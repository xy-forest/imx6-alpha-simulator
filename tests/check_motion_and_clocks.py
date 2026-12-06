import struct
import sys
import tempfile
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from board_session import BoardSession
with tempfile.TemporaryDirectory() as directory:
    program=Path(directory)/'idle.bin'
    program.write_bytes(struct.pack('<II',0xe320f003,0xeafffffd))
    board=BoardSession(program,0x80000000,sys.argv[1])
    board.start()
    try:
        def wr(addr,value):
            board._test(f'writel {addr:#x} {value:#x}')

        def rd(addr):
            return int(board._test(f'readl {addr:#x}'),0)

        def spi_exchange(data):
            result=[]
            for value in data:
                wr(0x02010008,0x00700011)
                wr(0x02010004,value)
                wr(0x02010008,0x00700015)
                result.append(rd(0x02010000)&0xff)
            return result

        def spi(data):
            wr(0x0209c000,0)
            result=spi_exchange(data)
            wr(0x0209c000,1<<20)
            return result

        # Check GPIO- and pinmux-selected chip select.
        wr(0x0209c000,1<<20)
        wr(0x0209c004,1<<20)
        assert spi([0xf5,0])==[0,0]
        wr(0x020e0094,5)
        assert spi([0xf5,0])==[0,0xaf]
        assert spi([0x6b,0x01])==[0,0]
        assert spi([0xeb,0])==[0,1]
        board._monitor('qom-set',{'path':'/machine/motion-sensor','property':'gyro-x','value':0xfedc})
        assert spi([0xbb]+14*[0])==[0,0,0,0,0,0x40,0,0,0,0xfe,0xdc,0,0,0,0]
        spi([0x6b,0x80])
        assert spi([0xeb,0])==[0,0x41]

        # CCM's GPIO1 gate must stop writes and suppress key IRQs while closed.
        wr(0x0209c004,1<<3)
        wr(0x0209c000,0)
        assert board.output_state('led-on')
        gate=rd(0x020c406c)
        wr(0x0209c010,0x30)
        wr(0x0209c018,1<<18)
        wr(0x020c406c,gate & ~(3<<26))
        wr(0x0209c000,1<<3)
        assert rd(0x0209c004)==0
        board.set_key(True)
        board.set_key(False)
        wr(0x020c406c,gate)
        assert board.output_state('led-on') and not rd(0x0209c018)&(1<<18)
        wr(0x0209c000,1<<3)
        assert not board.output_state('led-on')

        # GPT source 5: 24 MHz crystal divided by 8.
        wr(0x02098004,7<<12)
        wr(0x02098000,0x749)
        first=rd(0x02098024)
        begin=time.monotonic()
        time.sleep(.020)
        counts=rd(0x02098024)-first
        elapsed=time.monotonic()-begin
        assert elapsed*1_000_000 < counts < elapsed*5_000_000, counts
        print('ECSPI3/ICM-20608-G sample and chip select, GPIO1 clock gate, and GPT oscillator passed')
    finally:
        board.stop()
