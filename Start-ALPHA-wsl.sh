#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if ! command -v wslpath >/dev/null; then
    printf '%s\n' '请在 WSL 中运行此脚本。' >&2
    exit 2
fi
runtime="$root/build/windows-x86_64"
python="$runtime/python/python.exe"
qemu="$runtime/qemu/qemu-system-arm.exe"
if [[ ! -f "$python" || ! -f "$qemu" ]]; then
    printf '%s\n' '请先将完整的 Windows x64 便携包解压到 Windows 磁盘，例如 /mnt/c 下的目录。' >&2
    exit 2
fi

qemu_path=$(wslpath -wa "$qemu")
case "${1:-}" in
    '')
        exec "$python" -X utf8 "$(wslpath -wa "$root/tools/board_app.py")" \
             --qemu "$qemu_path" --image "$(wslpath -wa "$root/build/images/alientek-desktop.img")"
        ;;
    --run)
        shift
        if (( $# == 0 )); then
            printf '%s\n' '用法：bash Start-ALPHA-wsl.sh --run 程序.elf [运行参数]' >&2
            exit 2
        fi
        program=$(wslpath -wa "$1")
        shift
        exec "$python" -X utf8 "$(wslpath -wa "$root/tools/run_board.py")" \
             --machine alientek-imx6ull-alpha --qemu "$qemu_path" "$program" "$@"
        ;;
    *)
        printf '%s\n' '用法：bash Start-ALPHA-wsl.sh [--run 程序.elf [运行参数]]' >&2
        exit 2
        ;;
esac
