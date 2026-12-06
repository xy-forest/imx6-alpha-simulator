#!/usr/bin/env python3
"""Run ARM firmware or Linux on the i.MX6 QEMU machines."""

import argparse
from pathlib import Path
import shutil
import signal
import subprocess
import sys


STORAGE_PORTS = {"sd": 1, "emmc": 2, "evk": 2}


def address(value):
    try:
        result = int(value, 0)
    except ValueError as error:
        raise argparse.ArgumentTypeError("装载地址应为整数，例如 0x80000000") from error
    if not 0 <= result <= 0xFFFFFFFC or result % 4:
        raise argparse.ArgumentTypeError("装载地址应为按 4 字节对齐的 32 位地址")
    return result


def qemu_loader(program, load_address):
    program = Path(program).resolve()
    if not program.is_file():
        raise ValueError(f"找不到程序文件 {program}")
    with program.open("rb") as handle:
        header = handle.read(52)
    if not header:
        raise ValueError("程序文件为空")

    # QEMU's keyval syntax represents a literal comma as two commas.
    filename = str(program).replace(",", ",,")
    loader = f"loader,file={filename},cpu-num=0"
    if header.startswith(b"\x7fELF"):
        if (len(header) < 52 or header[4:7] != b"\x01\x01\x01"
                or header[16:20] != b"\x02\x00\x28\x00"):
            raise ValueError("需要已链接的 32 位小端 ARM ELF 可执行文件")
        if load_address is not None:
            raise ValueError("ELF 使用文件中的装载地址和入口")
    elif load_address is None:
        raise ValueError("原始 BIN 需要 --load-address")
    else:
        loader += f",addr={load_address:#x},force-raw=on"
    return loader


def qemu_command(qemu, serial, loader=None, machine="mcimx6ul-evk", memory=256,
                 network=False, sd_boot=False, forwards=(), storage="evk", *,
                 tftp_dir=None):
    machine_option = machine
    if sd_boot:
        machine_option += f",sd-boot=on,boot-port={STORAGE_PORTS[storage]}"
    if storage == "emmc":
        machine_option += ",emmc=on"
    base = [qemu, "-machine", machine_option, "-m", str(memory), "-nodefaults",
            "-display", "none", "-monitor", "none", "-serial", serial]
    if network or forwards or tftp_dir is not None:
        tftp = ""
        if tftp_dir is not None:
            directory = Path(tftp_dir).expanduser().resolve()
            if not directory.is_dir():
                raise ValueError(f"找不到 TFTP 目录 {directory}")
            tftp = ",tftp=" + str(directory).replace(",", ",,")
        peer = "user,net=10.0.2.0/24" + tftp
        peer += "".join(f",hostfwd={rule}" for rule in forwards)
        base.extend(["-nic", "user,net=10.0.3.0/24" + tftp, "-nic", peer])
    else:
        base.extend(["-nic", "none"])
    if loader is not None:
        base.extend(["-device", loader])
    return base


def port_forward(value):
    parts = value.strip().lower().split(":")
    if (len(parts) == 3 and parts[0] in ("tcp", "udp")
            and all(p.isascii() and p.isdecimal() and len(p) <= 5 for p in parts[1:])):
        protocol, host, guest = parts
        if all(1 <= int(port) <= 65535 for port in (host, guest)):
            return f"{protocol}:127.0.0.1:{int(host)}-:{int(guest)}"
    raise argparse.ArgumentTypeError("端口映射格式如 tcp:8080:80 或 udp:8080:8080")


def sd_argument(sd_image, storage):
    if not sd_image.is_file():
        raise ValueError(f"找不到 SD 镜像 {sd_image}")
    path = str(sd_image.resolve()).replace(",", ",,")
    return f"file={path},if=sd,index={STORAGE_PORTS[storage] - 1},format=raw,snapshot=on"


def sd_boot_arguments(sd_image, storage="evk"):
    return ["-drive", sd_argument(sd_image, storage)]


def usb_image_arguments(image):
    if not image.is_file():
        raise ValueError(f"找不到 USB 磁盘镜像 {image}")
    path = str(image.resolve()).replace(",", ",,")
    return [
        "-drive", f"file={path},if=none,id=alpha-usb,format=raw,snapshot=on",
        "-device", "usb-storage,bus=usb-bus.1,drive=alpha-usb",
    ]


