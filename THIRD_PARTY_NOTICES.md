# Third-party notices

- [DownKyi Core](https://github.com/crazysmile-PhD/downkyicore), GPL-3.0. Linked directly by the bridge; original license remains in `vendor/downkyicore/LICENSE`.
- [Ultimate Vocal Remover GUI](https://github.com/Anjok07/ultimatevocalremovergui), by Anjok07 and the UVR contributors. The upstream README declares MIT licensing and requests credit for model use; the pinned tree does not include the linked root LICENSE file. Its original README and source notices are preserved in `vendor/uvr`. Do not invent missing upstream license text.
- [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator), MIT. Used as the headless inference adapter for UVR-compatible models; installed from the pinned Python lockfile.
- UVR MDX instrumental model: `UVR-MDX-NET-Inst_HQ_3.onnx`, distributed by [TRvlvr/model_repo](https://github.com/TRvlvr/model_repo). Credit to UVR, Anjok07 and the model contributors.
- Male/female separation model: `bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt`, by aufr33; config and weights distributed in the audio-separator `model-configs` release. Weights are downloaded separately and not committed.
- FFmpeg, distributed by imageio-ffmpeg; see the installed binary's `-version` / `-L` output for build configuration and license. No FFmpeg executable is committed.
- Python runtime libraries keep their respective package licenses. New BiliKTV source is GPL-3.0-or-later; the complete GPL text is in `LICENSE`.
