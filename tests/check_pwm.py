import struct
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from board_session import BoardSession

PWM1_BASE = 0x02080000

with tempfile.TemporaryDirectory() as scratch:
    program = Path(scratch) / "idle.bin"
    program.write_bytes(struct.pack("<II", 0xe320f003, 0xeafffffd))
    board = BoardSession(program, 0x80000000, sys.argv[1])
    irq_events = []

    def qtest(command):
        board._qtest.write(command.encode() + b"\n")
        while (reply := board._qtest.readline().decode().strip()).startswith("IRQ "):
            irq_events.append(reply)
        assert reply == "OK" or reply.startswith("OK "), reply
        return reply.removeprefix("OK").strip()

    def write(offset, value):
        qtest(f"writel {PWM1_BASE + offset:#x} {value:#x}")

    def read(offset):
        return int(qtest(f"readl {PWM1_BASE + offset:#x}"), 0)

    try:
        board.start()
        qtest("irq_intercept_in /machine/soc/a7mpcore")
        assert read(0x10) == 0xfffe
        write(0x10, 3276)
        for sample in (819, 1639, 2458, 3278, 1000):
            write(0x0c, sample)
        assert read(0x04) == 0x44
        write(0x04, 0x40)
        assert read(0x04) == 4
        write(0x08, 2)

        # 32 kHz source, about 100 ms per period, watermark at two free slots.
        write(0x00, (1 << 26) | (3 << 16) | 1)
        assert read(0x04) & 0xf == 3
        assert board.output_state("backlight-permille") == 249

        clock_address = 0x020C4078
        clock_gate = int(qtest(f"readl {clock_address:#x}"), 0)
        qtest(f"writel {clock_address:#x} {clock_gate & ~(3 << 16):#x}")
        stopped_counter = read(0x14)
        time.sleep(0.12)
        assert read(0x14) == stopped_counter
        assert read(0x04) & 7 == 3
        assert board.output_state("backlight-permille") == 0
        qtest(f"writel {clock_address:#x} {clock_gate:#x}")
        assert read(0x04) & 7 == 3
        deadline = time.monotonic() + 0.7
        while read(0x04) & 7 == 3 and time.monotonic() < deadline:
            time.sleep(0.002)
        assert read(0x04) & 0x18 == 0x18
        assert "IRQ raise 83" in irq_events, irq_events
        assert read(0x14) <= 3277

        write(0x00, 0)
        write(0x04, 0x78)
        assert read(0x04) & 0x78 == 0
        assert "IRQ lower 83" in irq_events, irq_events
        write(0x00, 8)
        assert (read(0x00), read(0x04), read(0x10)) == (0, 0, 0xfffe)
        print("PWM1 FIFO, watermark, compare/rollover state, GIC interrupt and reset passed")
    finally:
        board.stop()