def audio_arguments(wave_file=None):
    if wave_file is None:
        backend = {"darwin": "coreaudio", "win32": "dsound"}.get(sys.platform)
        if backend is None:
            raise ValueError("扬声器选项需要 Core Audio 或 Windows DirectSound")
        options = f"{backend},id=alpha-sound"
    else:
        if wave_file.exists() or not wave_file.parent.is_dir():
            raise ValueError("请选择存在的目录和一个未使用的 WAV 文件名")
        path = str(wave_file.resolve()).replace(",", ",,")
        options = f"wav,id=alpha-sound,path={path},out.frequency=48000,out.channels=2,out.format=s16"
    return ["-audiodev", options, "-machine", "audiodev=alpha-sound"]


def qspi_image_arguments(image):
    if not image.is_file() or image.stat().st_size != 32 * 1024 * 1024:
        raise ValueError("N25Q256A 需要一个 32 MiB 原始 NOR 镜像文件")
    path = str(image.resolve()).replace(",", ",,")
    return ["-drive", f"file={path},if=mtd,index=0,format=raw,snapshot=on"]


def linux_boot_arguments(kernel, dtb, sd_image, cmdline=None, storage="evk"):
    for file in (kernel, dtb):
        if not file.is_file():
            raise ValueError(f"找不到启动文件 {file}")
    if cmdline is None:
        device = STORAGE_PORTS[storage] - 1
        cmdline = f"console=ttymxc0,115200 root=/dev/mmcblk{device}p2 rootwait rw"
    return ["-kernel", str(kernel.resolve()), "-dtb", str(dtb.resolve()),
            "-append", cmdline] + sd_boot_arguments(sd_image, storage)


