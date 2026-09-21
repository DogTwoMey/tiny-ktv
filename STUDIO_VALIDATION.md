# BiliKTV Studio 验证记录

最新 0.7 K 歌资源工作室的回归、GPU、交互和轻量包验证见 [K 歌验证记录](docs/KARAOKE_VALIDATION.md)。以下保留 0.6 重构基线。

本次记录对应当前工作区的 Studio 重构，运行环境为 Windows、Python 3.12、Node.js 22 和 .NET 10。

## 自动化与实际媒体流程

- Python 全量回归：234 项通过，1 项跳过。跳过项需要 Windows 创建符号链接的权限；其余工程路径边界测试通过。两条警告来自 Starlette 的测试依赖弃用提示。
- .NET 桥接测试通过：Cookie 响应与重定向隔离、DPAPI 加密、会话恢复、损坏恢复和退出清理。
- 客户端 11 项测试通过，TypeScript/Vite 生产构建成功；构建有入口体积提示，未影响构建完成。
- 真实 HTTP 媒体流程使用 9 秒合成视频，完成上传、全部人声分离、升调、手动歌词工程创建和预览。总耗时 22.27 秒；实际模型后端为 `CUDAExecutionProvider`，未发生 CPU 回退。
- 预览结果为 H.264/AAC、9 秒，HTTP Range 请求返回 206。此测试验证执行路径，不用于评估真实歌曲的分离质量。
- 歌词回归覆盖模型词时间保留、停顿、文本修改失效、插入/删除行、工程修订冲突、审核导出，以及真实 FFmpeg/libass 渲染。

复现命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
dotnet run --project bridge-tests/BiliKtv.SecurityTests.csproj -c Release
npm --prefix web test
npm --prefix web run build
git diff --check
```

## 浏览器验收

使用独立测试数据目录验证了同页歌词编辑、逐行审核、视频导出、播放器实际播放、偏好保存和 390×844 手机布局。修改歌词正文后旧词时间会撤销；审核导出任务生成可播放成片。手机视口未发现横向溢出。

明亮主题的白色与浅蓝、暗黑主题的近黑与低饱和蓝灰均已通过实页查看。停止工作室的确认、成功状态及服务进程正常退出已验证；资源和偏好在重启后保留。

测试数据与原始收据保存在 Git 忽略的 `test-artifacts/` 中：GPU 流程为 `studio-gpu-validation/validation.json`，Python 测试日志为 `studio-build-final/python-tests.log`。

## 平台与设备范围

Windows 源码运行包构建包含静态客户端、自包含 .NET 桥接、当前 Python 源码、依赖锁及许可证。macOS 14+/ARM64、Linux x86_64 的依赖解析和与 Web 依赖锁的组合解析通过；三平台构建已配置到 GitHub Actions。

需要对应设备继续验收的项目包括 macOS/Linux 原生安装和推理、系统密钥环、手机 HTTPS/PWA 安装、真实账户重新扫码及重启恢复、电视发现与投屏。远程 CI 尚未运行。

本次交付提供浏览器/PWA 客户端和电脑处理主机。Android/iOS 原生应用包、独立 DLNA 接收端和包含全部 Python/模型的新版完整离线安装包不在本次已验证产物中。抖音与在线多模态分析保留明确接入边界，尚未接入实际平台。
