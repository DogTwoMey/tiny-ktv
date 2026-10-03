# BiliKTV Android 来宾

同一个 APK 连接 Windows x64 和 Apple Silicon Mac 主机。Android 8.0 及以上，需要可正常运行当前网页的 Android System WebView / Chrome。

1. 手机与电脑连接同一局域网。主机启动 `start.cmd --lan --public-url http://192.168.1.50:8930`；Mac 使用 `sh start.sh --lan --public-url http://192.168.1.50:8930`，地址替换为电脑实际局域网 IPv4。
2. 主机欢唱页选择“手机点歌”，创建来宾会话。
3. 安装 APK，粘贴完整来宾加入链接。也可用手机相机扫码，在手机点歌页面点击“在 Android 应用打开”，或把链接分享给 BiliKTV 来宾。
4. 选择歌曲、填写演唱者并提交。主持接收后进入共享队列；应用显示本人请求状态和预计等待时间。主持可以结束会话。

主机必须保持运行。来宾会话有效 12 小时，只允许目录、本人状态和点歌请求。应用需要局域网访问，不在手机运行分离模型。明文 HTTP 用于受信任局域网，访客网络隔离、防火墙或 AP 隔离可能阻止连接。

源码采用 Android 原生 WebView，无 JavaScript 原生桥、文件访问或自定义证书绕过。来宾票据由页面保存在会话内；应用不保存加入链接。断开、返回或切换主机销毁当前页面。

## 构建

安装 JDK 17、Android SDK platform 35、build-tools 35.0.0，设置 `BILIKTV_ANDROID_KEYSTORE`、`BILIKTV_ANDROID_KEYSTORE_PASSWORD`（别名 `biliktv-guest`）。

```text
python scripts/build_android.py --sdk <SDK目录> --java-home <JDK目录>
```

构建执行链接 / 来源校验、DEX 编译、对齐、release 签名和签名验证，并输出 SHA-256。后续更新必须继续使用相同签名密钥；密钥及密码只保留在发布者本机，不上传 GitHub。
