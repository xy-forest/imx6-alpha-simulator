#!/usr/bin/env python3
"""Inspect the installed i.MX6UL model without running guest firmware."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo


def inspect_model(qemu):
    commands = [
        {"execute": "qmp_capabilities"},
        {"execute": "human-monitor-command", "arguments": {"command-line": "info qtree"}},
        {"execute": "quit"},
    ]
    result = subprocess.run(
        [qemu, "-M", "mcimx6ul-evk", "-S", "-display", "none", "-serial", "none",
         "-monitor", "none", "-nic", "none", "-qmp", "stdio"],
        input="\n".join(json.dumps(item) for item in commands) + "\n",
        text=True, capture_output=True, timeout=15, check=True,
    )
    tree = None
    version = None
    for line in result.stdout.splitlines():
        item = json.loads(line)
        if "error" in item:
            raise RuntimeError(item["error"])
        if "QMP" in item:
            version = item["QMP"]["version"]
        if isinstance(item.get("return"), str):
            tree = item["return"]
    if tree is None or version is None:
        raise RuntimeError("QEMU did not return a device tree and version")
    return {"version": version, "device_tree": tree, "diagnostics": result.stderr}


def probe_registers(qemu):
    commands = [
        "readl 0x020e0068", "writel 0x020e0068 0x5", "readl 0x020e0068",
        "readl 0x0209c004", "writel 0x0209c004 0x8", "readl 0x0209c004",
        "writel 0x0209c000 0x8", "readl 0x0209c000", "readl 0x0209c008",
        "irq_intercept_out /machine/soc/gpio0",
        "writel 0x0209c000 0x0", "writel 0x0209c000 0x8", "writel 0x0209c000 0x0",
        "set_irq_in /machine/soc/gpio0 unnamed-gpio-in 18 1", "readl 0x0209c008",
        "set_irq_in /machine/soc/gpio0 unnamed-gpio-in 18 0", "readl 0x0209c008",
    ]
    trace = []
    with tempfile.TemporaryDirectory(prefix="alpha-probe-", dir="/tmp") as directory:
        address = str(Path(directory) / "qtest.sock")
        with tempfile.TemporaryFile(mode="w+t") as diagnostics:
            process = subprocess.Popen(
                [qemu, "-M", "mcimx6ul-evk", "-S", "-display", "none",
                 "-serial", "none", "-monitor", "none", "-nic", "none",
                 "-qtest", f"unix:{address},server=on,wait=off", "-qtest-log", "/dev/null"],
                stdout=subprocess.DEVNULL, stderr=diagnostics,
            )
            try:
                with socket.socket(socket.AF_UNIX) as connection:
                    connection.settimeout(3)
                    deadline = time.monotonic() + 5
                    while True:
                        try:
                            connection.connect(address)
                            break
                        except (FileNotFoundError, ConnectionRefusedError):
                            if process.poll() is not None or time.monotonic() >= deadline:
                                raise RuntimeError("QEMU qtest socket did not become ready")
                            time.sleep(0.02)
                    with connection.makefile("rwb", buffering=0) as channel:
                        for command in commands:
                            channel.write((command + "\n").encode())
                            events = []
                            while True:
                                response = channel.readline().decode().strip()
                                if not response.startswith("IRQ "):
                                    break
                                events.append(response)
                            if not (response == "OK" or response.startswith("OK ")):
                                raise RuntimeError(f"{command}: {response}")
                            trace.append({"command": command, "response": response, "events": events})
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            diagnostics.seek(0)
            return {"trace": trace, "diagnostics": diagnostics.read()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", default="qemu-system-arm")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    qemu = shutil.which(args.qemu)
    if qemu is None:
        parser.error(f"QEMU executable not found: {args.qemu}")
    report = {
        "recorded_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "host": {"system": platform.system(), "machine": platform.machine()},
        "qemu_executable": qemu,
        "machine": "mcimx6ul-evk",
        "scope": "Paused virtual hardware only; no guest firmware or real-board comparison.",
        "model": inspect_model(qemu),
        "register_probe": probe_registers(qemu),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"Saved probe results: {args.output.resolve()}")
    for entry in report["register_probe"]["trace"]:
        print(f"{entry['command']} => {entry['response']}")
        for event in entry["events"]:
            print(f"  {event}")


if __name__ == "__main__":
    main()