def main():
    parser = argparse.ArgumentParser(description="在 i.MX6 虚拟板启动裸机程序或 Linux，终端连接 UART1。")
    parser.add_argument("program", type=Path, nargs="?", help="32 位 ARM 裸机 ELF 或原始 BIN")
    parser.add_argument("--load-address", type=address, help="原始 BIN 的装载地址和程序入口")
    parser.add_argument("--qemu", default="qemu-system-arm", help="QEMU 可执行文件")
    parser.add_argument("--machine", default="mcimx6ul-evk",
                        choices=("mcimx6ul-evk", "alientek-imx6ull-alpha"))
    parser.add_argument("--memory", type=int, help="模拟内存大小（MiB）")
    parser.add_argument("--kernel", type=Path, help="Linux ARM zImage")
    parser.add_argument("--u-boot", type=Path, help="直接装入内存的 U-Boot BIN")
    parser.add_argument("--dtb", type=Path, help="Linux 设备树二进制")
    parser.add_argument("--sd-image", type=Path, help="含根文件系统的原始 SD 镜像")
    parser.add_argument("--usb-image", type=Path, help="连接到 USB Host 的原始磁盘镜像")
    parser.add_argument("--qspi-image", type=Path, help="ALPHA 的 32 MiB QuadSPI NOR 镜像")
    audio_output = parser.add_mutually_exclusive_group()
    audio_output.add_argument("--speaker", action="store_true", help="通过本机扬声器播放板端音频")
    audio_output.add_argument("--audio-wav", type=Path, help="将板端音频写入新 WAV 文件")
    parser.add_argument("--storage", choices=STORAGE_PORTS, default="evk",
                        help="ALPHA SD 卡 (sd)，ALPHA eMMC (emmc)，EVK 测试卡 (evk)")
    parser.add_argument("--emmc-boot-size", type=int, metavar="KiB",
                        help="组合 eMMC 镜像中每个专用启动区的大小，单位 KiB")
    parser.add_argument("--emmc-boot-from", choices=("user", "boot0", "boot1"),
                        help="eMMC 上电启动区，默认 user")
    parser.add_argument("--cmdline", help="Linux 内核启动参数")
    parser.add_argument("--network", action="store_true", help="连接两路模拟以太网到用户态网络")
    parser.add_argument("--tftp-dir", type=Path, help="启用网口并向板端提供此目录中的 TFTP 文件")
    parser.add_argument("--forward", action="append", default=[], type=port_forward,
                        help="把本机端口映射到板端端口，如 tcp:8080:80，可重复")
    parser.add_argument("--uart", choices=("stdio", "pty"), default="stdio",
                        help="UART1 接到终端或供其他程序打开的系统伪终端")
    parser.add_argument("--timeout", type=int, help="运行秒数，超时退出码为 124")
    args = parser.parse_args()
    if args.timeout is not None and args.timeout < 1:
        parser.error("运行秒数必须为正整数")

    if args.memory is not None and args.memory <= 0:
        parser.error("内存大小必须为正数")
    qemu = shutil.which(args.qemu)
    if qemu is None:
        parser.error(f"找不到 QEMU 可执行文件 {args.qemu}")
    machine = args.machine
    try:
        if args.sd_image is not None and not any(
            (args.program, args.load_address, args.u_boot, args.kernel, args.dtb, args.cmdline)
        ):
            machine = "alientek-imx6ull-alpha"
            command = qemu_command(qemu, args.uart, machine=machine,
                                   memory=args.memory or 512, network=args.network,
                                   sd_boot=True, forwards=args.forward, storage=args.storage,
                                   tftp_dir=args.tftp_dir)
            command.extend(sd_boot_arguments(args.sd_image, args.storage))
        elif args.u_boot is not None and args.sd_image is not None and not any((args.program, args.kernel, args.dtb, args.cmdline)):
            loader = qemu_loader(args.u_boot, args.load_address if args.load_address is not None else 0x87800000)
            command = qemu_command(qemu, args.uart, loader, machine, args.memory or 512,
                                   args.network, forwards=args.forward, storage=args.storage,
                                   tftp_dir=args.tftp_dir)
            command.extend(sd_boot_arguments(args.sd_image, args.storage))
        elif args.program is not None and not any((args.u_boot, args.kernel, args.dtb, args.sd_image, args.cmdline)):
            command = qemu_command(qemu, args.uart, qemu_loader(args.program, args.load_address),
                                   machine, args.memory or 256, args.network,
                                   forwards=args.forward, tftp_dir=args.tftp_dir)
        elif args.program is None and args.u_boot is None and args.load_address is None and all((args.kernel, args.dtb, args.sd_image)):
            command = qemu_command(qemu, args.uart, machine=machine, memory=args.memory or 512,
                                   network=args.network, forwards=args.forward, storage=args.storage,
                                   tftp_dir=args.tftp_dir)
            command.extend(linux_boot_arguments(args.kernel, args.dtb, args.sd_image,
                                                args.cmdline, args.storage))
        else:
            parser.error("指定裸机程序或 --sd-image，也可搭配 --kernel 与 --dtb，或搭配 --u-boot。")
        if args.emmc_boot_size is not None:
            if args.storage != "emmc" or args.sd_image is None or machine != "alientek-imx6ull-alpha":
                raise ValueError("组合 eMMC 镜像需要 ALPHA 板型和 --storage emmc --sd-image")
            size = args.emmc_boot_size
            if size < 128 or size > 32640 or size % 128:
                raise ValueError("单个 eMMC 启动区大小应在 128–32640 KiB 内，且为 128 KiB 的倍数")
            area = ("user", "boot0", "boot1").index(args.emmc_boot_from or "user")
            command.extend(["-machine", f"emmc-boot-area-size={size * 1024},emmc-boot-area={area}"])
        elif args.emmc_boot_from is not None:
            raise ValueError("指定 eMMC 启动区时需要 --emmc-boot-size")
        if args.speaker or args.audio_wav is not None:
            if machine != "alientek-imx6ull-alpha":
                raise ValueError("WM8960 音频需要 ALPHA 板型")
            command.extend(audio_arguments(args.audio_wav))
        if args.usb_image is not None:
            command.extend(usb_image_arguments(args.usb_image))
        if args.qspi_image is not None:
            if machine != "alientek-imx6ull-alpha":
                raise ValueError("QuadSPI NOR 镜像需要 ALPHA 板型")
            command.extend(qspi_image_arguments(args.qspi_image))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    try:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        with subprocess.Popen(command, creationflags=flags) as process:
            try:
                return process.wait(timeout=args.timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                # Give QEMU time to close the audio and disk backends.
                if sys.platform == "win32":
                    try:
                        process.send_signal(signal.CTRL_BREAK_EVENT)
                    except OSError:
                        process.terminate()
                else:
                    process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                if isinstance(error, subprocess.TimeoutExpired):
                    print(f"已运行 {args.timeout} 秒，模拟已停止。", file=sys.stderr)
                    return 124
                return 130
    except OSError as error:
        print(f"无法启动 QEMU：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
