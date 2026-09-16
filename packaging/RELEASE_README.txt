BiliKTV — Windows x64 便携完整版

1. 将整个 ZIP 解压到一个目录。不要只提取 BiliKTV.exe。
2. 双击 BiliKTV.exe。不需要另装 Python、.NET、FFmpeg、UVR 或 CUDA。
3. 扫码登录 B 站，粘贴视频分享链接，选择分 P、消除人声方式及 ±6 key（每 key 为一个半音），制作视频。
4. 默认输出到当前用户的 Videos\BiliKTV，也可在界面选择其他位置。

支持目标：Windows 10/11 64 位（x64）。建议使用更新完毕的 Windows 10 22H2 或 Windows 11。
本版优先使用 NVIDIA GPU，内置 CUDA 13、cuDNN 和两个人声分离模型。
需兼容 CUDA 13 的 NVIDIA 驱动；CUDA 不可用时自动回退 CPU。男女声分离为实验性。
程序目录无需可写；媒体临时文件和运算缓存在 %LOCALAPPDATA%\BiliKTV。
本地视频处理无需联网；B 站扫码、解析及下载仍需联网。账户 Cookie 使用 Windows DPAPI 在当前用户目录加密保存，重启后自动恢复；退出登录会清除。
本版保留原视频已有的歌词画面，不自动生成歌词或逐字高亮。

verification.json 是本构建的实际验证结果；SHA256SUMS.json 是包内文件校验清单。
模型权重及元数据会验证 SHA-256，缺失或损坏时请重新解压完整包。
LICENSE、THIRD_PARTY_NOTICES.md、runtime/python/Lib/site-packages 中的各包许可证以及 source 目录提供许可和源码信息。
这是未签名的开发者构建，不含自动更新器。运行环境只随新发布包更新。
