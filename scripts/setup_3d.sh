#!/usr/bin/env bash
# CPU-only TripoSR, local to this project. No CUDA toolkit or C++ build step.
set -euo pipefail
cd "$(dirname "$0")/.."
venv=.runtime/venv-3d
if (( $# > 1 )) || [[ ${1:-} != "" && $1 != "--views" ]]; then
    echo "用法: bash scripts/setup_3d.sh [--views]" >&2
    exit 2
fi
if [[ ! -x "$venv/bin/python" ]]; then
    uv venv --python 3.12 "$venv"
fi
geometry=(pillow==11.3.0 trimesh==4.7.4 scipy==1.18.1 scikit-image==0.25.2 imageio==2.37.0 numpy==2.2.6)
if [[ ${1:-} == "--views" ]]; then
    uv pip install --python "$venv/bin/python" "${geometry[@]}"
    "$venv/bin/python" pipeline/carve.py --help >/dev/null
    exit 0
fi
source_dir=.runtime/TripoSR
model_dir=models/triposr
mkdir -p "$model_dir" "$source_dir"

# Cache verified files and allow resuming an interrupted checkpoint download.
fetch() {
    local file="$1" digest="$2" url="$3"
    local partial="$file.part"
    if [[ -f "$file" ]] && echo "$digest  $file" | sha256sum --check --status; then
        return
    fi
    echo "下载 $file"
    local opts=(-fLsS --retry 4 --connect-timeout 20 --speed-time 60 --speed-limit 1024)
    if ! curl "${opts[@]}" -C - --output "$partial" "$url" ||
       ! echo "$digest  $partial" | sha256sum --check --status; then
        # A fresh download also handles servers that do not allow ranges.
        curl "${opts[@]}" --output "$partial" "$url"
        echo "$digest  $partial" | sha256sum --check --status || {
            echo "$file 校验失败" >&2
            exit 1
        }
    fi
    mv "$partial" "$file"
}

repo=https://codeload.github.com/VAST-AI-Research/TripoSR/tar.gz/107cefdc244c39106fa830359024f6a2f1c78871
weights=https://huggingface.co/stabilityai/TripoSR/resolve/5b521936b01fbe1890f6f9baed0254ab6351c04a
dino=https://huggingface.co/facebook/dino-vitb16/resolve/f205d5d8e640a89a2b8ef0369670dfc37cc07fc2
fetch .runtime/TripoSR.tar.gz bcb414550dcfcb9f5ea6a7b9c12f2bbff889f5b4a564a493178393360d9034ec "$repo"
fetch "$model_dir/config.yaml" 74ca708ce086bf68e97709ea6b3d91f14717921c04691e84043f0eb8fcc68e62 "$weights/config.yaml"
fetch "$model_dir/config.json" b87c0270b97db085fd82cf114a761fd0f62ae7914fbd407c752a2260646b689c "$dino/config.json"
fetch "$model_dir/model.ckpt" 429e2c6b22a0923967459de24d67f05962b235f79cde6b032aa7ed2ffcd970ee "$weights/model.ckpt"

uv pip install --python "$venv/bin/python" --index https://download.pytorch.org/whl/cpu 'torch==2.15.0+cpu'
uv pip install --python "$venv/bin/python" \
    omegaconf==2.3.0 einops==0.8.1 transformers==4.49.0 "${geometry[@]}"

tar xzf .runtime/TripoSR.tar.gz --strip-components=1 -C "$source_dir"
# Only change the pinned local copy. The input is already segmented, and the
# ViT weights are included in the TripoSR checkpoint. Load its config locally.
sed -i -e '/^import rembg$/d' -e '/image = rembg.remove/i\        import rembg' "$source_dir/tsr/utils.py"
sed -i -e '/^from huggingface_hub import hf_hub_download$/d' \
    -e '/^                hf_hub_download(/,/^                )$/c\                self.cfg.pretrained_model_name_or_path, local_files_only=True' \
    "$source_dir/tsr/models/tokenizers/image.py"

# skimage already returns XYZ for the ij-indexed density field. Keep faces
# outward-facing in right-handed coordinates. Drop the torchmcubes axis swap.
sed -i -e 's/from torchmcubes import marching_cubes/from skimage.measure import marching_cubes/' \
    -e '/^        try:$/,/v_pos = v_pos\[\.\.\., \[2, 1, 0\]\]/c\        vertices, faces, _, _ = self.mc_func(level.numpy(), 0.0, gradient_direction="ascent", allow_degenerate=False)\n        v_pos = torch.from_numpy(vertices.copy())\n        t_pos_idx = torch.from_numpy(faces.copy()).long()' \
    "$source_dir/tsr/models/isosurface.py"
echo "TripoSR 已安装。"
