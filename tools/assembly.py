"""Build a single Cortex-A7 assembly source for the board loader."""

import locale
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


def toolchain_directory():
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).parent.parent / "Resources"
    else:
        root = Path(__file__).resolve().parent.parent / "build"
    return root / "arm-gnu-toolchain" / "bin"


def assemble(source, load_address):
    source = source.resolve(strict=True)
    tool_bin = toolchain_directory()
    tools = {}
    for name in ("gcc", "ld"):
        tool = f"arm-none-eabi-{name}"
        bundled = tool_bin / (tool + (".exe" if sys.platform == "win32" else ""))
        tools[name] = str(bundled) if bundled.is_file() else shutil.which(tool)
        if not tools[name]:
            raise RuntimeError("找不到 ARM GNU 工具链。请解压完整的发布包，或在 PATH 中加入 arm-none-eabi-gcc 和 arm-none-eabi-ld。")

    def run(command):
        try:
            result = subprocess.run(
                command, cwd=source.parent, capture_output=True, timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("汇编或链接超过 30 秒。请检查源码及其包含的文件。") from error
        raw = result.stderr + result.stdout
        try:
            diagnostic = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            diagnostic = raw.decode(locale.getencoding(), errors="replace").strip()
        if result.returncode:
            raise RuntimeError(diagnostic or f"{Path(command[0]).name} 退出码 {result.returncode}")
        return diagnostic

    with TemporaryDirectory(prefix="alpha-build-") as directory:
        obj = Path(directory) / "program.o"
        elf = Path(directory) / "program.elf"
        language = "assembler-with-cpp" if source.suffix == ".S" else "assembler"
        assembler_dir = Path(tools["gcc"]).parent.parent / "arm-none-eabi" / "bin"
        search = ["-B", str(assembler_dir) + os.sep] if assembler_dir.is_dir() else []
        messages = [run([tools["gcc"], *search, "-mcpu=cortex-a7", "-marm", "-x", language,
                         "-c", str(source), "-o", str(obj)])]
        script = source.with_suffix(".ld")
        link = ["-T", str(script)] if script.is_file() else ["-n", f"-Ttext={load_address:#x}"]
        messages.append(run([tools["ld"], *link, "--require-defined=_start",
                             "-e", "_start", str(obj), "-o", str(elf)]))
        return elf.read_bytes(), "\n".join(message for message in messages if message)
