# BiliKTV Android 来宾

APK 内置与 Web 访客共享的移动工作台，提供三个入口：

- **点歌**：搜索 Host 曲库、选择歌曲、填写昵称并提交。请求由主持人审核后进入演唱队列；提交结果未知时保留原请求重试，避免重复点歌。
- **主机任务**：只读查看 Host 所有排队 / 运行任务和最近 20 条任务记录，显示状态并自动同步。任务详情、取消、重试及编辑仍在 Host 操作。
- **我的点歌**：查看本人本场会话的点歌、审核 / 排队 / 演唱状态和预计等待时间。

选中歌曲工程后可点击“预渲染伴奏”，使用工程保存的当前伴奏、原速、无额外移调在 Host 生成兼容视频。相同工程版本复用正在执行或已完成且文件仍存在的预渲染；更改工程后重新生成。输出保存在 Host 曲库对应工程的输出中，不自动开始播放或改变演唱队列。手机不运行媒体处理或分离模型。

## 连接

1. 手机与电脑连接同一受信任局域网。Windows 主机启动 `start.cmd --lan --public-url http://192.168.1.50:8930`；Mac 使用 `sh start.sh --lan --public-url http://192.168.1.50:8930`，地址替换为电脑实际局域网 IPv4。
2. 主机欢唱页选择“手机点歌”，创建来宾会话。
3. 安装 APK，在连接界面粘贴完整来宾加入链接。也可用手机相机扫码，把链接分享给 BiliKTV 来宾，或使用 `biliktv://guest?url=<编码后的加入链接>` 打开应用。
4. 连接后在应用中操作。断网时保留上次同步数据并禁用提交，恢复网络后自动同步，也可手动刷新。

主机必须保持运行。会话有效 12 小时，主持人可随时结束会话。切换主机或返回会销毁当前页面，不持久保存加入链接。明文 HTTP 只用于受信任局域网；访客网络隔离、防火墙或 AP 隔离可能阻止连接。

Android 与 Web 访客共享 `web/src/Guest.tsx`，界面从 APK 的 `assets/guest` 加载，数据请求采用加入链接的同一 Host 来源。原生 WebView 仅允许以下访客路由，不能读取设置、凭证、完整工程、私人录音，不能调用管理任务的接口：

| 方法 | 路径 | 能力 |
| --- | --- | --- |
| GET | `/api/party/guest/catalog` | 可播放曲库 |
| GET | `/api/party/guest/state` | 本人点歌状态 |
| GET | `/api/party/guest/jobs` | 精简任务状态，不含路径、原始错误或任务配方 |
| POST | `/api/party/guest/requests` | 提交点歌，仍须主持人审核 |
| POST | `/api/party/guest/prerender` | 仅提交曲库歌曲工程的固定伴奏视频预渲染 |

Host 限制全局最多 4 个访客预渲染任务同时排队 / 运行，每个会话新增预渲染至少间隔 5 秒；同版本重复提交复用原任务。渲染还受 Host 原有工程互斥及任务总数限制。旧 Host 可继续点歌；任务 / 预渲染面板会提示更新主机。完整功能需安装含上述路由的 Host 版本。

## 构建与验证

Android 8.0 及以上，需要可正常运行当前网页的 Android System WebView / Chrome。构建需 Node.js 24、JDK 17、Android SDK platform 35、build-tools 35.0.0，设置 `BILIKTV_ANDROID_KEYSTORE`、`BILIKTV_ANDROID_KEYSTORE_PASSWORD`（别名 `biliktv-guest`）。

```text
python scripts/build_android.py --sdk <SDK目录> --java-home <JDK目录>
```

构建执行 `npm --prefix web ci` 和 `npm --prefix web run build:android`，把当前共享访客界面打入 APK，随后执行 Java 来源 / 路径白名单校验、DEX 编译、对齐、release 签名、签名和 ZIP 完整性验证，并输出 SHA-256。后续更新必须使用相同签名密钥；密钥及密码仅保留在发布者本机。

单独检查：`npm --prefix web test`、`npm --prefix web run build`、`npm --prefix web run build:android`、`python -m pytest tests/test_party.py tests/test_production_server.py tests/test_android_build.py -q`。CI 构建两种前端，并检查访客权限与打包契约。APK 的本地界面更新需重新构建 APK；新增接口还需更新 Host。构建、浏览器验证和 APK 静态验证不能替代真机安装、升级、局域网与后台恢复验收。
