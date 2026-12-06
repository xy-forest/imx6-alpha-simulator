import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'tools'))
from board_session import BoardSession
from run_board import audio_arguments, qemu_loader


def compile_firmware(work):
    obj = work / 'sai-native.o'
    program = work / 'sai-native.bin'
    subprocess.run(['clang', '-target', 'armv7-none-eabi', '-mcpu=cortex-a7',
                    '-c', PROJECT / 'tests/sai-native.S', '-o', obj], check=True)
    data = obj.read_bytes()
    section_offset, = struct.unpack_from('<I', data, 32)
    section_size, count, names_index = struct.unpack_from('<HHH', data, 46)
    sections = [struct.unpack_from('<10I', data, section_offset + section_size * i)
                for i in range(count)]
    names = sections[names_index]
    strings = data[names[4]:names[4] + names[5]]
    text_index = next(i for i, sec in enumerate(sections)
                      if strings[sec[0]:].split(b'\0', 1)[0] == b'.text')
    assert not any(sec[1] in (4, 9) and sec[7] == text_index for sec in sections)
    offset, size = sections[text_index][4:6]
    program.write_bytes(data[offset:offset + size])
    return program


def check_sai(qemu, work):
    program = compile_firmware(work)
    audio = work / 'sai-native.wav'
    args = ['-device', qemu_loader(program, 0x80000000)] + audio_arguments(audio)
    board = BoardSession(qemu=qemu, boot_arguments=args)
    interrupts = set()

    def qtest(command):
        board._qtest.write(command.encode() + b'\n')
        while (line := board._qtest.readline().decode().strip()).startswith('IRQ '):
            interrupts.add(line)
        assert line.startswith('OK'), line
        return line.removeprefix('OK').strip()

    def read(address):
        return int(qtest(f'readl {address:#x}'), 16)

    board.start()
    try:
        for side, value in [('left', 0x12340000), ('right', -0x22000000)]:
            board._monitor('qom-set', {'path': '/machine/audio-codec',
                                      'property': 'input-' + side, 'value': value})
        qtest('irq_intercept_in /machine/soc/a7mpcore')
        qtest('writel 0x80002000 1')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            count = read(0x8000200c)
            if count >= 500:
                break
            assert read(0x80002010) == 0, 'WM8960 did not acknowledge I²C writes'
            time.sleep(.015)
        left = read(0x80002004)
        right = read(0x80002008)
        assert count >= 500 and (left, right) == (0x1234, 0xde00), (count, left, right)
        assert {'IRQ raise 98', 'IRQ lower 98'}.issubset(interrupts), interrupts
        print(f'ARM read SAI2 RX words {left:#06x} and {right:#06x} across {count} frames. IRQ 98 asserted and cleared.')

        # The guest has completed codec setup. Mute its DAC over I²C2.
        for offset, value in ((8, 0xb0), (16, 0x34), (16, 0x0a), (16, 0x08), (8, 0x80)):
            qtest(f'writeb {0x021a4000 + offset:#x} {value:#x}')
        time.sleep(.30)
        board._monitor('quit')
        assert board.process.wait(timeout=8) == 0
    finally:
        board.stop()

    with wave.open(str(audio), 'rb') as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (48000, 2, 2)
        pcm = list(struct.iter_unpack('<hh', wav.readframes(wav.getnframes())))
    signal = [frame for frame in pcm if abs(abs(frame[0]) - 8192) <= 1 and
              abs(frame[0] + frame[1]) <= 1]
    assert len(signal) >= 250 and signal[0][0] != signal[0][1], len(signal)
    assert any(left > 0 for left, _ in signal) and any(left < 0 for left, _ in signal)
    assert pcm[-48:] == [(0, 0)] * 48, pcm[-8:]
    print(f'48 kHz stereo WAV captured {len(signal)} matching guest TX frames and went silent after codec mute.')


with tempfile.TemporaryDirectory() as work:
    check_sai(sys.argv[1], Path(work))
