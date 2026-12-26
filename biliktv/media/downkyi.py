"""Downkyi (.NET BiliKtv.Bridge) provider adapter for Bilibili video resolution, download, and QR login."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urljoin, urlsplit
import uuid

from ..core import config as runtime_config
from .sources import SourceProviderError, lyric_query

_BILIBILI_HOSTS = ("bilibili.com", "www.bilibili.com", "m.bilibili.com")
_QR_EXPIRED = 86038
_QR_SCANNED = 86090


# region Link parsing
@dataclass(frozen=True)
class VideoLink:
    id: str
    page: int = 1

    @property
    def url(self) -> str:
        return f"https://www.bilibili.com/video/{self.id}/?p={self.page}"


# Detect whether user text looks like a Bilibili share string, link, BV ID, or av ID.
def looks_like_bilibili(text: str) -> bool:
    stripped = text.strip()
    if not stripped or len(stripped) > 16384:
        return False
    if re.fullmatch(r"(BV[0-9A-Za-z]{10}|av[0-9]+)", stripped):
        return True
    for raw in re.findall(r"https?://[^\s<>\"“”‘’【】]+", stripped):
        host = (urlsplit(raw.rstrip("。，、；;！!？?）)]}")).hostname or "").lower()
        if host == "b23.tv" or host in _BILIBILI_HOSTS:
            return True
    return False


# Parse and sanitize a Bilibili share string, URL, BV ID, or av ID without forwarding query tokens.
def parse_share(text: str, resolve_short=None) -> VideoLink:
    text = text.strip()
    if len(text) > 16384:
        raise ValueError("分享内容过长")
    raw = re.fullmatch(r"(BV[0-9A-Za-z]{10}|av[0-9]+)", text)
    if raw:
        return VideoLink(raw[1])
    urls = re.findall(r"https?://[^\s<>\"“”‘’【】]+", text)
    for value in urls:
        value = value.rstrip("。，、；;！!？?）)]}")
        url = urlsplit(value)
        if url.username or url.password or url.port not in (None, 80, 443):
            continue
        if url.hostname == "b23.tv":
            if resolve_short is None:
                raise ValueError("短链接需要联网展开")
            return parse_share(resolve_short(value), None)
        if url.hostname not in _BILIBILI_HOSTS:
            continue
        match = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10}|av[0-9]+)/?", url.path)
        if match:
            try:
                page = int(parse_qs(url.query).get("p", ["1"])[0])
            except ValueError:
                raise ValueError("分 P 编号必须是正整数") from None
            if page < 1:
                raise ValueError("分 P 编号必须是正整数")
            return VideoLink(match[1], page)
    raise ValueError("未找到有效的哔哩哔哩视频链接、BV 号或 av 号")


# Expand b23.tv short links over credential-free HTTPS redirects with strict host validation.
def resolve_short_link(url: str) -> str:
    import requests

    for _ in range(5):
        parts = urlsplit(url)
        if parts.hostname in _BILIBILI_HOSTS:
            return url
        if parts.hostname != "b23.tv" or parts.username or parts.password or parts.port not in (None, 443):
            raise ValueError("短链接跳转到了不受信任的站点")
        url = "https://b23.tv" + parts.path + ("?" + parts.query if parts.query else "")
        with requests.get(url, allow_redirects=False, timeout=20, stream=True) as response:
            if response.status_code not in (301, 302, 303, 307, 308):
                raise ValueError("无法展开该短链接")
            url = urljoin(url, response.headers.get("Location", ""))
    raise ValueError("短链接跳转次数过多")
# endregion


# region .NET Bridge IPC
class BridgeError(SourceProviderError):
    """Raised when the Downkyi .NET bridge reports an upstream or IPC failure."""


# Locate the compiled Downkyi .NET bridge executable or assembly across dev and packaged layouts.
def bridge_command(root: Path | None = None) -> list[str]:
    base = Path(root or runtime_config.ROOT)
    windows = runtime_config._WINDOWS
    for folder in (base / "runtime" / "bridge", base / ".build"):
        apphost = folder / ("BiliKtv.Bridge.exe" if windows else "BiliKtv.Bridge")
        if apphost.is_file() and (windows or os.access(apphost, os.X_OK)):
            return [str(apphost)]
        assembly = folder / "BiliKtv.Bridge.dll"
        local_dotnet = base / ".dotnet" / ("dotnet.exe" if windows else "dotnet")
        dotnet = str(local_dotnet) if local_dotnet.is_file() else shutil.which("dotnet")
        if assembly.is_file() and dotnet:
            return [dotnet, str(assembly)]
    raise BridgeError("Downkyi 下载组件未就绪（可运行 dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build 构建）")


def bridge_available(root: Path | None = None) -> bool:
    try:
        bridge_command(root)
        return True
    except SourceProviderError:
        return False


class Bridge:
    """Manage a private stdin/stdout JSON-RPC child process wrapping DownkyiCore."""

    def __init__(self, root: Path | None = None):
        self._root = root
        self.lock = threading.Lock()
        self.process: subprocess.Popen | None = None

    def call(self, op: str, **args):
        with self.lock:
            base = Path(self._root or runtime_config.ROOT)
            if self.process is None or self.process.poll() is not None:
                helper = base / "biliktv" / "core" / "credentials.py"
                env = {
                    **os.environ,
                    "BILIKTV_PYTHON": sys.executable,
                    "BILIKTV_CREDENTIAL_HELPER": str(helper.resolve()),
                }
                if os.environ.get("BILIKTV_DATA_DIR") or runtime_config.PACKAGED:
                    env["BILIKTV_DATA_DIR"] = str(runtime_config.DATA_ROOT)
                local_dotnet = base / ".dotnet" / ("dotnet.exe" if runtime_config._WINDOWS else "dotnet")
                if not runtime_config.PACKAGED and local_dotnet.is_file():
                    env["DOTNET_ROOT"] = str(local_dotnet.parent)
                try:
                    self.process = subprocess.Popen(
                        bridge_command(base),
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        encoding="utf-8",
                        creationflags=runtime_config.CREATE_NO_WINDOW,
                        env=env,
                    )
                except OSError as error:
                    raise BridgeError("无法启动 Downkyi 下载组件，请检查运行环境或替换媒体下载源") from error
            assert self.process.stdin is not None and self.process.stdout is not None
            try:
                self.process.stdin.write(json.dumps({"op": op, **args}) + "\n")
                self.process.stdin.flush()
                line = self.process.stdout.readline()
            except OSError as error:
                raise BridgeError("Downkyi 下载组件通信中断") from error
            if not line:
                raise runtime_config.Cancelled("下载组件已停止，请重试")
            reply = json.loads(line)
            if not reply["ok"]:
                if reply.get("error") == "SECURE_STORAGE_UNAVAILABLE":
                    raise BridgeError("无法保存登录，请解锁系统钥匙串；Linux 需要运行 Secret Service")
                raise BridgeError(f"哔哩哔哩请求失败（{reply['error']}）。请检查网络、视频权限或重新扫码登录。")
            return reply["result"]

    def close(self) -> None:
        # NOTE: Intentional lock-free kill so job cancellation can interrupt a blocking stdout read.
        proc = self.process
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
# endregion


# region Provider adapter
def _part_query(query: dict, part: str) -> dict:
    name = re.sub(r"^(?:[Pp]?\d{1,3}[ .、_-]+)", "", part.strip())
    if not name or re.fullmatch(r"(?:[Pp]?\d+|正片|完整版|原版|原唱|伴奏|纯音乐|无人声|歌词|现场|MV|PV|Live|卡拉OK|无损|高清|4k)(?:版|音质)?", name, re.I):
        return query
    fields = lyric_query(name)
    if fields["artist"] or "《" in name or re.search(r"合集|歌单|专辑|演唱会|曲集|精选", query["song"]):
        return {"song": fields["song"], "artist": fields["artist"] or query["artist"]}
    return query


def _resolved_video(link: VideoLink, result: dict, provider) -> dict:
    query = lyric_query(result["title"], result.get("description", ""))
    pages = [{"page": p["page"], "part": p["title"]} for p in result["pages"]]
    selected = query
    if len(pages) > 1:
        for page in pages:
            fields = _part_query(query, page["part"])
            page.update(fields)
            if page["page"] == link.page:
                selected = fields
    return {
        "provider": provider.id,
        "provider_name": provider.name,
        "link": link.url,
        "title": result["title"],
        "selected_page": link.page,
        "pages": pages,
        **selected,
    }


class DownkyiSession:
    """Per-job download session owning an isolated Bridge child process for safe cancellation."""

    def __init__(self, link: VideoLink, bridge_factory=Bridge):
        self.link = link
        self.label = link.id
        self._bridge = bridge_factory()

    def acquire(self, directory: Path, page: int = 1) -> dict:
        target_page = page or self.link.page
        # NOTE: Each attempt re-requests playurl, so Bilibili may hand out a healthier CDN node.
        for attempt in range(3):
            try:
                result = self._bridge.call("download", id=self.link.id, page=target_page, directory=str(directory))
                query = lyric_query(result["title"], result.pop("description", ""))
                result.update(_part_query(query, result.pop("part", "") or ""))
                return result
            except BridgeError as error:
                if "（NETWORK）" not in str(error) or attempt == 2:
                    raise
                time.sleep(1.2 * (attempt + 1))

    def close(self) -> None:
        self._bridge.close()


class DownkyiProvider:
    """MediaSourceProvider implementation backed by Downkyi (.NET BiliKtv.Bridge)."""

    id = "downkyi"
    platform = "bilibili"
    name = "哔哩哔哩"
    supports_auth = True

    def __init__(self, bridge_factory=Bridge, available_check=None):
        self._bridge_factory = bridge_factory
        self._available_check = available_check
        self._account: Bridge | None = None
        self._qr_lock = threading.Lock()
        self._qr_id: str | None = None
        self._qr_created = 0.0

    def is_available(self) -> bool:
        if self._available_check is not None:
            return bool(self._available_check())
        return bridge_available()

    def descriptor(self) -> dict:
        available = self.is_available()
        return {
            "id": self.id,
            "platform": self.platform,
            "name": self.name,
            "available": available,
            "placeholder": "粘贴哔哩哔哩视频链接、分享文案或 BV 号…",
            "unavailable_reason": None if available else "哔哩哔哩 (Downkyi) 下载组件未安装或不可用",
            "auth": {
                "kind": "qr",
                "title": "哔哩哔哩账号登录（Downkyi）",
                "description": "登录后可获取更高清晰度的视频源（如 1080P60 / 4K）。登录凭证仅加密保存在本机。",
                "qr_prompt": "请打开哔哩哔哩手机 App 扫码登录",
            },
        }

    def matches(self, text: str) -> bool:
        return looks_like_bilibili(text)

    def validate_link(self, text: str) -> VideoLink:
        return parse_share(text, resolve_short_link)

    def resolve(self, text: str) -> dict:
        link = self.validate_link(text)
        bridge = self._bridge_factory()
        try:
            result = bridge.call("resolve", id=link.id)
        finally:
            bridge.close()
        return _resolved_video(link, result, self)

    def open_session(self, text: str) -> DownkyiSession:
        link = self.validate_link(text)
        return DownkyiSession(link, self._bridge_factory)

    def _account_bridge(self) -> Bridge:
        if self._account is None:
            self._account = self._bridge_factory()
        return self._account

    def account_status(self) -> dict:
        return self._account_bridge().call("session")

    def start_login(self) -> dict:
        import qrcode

        with self._qr_lock:
            result = self._account_bridge().call("login")
            self._qr_id = uuid.uuid4().hex
            self._qr_created = time.monotonic()
            buffer = io.BytesIO()
            qrcode.make(result["qr"]).save(buffer, format="PNG")
            return {
                "id": self._qr_id,
                "image": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
            }

    def poll_login(self, identifier: str) -> dict:
        with self._qr_lock:
            if identifier != self._qr_id or time.monotonic() - self._qr_created > 180:
                return {"authenticated": False, "status": "expired", "code": _QR_EXPIRED}
            reply = self._account_bridge().call("poll")
            authenticated = bool(reply.get("authenticated"))
            code = reply.get("code")
            if authenticated:
                self._qr_id = None
                status = "authenticated"
            elif code == _QR_EXPIRED:
                self._qr_id = None
                status = "expired"
            elif code == _QR_SCANNED:
                status = "scanned"
            else:
                status = "pending"
            return {**reply, "authenticated": authenticated, "status": status}

    def logout(self) -> dict:
        with self._qr_lock:
            self._qr_id = None
            return self._account_bridge().call("logout")

    def close(self) -> None:
        if self._account is not None:
            self._account.close()
            self._account = None


# Convenience single-shot wrapper retained for direct provider resolution/acquisition tests.
class BilibiliSource:
    id = "downkyi"
    name = "哔哩哔哩"

    def __init__(self, bridge=None, link: VideoLink | None = None):
        self.bridge = bridge or Bridge()
        self.link = link

    def resolve(self, text: str) -> dict:
        link = parse_share(text, resolve_short_link)
        result = self.bridge.call("resolve", id=link.id)
        return _resolved_video(link, result, self)

    def acquire(self, directory: Path, page: int = 1) -> dict:
        if self.link is None:
            raise ValueError("缺少已解析的视频链接")
        return DownkyiSession(self.link, lambda: self.bridge).acquire(directory, page)

    def close(self) -> None:
        self.bridge.close()
# endregion
