import argparse
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

parser = argparse.ArgumentParser(description="在进程内验证 ALPHA 板的 ARM、GPIO、引脚复用、UART 和复位")
parser.add_argument("qemu", help="已应用板型补丁的 qemu-system-arm")
parser.add_argument("--clang", default="clang", help="支持 ARM 目标的 Clang")
args = parser.parse_args()

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'tools'))
from board_session import BoardSession

source = '''.syntax unified
.arm
.text
.global _start
_start:
 ldr r3, =0x020e0000
 mov r1, #5
 str r1,[r3,#0x68]
 str r1,[r3,#0x8c]
 ldr r3, =0x02290000
 str r1,[r3,#0x0c]
 ldr r3, =0x020ac000
 mov r1, #2
 str r1,[r3,#4]
 str r1,[r3,#0]
 ldr r4, =0x0209c000
 mov r1,#8
 str r1,[r4,#0]
 str r1,[r4,#4]
 mov r1,#0x30
 str r1,[r4,#0x10]
 mov r1,#0x40000
 str r1,[r4,#0x14]
 str r1,[r4,#0x18]
 ldr r0, =0x02020000
 mov r1, #1
 str r1,[r0,#0x80]
 mov r1,#7
 str r1,[r0,#0x84]
 mov r1,#82
 str r1,[r0,#0x40]
loop:
 ldr r1,[r4,#8]
 tst r1,#0x40000
 movne r1,#8
 moveq r1,#0
 str r1,[r4,#0]
 ldr r1,[r0,#0x98]
 tst r1,#1
 ldrne r1,[r0,#0]
 strne r1,[r0,#0x40]
 b loop
'''

def ensure(probe):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        if probe():
            return
        time.sleep(.02)
    raise RuntimeError('超时')

with tempfile.TemporaryDirectory() as tmp:
    d=Path(tmp); s=d/'native.S'; o=d/'native.o'; b=d/'native.bin'; s.write_text(source)
    subprocess.run([args.clang,'-target','armv7-none-eabi','-mcpu=cortex-a7','-c',s,'-o',o],check=True)
    data=o.read_bytes(); offset=struct.unpack_from('<I',data,32)[0]; size,n,name=struct.unpack_from('<HHH',data,46)
    sections=[struct.unpack_from('<10I',data,offset+size*i) for i in range(n)]
    ni=sections[name]; names=data[ni[4]:ni[4]+ni[5]]
    t=next(x for x in sections if names[x[0]:].split(b'\0',1)[0]==b'.text')
    assert not any(r[1] in (4,9) and r[7] == sections.index(t) for r in sections)
    b.write_bytes(data[t[4]:t[4]+t[5]])
    session=BoardSession(b,0x80000000,qemu=args.qemu)
    try:
        session.start()
        ensure(lambda:b'R' in session.read_uart())
        assert int(session._test('readl 0x020e0068'),0) == 5
        assert not session.output_state('led-on')
        assert session.output_state('beep-on')
        session.set_key(True)
        ensure(lambda:session.output_state('led-on'))
        assert int(session._test('readl 0x0209c018'),0) & (1<<18)
        session._test('writel 0x020e0068 0x0')
        assert int(session._test('readl 0x020e0068'),0) == 0
        assert not session.output_state('led-on')
        session._test('writel 0x020e0068 0x5')
        assert session.output_state('led-on')
        session._test('writel 0x0229000c 0x0')
        assert not session.output_state('beep-on')
        session.set_key(False)
        ensure(lambda:not session.output_state('led-on'))
        session._test('writel 0x0209c018 0x40000')
        session._test('writel 0x020e008c 0x0')
        disconnected = int(session._test('readl 0x0209c008'),0)
        session.set_key(True); session.set_key(False)
        assert int(session._test('readl 0x0209c008'),0) == disconnected
        session.send_uart(b'Q'); ensure(lambda:b'Q' in session.read_uart())
        session.reset(); ensure(lambda:b'R' in session.read_uart())
        assert not session.output_state('led-on')
        assert session.output_state('beep-on')
    finally: session.stop()
    assert not session.running
    print('ARM 指令执行/引脚复用寄存器/LED 与蜂鸣器/按键输入与 GPIO 中断锁存/UART/复位通过')
