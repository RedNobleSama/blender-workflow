#!/usr/bin/env bash
# Optional local slicer. Extract without FUSE or a system installation.
set -euo pipefail
base=$(cd "$(dirname "$0")/.." && pwd)
dest="$base/.runtime/bambu-studio"
if [[ -x "$dest/AppRun" ]]; then
    printf "Bambu Studio 已安装在 %s\n" "$dest"
    exit 0
fi
if [[ -e "$dest" ]]; then
    printf "目标目录已存在，请检查 %s 或设置 FORMA_BAMBU_STUDIO。\n" "$dest" >&2
    exit 1
fi
[[ "$(uname -s)/$(uname -m)" == Linux/x86_64 ]] || {
    echo "此安装脚本仅用于 Linux x86-64。其他系统可直接下载 3MF。" >&2
    exit 1
}
mkdir -p "$base/.runtime"
scratch=$(mktemp -d "$base/.runtime/bambu-install.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
url=https://github.com/bambulab/BambuStudio/releases/download/v02.09.02.65/BambuStudio_ubuntu24.04-v02.09.02.65-20261208142859.AppImage
sha=7a94fed5e851157dd6ec18877a7657dd6d6407284c592736d3144555ed5bc04c
if [[ $# == 1 ]]; then
    cp -- "$1" "$scratch/BambuStudio.AppImage"
else
    curl -fSL --retry 3 --connect-timeout 20 "$url" -o "$scratch/BambuStudio.AppImage"
fi
(
    cd "$scratch"
    printf "%s  BambuStudio.AppImage\n" "$sha" | sha256sum --check
    chmod u+x BambuStudio.AppImage
    ./BambuStudio.AppImage --appimage-extract >/dev/null
    mkdir home
    HOME="$scratch/home" XDG_CONFIG_HOME="$scratch/home" XDG_CACHE_HOME="$scratch/home" ./squashfs-root/AppRun --help > help.log
    grep -q -- '--info' help.log
)
mv -T "$scratch/squashfs-root" "$dest"
printf 'Bambu Studio 2.9.2.65 已安装在 %s\n' "$dest"
