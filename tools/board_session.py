"""Control a running ALPHA-compatible QEMU session through local sockets."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from run_board import audio_arguments, qemu_command, qemu_loader, qspi_image_arguments, usb_image_arguments


ALPHA_MACHINE = "alientek-imx6ull-alpha"
ALPHA_IO_PATH = "/machine/alpha-io"


class BoardSession:
    def __init__(self, program=None, load_address=None, qemu="qemu-system-arm", *,
                 boot_arguments=(), memory=256, network=False, sd_boot=False, forwards=(),
                 storage="evk", expose_uart=False, speaker=False, tftp_dir=None,
                 usb_image=None, qspi_image=None, usb_keyboard=False,
                 gdb_port=0, pause_on_start=False):
        if (program is not None) == bool(boot_arguments):
            raise ValueError("需要一个裸机程序或一套系统启动文件")
        self.loader = qemu_loader(program, load_address) if program is not None else None
        self.boot_arguments = list(boot_arguments)
        self.memory = memory
        self.network = network
        self.sd_boot = sd_boot
        self.forwards = tuple(forwards)
        self.tftp_dir = tftp_dir
        self.storage = storage
        self.expose_uart = expose_uart
        self.speaker = speaker
        self.usb_keyboard = usb_keyboard
        self.gdb_port = gdb_port
        self.pause_on_start = pause_on_start
        if not 0 <= gdb_port <= 65535 or (pause_on_start and not gdb_port):
            raise ValueError("暂停启动需要有效的 GDB 端口。")
        if usb_keyboard:
            # Each emulated controller has one root port. Put the keyboard
            # on the other controller when a disk occupies USB Host.
            bus = 0 if usb_image is not None else 1
            self.boot_arguments.extend(["-device", f"usb-kbd,bus=usb-bus.{bus}"])
        if usb_image is not None:
            self.boot_arguments.extend(usb_image_arguments(usb_image))
        if qspi_image is not None:
            self.boot_arguments.extend(qspi_image_arguments(qspi_image))
        self.host_serial = None
        self.qemu = shutil.which(qemu)
        if self.qemu is None:
            raise ValueError(f"找不到 QEMU 可执行文件 {qemu}")
        self._stack = None
        self.process = None
        self._monitor_lock = threading.Lock()

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def start(self):
        self.stop()
        with ExitStack() as resources:
            directory = Path(resources.enter_context(tempfile.TemporaryDirectory(
                prefix="imx-", dir="/tmp" if sys.platform == "darwin" else None,
            )))
            self._display_path = directory / "lcd.ppm"
            self._errors = resources.enter_context(tempfile.TemporaryFile(mode="w+b"))
            # Bind loopback endpoints before launching QEMU so every private
            # connection has an assigned port on macOS and Windows.
            listeners = {}
            for name in ("uart", "qmp", "qtest"):
                listener = resources.enter_context(socket.socket(socket.AF_INET))
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                listener.settimeout(0.2)
                listeners[name] = listener

            def endpoint(name):
                return f"tcp:127.0.0.1:{listeners[name].getsockname()[1]}"

            serial = endpoint("uart")
            serial_backends = []
            if self.expose_uart:
                serial = "chardev:alpha-uart"
                uart_port = listeners["uart"].getsockname()[1]
                host_serial = (
                    "socket,id=alpha-host-serial,host=127.0.0.1,port=0,server=on,wait=off"
                    if sys.platform == "win32" else "pty,id=alpha-host-serial"
                )
                serial_backends = [
                    "-chardev", f"socket,id=alpha-console,host=127.0.0.1,port={uart_port}",
                    "-chardev", host_serial,
                    "-chardev", "hub,id=alpha-uart,chardevs.0=alpha-console,chardevs.1=alpha-host-serial",
                ]
            command = qemu_command(self.qemu, serial, self.loader, ALPHA_MACHINE,
                                   self.memory, self.network, self.sd_boot,
                                   self.forwards, self.storage, tftp_dir=self.tftp_dir)
            command += serial_backends + self.boot_arguments
            if self.speaker:
                command.extend(audio_arguments())
            if self.gdb_port:
                command.extend(["-gdb", f"tcp:127.0.0.1:{self.gdb_port}"])
            self.process = subprocess.Popen(
                command + ["-S", "-qmp", endpoint("qmp"), "-qtest", endpoint("qtest"),
                           "-qtest-log", os.devnull],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=self._errors,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            resources.callback(self._terminate)
            self.uart = resources.enter_context(self._accept(listeners["uart"], "uart"))
            self._uart_buffer = bytearray()
            self._uart_error = None
            self._uart_lock = threading.Lock()
            self._uart_stop = threading.Event()
            self.uart.settimeout(0.2)
            reader = threading.Thread(target=self._read_uart_loop, daemon=True)
            reader.start()
            resources.callback(self._stop_uart, reader)
            qmp = resources.enter_context(self._accept(listeners["qmp"], "qmp"))
            self._qmp_socket = qmp
            qmp.settimeout(8)
            self._qmp = resources.enter_context(qmp.makefile("rwb", buffering=0))
            greeting = self._qmp.readline()
            if not greeting or "QMP" not in json.loads(greeting):
                raise RuntimeError(self._startup_detail("QEMU 未返回监控协议握手"))
            self._monitor("qmp_capabilities")
            if self.expose_uart:
                devices = self._monitor("query-chardev")
                port = next((dev["filename"] for dev in devices
                             if dev["label"] == "alpha-host-serial"), "")
                if sys.platform == "win32":
                    endpoint_name = port.removeprefix("disconnected:").split(",", 1)[0]
                    if not endpoint_name.startswith("tcp:127.0.0.1:"):
                        raise RuntimeError("QEMU 未提供本机 TCP 串口")
                    self.host_serial = endpoint_name
                else:
                    if not port.startswith("pty:/dev/"):
                        raise RuntimeError("QEMU 未提供本机串口")
                    self.host_serial = port.removeprefix("pty:")
            qtest = resources.enter_context(self._accept(listeners["qtest"], "qtest"))
            self._qtest = resources.enter_context(qtest.makefile("rwb", buffering=0))
            self.set_key(False)
            if not self.pause_on_start:
                self._monitor("cont")
            self._stack = resources.pop_all()

    def _accept(self, listener, name):
        deadline = time.monotonic() + 6
        while self.running and time.monotonic() < deadline:
            try:
                connection, _ = listener.accept()
                listener.close()
                return connection
            except socket.timeout:
                continue
        raise RuntimeError(self._startup_detail(f"QEMU 接口 {name} 启动失败"))

    def _startup_detail(self, fallback):
        self._errors.seek(0)
        detail = self._errors.read(4000).decode(errors="replace").strip()
        return detail or fallback

    def _monitor(self, command, arguments=None):
        with self._monitor_lock:
            return self._monitor_exchange(command, arguments)

    def _monitor_exchange(self, command, arguments):
        request = {"execute": command}
        if arguments is not None:
            request["arguments"] = arguments
        self._qmp.write(json.dumps(request).encode() + b"\n")
        while True:
            line = self._qmp.readline()
            if not line:
                raise RuntimeError("QEMU 监控连接已关闭")
            reply = json.loads(line)
            if "return" in reply:
                return reply["return"]
            if "error" in reply:
                raise RuntimeError(reply["error"]["desc"])

    def _test(self, command):
        self._qtest.write(command.encode() + b"\n")
        result = self._qtest.readline().decode().strip()
        if result != "OK" and not result.startswith("OK "):
            raise RuntimeError(result or "QEMU GPIO 连接已关闭")
        return result.removeprefix("OK").strip()

    def set_key(self, pressed):
        self._test(f"set_irq_in {ALPHA_IO_PATH} key 0 {int(pressed)}")

    def output_state(self, name):
        return self._monitor("qom-get", {"path": ALPHA_IO_PATH, "property": name})

    def board_outputs(self):
        return self.output_state("led-on"), self.output_state("beep-on")

    def set_sensor(self, name, value):
        self._monitor("qom-set", {"path": "/machine/light-sensor",
                                   "property": name, "value": value})

    def set_adc1_input(self, millivolts):
        self._monitor("qom-set", {"path": "/machine/soc/adc1",
                                  "property": "channel-1-mv", "value": millivolts})

    def set_touch(self, x, y, down):
        # The ALPHA FT5426 panel connects the axes in this order.
        contact = y | (x << 12) | (int(down) << 24)
        self._monitor("qom-set", {"path": "/machine/touch-panel",
                                   "property": "contact", "value": contact})

    def send_usb_key(self, name, down):
        self._monitor("input-send-event", {"events": [{
            "type": "key", "data": {"down": down, "key": {"type": "qcode", "data": name}},
        }]})

    def capture_display(self):
        with self._monitor_lock:
            self._monitor_exchange("screendump", {"filename": str(self._display_path)})
            return self._display_path.read_bytes()

    def read_uart(self):
        with self._uart_lock:
            if not self._uart_buffer and self._uart_error is not None:
                raise RuntimeError("QEMU 串口连接已关闭") from self._uart_error
            data = bytes(self._uart_buffer[:65536])
            del self._uart_buffer[:len(data)]
            return data

    def _read_uart_loop(self):
        while not self._uart_stop.is_set():
            try:
                data = self.uart.recv(8192)
                if not data:
                    raise EOFError("UART 流结束")
            except socket.timeout:
                continue
            except (OSError, EOFError) as error:
                with self._uart_lock:
                    self._uart_error = error
                return
            with self._uart_lock:
                self._uart_buffer.extend(data)
                overflow = len(self._uart_buffer) - 1024 * 1024
                if overflow > 0:
                    del self._uart_buffer[:overflow]

    def _stop_uart(self, reader):
        self._uart_stop.set()
        reader.join(timeout=1)

    def send_uart(self, data):
        self.uart.sendall(data)

    def reset(self):
        if not self.running:
            raise RuntimeError("模拟器未运行")
        self.set_key(False)
        self._monitor("system_reset")

    def _terminate(self):
        if self.running:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None

    def stop(self):
        self.host_serial = None
        if self._stack is not None:
            if self.running and self._monitor_lock.acquire(timeout=0.2):
                try:
                    self._qmp_socket.settimeout(0.8)
                    self._monitor_exchange("quit", None)
                    self.process.wait(timeout=1)
                except (OSError, RuntimeError, subprocess.TimeoutExpired):
                    pass
                finally:
                    self._monitor_lock.release()
            try:
                self._qmp_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            finally:
                self._stack.close()
                self._stack = None
