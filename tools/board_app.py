#!/usr/bin/env python3
"""Desktop controls for the ALPHA board simulator."""

import argparse
import codecs
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shlex
import sys
from tempfile import TemporaryDirectory

from PySide6 import QtCore, QtGui, QtWidgets

from assembly import assemble
from board_session import BoardSession
from experiment_config import load_experiment, read_settings, restore_settings, save_experiment
from host_file import HostFile
from run_board import address, linux_boot_arguments, port_forward, sd_boot_arguments


STYLE = """
QWidget#workspace, QDialog#settings { background: #f3f4f6; color: #202124; }
QFrame#boot { border-bottom: 1px solid #dadddf; }
QLabel#title { color: #202124; font-size: 23px; font-weight: 650; }
QLabel#sourceName { color: #202124; font-weight: 600; }
QLabel#hint { color: #545a64; }
QLabel#state { color: #545a64; padding: 0 4px; }
QLabel#state[running="true"] { color: #29633c; }
QLabel#section { color: #252525; font-size: 14px; font-weight: 600; }
QSplitter::handle:horizontal { background: #d8d8d8; margin: 0 4px; }
QLabel#led { background: #b2b2b2; border-radius: 4px; }
QLabel#led[lit="true"] { background: #168447; }
QPushButton, QToolButton { color: #262626; background: #ffffff;
                         border: 1px solid #c9cdd3; border-radius: 7px;
                         min-height: 17px; padding: 4px 10px; }
QToolButton { padding-right: 16px; }
QPushButton:hover, QToolButton:hover { background: #eeeeee; }
QPushButton:pressed, QToolButton:pressed { background: #e1e1e1; }
QPushButton:disabled, QToolButton:disabled { color: #777777;
                                           background: #f1f1f1; border-color: #d9d9d9; }
QPushButton#run { color: white; background: #0064d6; border-color: #0064d6; font-weight: 600; }
QPushButton#run:hover { background: #0e559b; }
QPushButton#run:disabled { color: #777777; background: #f1f1f1; border-color: #d9d9d9; }
QLineEdit, QSpinBox, QComboBox { background: #ffffff; color: #252525;
                                border: 1px solid #cfcfcf; border-radius: 4px;
                                padding: 4px 7px; selection-background-color: #1366b8; }
QLineEdit#source { margin-left: 2px; }
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QSpinBox:focus,
QComboBox:focus, QPlainTextEdit:focus { border-color: #1366b8; }
QPlainTextEdit { background: #ffffff; color: #252525; border: 1px solid #d0d0d0;
                 border-radius: 3px; padding: 6px; selection-background-color: #c8e2fe; }
QCheckBox { color: #333333; spacing: 5px; }
"""

KEY = QtCore.Qt.Key
USB_KEYS = {
    KEY.Key_Escape: "esc", KEY.Key_Tab: "tab", KEY.Key_Backspace: "backspace",
    KEY.Key_Return: "ret", KEY.Key_Enter: "ret", KEY.Key_Space: "spc",
    KEY.Key_Delete: "delete", KEY.Key_Insert: "insert", KEY.Key_Home: "home",
    KEY.Key_End: "end", KEY.Key_PageUp: "pgup", KEY.Key_PageDown: "pgdn",
    KEY.Key_Up: "up", KEY.Key_Down: "down", KEY.Key_Left: "left", KEY.Key_Right: "right",
    KEY.Key_Shift: "shift", KEY.Key_Control: "ctrl", KEY.Key_Alt: "alt",
    KEY.Key_CapsLock: "caps_lock",
    KEY.Key_Minus: "minus", KEY.Key_Equal: "equal", KEY.Key_Comma: "comma",
    KEY.Key_Period: "dot", KEY.Key_Slash: "slash", KEY.Key_Semicolon: "semicolon",
    KEY.Key_Apostrophe: "apostrophe", KEY.Key_Backslash: "backslash",
    KEY.Key_BracketLeft: "bracket_left", KEY.Key_BracketRight: "bracket_right",
    KEY.Key_QuoteLeft: "grave_accent",
}
USB_KEYS.update((key, chr(key).lower()) for key in range(KEY.Key_A, KEY.Key_Z + 1))
USB_KEYS.update((key, chr(key)) for key in range(KEY.Key_0, KEY.Key_9 + 1))
USB_KEYS.update((key, f"f{key - KEY.Key_F1 + 1}") for key in range(KEY.Key_F1, KEY.Key_F12 + 1))


