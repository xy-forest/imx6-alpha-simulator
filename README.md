# IMX6 Alpha 开发板模拟器

在电脑上运行正点原子 i.MX6ULL ALPHA v2.2 的 ARM 裸机程序和嵌入式 Linux。项目在 QEMU 上增加了 ALPHA 板型和外设模型。板端程序访问的 GPIO、串口和显示控制器由 QEMU 模拟，界面用来操作触屏、查看串口和观察 LED。

## 下载与启动

从 [Releases](https://github.com/xy-forest/imx6-alpha-simulator/releases/latest) 下载对应的 ZIP，将整个压缩包解压到本地。

| 平台 | 文件 | 启动 |
| --- | --- | --- |
| Windows x64 | `IMX6-Alpha-Windows-x64.zip` | 双击 `IMX6 Alpha.exe` |
| Apple 芯片 Mac | `IMX6-Alpha-macOS-arm64.zip` | 打开 `IMX6 Alpha.app` |

第一次打开，保留「Linux 示例桌面」，点「启动板子」。桌面出现后可以在 LCD 上打开计算器，也可以在 UART1 输入 `uname -m`，查看输出 `armv7l`。

试运行自己的程序时，先点「停止」，再用「选择启动文件」加载 ARM ELF、BIN 或汇编源码。包内的 `examples/led.S` 可以直接选为「汇编源码」，点「汇编并运行」，观察 LED0 点亮。

《使用说明》随包提供，也可以在下载页单独下载。串口与网口联调、U-Boot TFTP、WSL 2 交叉编译和 Qt 示例都有对应步骤。Qt 项目位于包内的 `examples/QtBoardDebug/`。

## 在 WSL 2 中启动

先把 Windows 包解压到 Windows 磁盘，在 WSL 终端进入解压目录。运行第一条命令打开界面，或运行第二条命令启动已编译的裸机 ELF。

```sh
bash Start-ALPHA-wsl.sh
bash Start-ALPHA-wsl.sh --run ./main.elf
```

## 源码

- `qemu/` 存放 ALPHA 板型和外设补丁。
- `tools/` 存放 PySide6 界面、QEMU 启动逻辑和 Windows 启动器。
- `compat/` 存放 Linux 4.1 和 U-Boot 的兼容补丁及板端脚本。
- `examples/` 存放 ARM 汇编和 Qt 联调源码，`tests/` 存放外设回归脚本。

构建 QEMU 时，以固定快照 `ee79f81f334112ed5b907d15e7e8bebd86b43704` 为基础，在其源码目录按文件名顺序用 `patch -p1` 应用 `qemu/` 中的补丁。配置目标 `arm-softmmu` 并启用 libslirp。[QEMU 源码快照](https://github.com/patchew-project/qemu/tree/ee79f81f334112ed5b907d15e7e8bebd86b43704)

```sh
./configure --target-list=arm-softmmu --enable-slirp --disable-fuse
make -j4
```

将下面的路径换成构建产物的位置，就可以运行 ARM、GPIO、UART 和复位的回归测试。测试需要支持 ARM 目标的 Clang。

```sh
python3 tests/check_board.py /path/to/qemu-system-arm
```

© 2026 xinyan 版权所有。第三方组件的许可证随发布包提供。[版权与署名](版权与署名.txt)
