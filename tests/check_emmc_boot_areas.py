import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'tools'))
from board_session import BoardSession
from run_board import sd_boot_arguments


def receive(board, wait, timeout=40):
    deadline = time.monotonic() + timeout
    output = bytearray()
    while time.monotonic() < deadline:
        output += board.read_uart()
        if wait in output:
            return bytes(output)
        time.sleep(0.015)
    raise TimeoutError(output[-5000:].decode(errors='replace'))


size = 4 * 1024 * 1024
base = 0x00910000
sector = bytearray(512)
sector[:4] = b'\xd1\x00\x20\x40'
struct.pack_into('<7I', sector, 4, base + 64, 0, 0, base + 32, base, 0, 0)
struct.pack_into('<3I', sector, 32, base, len(sector), 0)
struct.pack_into('<3I', sector, 64, 0xe59f4000, 0xeafffffe, 0x424f4f32)
with tempfile.TemporaryDirectory() as work:
    image = Path(work) / 'emmc.img'
    with (root / 'build/images/alientek-demo.img').open('rb') as original, image.open('wb') as combined:
        combined.write(original.read(size))
        combined.seek(size + 1024)
        combined.write(sector)
        combined.seek(size * 2)
        original.seek(0)
        shutil.copyfileobj(original, combined)
        combined.seek(size * 2 + 1024)
        combined.write(bytes(512))
    arguments = ['-machine', f'emmc-boot-area-size={size},emmc-boot-area=1']
    arguments += sd_boot_arguments(image, 'emmc')
    board = BoardSession(qemu=sys.argv[1], boot_arguments=arguments,
                         sd_boot=True, storage='emmc', memory=512)
    try:
        board.start()
        boot = receive(board, b'Hit any key to stop autoboot:')
        assert b'U-Boot 2016.03' in boot, boot
        print(boot.decode(errors='replace'), flush=True)
        board.send_uart(b'\r')
        print(receive(board, b'=> ').decode(errors='replace'), flush=True)
        for command in (b'mmc dev 1 0', b'mmc partconf 1 0 2 0'):
            board.send_uart(command + b'\r')
            print(receive(board, b'=> ').decode(errors='replace'), flush=True)
        for _ in range(2):
            board.reset()
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                registers = board._monitor('human-monitor-command', {'command-line': 'info registers'})
                if 'r04=424f4f32' in registers.lower():
                    assert 'r15=00910044' in registers.lower(), registers
                    print('Boot2 ARM code executed after reset', flush=True)
                    break
                time.sleep(.08)
            else:
                raise TimeoutError(registers + '\n' + board.read_uart().decode(errors='replace'))
    finally:
        board.stop()
    with image.open('rb') as original:
        original.seek(size + 1024)
        assert original.read(512) == sector
