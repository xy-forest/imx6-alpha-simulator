import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
from board_session import BoardSession
from run_board import sd_boot_arguments


def compile_program(directory):
    obj = directory / "tftp-led.o"
    subprocess.run(
        ["clang", "-target", "armv7-none-eabi", "-mcpu=cortex-a7", "-Os", "-ffreestanding",
         "-c", PROJECT / "tests/tftp-led.c", "-o", obj],
        check=True,
    )
    data = obj.read_bytes()
    offset, = struct.unpack_from("<I", data, 32)
    entry_size, count, names_index = struct.unpack_from("<HHH", data, 46)
    sections = [struct.unpack_from("<10I", data, offset + entry_size * index)
                for index in range(count)]
    _, _, _, _, offset, size, *_ = sections[names_index]
    names = data[offset:offset + size]
    text_index = next(index for index, section in enumerate(sections)
                      if names[section[0]:].split(b"\0", 1)[0] == b".text")
    assert not any(section[1] in (4, 9) and section[7] == text_index for section in sections)
    offset, size = sections[text_index][4:6]
    program = data[offset:offset + size]
    (directory / "tftp-led.bin").write_bytes(program)
    return program


def expect(board, marker, timeout=10):
    output = bytearray()
    deadline = time.monotonic() + timeout
    while marker not in output and time.monotonic() < deadline:
        output.extend(board.read_uart())
        if b"data abort" in output:
            break
        time.sleep(0.01)
    print(output.decode(errors="replace").replace("\r", ""), end="", flush=True)
    assert marker in output and b"data abort" not in output, repr(output)
    return output


def command(board, text, marker=b"=> "):
    board.send_uart(text.encode("ascii") + b"\r")
    return expect(board, marker)


def check_tftp(qemu, directory):
    payload = compile_program(directory)
    image = PROJECT / "build/images/alientek-linux4.img"
    board = BoardSession(qemu=qemu, boot_arguments=sd_boot_arguments(image, "sd"),
                         sd_boot=True, storage="sd", memory=512, tftp_dir=directory)
    try:
        board.start()
        expect(board, b"Hit any key to stop autoboot", 20)
        board.send_uart(b" ")
        expect(board, b"=> ")
        for setting in ("ethaddr 52:54:00:12:34:56", "ipaddr 10.0.2.15",
                        "serverip 10.0.2.2", "netmask 255.255.255.0"):
            command(board, f"setenv {setting}")
        output = command(board, "tftpboot 0x82000000 tftp-led.bin")
        assert f"Bytes transferred = {len(payload)} ".encode() in output, output
        output = command(board, f"crc32 0x82000000 {len(payload):x}")
        assert f"==> {zlib.crc32(payload):08x}".encode() in output, output
        command(board, "go 0x82000000", b"Starting application at 0x82000000")
        levels = []
        deadline = time.monotonic() + 6
        while len(levels) < 4 and time.monotonic() < deadline:
            level = board.output_state("led-on")
            if not levels or levels[-1] != level:
                levels.append(level)
            time.sleep(0.025)
        print("LED0:", " -> ".join("on" if level else "off" for level in levels))
        assert len(levels) == 4, "The downloaded ARM C program did not blink LED0"
    finally:
        board.stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="alpha-tftp,") as directory:
        check_tftp(sys.argv[1], Path(directory))
