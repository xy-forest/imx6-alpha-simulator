import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'tools'))
from board_session import BoardSession
from run_board import sd_boot_arguments

BASE = 0x021BC000
PLL_ARM = 0x020C8000
CACRR = 0x020C4010
BUSY = 1 << 8
ERROR = 1 << 9
RELOAD = 1 << 10
UNLOCK = 0x3E770000
GP1_ROW = 38
GP1_SHADOW = 0x660


def read(board, address):
    return int(board._test(f'readl {address:#x}'), 16)


def write(board, address, value):
    board._test(f'writel {address:#x} {value:#x}')


def wait_idle(board):
    deadline = time.monotonic() + 0.7
    while time.monotonic() < deadline:
        ctrl = read(board, BASE)
        if not ctrl & BUSY:
            assert not ctrl & ERROR, hex(ctrl)
            return
    raise TimeoutError('OCOTP BUSY did not clear')


def sense(board, row):
    write(board, BASE, row)
    write(board, BASE + 0x30, 1)
    wait_idle(board)
    return read(board, BASE + 0x40)


def program(board, row, value):
    write(board, BASE, UNLOCK | row)
    write(board, BASE + 0x20, value)
    wait_idle(board)


def receive(board, marker):
    deadline = time.monotonic() + 65
    output = bytearray()
    while time.monotonic() < deadline:
        output.extend(board.read_uart())
        if marker in output:
            return bytes(output)
        time.sleep(0.04)
    raise TimeoutError(output[-3000:].decode(errors='replace'))


qemu = sys.argv[1]
image = PROJECT / 'build/images/alientek-linux4.img'
board = BoardSession(qemu=qemu, boot_arguments=sd_boot_arguments(image, 'sd'),
                     storage='sd', sd_boot=True, memory=512)
try:
    board.start()
    boot = receive(board, b'/ # ')
    assert b'792 MHz (running at 396 MHz)' in boot, boot[:2000]
    assert read(board, BASE + 0x440) & 0x30000 == 0x20000
    assert sense(board, 4) & 0x30000 == 0x20000
    board.send_uart(b"cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_frequencies; printf '\\nOCOTP-%s\\n' READY\r")
    frequencies = receive(board, b'\nOCOTP-READY')
    assert b'792000' in frequencies and b'996000' not in frequencies, frequencies
    for line in boot.splitlines():
        if b'CPU:   Freescale' in line or b'Linux version ' in line:
            print(line.decode(errors='replace'))
    print(frequencies.decode(errors='replace').strip(), flush=True)
    board.send_uart(
        b"cd /sys/devices/system/cpu/cpu0/cpufreq && echo userspace >scaling_governor && "
        b"echo 792000 >scaling_setspeed && cat scaling_cur_freq && "
        b"printf '\\nOCOTP-%s\\n' SWITCHED\r"
    )
    switched = receive(board, b'\nOCOTP-SWITCHED')
    assert b'\n792000\r\n' in switched, switched
    assert read(board, PLL_ARM) & 0x7f == 66
    assert read(board, CACRR) & 7 == 0
    print(switched.decode(errors='replace').strip(), flush=True)
finally:
    board.stop()

with tempfile.TemporaryDirectory() as work:
    program_file = Path(work) / "idle.bin"
    program_file.write_bytes(bytes.fromhex("feffffea"))
    raw = BoardSession(program_file, 0x80000000, qemu, memory=512)
    try:
        raw.start()
        assert read(raw, PLL_ARM) == 0x00013063
        assert read(raw, CACRR) == 0
        assert read(raw, BASE + GP1_SHADOW) == 0
        write(raw, BASE + GP1_SHADOW, 0xDEADBEEF)
        assert read(raw, BASE + GP1_SHADOW) == 0xDEADBEEF
        assert sense(raw, GP1_ROW) == 0
        write(raw, BASE + 0x20, 0x99)
        assert sense(raw, GP1_ROW) == 0
        program(raw, GP1_ROW, 0x15)
        program(raw, GP1_ROW, 0x20)
        assert sense(raw, GP1_ROW) == 0x35
        assert read(raw, BASE + GP1_SHADOW) == 0xDEADBEEF
        write(raw, BASE + 4, RELOAD)
        wait_idle(raw)
        assert read(raw, BASE + GP1_SHADOW) == 0x35
        write(raw, BASE + GP1_SHADOW, 0xAA)
        raw.reset()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and read(raw, BASE + GP1_SHADOW) != 0x35:
            time.sleep(0.01)
        assert read(raw, BASE + GP1_SHADOW) == 0x35
        program(raw, 0, 3 << 10)
        write(raw, BASE + 4, RELOAD)
        wait_idle(raw)
        write(raw, BASE + GP1_SHADOW, 0)
        assert read(raw, BASE) & ERROR
        write(raw, BASE + 8, ERROR)
        write(raw, BASE, UNLOCK | GP1_ROW)
        write(raw, BASE + 0x20, 0x40)
        assert read(raw, BASE) & ERROR
        write(raw, BASE + 8, ERROR)
        assert sense(raw, GP1_ROW) == 0x35
        print('OCOTP direct sense, keyed one-way programming, shadow reload and override, reset retention, and region locking passed.')
    finally:
        raw.stop()
