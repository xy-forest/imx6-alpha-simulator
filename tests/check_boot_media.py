import hashlib
from pathlib import Path
import struct
import sys
import time

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
from board_session import BoardSession
from run_board import sd_boot_arguments


def wait_for_uart(board, marker):
    output = bytearray()
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        output.extend(board.read_uart())
        if marker in output:
            return bytes(output)
        time.sleep(0.05)
    raise TimeoutError(output[-2500:].decode(errors="replace"))


def wait_for_payload(board):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        registers = board._monitor("human-monitor-command", {"command-line": "info registers"})
        if "r04=53444e45" in registers.lower():
            assert "r15=00910044" in registers.lower(), registers
            return
        time.sleep(0.05)
    raise TimeoutError(registers)


image = PROJECT / "build/images/alientek-linux4.img"
with image.open("rb") as stream:
    stream.seek(1024)
    initial = stream.read(512)

# The new IVT loads an ARM program to OCRAM. Its first instruction sets r4
# from a literal and its second instruction keeps the CPU at that address.
base = 0x00910000
sector = bytearray(512)
sector[:4] = b"\xd1\x00\x20\x40"
struct.pack_into("<7I", sector, 4, base + 64, 0, 0, base + 32, base, 0, 0)
struct.pack_into("<3I", sector, 32, base, len(sector), 0)
struct.pack_into("<3I", sector, 64, 0xe59f4000, 0xeafffffe, 0x53444e45)
encoded = "".join(f"\\0{byte:03o}" for byte in sector[:76])
digest = hashlib.sha256(sector).hexdigest().encode("ascii")
board = BoardSession(qemu=sys.argv[1], boot_arguments=sd_boot_arguments(image, "sd"),
                     sd_boot=True, storage="sd", memory=512)
try:
    board.start()
    boot = wait_for_uart(board, b"/ # ")
    assert b"U-Boot 2016.03" in boot
    board.send_uart((
        f"printf '%b' '{encoded}' | dd of=/dev/mmcblk0 bs=512 seek=2 conv=sync,notrunc && "
        "sync && dd if=/dev/mmcblk0 bs=512 skip=2 count=1 2>/dev/null | sha256sum; "
        "printf '\\nFLASH-%s\\n' DONE\r"
    ).encode("ascii"))
    written = wait_for_uart(board, b"\nFLASH-DONE")
    assert digest in written, written
    for _ in range(2):
        board.reset()
        wait_for_payload(board)
finally:
    board.stop()

with image.open("rb") as stream:
    stream.seek(1024)
    assert stream.read(512) == initial
print("Guest Linux rewrote the SD IVT via the uSDHC driver; both resets executed the replacement ARM instructions in OCRAM. The source image did not change.")
