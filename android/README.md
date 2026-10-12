# BiliKTV Android 来宾

APK 内置与 Web 访客端共享的点歌前端：加入会话、搜索曲库、填写演唱者、提交点歌及查看本人请求状态和预计等待时间。启动时从 APK 加载界面，曲库和会话数据通过局域网 Host API 获取。同一个 APK 连接 Windows x64 和 Apple Silicon Mac 主机。Android 8.0 及以上，需要可正常运行当前网页的 Android System WebView / Chrome。

1. 手机与电脑连接同一局域网。主机启动 `start.cmd --lan --public-url http://192.168.1.50:8930`；Mac 使用 `sh start.sh --lan --public-url http://192.168.1.50:8930`，地址替换为电脑实际局域网 IPv4。
2. 主机欢唱页选择“手机点歌”，创建来宾会话。
3. 安装 APK，在“手机点歌”界面粘贴完整来宾加入链接。也可用手机相机扫码，把链接分享给 BiliKTV 来宾，或使用 `biliktv://guest?url=<编码后的加入链接>` 打开应用。
4. 选择歌曲、填写演唱者并提交。主持接收后进入共享队列；应用显示本人请求状态和预计等待时间。主持可以结束会话。

主机必须保持运行。来宾会话有效 12 小时，只允许目录、本人状态和点歌请求。应用需要局域网访问，不在手机运行分离模型。明文 HTTP 用于受信任局域网，访客网络隔离、防火墙或 AP 隔离可能阻止连接。

源码采用 Android 原生 WebView，从 APK 的 `assets/guest` 提供 HTML、JavaScript 和 CSS，在加入链接的 Host 来源下运行；相对路径的访客 API 请求沿用服务端的同源与票据校验。网络访问限于当前 Host 的访客目录、本人状态和点歌请求。来宾票据由页面保存在会话内；应用不保存加入链接。断开、返回或切换主机销毁当前页面。

## 构建

安装 Node.js 24、JDK 17、Android SDK platform 35、build-tools 35.0.0，设置 `BILIKTV_ANDROID_KEYSTORE`、`BILIKTV_ANDROID_KEYSTORE_PASSWORD`（别名 `biliktv-guest`）。

```text
python scripts/build_android.py --sdk <SDK目录> --java-home <JDK目录>
```

构建先执行 `npm --prefix web ci` 和 `npm --prefix web run build:android`，用当前源码的 `Guest.tsx` 生成独立访客前端并打入 APK。随后执行加入链接、包内资源路径和访客 API 来源校验、DEX 编译、对齐、release 签名、签名及 APK 完整性验证，输出 SHA-256。后续更新必须继续使用相同签名密钥；密钥及密码只保留在发布者本机，不上传 GitHub。

单独检查前端可运行 `npm --prefix web run build:android`，产物为 `web/dist-android`；普通 Web 构建仍输出 `web/dist`。CI 同时构建两种前端并运行 APK 打包回归检查。前端改动通过重新构建 APK 分发；Host 必须提供兼容的访客 API。
