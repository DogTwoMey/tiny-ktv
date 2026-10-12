import { useState } from "react";
import { createRoot } from "react-dom/client";
import Guest from "./Guest";
import "./styles.css";

function AndroidGuest() {
  const [link, setLink] = useState("");
  const joined = new URLSearchParams(location.hash.slice(1)).has("guest") || !!sessionStorage.getItem("biliktv-guest-token");
  if (joined) return <>
    <nav style={{ maxWidth: 640, padding: "16px 24px 0", margin: "auto" }} aria-label="来宾会话"><a href="biliktv://guest">断开 / 切换主机</a></nav>
    <Guest />
  </>;
  return <main className="guest-page" style={{ maxWidth: 640, padding: 24, margin: "auto" }}>
    <h1>手机点歌</h1>
    <p>手机与 Windows / Mac 主机连接同一局域网，在主机欢唱页打开“手机点歌”，获取来宾加入链接。</p>
    <form onSubmit={event => {
      event.preventDefault();
      location.href = `biliktv://guest?url=${encodeURIComponent(link.trim())}`;
    }} style={{ display: "grid", gap: 16 }}>
      <label>来宾加入链接<input type="url" required autoComplete="off" spellCheck={false} style={{ width: "100%" }} placeholder="http://192.168.1.50:8930/?page=guest#guest=…" value={link} onChange={event => setLink(event.target.value)} /></label>
      <button type="submit">加入点歌</button>
    </form>
    <p>也可用手机相机扫描主机二维码，再把加入链接分享给 BiliKTV 来宾。</p>
  </main>;
}

createRoot(document.getElementById("root")!).render(<AndroidGuest />);
