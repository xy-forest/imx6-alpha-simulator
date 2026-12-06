"""Read and write settings for a board experiment."""

import json
import os
from pathlib import Path

from PySide6 import QtCore, QtWidgets


FILE_COUNTS = {"none": 0, "program": 1, "disk": 1, "linux": 3}
PATH_FIELDS = {"tftp_dir", "usb_image", "qspi_image"}


def read_settings(fields):
    result = {}
    for key, widget in fields.items():
        if isinstance(widget, QtWidgets.QLineEdit):
            result[key] = widget.text()
        elif isinstance(widget, QtWidgets.QComboBox):
            result[key] = widget.currentData()
        elif isinstance(widget, QtWidgets.QSpinBox):
            result[key] = widget.value()
        else:
            result[key] = widget.isChecked()
    return result


def save_experiment(path, kind, files, settings):
    def relative(value):
        if not value:
            return ""
        resolved = Path(value).expanduser().resolve()
        try:
            return os.path.relpath(resolved, path.parent)
        except ValueError:
            return str(resolved)

    settings = dict(settings)
    for key in PATH_FIELDS:
        settings[key] = relative(settings[key])
    data = {"version": 1, "boot": kind, "files": [relative(file) for file in files], "settings": settings}
    target = QtCore.QSaveFile(str(path))
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if not target.open(QtCore.QIODevice.WriteOnly):
        raise OSError(target.errorString())
    if target.write(payload) != len(payload) or not target.commit():
        raise OSError(target.errorString())


def load_experiment(path, fields):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("无法识别实验配置版本。")
    kind, files, settings = data.get("boot"), data.get("files"), data.get("settings")
    if (not isinstance(kind, str) or kind not in FILE_COUNTS or not isinstance(files, list)
            or len(files) != FILE_COUNTS[kind] or not all(isinstance(file, str) and file for file in files)
            or not isinstance(settings, dict)):
        raise ValueError("实验配置中的启动文件或板卡选项不完整。")

    def absolute(value):
        return (path.parent / Path(value).expanduser()).resolve()

    values = read_settings(fields)
    for key, widget in fields.items():
        value = settings.get(key, values[key])
        if type(value) is not type(values[key]):
            raise ValueError(f"实验配置中的 {key} 无效。")
        if isinstance(widget, QtWidgets.QComboBox) and widget.findData(value) < 0:
            raise ValueError(f"实验配置中的 {key} 无效。")
        if isinstance(widget, QtWidgets.QSpinBox) and not widget.minimum() <= value <= widget.maximum():
            raise ValueError(f"实验配置中的 {key} 超出范围。")
        values[key] = str(absolute(value)) if key in PATH_FIELDS and value else value
    return kind, [absolute(file) for file in files], values


def restore_settings(fields, settings):
    for key, widget in fields.items():
        value = settings[key]
        if isinstance(widget, QtWidgets.QLineEdit):
            widget.setText(value)
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentIndex(widget.findData(value))
        elif isinstance(widget, QtWidgets.QSpinBox):
            widget.setValue(value)
        else:
            widget.setChecked(value)
