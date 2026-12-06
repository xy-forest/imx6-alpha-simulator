import re
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
from board_session import BoardSession
from run_board import sd_boot_arguments


def read_until(board, marker, timeout):
    output = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        output.extend(board.read_uart())
        if marker in output:
            return bytes(output)
        time.sleep(0.05)
    raise TimeoutError(output[-2500:].decode(errors="replace"))


def tap(board, x, y):
    board.set_touch(x, y, True)
    time.sleep(0.16)
    board.set_touch(x, y, False)
    time.sleep(0.20)


def calculator_display(board):
    signature, size, maximum, pixels = board.capture_display().split(b"\n", 3)
    assert (signature, size, maximum) == (b"P6", b"1024 600", b"255")
    return pixels[3 * 1024 * 12:3 * 1024 * 45]


def wait_display(board, matches, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pixels = calculator_display(board)
        if matches(pixels):
            return pixels
        time.sleep(0.05)
    raise TimeoutError("Calculator display did not settle")


image = PROJECT / "build/images/alientek-linux4.img"
board = BoardSession(qemu=sys.argv[1], boot_arguments=sd_boot_arguments(image, "sd"),
                     sd_boot=True, storage="sd", memory=512)
try:
    board.start()
    boot = read_until(board, b"/ # ", 45)
    assert b"Linux version 4.1.15" in boot
    assert b"#0: wm8960-audio" in boot
    assert b"imx-rng 2284000.rngb: iMX RNG Registered." in boot
    assert b"flexcan 2090000.can: device registered" in boot
    assert b"Timeout for adc calibration" not in boot

    assert board.output_state("backlight-permille") == 1000
    for brightness, duty in ((4, 125), (0, 0), (7, 1000)):
        board.send_uart(
            f"echo {brightness} >/sys/class/backlight/backlight/brightness; "
            "printf '\\nPWM-%s\\n' DONE\r".encode()
        )
        read_until(board, b"\nPWM-DONE", 10)
        deadline = time.monotonic() + 1
        while board.output_state("backlight-permille") != duty:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Backlight did not reach {duty}/1000")
            time.sleep(0.01)

    for voltage, raw in ((0, b"0"), (1650, b"2048"), (3300, b"4095")):
        board.set_adc1_input(voltage)
        board.send_uart(
            b"cat /sys/bus/iio/devices/iio:device0/in_voltage1_raw; "
            b"printf '\\nADC-%s\\n' DONE\r"
        )
        adc = read_until(board, b"\nADC-DONE", 10)
        assert re.search(rb"\n" + raw + rb"\r?\n", adc), adc

    before = calculator_display(board)
    board.send_uart(b"qt-linuxfb qt-calculator >/tmp/qt.log 2>&1 &\r")
    wait_display(board, lambda pixels: pixels != before, 60)
    time.sleep(0.5)
    tap(board, 850, 103)
    zero = calculator_display(board)

    for x, y in ((428, 430), (764, 540), (597, 430), (932, 540)):
        tap(board, x, y)
    result = wait_display(board, lambda pixels: pixels != zero, 4)
    tap(board, 850, 103)
    wait_display(board, lambda pixels: pixels == zero, 4)
    tap(board, 428, 320)
    wait_display(board, lambda pixels: pixels == result, 4)

    board.send_uart(
        b"/sbin/ip link set can0 up type can bitrate 125000 loopback on && "
        b"/sbin/ip -details link show can0; printf '\\nCAN-%s\\n' READY\r"
    )
    can_setup = read_until(board, b"\nCAN-READY", 15)
    assert b"bitrate 125000" in can_setup, can_setup
    board.send_uart(
        b"candump -L -n 1 can0 >/tmp/can-frame & p=$!; sleep 1; "
        b"cansend can0 321#00417F80FF0D0A; wait $p; cat /tmp/can-frame; "
        b"printf 'CAN-RX=%s\\n' \"$(cat /sys/class/net/can0/statistics/rx_packets)\"; "
        b"printf 'CAN-%s\\n' DONE\r"
    )
    can = read_until(board, b"\nCAN-DONE", 25)
    assert re.search(rb"\([\d.]+\) can0 321#00417F80FF0D0A", can), can
    assert re.search(rb"\nCAN-RX=[1-9]\d*", can), can
    print("Linux 4.1.15 boot, RNGB, ADC, ARM Qt LinuxFB and touch, FlexCAN hardware loopback passed")
finally:
    board.stop()
