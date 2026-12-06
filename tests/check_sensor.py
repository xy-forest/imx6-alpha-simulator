import struct
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from board_session import BoardSession

with tempfile.TemporaryDirectory() as directory:
    program = Path(directory) / "idle.bin"
    program.write_bytes(struct.pack("<II", 0xe320f003, 0xeafffffd))
    board = BoardSession(program, 0x80000000, qemu=sys.argv[1])
    board.start()
    try:
        def write(offset, value):
            board._test(f"writeb {0x021a0000 + offset:#x} {value:#x}")

        def read(offset):
            return int(board._test(f"readb {0x021a0000 + offset:#x}"), 0)

        def address(register):
            write(8, 0xb0)
            write(16, 0x3c)
            assert read(12) & 1 == 0, "I2C1 slave did not acknowledge"
            write(16, register)

        def set_register(register, value):
            address(register)
            write(16, value)
            write(8, 0x80)

        def get_registers(register, count):
            address(register)
            write(8, 0xb4)
            write(16, 0x3d)
            assert read(12) & 1 == 0, "I2C1 slave did not acknowledge read"
            write(8, 0xa0)
            read(16)
            result = [read(16) for _ in range(count - 1)]
            write(8, 0x80)
            return result + [read(16)]

        for prop, value in {"ambient-raw": 0x1234, "infrared-raw": 0x155,
                            "proximity-raw": 0x243}.items():
            board._monitor("qom-set", {"path": "/machine/light-sensor",
                                      "property": prop, "value": value})
        assert get_registers(0, 1) == [0]
        set_register(0, 3)
        assert get_registers(0, 1) == [3]
        deadline = time.monotonic() + 2
        while get_registers(1, 1) != [3]:
            if time.monotonic() >= deadline:
                raise AssertionError("I2C sensor conversion did not complete")
            time.sleep(0.01)
        set_register(2, 1)
        assert int(board._test("readl 0x0209c008"), 0) & 2 == 0
        assert get_registers(0x0a, 6) == [0x01, 0x55, 0x34, 0x12, 0x83, 0xa4]
        assert get_registers(1, 1) == [3]
        set_register(1, 3)
        assert get_registers(1, 1) == [0]
        assert int(board._test("readl 0x0209c008"), 0) & 2
        set_register(0, 4)
        assert get_registers(0, 1) == [0]
        assert get_registers(0x0a, 6) == [0] * 6
        print("I2C1 AP3216C: mode, conversion, six data registers, GPIO interrupt and reset passed")
    finally:
        board.stop()
