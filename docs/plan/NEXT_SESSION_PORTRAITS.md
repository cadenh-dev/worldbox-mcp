# Portrait model bake-off (CadenCachy, local model testing only)

> **Done and set aside (2026-12-05).** The bake-off ran; local image models are set aside (DECISIONS D-20). Chickxel cleanup is drafted as x22 (tasks/X-followups.md). Kept for reference only.

Paste the block below into a new thread on the Linux PC (CadenCachy). It is self-contained.

It merges two research reports from 2026-12-06: the Antigravity unit (A) and a second
"Local ComfyUI Bake-Off Plan" report (B). Where they disagree, the block says which to try
first and what to fall back to. The table at the end lists the disagreements.

```text
You are running a LOCAL IMAGE-MODEL BAKE-OFF on the Linux PC CadenCachy for the
"AI God for WorldBox" project. Goal: find the best local model for the gods' pixel-art
portraits, make each god's 4 expression portraits from its character sheet, and end with
the user keeping 1 or 2 models. This is MODEL TESTING ONLY.

SCOPE
- Do: install ComfyUI on ROCm, download the models below, generate portraits, pixelate,
  build a side-by-side comparison, let the user pick, delete the losers.
- Do NOT: change code in the repo (hub, overlay, C# mod), add repo dependencies, wire anything
  into the game or hub, commit or push. The only repo-adjacent output allowed is copying the
  user's chosen images into data/gods/<id>/portraits_src/ (git-ignored) at the very end, after
  the user approves.
- Work OUTSIDE the repo: ComfyUI in ~/AI/ComfyUI; scripts and outputs in ~/AI/portrait-bakeoff/.
- Close WorldBox first if it runs (shared GPU). Do not start Steam, WorldBox or OBS.
- Subagents: only if useful, and only as T3 subagents (delegate_task), never the native Agent
  tool. Doing it yourself is fine.
- Start by reporting the machine check (step 0) and the download plan with GB totals, then wait
  for the user's go before downloading more than ~20 GB.

MACHINE
- CachyOS, kernel 7.x, AMD RX 7900 XTX 24 GB (gfx1100 / RDNA3), ROCm 10.2, 32 GB RAM,
  ~576 GB free on /home. Python 3.12, uv available.

HARD SAFETY RULE: NO FP8 DIFFUSION WEIGHTS
- On Linux gfx1100, fp8_e4m3fn diffusion models hung the GPU scheduler and HARD-FROZE the whole
  system up to ROCm 7.2 (ROCm/ROCm#6081), and ComfyUI's emulated fp8 path corrupted memory
  (ComfyUI#17060). One Windows user had working FP8 on ROCm 10.2 (ComfyUI#18047); Linux ROCm 10.2
  is unconfirmed. RDNA3 has no FP8 hardware, so there is no speed gain to win.
- So: use BF16, INT8 or GGUF diffusion weights only. Never load *fp8*, *mxfp8*, *nvfp4* or *fp4*
  diffusion files. An FP8 smoke test is allowed only if the user explicitly asks, after warning
  them it can freeze the PC (save open work first).
- Text encoders: prefer non-fp8 files too (listed below). Use an fp8 text encoder only as a
  fallback, with the user's OK, and note it in the report.

STEP 0: MACHINE CHECK
- `id` shows the user in the render and video groups (if not, tell the user; it needs a re-login).
- rocminfo / amd-smi show gfx1100. Report free disk and free VRAM (nothing else on the GPU).

STEP 1: INSTALL COMFYUI (verify each step before the next)
1. git clone https://github.com/Comfy-Org/ComfyUI.git ~/AI/ComfyUI
   cd ~/AI/ComfyUI && uv venv .venv --python 3.12 && source .venv/bin/activate
2. Install the ROCm 10.2 PyTorch wheels from AMD's index BEFORE requirements.txt. Try in order,
   stop at the first that installs and passes the check:
   a) uv pip install --index-url https://stable.repo.amd.com/rocm/whl-next/ \
        --extra-index-url https://pypi.org/simple --index-strategy unsafe-best-match \
        "torch[device-gfx1100]==2.15.0+rocm10.2.0" \
        "torchvision[device-gfx1100]==0.29.2+rocm10.2.0" "torchaudio==2.11.1+rocm10.2.0"
   b) same with `python -m pip install` (AMD's documented tool) instead of uv.
   c) the 2.14.0 set: "torch[device-gfx1100]==2.14.0+rocm10.2.0"
      "torchvision[device-gfx1100]==0.29.0+rocm10.2.0" "torchaudio==2.11.0.3+rocm10.2.0".
   d) if the device-gfx1100 extra is not on the index, use [device-all] instead.
   e) last resort: AMD's Docker image rocm/pytorch:rocm10.2.0_ubuntu24.04_py3.12_pytorch_release_2.15.0
      (--device=/dev/kfd --device=/dev/dri --group-add video --group-add render --ipc=host).
      Ask the user before using Docker. PyTorch's rocm7.2 index is a fallback only with the user's OK.
   Check: python -c "import torch; print(torch.cuda.is_available(), torch.version.hip, torch.cuda.get_device_name(0))"
   must print True, a HIP version, and the RX 7900 XTX.
3. uv pip install -r requirements.txt (and manager_requirements.txt only if you want the Manager;
   install the ComfyUI-GGUF custom node only if a GGUF fallback is needed).
4. Launch: python main.py --reserve-vram 3 --use-pytorch-cross-attention
   - Never: --enable-dynamic-vram (corrupt output after model reload on ROCm, ComfyUI#16437);
     HSA_OVERRIDE_GFX_VERSION (gfx1100 is native); --use-sage-attention or --fast while debugging.
   - The startup log should show "torch.backends.cudnn.enabled = False".
   - First runs are slow (one-time MIOpen kernel compile). Time the 2nd and 3rd runs, not the 1st.
   - Attention A/B: AOTriton SDPA can be slower on RX 7900 (ROCm/TheRock#10098). On the first model,
     time 3 images with --use-pytorch-cross-attention and 3 with --use-split-cross-attention; keep the
     faster stable one for all models.
   - Troubleshooting: black/NaN images -> --fp32-vae, then --force-upcast-attention; VAE OOM ->
     tiled VAE (automatic), --cpu-vae as last resort; driver crash or reset on heavy runs ->
     --reserve-vram 4; offload stalls or memory faults -> --disable-pinned-memory (and for Qwen GGUF
     --async-offload). Batch size 1 always.
5. Drive ComfyUI through its HTTP API (POST /prompt with workflow JSON exported in API format)
   from scripts in ~/AI/portrait-bakeoff/, so every run is reproducible. Log per image: model,
   LoRA + strength, seed, steps, CFG, seconds, peak VRAM.

CHARACTER SHEETS (source of truth for prompts)
- Repo root /home/cadenh/Documents/T3Code/projects/worldbox-mod-ai-god:
  data/s7/data/gods/ignis/character.json and data/s7/data/gods/mira/character.json.
  Use name, title, domain, personality, appearance_prompt, and color_hex as the dominant accent.
  - Ignis, "Trickster of Sudden Turns" (mischief, irony, reversals): slender androgynous god,
    flickering ember-orange hair, a grin that never quite settles, cloak stitched from mismatched
    banners. Playful, theatrical. #FF6A1A.
  - Mira, "The Benevolent Gardener" (growth, harvests, quiet mercy): leafy green hair braided with
    small flowers, warm kind eyes, soft smile, simple moss-green robe with a vine collar, small sprout
    on the head. Gentle, patient. #4CAF50.
- Baseline to beat: the Antigravity (cloud) test images in data/s7/data/gods/<id>/portraits_src/.

PORTRAIT SPEC
- Head-and-shoulders bust, centred, square (1024x1024 or ~1 MP), plain flat background, WorldBox-like
  look: chunky pixel art, bold outlines, limited palette, bright readable colours, readable at small size.
- 4 expressions per god: neutral, angry, pleased, shocked. Same character, outfit, colours and
  framing in all 4. Method: make NEUTRAL first (text-to-image, 4 seeds, pick the best), then make the
  other 3 FROM the neutral image with the model's reference/edit workflow, changing only the face.
- Shared pixelate post-step, same settings for every model (Pillow, in ~/AI/portrait-bakeoff/):
  downscale to a 64x64 grid (also try 96x96 and the 8x nearest downscale), quantize to ~24-32
  colours keeping color_hex, nearest-neighbour upscale to 512x512. Keep raw and pixelated files.

LICENCE FILTER (monetised YouTube; do not download excluded items)
- EXCLUDED: FLUX.2 [klein] 9B (FLUX Non-Commercial); Qwen-Image 2.1 / 2.1 Turbo (Qwen Research
  License); IP-Adapter-FaceID (non-commercial); nerijs/pixel-art-xl for any final use (author says a
  licensing fee applies: huggingface.co/nerijs/pixel-art-xl/discussions/7).
- UNCLEAR, test only, cannot win without a licence check: prithivMLmods/Qwen-Image-2512-Pixel-Art-LoRA
  (reports disagree), adirik/pixel-art-lora-flux.2-klein-4B (one report: Apache 2.0, the other: not
  found), Qwen-Image-Edit-2511-Lightning LoRA. Before declaring a winner, open each chosen file's HF
  model card and record its licence line in the report.

CANDIDATE A (test first): FLUX.2 [klein] 4B, Apache 2.0
- Repo Comfy-Org/Flux-2-Klein-4B. Use the BF16 files (no fp8):
  - flux-2-klein-4b.safetensors (distilled, 4 steps, ~7.75 GB) -> models/diffusion_models/
  - optional flux-2-klein-base-4b.safetensors (undistilled, ~20 steps, CFG ~5) -> same folder
  - split_files/text_encoders/qwen_3_4b.safetensors (~8 GB; not the fp4 one) -> models/text_encoders/
  - split_files/vae/flux2-vae.safetensors (~336 MB) -> models/vae/
  If the BF16 filenames are not in the repo tree, check black-forest-labs/FLUX.2-klein-4B and report;
  do not switch to the fp8 files.
- LoRAs -> models/loras/:
  - Limbicnation/pixel-art-lora (main candidate; Apache 2.0, CC0 data; trained on klein-4B distilled).
    Use the ComfyUI-format file (pytorch_lora_weights.comfyui.safetensors if present). Prompt
    "pixel art sprite, <description>, game asset" (+ "16-bit pixel art"); strength 0.85-1.4; 4 steps,
    CFG 1.0, euler. It was trained on full-body sprites: say "head and shoulders portrait" explicitly.
  - adirik/pixel-art-lora-flux.2-klein-4B, pixelart_lora.safetensors (~370 MB), trigger PXART4;
    try on both distilled and base.
- Expressions: docs.comfy.org/tutorials/flux/flux-2-klein (official templates). UNETLoader,
  CLIPLoader (type flux2), VAELoader, LoraLoaderModelOnly; LoadImage -> ImageScaleToTotalPixels (1 MP)
  -> VAEEncode -> ReferenceLatent on the conditioning; EmptyFlux2LatentImage, Flux2Scheduler,
  KSamplerSelect euler, CFGGuider, RandomNoise (lock the seed), SamplerCustomAdvanced.
  Reference example: huggingface.co/svntax-dev/pixel_spritesheet_4walk_small_lora_v1
  (flux2_klein_image_edit_4b_base_pixel_spritesheet_workflow.json).

CANDIDATE B (test second): Qwen-Image 2512 + Qwen-Image-Edit 2511, Apache 2.0
- 20B models: BF16 (~41 GB) does not fit, and fp8 is banned here, so use INT8 (or GGUF):
  - T2I: lightx2v/Qwen-Image-2512-Lightning, qwen_image_2512_int8_4steps_v1.0.safetensors (~20.5 GB,
    4-step fused) -> models/diffusion_models/. GGUF fallback: unsloth/Qwen-Image-2512-GGUF Q6_K
    (~17.9 GB) or Q5_K_M (~15.4 GB) -> models/unet/ (needs ComfyUI-GGUF).
  - Edit: Comfy-Org/Qwen-Image-Edit_ComfyUI, qwen_image_edit_2511_int8_convrot.safetensors (~20.5 GB)
    + lightx2v/Qwen-Image-Edit-2511-Lightning, Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors
    (~850 MB) -> models/loras/. GGUF fallback: unsloth/Qwen-Image-Edit-2511-GGUF Q6_K / Q4_K_M.
  - Text encoder: Comfy-Org/Qwen-Image split_files/text_encoders/qwen_2.5_vl_7b.safetensors (~16.6 GB,
    non-fp8; ComfyUI swaps it with the DiT). fp8_scaled (~9.4 GB) only as a user-approved fallback.
    Download from Comfy-Org/Qwen-Image (Apache 2.0 path), not from Hunyuan-Video repos.
  - VAE: Comfy-Org/Qwen-Image split_files/vae/qwen_image_vae.safetensors (~254 MB).
  - Pixel LoRA for 2512 T2I: artificialguybr/PIXELART-REDMOND-QWENIMAGE (Apache 2.0; triggers
    "Pixel Art", "PixArFK"; strength 0.7-1.0) as the main pick; prithivMLmods/Qwen-Image-2512-Pixel-Art-LoRA
    (trigger "Pixel Art"; licence unclear) as a test-only comparison. No Edit-2511 pixel LoRA exists;
    Edit-2511 should keep the style of the input image. A 2512 LoRA on 2511 is unverified: try it once,
    note the result, do not rely on it.
- Expressions: official template image_qwen_image_edit_2511_int8.json
  (github.com/Comfy-Org/workflow_templates) and docs.comfy.org/tutorials/image/qwen/qwen-image-edit-2511:
  TextEncodeQwenImageEditPlus with the neutral image as image1, ModelSamplingAuraFlow shift 3.1,
  CFGNorm, KSampler euler/simple, 4 steps CFG 1 with the Lightning LoRA (40 steps CFG 4 without).
  T2I template: image_qwen_Image_2512.json.
- gfx1100 notes: do NOT enable the comfy-kitchen int8 attention (pure noise with long prompts,
  ComfyUI#16711). INT8 uses ComfyUI's Triton backend on ROCm (needs Triton 3.7+). If INT8 will not load
  or is very slow, use GGUF with --async-offload --disable-pinned-memory (ROCm/TheRock#9173: ~142 s per
  Q8 edit on Windows ROCm 7.1; Q8 decode sometimes spilled RAM). Watch system RAM (32 GB).

CANDIDATE C (optional, only if time is left): SDXL Base 1.0 + nerijs/pixel-art-xl
- Quality reference only; cannot be the winner (LoRA licensing fee). Files:
  stabilityai/stable-diffusion-xl-base-1.0 sd_xl_base_1.0.safetensors (~6.9 GB) -> models/checkpoints/
  (no Refiner); madebyollin/sdxl-vae-fp16-fix (required, prevents black NaN images) via Load VAE;
  LoRA weight 1.2, no trigger needed; 8x nearest downscale. Consistency: seed-locked img2img
  (denoise 0.35-0.55) or ComfyUI_IPAdapter_plus (maintenance-only) with h94/IP-Adapter
  ip-adapter-plus_sdxl_vit-h (not FaceID). If an external VAE gives noisy output, compare with the
  checkpoint's own VAE (ComfyUI#10642).

BAKE-OFF METHOD
1. Smoke test each model with one image before the full run.
2. Per (model, LoRA) variant: 4 seeds of neutral per god -> pick the best -> angry/pleased/shocked from it.
3. Pixelate everything with the shared script.
4. ~/AI/portrait-bakeoff/compare.html (static local file): one row per variant; per god the 4 pixelated
   expressions + the raw neutral; plus the Antigravity baseline row. Under each row: model, LoRA,
   seconds/image (2nd+ run), peak VRAM, licence. Show it to the user.
5. Notes per variant: likeness to the character sheet, consistency across the 4 expressions, clean
   pixel grid after edits, WorldBox look, readability at small size, speed, stability (any crash/freeze).
   No speed numbers exist for this card in either research report: these measurements are new data.

END OF SESSION
- Ask the user which 1 or 2 variants to keep. List the other model files with GB freed, confirm,
  then delete them from ~/AI/ComfyUI/models.
- Only if the user approves: copy the chosen set into data/gods/<id>/portraits_src/
  {neutral,angry,pleased,shocked}.png (and the data/s7/data/gods copy). The user runs
  `aigod portraits <id> --force` later. No other repo changes.
- Report: the install commands that worked (and which fallback), launch flags chosen and why,
  per-variant timings and VRAM, licences confirmed, the winner(s), file locations, and a short note
  for a future WP that would add a "comfyui" image backend to the hub (do not build it).
```

