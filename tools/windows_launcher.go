//go:build windows

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

const createNoWindow = 0x08000000

func showError(message string) {
	text, _ := syscall.UTF16PtrFromString(message)
	title, _ := syscall.UTF16PtrFromString("IMX6 Alpha")
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(
		0, uintptr(unsafe.Pointer(text)), uintptr(unsafe.Pointer(title)), 0x10,
	)
	os.Exit(1)
}

func main() {
	executable, err := os.Executable()
	if err != nil {
		showError("请从解压后的文件夹打开 IMX6 Alpha.exe。")
	}
	directory := filepath.Dir(executable)
	runtime := filepath.Join(directory, "build", "windows-x86_64")
	python := filepath.Join(runtime, "python", "python.exe")
	qemu := filepath.Join(runtime, "qemu", "qemu-system-arm.exe")
	application := filepath.Join(directory, "tools", "board_app.py")
	image := filepath.Join(directory, "build", "images", "alientek-desktop.img")
	for _, path := range []string{python, qemu, application, image} {
		info, err := os.Stat(path)
		if err != nil || !info.Mode().IsRegular() {
			showError("启动文件不齐。请解压整个 ZIP，再打开 IMX6 Alpha.exe。")
		}
	}

	command := exec.Command(python, "-X", "utf8", application, "--qemu", qemu, "--image", image)
	command.Dir = directory
	command.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNoWindow}
	if err := command.Run(); err != nil {
		showError("模拟器启动或运行时出错。请双击同目录的 Start-ALPHA.bat 查看报错。\n\n" + err.Error())
	}
}
