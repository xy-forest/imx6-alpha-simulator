#!/bin/zsh
set -eu
cd -- "$(dirname -- "$0")"

alpha_python=${ALPHA_PYTHON:-python3}
if [[ -z ${ALPHA_PYTHON:-} && -x "$HOME/anaconda3/bin/python" ]]; then
    alpha_python="$HOME/anaconda3/bin/python"
fi
alpha_qemu=build/macos-arm64/qemu-system-arm
alpha_image=build/images/alientek-desktop.img

if [[ -f "$alpha_image" ]]; then
    exec "$alpha_python" tools/board_app.py --qemu "$alpha_qemu" --image "$alpha_image"
fi
exec "$alpha_python" tools/board_app.py --qemu "$alpha_qemu"