## Where the two research reports disagree

| Topic | Report A (Antigravity) | Report B (bake-off plan) | Handoff choice |
|---|---|---|---|
| FLUX klein 4B weights | BF16 `flux-2-klein-4b.safetensors`, 7.75 GB, verified | fp8 files `flux-2-klein-4b-fp8`, sizes not found | BF16; fp8 banned (hard-freeze risk, ROCm#6081) |
| Qwen text encoder | fp8_scaled 9.4 GB or bf16 16.6 GB | fp8_scaled | bf16 first, fp8 only with OK |
| PyTorch wheel | 2.15.0 + `[device-gfx1100]` (ComfyUI#18047) | 2.14.0 + pypi extra index; `device-all` if gfx1100 missing | try 2.15.0, then 2.14.0, then device-all, then Docker |
| Launch flags | `--use-pytorch-cross-attention` | `--reserve-vram 3`; AOTriton slow on RX 7900 (TheRock#10098) | both, plus a timed attention A/B |
| adirik LoRA licence | Apache 2.0 (verified) | not found | test-only until the card is checked |
| prithivMLmods LoRA licence | Apache 2.0 | not found | test-only; REDMOND is the main Qwen LoRA |
| SDXL / pixel-art-xl | RAIL++-M; LoRA needs a licence fee | licences not found | optional reference, cannot win |
| Excluded models | klein 9B | klein 9B, Qwen-Image 2.1 | exclude both |

## Sources

- Report A: Antigravity research unit, 2026-12-06 (T3 child thread "research: local pixel-art portrait models on RX 7900 XTX").
- Report B: "Local ComfyUI Bake-Off Plan for Pixel-Art God Portraits on AMD RX 7900 XTX", pasted by the user 2026-12-06.
- Key issues: ROCm/ROCm#6081, #5519; ROCm/TheRock#9173, #10098; ComfyUI#18047, #17060, #16711, #16437, #14861, #14777, #11519, #10642, #10460; nerijs/pixel-art-xl discussions/7.
- Docs: docs.comfy.org/tutorials/flux/flux-2-klein, docs.comfy.org/tutorials/image/qwen/qwen-image-2512, docs.comfy.org/tutorials/image/qwen/qwen-image-edit-2511, rocm.docs.amd.com/projects/ai-ecosystem/en/latest/frameworks/pytorch/install.html.
