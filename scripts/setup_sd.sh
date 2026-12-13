#!/usr/bin/env bash
# Stable Diffusion 1.5 on CPU. Keep weights and Python dependencies in this project.
set -euo pipefail
cd "$(dirname "$0")/.."

venv=.runtime/venv-sd
if [[ ! -x "$venv/bin/python" ]]; then
    uv venv --python 3.10 "$venv"
fi
uv pip install --python "$venv/bin/python" --index https://download.pytorch.org/whl/cpu \
    torch==2.5.1+cpu torchvision==0.20.1+cpu
uv pip install --python "$venv/bin/python" \
    diffusers==0.32.2 transformers==4.48.0 huggingface_hub==0.30.2 \
    accelerate==1.3.0 peft==0.14.0 safetensors==0.5.3

base=Lykon/dreamshaper-8/resolve/a7e52b98680b1ba8ff7bce97c7f9f2e2e5337917
lora=latent-consistency/lcm-lora-sdv1-5/resolve/cf2fced511dbe7e26c8d1d397e728fbab875db4b

verify() {
    printf '%s  %s\n' "$1" "$2" | sha256sum --check --status
}

while read -r hash path; do
    file="models/sd/$path"
    if [[ -f "$file" ]] && verify "$hash" "$file"; then
        continue
    fi
    src=$base
    if [[ $path == lcm/* ]]; then src=$lora; fi
    url="https://huggingface.co/$src/${path#*/}"
    mkdir -p "$(dirname "$file")"
    echo "下载 $path"
    opts=(-fLsS --connect-timeout 15 --retry 4 --speed-time 60 --speed-limit 1024)
    if ! curl "${opts[@]}" -C - "$url" -o "$file.part" || ! verify "$hash" "$file.part"; then
        # Some mirrors refuse ranges. Retry the full file before giving up.
        curl "${opts[@]}" "$url" -o "$file.part"
        verify "$hash" "$file.part" || { echo "$path 校验失败" >&2; exit 1; }
    fi
    mv "$file.part" "$file"
done <<'WEIGHTS'
591434041d60521ec6b666b3635a8fa03330435bab1361b0502f968dae3f389a dreamshaper-8/README.md
6f638fb9401a6d6296feff533ee7efe657b787c49f954f82f5906b36ef2a1b1f dreamshaper-8/feature_extractor/preprocessor_config.json
fcee0918cf5816238f4fd35ce1bdc329616b6213ada6dbf5a22953c71390aa35 dreamshaper-8/model_index.json
55ce0f16fe75a93e1da5873db2e9acee88a6e2982891cf118490a684cdfae408 dreamshaper-8/safety_checker/config.json
57ecdfa243b170f9b4cb3eefaf0f64552ef78fc0bf0eb1c5b9675308447184f6 dreamshaper-8/safety_checker/model.fp16.safetensors
725c528a8f6f91d3e11a543718f1066b6d1682a147483c1a4a4aecf67fd9c824 dreamshaper-8/scheduler/scheduler_config.json
52e29b35e93261515dc07bf248ec8398a729e54f1886e946f8c095ede26be29b dreamshaper-8/text_encoder/config.json
fda1f312e49f667179f53878e6ac717d8f37d6119cc5adb76fba88895b94d0a7 dreamshaper-8/text_encoder/model.fp16.safetensors
9fd691f7c8039210e0fced15865466c65820d09b63988b0174bfe25de299051a dreamshaper-8/tokenizer/merges.txt
c4864a9376a8401918425bed71fc14fc0e81f9b59ec45c1cf96cccb2df508eac dreamshaper-8/tokenizer/special_tokens_map.json
19d7b034cb0cc3ce9766c2231373ab8aa8991fc72e2c8f76558bfaae3de0d563 dreamshaper-8/tokenizer/tokenizer_config.json
e089ad92ba36837a0d31433e555c8f45fe601ab5c221d4f607ded32d9f7a4349 dreamshaper-8/tokenizer/vocab.json
8125830747f921e26e263e394b8954482cf3b4b4f1beb154704ee3cc57042be8 dreamshaper-8/unet/config.json
ac0a7f112b9485d3e0c492fad89891ba82c60d7b09653bf5083b5a2b592828f3 dreamshaper-8/unet/diffusion_pytorch_model.fp16.safetensors
ac5ee038bf165a245be9259ff14753de0d77d0fe2ee3ac39364c589d44410f48 dreamshaper-8/vae/config.json
ff38c7ec66a4ae76f466a3ade876522bff4fea8add1981cc433f518666cea33d dreamshaper-8/vae/diffusion_pytorch_model.fp16.safetensors
cdb9c82b7c7b6f43976b4b274e9eb594f60e6db20f224d2731db5be3ac70d741 lcm/README.md
8f90d840e075ff588a58e22c6586e2ae9a6f7922996ee6649a7f01072333afe4 lcm/pytorch_lora_weights.safetensors
WEIGHTS
echo "文生图模型已校验并就绪。"
