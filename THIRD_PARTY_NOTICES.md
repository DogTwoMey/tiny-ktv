# Third-party notices

- [OpenAI Whisper](https://github.com/openai/whisper), MIT; code version 20250625 and official checksum-addressed model weights. Used for local lyric transcription. Optional weights are downloaded to the user's cache.
- [Stable-ts](https://github.com/jianfch/stable-ts), MIT; version 2.19.1. Aligns provided lyrics against local vocal audio using the bundled Whisper turbo weights. The pinned upstream repository is archived; compatibility is verified with the bundled runtime.
- [TorchAudio](https://github.com/pytorch/audio), BSD-2-Clause; version 2.11.0, used by Stable-ts for audio processing. Wheel license and metadata are retained.
- [pykakasi](https://github.com/miurahr/pykakasi), GPL-3.0-or-later; version 2.3.0. Generates editable Japanese dictionary readings. Its dependency and dictionary notices remain in the installed distribution.
- Subtitle layout uses locally installed Windows CJK fonts; those fonts are not copied into releases.

- [DownKyi Core](https://github.com/crazysmile-PhD/downkyicore), GPL-3.0. Linked directly by the bridge; original license remains in `vendor/downkyicore/LICENSE`.
- [Ultimate Vocal Remover GUI](https://github.com/Anjok07/ultimatevocalremovergui), by Anjok07 and the UVR contributors. The upstream README declares MIT licensing and requests credit for model use; the pinned tree does not include the linked root LICENSE file. Its original README and source notices are preserved in `vendor/uvr`. Do not invent missing upstream license text.
- [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator), MIT. Used as the headless inference adapter for UVR-compatible models; installed from the pinned Python lockfile.
- UVR MDX instrumental model: `UVR-MDX-NET-Inst_HQ_3.onnx`, distributed by [TRvlvr/model_repo](https://github.com/TRvlvr/model_repo). Credit to UVR, Anjok07 and the model contributors.
- Male/female separation model: `bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt`, by aufr33; config and weights distributed in the audio-separator `model-configs` release. Weights are downloaded separately and not committed.
- FFmpeg, distributed by imageio-ffmpeg; see the installed binary's `-version` / `-L` output for build configuration and license. No FFmpeg executable is committed.
- Python runtime libraries keep their respective package licenses. New BiliKTV source is GPL-3.0-or-later; the complete GPL text is in `LICENSE`.
- Windows portable releases include full CPython/Tcl/Tk and app-local Microsoft Visual C++ runtime components. Python and installed wheel license files are retained. Microsoft runtime files retain their original binary signatures; redistribution is subject to Microsoft's runtime redistribution terms: https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files. `release.json` records the exact runtime file hashes.
- Portable releases include application and submodule source snapshots in `source/`. For FFmpeg and its enabled third-party codecs, see the bundled `licenses/FFmpeg.txt`, the `imageio-ffmpeg` package notices and upstream source/build information at https://github.com/imageio/imageio-ffmpeg and https://ffmpeg.org/download.html. These components retain their own redistribution obligations.
- Portable releases include Intel oneTBB/TCM native runtimes for Numba. Their original license and third-party notices are retained under `licenses/Intel-runtime` and their wheel metadata. Release-only versions are pinned in `packaging/requirements.lock`; debug runtime DLLs are excluded.

- CUDA-enabled PyTorch and ONNX Runtime retain their wheel license files. Bundled NVIDIA CUDA 13 and cuDNN 9 runtime components are subject to the NVIDIA CUDA Toolkit EULA (https://docs.nvidia.com/cuda/eula/index.html) and cuDNN license (https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html). The NVIDIA display driver remains a system prerequisite.
