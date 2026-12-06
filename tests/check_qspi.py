import hashlib
import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
from board_session import BoardSession
from run_board import qspi_image_arguments, sd_boot_arguments


def read_until(board, marker, timeout=15):
    output = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        output.extend(board.read_uart())
        if marker in output:
            return bytes(output)
        time.sleep(0.04)
    raise TimeoutError(output[-2600:].decode(errors="replace"))


def run(board, command):
    board.send_uart((command + "; printf '\\nNOR-%s\\n' DONE\r").encode())
    return read_until(board, b"\nNOR-DONE")


image = Path(sys.argv[2]) if len(sys.argv) > 2 else PROJECT / "build/images/alientek-linux4.img"
payload = b"MX6ULL88" * 75
erased = hashlib.sha256(bytes([255]) * 640).hexdigest().encode()
written = hashlib.sha256(payload + bytes([255]) * 40).hexdigest().encode()
offset = 131071  # 128-byte blocks, spanning the 16 MiB address boundary.

with tempfile.TemporaryDirectory() as work:
    fixture = Path(work) / "flash.img"
    fill = bytes([255]) * 1024 * 1024
    with fixture.open("wb") as stream:
        for _ in range(32):
            stream.write(fill)
        stream.seek(0)
        stream.write(b"ALPHA-NOR")
    initial = hashlib.sha256(fixture.read_bytes()).digest()
    args = sd_boot_arguments(image, "sd") + qspi_image_arguments(fixture)
    board = BoardSession(qemu=sys.argv[1], boot_arguments=args, sd_boot=True,
                         storage="sd", memory=512)
    try:
        board.start()
        boot = read_until(board, b"/ # ", 55)
        assert b"n25q256a (32768 Kbytes)" in boot
        info = run(board, "cat /proc/mtd; dd if=/dev/mtd0 bs=9 count=1 2>/dev/null")
        assert b"mtd0: 02000000 00010000" in info
        assert b"\nALPHA-NOR" in info

        read = f"dd if=/dev/mtd0 bs=128 skip={offset} count=5 2>/dev/null | sha256sum"
        assert erased in run(board, read)
        result = run(
            board,
            "i=0; while [ $i -lt 75 ]; do printf MX6ULL88; i=$((i+1)); done >/tmp/nor.bin; "
            f"dd if=/tmp/nor.bin of=/dev/mtd0 bs=128 seek={offset} conv=notrunc 2>/dev/null; {read}",
        )
        assert written in result, result
        # Rewriting a programmed byte with 0xff cannot set its bits back to one.
        result = run(
            board,
            f"printf '\\377' | dd of=/dev/mtd0 bs=1 seek={offset * 128} conv=notrunc 2>/dev/null; {read}",
        )
        assert written in result, result
        board.reset()
        read_until(board, b"/ # ", 55)
        assert written in run(board, read)

        result = run(board, f"/usr/sbin/flash_erase /dev/mtd0 0xff0000 2 && {read}")
        assert erased in result, result
        assert b"\nALPHA-NOR" in run(board, "dd if=/dev/mtd0 bs=9 count=1 2>/dev/null")
    finally:
        board.stop()
    assert hashlib.sha256(fixture.read_bytes()).digest() == initial
    print("N25Q256A JEDEC probe, DTR reads, four-byte page programming, reset retention, erase and image isolation passed")
