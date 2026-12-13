#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if (( $# > 1 )) || [[ ${1:-} != "" && $1 != "--views" ]]; then
    echo "用法: bash scripts/setup.sh [--views]" >&2
    exit 2
fi
for bin in uv curl tar xz sha256sum; do
    command -v "$bin" >/dev/null || { echo "请先安装 $bin" >&2; exit 1; }
done
uv sync --frozen --python 3.12
mkdir -p .runtime models/zh_en runs
download() {
    local name="$1" hash="$2" url="$3"
    [[ -f "$name" ]] && echo "$hash  $name" | sha256sum --check --status && return 0
    echo "下载 $name"
    curl -fSL --retry 4 --connect-timeout 20 -o "$name.part" "$url"
    echo "$hash  $name.part" | sha256sum --check
    mv "$name.part" "$name"
}
if [[ ! -x .runtime/blender/blender ]]; then
    download .runtime/blender.tar.xz b7d09d1aa7c346fed1e56390e815dbf1589d47324734fbad9e2007fe75ca0b8d \
        https://download.blender.org/release/Blender4.5/blender-4.5.17-linux-x64.tar.xz
    mkdir -p .runtime/blender
    tar -xJf .runtime/blender.tar.xz --strip-components=1 -C .runtime/blender
fi
download models/isnet-general-use.onnx 60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a \
    https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx
if [[ ${1:-} == "--views" ]]; then
    bash scripts/setup_3d.sh --views
    ./studio doctor --views
    echo "三视图环境已就绪。用 ./studio 启动，打开 http://127.0.0.1:8765/?views=1"
    exit 0
fi
base=https://huggingface.co/Xenova/opus-mt-zh-en/resolve/39d480d52a9ea3065a1f117adfe4dbc55de10e6f
download models/zh_en/source.spm e27a3a1b539f4959ec72ea60e453f49156289f95d4e6000b29332efc45616203 "$base/source.spm"
download models/zh_en/target.spm 6a881f4717cd7265f53fea54fd3dc689c767c05338fac7a4590f3088cb2d7855 "$base/target.spm"
download models/zh_en/vocab.json 08a119a1defd522fa047cb5e3bfe3e89633e96caa38ced0dc9cee7ef1021a011 "$base/vocab.json"
download models/zh_en/encoder_model_quantized.onnx 84d5e171b626bc8b6b220d022ac58696e9528c25deeacca62b5cbf4364547a99 "$base/onnx/encoder_model_quantized.onnx"
download models/zh_en/decoder_model_quantized.onnx debcc3054b9ff9aaed972bd6e251a459abe1e2f1402da1efa63163dc2f46ef73 "$base/onnx/decoder_model_quantized.onnx"
bash scripts/setup_sd.sh
bash scripts/setup_3d.sh
./studio doctor
