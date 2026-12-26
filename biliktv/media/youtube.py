"""YouTube single-video source for Studio."""
from __future__ import annotations

from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from ..core.config import Runner, ffmpeg_path, worker_python
from .sources import SourceProviderError, lyric_query

_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_FORMAT = (
    "bv[ext=mp4][vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4][vcodec^=avc1]/"
    "bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]"
)
_MISSING = "YouTube 下载组件未就绪，请安装项目依赖（yt-dlp、yt-dlp-ejs 和 Deno）"


# region Link parsing
def _youtube_urls(text: str):
    if len(text) > 16384:
        return
    for raw in re.findall(r'https?://[^\s<>"“”‘’【】]+', text, re.I):
        try:
            url = urlsplit(raw.rstrip("。，、；;！!？?）)]}"))
            if url.hostname in _HOSTS and url.username is None and url.port in (None, 80, 443):
                yield url
        except ValueError:
            continue


def video_id(text: str) -> str:
    for url in _youtube_urls(text):
        path = url.path.removesuffix("/")
        if url.hostname == "youtu.be":
            candidate = path.removeprefix("/")
        elif path == "/watch":
            ids = parse_qs(url.query, keep_blank_values=True).get("v", [])
            candidate = ids[0] if len(ids) == 1 else ""
        elif path.startswith(("/shorts/", "/embed/", "/live/")):
            candidate = path.split("/", 2)[2]
        else:
            continue
        if _VIDEO_ID.fullmatch(candidate):
            return candidate
    raise ValueError("请粘贴具体的 YouTube 视频链接，频道或播放列表无法直接导入")
# endregion


# region Acquisition
def _deno_path() -> str | None:
    if find_spec("yt_dlp") is None or find_spec("yt_dlp_ejs") is None:
        return None
    try:
        from deno import find_deno_bin

        path = find_deno_bin()
        return path if os.access(path, os.X_OK) else None
    except (ImportError, OSError):
        return None


def _song_metadata(info: dict) -> dict[str, str]:
    query = lyric_query(info["title"], info.get("description") or "")
    artists = info.get("artists")
    if isinstance(artists, list):
        query["artist"] = " / ".join(item.strip() for item in artists if isinstance(item, str) and item.strip())[:100] or query["artist"]
    for key, field, limit in (("track", "song", 200), ("artist", "artist", 100)):
        value = info.get(key)
        if isinstance(value, str) and value.strip():
            query[field] = value.strip()[:limit]
    return query


class YouTubeSession:
    def __init__(self, identifier: str):
        self.label = identifier
        self.link = f"https://www.youtube.com/watch?v={identifier}"
        self.runner = Runner()

    def _extract(self, directory: Path | None = None) -> dict:
        deno = _deno_path()
        if not deno:
            raise SourceProviderError(_MISSING)
        args = [
            *worker_python(), "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs",
            "--no-cache-dir", "--no-remote-components", "--js-runtimes", f"deno:{deno}",
            "--use-extractors", "^youtube$", "--no-playlist", "--no-progress",
            "--socket-timeout", "15", "--extractor-retries", "1", "--retries", "2",
            "--fragment-retries", "2", "--abort-on-unavailable-fragments",
            "--match-filters", "live_status=not_live", "--match-filters", "live_status=was_live",
            "--format", _FORMAT, "--format-sort", "channels:2", "--ffmpeg-location", ffmpeg_path(),
        ]
        if directory is None:
            args.extend(["--simulate", "--print", "%(.{id,title,track,artist,artists,description})j"])
        else:
            args.extend([
                "--no-simulate", "--merge-output-format", "mp4", "--output", "youtube.%(ext)s",
                "--print", "after_move:%(.{id,title,width,height,track,artist,artists,description})j",
            ])
        try:
            output = self.runner.run([*args, "--", self.link], cwd=directory, timeout_sec=60 if directory is None else 3600)
        except TimeoutError:
            raise SourceProviderError("YouTube 请求超时，请检查工作室主机的网络后重试") from None
        except (OSError, RuntimeError):
            raise SourceProviderError("YouTube 获取失败，请检查网络和视频是否公开可播放，或更新下载组件") from None
        if not output.strip():
            raise SourceProviderError("仅支持已发布的 YouTube 单个视频，请在直播或首映结束后再试")
        try:
            info = json.loads(output)
        except ValueError:
            raise SourceProviderError("YouTube 视频信息解析失败") from None
        if not isinstance(info, dict) or info.get("id") != self.label or not isinstance(info.get("title"), str):
            raise SourceProviderError("YouTube 返回的视频信息不完整或与链接不符")
        return info

    def acquire(self, directory: Path, page: int = 1) -> dict:
        if page != 1:
            raise ValueError("YouTube 视频仅支持单集导入")
        info = self._extract(directory)
        media = directory / "youtube.mp4"
        if not media.is_file() or not media.stat().st_size:
            raise SourceProviderError("未能下载完整的 YouTube 音视频")
        result = {"title": info["title"], "video": media, "audio": media, **_song_metadata(info)}
        if info.get("width") and info.get("height"):
            result.update(width=info["width"], height=info["height"])
        return result

    def close(self) -> None:
        self.runner.cancelled.set()
# endregion


# region Provider
class YouTubeProvider:
    id = "youtube"
    name = "YouTube"
    platform = "youtube"
    supports_auth = False

    def is_available(self) -> bool:
        return _deno_path() is not None

    def descriptor(self) -> dict:
        available = self.is_available()
        return {
            "id": self.id,
            "platform": self.platform,
            "name": self.name,
            "available": available,
            "placeholder": "粘贴 YouTube 视频链接…",
            "unavailable_reason": None if available else _MISSING,
            "auth": {"kind": "none"},
        }

    def matches(self, text: str) -> bool:
        return any(_youtube_urls(text))

    def validate_link(self, text: str) -> str:
        return video_id(text)

    def resolve(self, text: str) -> dict:
        session = self.open_session(text)
        info = session._extract()
        title = info["title"]
        return {
            "provider": self.id,
            "provider_name": self.name,
            "link": session.link,
            "title": title,
            "selected_page": 1,
            "pages": [{"page": 1, "part": title}],
            **_song_metadata(info),
        }

    def open_session(self, link: str) -> YouTubeSession:
        return YouTubeSession(self.validate_link(link))

    def close(self) -> None:
        pass
# endregion
