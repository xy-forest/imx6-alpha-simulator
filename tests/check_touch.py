import struct
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from board_session import BoardSession
with tempfile.TemporaryDirectory() as directory:
    app=Path(directory)/'idle.bin'
    app.write_bytes(struct.pack('<II',0xe320f003,0xeafffffd))
    s=BoardSession(app,0x80000000,sys.argv[1])
    s.start()
    try:
        def write(o,v):
            s._test(f'writeb {0x021a4000+o:#x} {v:#x}')

        def read(o):
            return int(s._test(f'readb {0x021a4000+o:#x}'),0)

        def regs(register,count):
            write(8,0xb0)
            write(16,0x70)
            assert read(12)&1==0
            write(16,register)
            write(8,0xb4)
            write(16,0x71)
            assert read(12)&1==0
            write(8,0xa0)
            read(16)
            values=[read(16) for _ in range(count-1)]
            write(8,0x80)
            return values+[read(16)]

        assert regs(0xa3,1)==[0x54]
        assert regs(0x2,5)==[0,0xc0,0,0,0]
        s._test('writel 0x0209c00c 0xc0000')
        s._test('writel 0x0209c018 0x200')
        s.set_touch(700,350,True)
        assert regs(0x2,7)==[1,0x01,0x5e,0x02,0xbc,64,64]
        assert int(s._test('readl 0x0209c018'),0)&(1<<9)
        s.set_touch(699,349,True)
        assert regs(0x2,5)==[1,0x81,0x5d,0x02,0xbb]
        s.set_touch(699,349,False)
        assert regs(0x2,5)==[0,0x41,0x5d,0x02,0xbb]
        s._test('writel 0x020ac004 0x200')
        write(8,0xb0)
        write(16,0x70)
        assert read(12)&1
        write(8,0x80)
        s._test('writel 0x020ac004 0')
        assert regs(0x2,5)==[0,0xc0,0,0,0]
        s._test('write 0x80010000 24 0x'+(struct.pack('<HHH',0xf800,0x07e0,0x001f)*4).hex())
        s._test('writel 0x021c8030 0x00040003')
        s._test('writel 0x021c8050 0x80010000')
        s._test('writel 0x021c8000 1')
        h1,h2,h3,pixels=s.capture_display().split(b'\n',3)
        assert (h1,h2,h3)==(b'P6',b'3 4',b'255')
        assert pixels[:9]==bytes([248,0,0,0,252,0,0,0,248])
        print('LCDIF DMA pixels and FT5426 I2C2 press/move/release, GPIO IRQ and reset passed')
    finally:
        s.stop()
