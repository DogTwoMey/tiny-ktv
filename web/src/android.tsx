import { useState } from "react";
import { createRoot } from "react-dom/client";
import Guest from "./Guest";

function AndroidGuest() {
  const [link, setLink] = useState("");
  const joined = new URLSearchParams(location.hash.slice(1)).has("guest") || !!sessionStorage.getItem("biliktv-guest-token");
  if (joined) return <Guest android />;
  return <main className="guest-page guest-join">
    <header className="guest-header"><div><span className="guest-brand">BiliKTV · 来宾</span><h1>连接主机，开始欢唱</h1></div></header>
    <p>在手机点歌、查看主机任务、提前渲染伴奏。</p>
    <ol><li>手机与电脑连接同一局域网。</li><li>在主机欢唱页打开“手机点歌”，创建来宾会话。</li><li>粘贴完整加入链接，或将相机扫到的链接分享给 BiliKTV 来宾。</li></ol>
    <form className="guest-join" onSubmit={event => {
      event.preventDefault();
      location.href = `biliktv://guest?url=${encodeURIComponent(link.trim())}`;
    }}>
      <label>来宾加入链接<input type="url" required autoComplete="off" autoCapitalize="none" spellCheck={false} placeholder="http://192.168.1.50:8930/?page=guest#guest=…" value={link} onChange={event => setLink(event.target.value)} /></label>
      <button className="guest-primary" type="submit">连接主机</button>
    </form>
    <footer className="guest-footer">界面内置于应用 · 歌曲与任务由主机提供</footer>
  </main>;
}

createRoot(document.getElementById("root")!).render(<AndroidGuest />);