class PanelView(QtWidgets.QWidget):
    touched = QtCore.Signal(int, int, bool)
    usb_key = QtCore.Signal(str, bool)

    def __init__(self, parent, floating=False):
        super().__init__(parent, QtCore.Qt.Window if floating else QtCore.Qt.Widget)
        self.setObjectName("lcd")
        self.setWindowTitle("ALPHA LCD")
        self.resize(804, 484)
        self.setMinimumSize(250, 165)
        self.image = QtGui.QImage()
        self.backlight = 1000
        self.contact = None
        self.keyboard_enabled = False
        self.pressed_keys = {}

    def set_keyboard_enabled(self, enabled):
        if not enabled:
            self.release_keys()
        self.keyboard_enabled = enabled
        self.setFocusPolicy(QtCore.Qt.ClickFocus if enabled else QtCore.Qt.NoFocus)

    def keyPressEvent(self, event):
        code = USB_KEYS.get(event.key()) if self.keyboard_enabled else None
        if code is None:
            super().keyPressEvent(event)
            return
        if not event.isAutoRepeat() and event.key() not in self.pressed_keys:
            self.pressed_keys[event.key()] = code
            self.usb_key.emit(code, True)
        event.accept()

    def keyReleaseEvent(self, event):
        if event.isAutoRepeat():
            return
        code = self.pressed_keys.pop(event.key(), None)
        if code is not None:
            self.usb_key.emit(code, False)
        else:
            super().keyReleaseEvent(event)

    def release_keys(self):
        codes = tuple(self.pressed_keys.values())
        self.pressed_keys.clear()
        for code in codes:
            self.usb_key.emit(code, False)

    def focusOutEvent(self, event):
        self.release_keys()
        super().focusOutEvent(event)

    def focusNextPrevChild(self, next_child):
        if self.keyboard_enabled and self.hasFocus():
            return False
        return super().focusNextPrevChild(next_child)

    def set_frame(self, data, backlight=1000):
        self.image = QtGui.QImage.fromData(data)
        if self.image.isNull():
            self.contact = None
        self.backlight = backlight
        self.update()

    def frame_rectangle(self):
        size = self.image.size().scaled(self.size(), QtCore.Qt.KeepAspectRatio)
        return QtCore.QRect((self.width() - size.width()) // 2,
                            (self.height() - size.height()) // 2, size.width(), size.height())

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        shape = QtGui.QPainterPath()
        shape.addRoundedRect(QtCore.QRectF(self.rect()), 3, 3)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setClipPath(shape)
        painter.fillRect(self.rect(), QtGui.QColor("#1d1e20"))
        if self.image.isNull():
            painter.setPen(QtGui.QColor("#e6eaf3"))
            painter.drawText(self.rect(), QtCore.Qt.AlignCenter, "等待板端画面")
        else:
            frame = self.frame_rectangle()
            painter.drawImage(frame, self.image)
            opacity = round(255 * (1000 - self.backlight) / 1000)
            if opacity:
                painter.fillRect(frame, QtGui.QColor(0, 0, 0, opacity))

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and not self.image.isNull():
            if self.frame_rectangle().contains(event.position().toPoint()):
                self.update_contact(event, True)

    def mouseMoveEvent(self, event):
        if self.contact is not None:
            self.update_contact(event, True)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self.contact is not None:
            self.update_contact(event, False)

    def update_contact(self, event, down):
        rect = self.frame_rectangle()
        if rect.isEmpty():
            return
        point = event.position()
        x = max(0, min(self.image.width() - 1, int((point.x() - rect.x())
                                                   * self.image.width() / rect.width())))
        y = max(0, min(self.image.height() - 1, int((point.y() - rect.y())
                                                    * self.image.height() / rect.height())))
        self.contact = (x, y) if down else None
        self.touched.emit(min(x, 4095), min(y, 4095), down)

    def closeEvent(self, event):
        self.release_keys()
        if self.contact is not None:
            x, y = self.contact
            self.contact = None
            self.touched.emit(min(x, 4095), min(y, 4095), False)
        super().closeEvent(event)


class BoardWindow(QtWidgets.QMainWindow):
    def __init__(self, qemu):
        super().__init__()
        self.qemu = qemu
        self.session = None
        self.host_file = None
        self.linux_files = None
        self.sd_image = None
        self.readback = None
        self.build_job = None
        self.build_output = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ALPHA")
        self.panel = PanelView(self)
        self.popout = None
        self.panel.touched.connect(self.set_touch)
        self.panel.usb_key.connect(self.send_usb_key)
        self.frame_poll = 0
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.setWindowTitle("IMX6 Alpha v2.2 模拟器")
        self.resize(1150, 650)
        self.setMinimumSize(820, 515)
        workspace = QtWidgets.QWidget(objectName="workspace")
        self.setCentralWidget(workspace)
        outer = QtWidgets.QVBoxLayout(workspace)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(13)

        heading = QtWidgets.QHBoxLayout()
        heading.addWidget(QtWidgets.QLabel("IMX6 Alpha v2.2", objectName="title"))
        heading.addStretch()
        self.profile_button = QtWidgets.QToolButton(text="实验配置")
        self.profile_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        profiles = QtWidgets.QMenu(self.profile_button)
        self.open_profile_action = profiles.addAction("打开配置…", self.open_profile)
        profiles.addAction("保存配置…", self.save_profile)
        self.profile_button.setMenu(profiles)
        heading.addWidget(self.profile_button)
        self.status = QtWidgets.QLabel("已停止", objectName="state")
        heading.addWidget(self.status)
        outer.addLayout(heading)

        self.settings = QtWidgets.QDialog(self)
        self.settings.setWindowTitle("板卡设置")
        self.settings.resize(580, 420)
        self.settings.setObjectName("settings")
        self.settings_button = QtWidgets.QPushButton("板卡选项…", clicked=lambda: self.open_settings(0))
        self.connect_button = QtWidgets.QPushButton("连接电脑…", clicked=lambda: self.open_settings(1))

        boot = QtWidgets.QFrame(objectName="boot")
        toolbar = QtWidgets.QHBoxLayout(boot)
        toolbar.setContentsMargins(0, 0, 0, 10)
        toolbar.setSpacing(7)
        self.source_type = QtWidgets.QLabel("启动文件")
        source = QtWidgets.QVBoxLayout()
        source.setSpacing(1)
        self.source_type.setObjectName("hint")
        source.addWidget(self.source_type)
        self.source_name = QtWidgets.QLabel("选择镜像或程序", objectName="sourceName")
        self.source_name.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        source.addWidget(self.source_name)
        toolbar.addLayout(source, 1)
        self.file = QtWidgets.QLineEdit(placeholderText="请选择启动文件")
        self.file.setObjectName("source")
        self.file.setReadOnly(True)
        self.file.setMinimumWidth(120)
        self.file.setAccessibleName("启动文件路径")
        self.file.setParent(workspace)
        self.file.hide()
        self.choose_button = QtWidgets.QToolButton(text="选择启动文件…")
        self.choose_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        options = QtWidgets.QMenu(self.choose_button)
        options.addAction("ARM 裸机程序（ELF / BIN）", self.choose_program)
        options.addAction("汇编源码（.s / .S）", self.choose_assembly)
        options.addAction("启动镜像（SD / eMMC）", self.choose_sd)
        options.addAction("Linux 启动文件目录", self.choose_linux)
        self.choose_button.setMenu(options)
        toolbar.addWidget(self.choose_button)
        self.run = QtWidgets.QPushButton("启动板子", objectName="run", clicked=self.start)
        self.reset = QtWidgets.QPushButton("复位", clicked=self.reset_board)
        self.stop_button = QtWidgets.QPushButton("停止", clicked=self.stop)
        for button in (self.run, self.reset, self.stop_button):
            toolbar.addWidget(button)
        toolbar.addSpacing(5)
        toolbar.addWidget(self.connect_button)
        toolbar.addWidget(self.settings_button)
        outer.addWidget(boot)
        self.next_step = QtWidgets.QLabel(objectName="hint", wordWrap=True)
        outer.addWidget(self.next_step)

        panels = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        panels.setChildrenCollapsible(False)
        panels.setHandleWidth(11)
        board = QtWidgets.QWidget()
        lcd = QtWidgets.QVBoxLayout(board)
        lcd.setContentsMargins(0, 0, 8, 0)
        lcd.setSpacing(7)
        lcd_header = QtWidgets.QHBoxLayout()
        lcd_header.addWidget(QtWidgets.QLabel("LCD 触屏", objectName="section"))
        lcd_header.addStretch()
        self.lcd_button = QtWidgets.QPushButton("独立窗口", clicked=self.open_lcd_window)
        lcd_header.addWidget(self.lcd_button)
        lcd.addLayout(lcd_header)
        lcd.addWidget(self.panel, 1)
        outputs = QtWidgets.QHBoxLayout()
        outputs.setSpacing(10)
        self.led = QtWidgets.QLabel(objectName="led")
        self.led.setFixedSize(8, 8)
        outputs.addWidget(self.led)
        self.led_text = QtWidgets.QLabel()
        outputs.addWidget(self.led_text)
        self.beep_text = QtWidgets.QLabel("蜂鸣器关")
        outputs.addWidget(self.beep_text)
        outputs.addStretch()
        self.key = QtWidgets.QPushButton("按住 KEY0")
        self.key.pressed.connect(lambda: self.set_key(True))
        self.key.released.connect(lambda: self.set_key(False))
        self.key.setToolTip("按住鼠标或空格，松开即释放")
        outputs.addWidget(self.key)
        lcd.addLayout(outputs)
        panels.addWidget(board)

        console = QtWidgets.QWidget()
        serial = QtWidgets.QVBoxLayout(console)
        serial.setContentsMargins(8, 0, 0, 0)
        serial.setSpacing(7)
        serial_header = QtWidgets.QHBoxLayout()
        serial_header.addWidget(QtWidgets.QLabel("串口 UART1", objectName="section"))
        serial_header.addStretch()
        self.log = QtWidgets.QPlainTextEdit(readOnly=True)
        self.log.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.log.setMaximumBlockCount(2500)
        self.log.setPlaceholderText("启动后在这里查看板端输出")
        serial_header.addWidget(QtWidgets.QPushButton("清空", clicked=self.log.clear))
        serial.addLayout(serial_header)
        serial.addWidget(self.log, 1)
        self.host_uart_path = QtWidgets.QLineEdit(readOnly=True)
        self.host_uart_path.setAccessibleName("本机串口地址")
        self.host_uart_path.setToolTip("复制此地址连接本机的串口工具")
        uart_row = QtWidgets.QHBoxLayout()
        uart_row.addWidget(self.host_uart_path, 1)
        self.copy_uart = QtWidgets.QPushButton(
            "复制地址",
            clicked=lambda: QtWidgets.QApplication.clipboard().setText(self.host_uart_path.text()),
        )
        uart_row.addWidget(self.copy_uart)
        serial.addLayout(uart_row)
        tx = QtWidgets.QHBoxLayout()
        self.input = QtWidgets.QLineEdit(placeholderText="发送到 UART1")
        self.input.setMaxLength(1024)
        self.input.returnPressed.connect(self.send)
        self.newline = QtWidgets.QCheckBox("回车")
        self.newline.setChecked(True)
        self.send_button = QtWidgets.QPushButton("发送", clicked=self.send)
        tx.addWidget(self.input, 1)
        tx.addWidget(self.newline)
        tx.addWidget(self.send_button)
        serial.addLayout(tx)
        panels.addWidget(console)
        panels.setSizes([610, 440])
        panels.setStretchFactor(0, 3)
        panels.setStretchFactor(1, 2)
        outer.addWidget(panels, 1)
        credits = QtWidgets.QLabel("作者 xinyan　© 2026 xinyan 版权所有", objectName="hint")
        credits.setAlignment(QtCore.Qt.AlignRight)
        credits.setToolTip("本项目原创部分版权所有。第三方组件保留各自的版权声明和许可证。")
        outer.addWidget(credits)

        settings = QtWidgets.QVBoxLayout(self.settings)
        settings.setContentsMargins(18, 18, 18, 18)
        settings.setSpacing(10)
        self.tabs = QtWidgets.QTabWidget()
        settings.addWidget(self.tabs, 1)
        boot_options = QtWidgets.QWidget()
        config = QtWidgets.QFormLayout(boot_options)
        self.storage = QtWidgets.QComboBox()
        self.storage.addItem("SD 卡（uSDHC1）", "sd")
        self.storage.addItem("eMMC（uSDHC2）", "emmc")
        self.storage.addItem("EVK 测试卡（uSDHC2）", "evk")
        config.addRow("镜像介质", self.storage)
        self.load_address = QtWidgets.QLineEdit("0x80000000")
        config.addRow("裸机装载地址", self.load_address)
        self.usb_disk = self.add_disk_field(config, "USB 磁盘镜像", "磁盘镜像 (*.img *.raw);;所有文件 (*)")
        self.qspi_disk = self.add_disk_field(config, "QSPI NOR 镜像", "32 MiB 镜像 (*.img *.bin *.raw);;所有文件 (*)")
        self.keyboard = QtWidgets.QCheckBox("点击 LCD 后把键盘交给板子")
        config.addRow("USB 键盘", self.keyboard)
        self.speaker = QtWidgets.QCheckBox("启用扬声器")
        config.addRow("音频", self.speaker)
        self.gdb_port = QtWidgets.QSpinBox()
        self.gdb_port.setRange(0, 65535)
        self.gdb_port.setSpecialValueText("关闭")
        config.addRow("GDB 本机端口", self.gdb_port)
        self.pause_cpu = QtWidgets.QCheckBox("启动时暂停 CPU，等待调试器")
        config.addRow("", self.pause_cpu)
        self.gdb_port.valueChanged.connect(self.update_controls)
        self.tabs.addTab(boot_options, "启动与介质")

        computer = QtWidgets.QWidget()
        config = QtWidgets.QFormLayout(computer)
        self.host_uart = QtWidgets.QCheckBox("开放本机串口")
        config.addRow("串口", self.host_uart)
        self.network = QtWidgets.QCheckBox("启用模拟网口")
        config.addRow("网口", self.network)
        self.tftp_dir = QtWidgets.QLineEdit(placeholderText="留空时关闭")
        self.tftp_dir.setClearButtonEnabled(True)
        tftp_row = QtWidgets.QHBoxLayout()
        tftp_row.addWidget(self.tftp_dir)
        self.tftp_choose = QtWidgets.QPushButton("选择…", clicked=self.choose_tftp)
        tftp_row.addWidget(self.tftp_choose)
        config.addRow("TFTP 目录", tftp_row)
        self.port_rules = QtWidgets.QLineEdit(placeholderText="tcp:8080:80,udp:9000:9000")
        config.addRow("端口映射", self.port_rules)
        shared = QtWidgets.QHBoxLayout()
        self.share_button = QtWidgets.QPushButton("从电脑选文件…", clicked=self.share_file)
        self.unshare_button = QtWidgets.QPushButton("停止共享", clicked=self.stop_sharing)
        shared.addWidget(self.share_button)
        shared.addWidget(self.unshare_button)
        config.addRow("传文件给 Linux", shared)
        self.share_hint = QtWidgets.QLabel("启动板子并在板端启用网络后，在这里选文件。", wordWrap=True)
        config.addRow(self.share_hint)
        self.share_command = QtWidgets.QLineEdit(readOnly=True)
        copy_command = QtWidgets.QPushButton(
            "复制命令", clicked=lambda: QtWidgets.QApplication.clipboard().setText(self.share_command.text())
        )
        self.share_result = QtWidgets.QWidget()
        result = QtWidgets.QHBoxLayout(self.share_result)
        result.setContentsMargins(0, 0, 0, 0)
        result.addWidget(self.share_command, 1)
        result.addWidget(copy_command)
        config.addRow(self.share_result)
        self.tabs.addTab(computer, "串口、网口与文件")

        inputs = QtWidgets.QWidget()
        sensors = QtWidgets.QFormLayout(inputs)
        self.light_inputs = {}
        for key, label, maximum in (
            ("ambient-raw", "光照原始值", 65535),
            ("infrared-raw", "红外原始值", 2047),
            ("proximity-raw", "接近原始值", 1023),
        ):
            field = QtWidgets.QSpinBox()
            field.setRange(0, maximum)
            field.valueChanged.connect(lambda value, prop=key: self.set_sensor(prop, value))
            sensors.addRow(label, field)
            self.light_inputs[key] = field
        self.analog_input = QtWidgets.QSpinBox(suffix=" mV")
        self.analog_input.setRange(0, 3300)
        self.analog_input.valueChanged.connect(self.set_analog_input)
        sensors.addRow("ADC1_IN1", self.analog_input)
        self.tabs.addTab(inputs, "传感器")
        close_settings = QtWidgets.QPushButton("关闭", clicked=self.settings.accept)
        settings.addWidget(close_settings, alignment=QtCore.Qt.AlignRight)
        self.timer = QtCore.QTimer(self, interval=90)
        self.timer.timeout.connect(self.refresh)
        self.file.textChanged.connect(self.update_controls)
        self.storage.currentIndexChanged.connect(self.update_controls)
        self.set_led(False)
        self.update_controls()

    def open_lcd_window(self):
        if self.popout is None:
            self.popout = PanelView(self, floating=True)
            self.popout.touched.connect(self.set_touch)
            self.popout.usb_key.connect(self.send_usb_key)
        self.popout.set_keyboard_enabled(self.panel.keyboard_enabled)
        self.popout.show()
        self.popout.raise_()

    def open_settings(self, index):
        self.tabs.setCurrentIndex(index)
        self.settings.show()
        self.settings.raise_()

    def add_disk_field(self, form, label, filters):
        field = QtWidgets.QLineEdit(placeholderText="留空时不接入")
        field.setClearButtonEnabled(True)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(field, 1)

        def choose():
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self.settings, f"选择{label}", field.text(), filters
            )
            if path:
                field.setText(path)

        button = QtWidgets.QPushButton("选择…", clicked=choose)
        row.addWidget(button)
        form.addRow(label, row)
        return field, button

    def share_file(self):
        file, _ = QtWidgets.QFileDialog.getOpenFileName(self.settings, "选择要传到板上的文件")
        if not file:
            return
        try:
            transfer = HostFile(file)
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self.settings, "无法共享文件", str(error))
            return
        self.stop_sharing()
        self.host_file = transfer
        filename = "".join(ch if ch.isprintable() else "_" for ch in transfer.file.name)
        destination = shlex.quote(f"/tmp/{filename}")
        self.share_command.setText(f"wget -O {destination} {transfer.guest_url()}")
        self.share_hint.setText(f"在板端终端运行下面的命令，文件会保存到 {destination}。")
        self.update_controls()

    def stop_sharing(self):
        if self.host_file is not None:
            self.host_file.close()
            self.host_file = None
        self.share_command.clear()
        self.share_hint.setText("启动板子并在板端启用网络后，在这里选文件。")
        self.update_controls()

    def choose_program(self):
        file, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "选择 ARM 程序", "", "ARM 程序 (*.elf *.bin);;所有文件 (*)",
        )
        if file:
            self.select_program(file)

    def choose_assembly(self):
        file, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "选择 ARM 汇编源码", "", "汇编源码 (*.s *.S)",
        )
        if file:
            self.select_program(file)

    def select_program(self, file):
        self.linux_files = None
        self.sd_image = None
        self.file.setText(str(file))
        self.update_controls()

    def choose_sd(self):
        file, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "选择 i.MX6 SD 卡镜像", "", "磁盘镜像 (*.img *.raw);;所有文件 (*)",
        )
        if file:
            self.select_sd(Path(file))

    def select_sd(self, file):
        self.sd_image = file
        self.linux_files = None
        self.file.setText(str(file))
        self.update_controls()

    def choose_tftp(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self.settings, "选择 TFTP 目录", self.tftp_dir.text()
        )
        if directory:
            self.tftp_dir.setText(directory)

    def choose_linux(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "选择 Linux 启动文件所在目录")
        if not folder:
            return
        path = Path(folder)
        kernel = path / "zImage"
        image = path / "sdcard.img"
        trees = sorted(path.glob("*.dtb"))
        if not kernel.is_file() or not image.is_file() or not trees:
            QtWidgets.QMessageBox.warning(self, "缺少启动文件", "请选择含 zImage、sdcard.img 和设备树 DTB 的目录。")
            return
        tree = trees[0]
        if len(trees) > 1:
            name, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择设备树", folder, "设备树 (*.dtb)")
            if not name:
                return
            tree = Path(name)
        self.select_linux(kernel, tree, image)

    def select_linux(self, kernel, tree, image):
        self.linux_files = kernel, tree, image
        self.sd_image = None
        self.file.setText(str(kernel.parent))
        self.update_controls()

    def profile_fields(self):
        return {
            "storage": self.storage, "load_address": self.load_address,
            "network": self.network, "port_rules": self.port_rules,
            "host_uart": self.host_uart, "tftp_dir": self.tftp_dir,
            "usb_image": self.usb_disk[0], "qspi_image": self.qspi_disk[0],
            "keyboard": self.keyboard, "speaker": self.speaker,
            "gdb_port": self.gdb_port, "pause_cpu": self.pause_cpu,
            "adc1_mv": self.analog_input, **self.light_inputs,
        }

    def save_profile(self):
        name, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "保存实验配置", "实验.alpha.json", "实验配置 (*.alpha.json *.json)",
        )
        if not name:
            return
        path = Path(name).resolve()
        if not path.suffix:
            path = path.with_suffix(".alpha.json")
        if self.linux_files:
            kind, files = "linux", self.linux_files
        elif self.sd_image:
            kind, files = "disk", [self.sd_image]
        elif self.file.text():
            kind, files = "program", [self.file.text()]
        else:
            kind, files = "none", []
        try:
            save_experiment(path, kind, files, read_settings(self.profile_fields()))
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self, "无法保存配置", str(error))
            return
        self.next_step.setText(f"已保存实验配置 {path.name}")

    def open_profile(self):
        name, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "打开实验配置", "", "实验配置 (*.alpha.json *.json)",
        )
        if not name:
            return
        fields = self.profile_fields()
        try:
            kind, files, settings = load_experiment(Path(name).resolve(), fields)
        except (OSError, UnicodeError, ValueError, RuntimeError) as error:
            QtWidgets.QMessageBox.warning(self, "无法打开配置", str(error))
            return
        restore_settings(fields, settings)
        if kind == "linux":
            self.select_linux(*files)
        elif kind == "disk":
            self.select_sd(files[0])
        else:
            self.select_program(files[0] if files else "")

    def update_controls(self):
        running = self.session is not None and self.session.running
        system_boot = self.linux_files is not None or self.sd_image is not None
        selected = self.file.text().strip()
        assembling = not system_boot and Path(selected).suffix.lower() == ".s"
        building = self.build_job is not None
        self.run.setText("汇编并运行" if assembling else "启动板子")
        self.run.setEnabled(bool(selected) and not running and not building)
        self.file.setToolTip(self.file.text())
        self.file.end(False)
        self.source_type.setText("Linux 启动目录" if self.linux_files else
                                 "启动镜像" if self.sd_image else "汇编源码" if assembling else
                                 "ARM 裸机程序" if selected else "启动文件")
        filename = Path(selected).name if selected else "选择镜像或程序"
        self.source_name.setText("Linux 示例桌面" if filename == "alientek-desktop.img" else filename)
        self.source_name.setToolTip(selected)
        if running:
            hint = ("在 LCD 操作板端界面，或在 UART1 查看日志和输入命令。"
                    if system_boot else "ARM 程序正在运行。观察 LED0、蜂鸣器和串口输出。")
            if self.session.gdb_port:
                hint += f"  GDB 地址：127.0.0.1:{self.session.gdb_port}"
        elif building:
            hint = "正在汇编并链接。"
        elif assembling:
            hint = "点「汇编并运行」。在右侧查看汇编报错或串口输出。"
        elif selected:
            hint = "点「启动板子」。串口启动日志会显示在右侧。"
        else:
            hint = "先选启动镜像或 ARM 裸机程序，再点「启动板子」。"
        self.next_step.setText(hint)
        self.status.setProperty("running", running)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        can_configure = not running and not building
        self.choose_button.setEnabled(can_configure)
        self.profile_button.setEnabled(not building)
        self.open_profile_action.setEnabled(can_configure)
        self.settings_button.setEnabled(not building)
        self.connect_button.setEnabled(not building)
        self.network.setEnabled(not running)
        self.tftp_dir.setEnabled(not running)
        self.tftp_choose.setEnabled(not running)
        self.host_uart.setEnabled(not running)
        self.host_uart_path.setText((self.session.host_serial or "") if running else "")
        self.host_uart_path.setVisible(bool(self.host_uart_path.text()))
        self.copy_uart.setVisible(bool(self.host_uart_path.text()))
        for group in (self.usb_disk, self.qspi_disk):
            for widget in group:
                widget.setEnabled(not running)
        self.keyboard.setEnabled(not running)
        self.gdb_port.setEnabled(not running)
        self.pause_cpu.setEnabled(not running and bool(self.gdb_port.value()))
        self.share_button.setEnabled(running and (
            self.session.network or self.session.forwards or self.session.tftp_dir is not None
        ))
        self.unshare_button.setEnabled(self.host_file is not None)
        self.share_result.setVisible(self.host_file is not None)
        self.port_rules.setEnabled(not running)
        self.storage.setEnabled(not running and system_boot)
        self.speaker.setEnabled(not running and sys.platform in ("darwin", "win32"))
        self.reset.setEnabled(running)
        self.stop_button.setEnabled(running)
        self.key.setEnabled(running)
        self.lcd_button.setEnabled(running)
        self.input.setEnabled(running)
        self.send_button.setEnabled(running)
        self.load_address.setEnabled(not running and not system_boot
                                     and Path(self.file.text()).suffix.lower() != ".elf")

    def start(self):
        source = Path(self.file.text().strip()).expanduser()
        if self.sd_image is not None or self.linux_files or source.suffix.lower() != ".s":
            self.boot()
            return
        if self.build_job is not None:
            return
        try:
            load_address = address(self.load_address.text())
        except argparse.ArgumentTypeError as error:
            QtWidgets.QMessageBox.warning(self, "装载地址无效", str(error))
            return
        self.log.clear()
        self.build_job = self.executor.submit(assemble, source, load_address)
        self.status.setText("汇编中")
        self.update_controls()
        self.timer.start()

    def finish_build(self):
        if not self.build_job.done():
            return
        job, self.build_job = self.build_job, None
        self.timer.stop()
        self.status.setText("已停止")
        self.update_controls()
        try:
            program, diagnostic = job.result()
            with_output = TemporaryDirectory(prefix="alpha-program-")
            try:
                path = Path(with_output.name) / "program.elf"
                path.write_bytes(program)
                if self.boot(path):
                    self.build_output = with_output
                    with_output = None
                    if diagnostic:
                        self.log.appendPlainText(diagnostic)
            finally:
                if with_output is not None:
                    with_output.cleanup()
        except (OSError, ValueError, RuntimeError) as error:
            self.log.setPlainText(str(error))
            self.status.setText("汇编失败")

    def boot(self, assembled_program=None):
        network = self.network.isChecked()
        storage = self.storage.currentData()
        expose_uart = self.host_uart.isChecked()
        speaker = self.speaker.isChecked()
        tftp_dir = self.tftp_dir.text() or None
        try:
            forwards = [port_forward(rule) for rule in self.port_rules.text().split(",") if rule.strip()]
            options = dict(network=network, forwards=forwards, expose_uart=expose_uart,
                           speaker=speaker, tftp_dir=tftp_dir, usb_keyboard=self.keyboard.isChecked(),
                           gdb_port=self.gdb_port.value(),
                           pause_on_start=bool(self.gdb_port.value() and self.pause_cpu.isChecked()))
            for option, group in (("usb_image", self.usb_disk), ("qspi_image", self.qspi_disk)):
                if value := group[0].text().strip():
                    options[option] = Path(value).expanduser()
            if self.sd_image is not None:
                candidate = BoardSession(qemu=self.qemu,
                                         boot_arguments=sd_boot_arguments(self.sd_image, storage),
                                         memory=512, sd_boot=True, storage=storage, **options)
            elif self.linux_files:
                args = linux_boot_arguments(*self.linux_files, storage=storage)
                candidate = BoardSession(qemu=self.qemu, boot_arguments=args, memory=512,
                                         storage=storage, **options)
            else:
                file = assembled_program or Path(self.file.text().strip()).expanduser()
                base = None if file.suffix.lower() == ".elf" else address(self.load_address.text())
                candidate = BoardSession(file, base, self.qemu, **options)
        except (OSError, ValueError, argparse.ArgumentTypeError) as error:
            QtWidgets.QMessageBox.warning(self, "无法加载程序", str(error))
            return
        self.stop()
        try:
            candidate.start()
            for name, field in self.light_inputs.items():
                candidate.set_sensor(name, field.value())
            candidate.set_adc1_input(self.analog_input.value())
        except (OSError, RuntimeError, ValueError) as error:
            candidate.stop()
            self.fail(error)
            return
        self.session = candidate
        self.panel.set_keyboard_enabled(candidate.usb_keyboard)
        self.log.clear()
        self.decoder.reset()
        self.status.setText("已启动" if candidate.pause_on_start else "运行中")
        self.update_controls()
        self.timer.start()
        return True

    def stop(self):
        self.timer.stop()
        if self.readback is not None:
            self.readback.cancel()
            self.readback = None
        if self.session is not None:
            self.session.stop()
        self.session = None
        if self.build_output is not None:
            self.build_output.cleanup()
            self.build_output = None
        self.panel.set_keyboard_enabled(False)
        if self.popout is not None:
            self.popout.set_keyboard_enabled(False)
            self.popout.close()
            self.popout.set_frame(b"")
        self.panel.set_frame(b"")
        self.set_led(False)
        self.beep_text.setText("蜂鸣器关")
        self.status.setText("已停止")
        self.stop_sharing()

    def send_usb_key(self, name, down):
        if self.session is not None and self.session.running:
            try:
                self.session.send_usb_key(name, down)
            except (OSError, RuntimeError) as error:
                self.fail(error)

    def reset_board(self):
        try:
            self.session.reset()
        except (OSError, RuntimeError, ValueError) as error:
            self.fail(error)
            return
        self.log.clear()
        self.decoder.reset()

    def fail(self, error):
        self.stop()
        QtWidgets.QMessageBox.warning(self, "模拟器已停止", str(error))

    def set_led(self, lit):
        if self.led.property("lit") == lit:
            return
        self.led.setProperty("lit", lit)
        self.led.style().unpolish(self.led)
        self.led.style().polish(self.led)
        self.led_text.setText("LED0 亮" if lit else "LED0 灭")

    def set_key(self, pressed):
        if self.session is not None:
            try:
                self.session.set_key(pressed)
            except (OSError, RuntimeError) as error:
                self.fail(error)

    def set_sensor(self, name, value):
        if self.session is not None:
            try:
                self.session.set_sensor(name, value)
            except (OSError, RuntimeError) as error:
                self.fail(error)

    def set_analog_input(self, millivolts):
        if self.session is not None:
            try:
                self.session.set_adc1_input(millivolts)
            except (OSError, RuntimeError) as error:
                self.fail(error)

    def set_touch(self, x, y, down):
        if self.session is not None:
            try:
                self.session.set_touch(x, y, down)
            except (OSError, RuntimeError) as error:
                self.fail(error)

    @staticmethod
    def poll_board(session, display):
        led, beep = session.board_outputs()
        frame = None
        if display:
            frame = session.capture_display(), session.output_state("backlight-permille")
        return led, beep, frame

    def refresh(self):
        if self.build_job is not None:
            self.finish_build()
            return
        try:
            if self.readback is not None and self.readback.done():
                led, beep, frame = self.readback.result()
                self.set_led(led)
                self.beep_text.setText("蜂鸣器开" if beep else "蜂鸣器关")
                if frame is not None:
                    self.panel.set_frame(*frame)
                    if self.popout is not None and self.popout.isVisible():
                        self.popout.set_frame(*frame)
                self.readback = None
            if self.readback is None:
                self.frame_poll += 1
                display = self.panel.isVisible() and self.frame_poll % 2 == 0
                self.readback = self.executor.submit(self.poll_board, self.session, display)
            data = self.session.read_uart()
        except (OSError, RuntimeError, ValueError) as error:
            self.fail(error)
            return
        if data:
            cursor = self.log.textCursor()
            cursor.movePosition(QtGui.QTextCursor.End)
            cursor.insertText(self.decoder.decode(data))
            overflow = self.log.document().characterCount() - 240_000
            if overflow > 0:
                cursor.movePosition(QtGui.QTextCursor.Start)
                cursor.movePosition(QtGui.QTextCursor.Right, QtGui.QTextCursor.KeepAnchor, overflow)
                cursor.removeSelectedText()
            cursor.movePosition(QtGui.QTextCursor.End)
            self.log.setTextCursor(cursor)

    def send(self):
        text = self.input.text() + ("\r" if self.newline.isChecked() else "")
        if self.session is not None and text:
            try:
                self.session.send_uart(text.encode("utf-8"))
            except (OSError, RuntimeError) as error:
                self.fail(error)
                return
            self.input.clear()

    def closeEvent(self, event):
        self.stop()
        self.executor.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description="打开 ALPHA 开发板模拟器")
    parser.add_argument("--qemu", default="qemu-system-arm")
    parser.add_argument("--image", type=Path, help="预选要启动的镜像")
    args = parser.parse_args()
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setStyleSheet(STYLE)
    window = BoardWindow(args.qemu)
    if args.image is not None:
        window.select_sd(args.image)
        if args.image.name == "alientek-desktop.img":
            window.network.setChecked(True)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
