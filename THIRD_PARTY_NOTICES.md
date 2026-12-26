# Third-party notices

- HyperSync-420M v4 by HyperAGI. The optional weights (revision `b2e501d5fd2ca4e0987a65d12f9951dfa946e3d2`) are distributed separately under CC BY-NC-SA 4.0. The download includes the model card and license. See [usage and consent](docs/MODEL_DISTRIBUTION.md).
- HyperAGILab/HyperSync, commit `36edbe210f4b23fec8df24fa8dab26264db87fa6`, Copyright 2026 HyperSync Contributors; Qwen3-ASR Transformers backend from `qwen-asr` 0.0.6, Copyright 2026 The Alibaba Qwen team. [Apache-2.0](biliktv/_vendor/hypersync/LICENSE). The local inference subset uses package-relative imports and local-only model loading; training scripts, Qwen service tools and pretrained weights are not included.

- [OpenAI Whisper](https://github.com/openai/whisper), MIT; code version 20250625 and official checksum-addressed model weights. Used for local lyric transcription. Optional weights are downloaded to the user's cache.
- [Stable-ts](https://github.com/jianfch/stable-ts), MIT; version 2.19.1. Aligns provided lyrics against local vocal audio using the selected local Whisper weights.
- [TorchAudio](https://github.com/pytorch/audio), BSD-2-Clause; version 2.11.0, used by Stable-ts for audio processing. Wheel license and metadata are retained.
- [pykakasi](https://github.com/miurahr/pykakasi), GPL-3.0-or-later; version 2.3.0. Generates editable Japanese dictionary readings. Its dependency and dictionary notices remain in the installed distribution.
- `korean-romanizer` 0.28.0, Copyright (C) 2020 Ilkyu Ju, GPL-3.0-or-later. Generates editable romanizations of Korean lyrics. See `LICENSE` and `COPYING` in the installed wheel’s `korean_romanizer-0.28.0.dist-info/licenses/` directory.
- Subtitle layout uses locally installed CJK system fonts; those fonts are not copied into releases.
- [DownKyi Core](https://github.com/crazysmile-PhD/downkyicore), GPL-3.0. Linked directly by the bridge; original license remains in `vendor/downkyicore/LICENSE`.
- yt-dlp (Unlicense) and yt-dlp-ejs (Unlicense, MIT and ISC) resolve and download YouTube media. Deno (MIT) runs the bundled JavaScript components. The Python distributions retain their license files.
- [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator), MIT. Used as the headless inference adapter for UVR-compatible models; installed from the pinned Python lockfile.
- UVR MDX instrumental and karaoke models: `UVR-MDX-NET-Inst_HQ_3.onnx` and `UVR_MDXNET_KARA_2.onnx`, distributed by [TRvlvr/model_repo](https://github.com/TRvlvr/model_repo). Credit to UVR, Anjok07 and the model contributors.
- Male/female separation model: `bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt`, by aufr33; config and weights distributed in the audio-separator `model-configs` release. Weights are downloaded separately and not committed.
- FFmpeg, distributed by `imageio-ffmpeg`; see the installed binary's `-version` / `-L` output for build configuration and license. No FFmpeg executable is committed.
- Python runtime libraries keep their respective package licenses. New tiny-ktv source is GPL-3.0-or-later; the complete GPL text is in `LICENSE`.
- Speaker timbre embeddings: [modelscope/3D-Speaker](https://github.com/modelscope/3D-Speaker) (`ERes2NetV2` and `CAM++`), Apache-2.0; ONNX exports distributed via [csukuangfj/speaker-embedding-models](https://huggingface.co/csukuangfj/speaker-embedding-models) (k2-fsa / sherpa-onnx), Apache-2.0.
- Windows portable runtime bundles include CPython 3.12 and app-local Microsoft Visual C++ runtime components. Python and installed wheel license files are retained. Microsoft runtime files retain their original binary signatures; redistribution is subject to Microsoft's runtime redistribution terms: https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files.
- Studio bundles include corresponding `bridge/`, `vendor/downkyicore/`, `biliktv/`, and `web/` sources alongside third-party wheel, NuGet, and npm license notices under `licenses/`. For FFmpeg and its enabled third-party codecs, see the `imageio-ffmpeg` package notices and upstream source/build information at https://github.com/imageio/imageio-ffmpeg and https://ffmpeg.org/download.html.
- Windows runtime bundles include Intel oneTBB/TCM native runtimes for Numba (`tbb` and `tcmlib` pinned in `requirements-win.lock`); original license notices are retained under `licenses/Intel-runtime`, and debug runtime DLLs are excluded.
- CUDA-enabled PyTorch and ONNX Runtime retain their wheel license files. Bundled NVIDIA CUDA 13 and cuDNN 9 runtime components are subject to the NVIDIA CUDA Toolkit EULA (https://docs.nvidia.com/cuda/eula/index.html) and cuDNN license (https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html). The NVIDIA display driver remains a system prerequisite.

- The Windows installer is built with Inno Setup. The CUDA runtime is distributed as a 7-Zip archive; see `licenses/7-Zip/` for the 7-Zip license and version.

## Studio interface and service

Exact resolved versions are recorded in `web/package-lock.json`, `requirements-core.lock`, `requirements-win.lock`, `requirements-macos.lock`, and `requirements-linux.lock`. Retain installed package license files and required notices when redistributing built clients or service environments.

- [React and React DOM](https://github.com/react/react/blob/main/LICENSE), MIT.
- [Material UI](https://github.com/mui/material-ui/blob/master/LICENSE), MIT; underlying [Google Material Design icons](https://github.com/google/material-design-icons/blob/master/LICENSE) are Apache-2.0.
- [Emotion](https://github.com/emotion-js/emotion/blob/main/LICENSE), MIT.
- [Vite](https://github.com/vitejs/vite/blob/main/LICENSE) and [its React plugin](https://github.com/vitejs/vite-plugin-react/blob/main/LICENSE), MIT; [TypeScript](https://github.com/microsoft/TypeScript/blob/main/LICENSE.txt), Apache-2.0; [Vitest](https://github.com/vitest-dev/vitest/blob/main/LICENSE), MIT.
- [FastAPI](https://github.com/fastapi/fastapi/blob/master/LICENSE) and [Pydantic](https://github.com/pydantic/pydantic/blob/main/LICENSE), MIT.
- [Starlette](https://github.com/Kludex/starlette/blob/main/LICENSE.md), [Uvicorn](https://github.com/Kludex/uvicorn/blob/main/LICENSE.md), and [HTTPX](https://github.com/encode/httpx/blob/master/LICENSE.md), BSD-3-Clause.
- [keyring 25.7.0](https://pypi.org/project/keyring/25.7.0/), MIT. Used with native Windows DPAPI, macOS Keychain, and Linux Secret Service backends.
