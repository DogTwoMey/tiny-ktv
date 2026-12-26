"""Pluggable remote media source provider seam, registry, and local file source."""
from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Protocol
import unicodedata


class SourceProviderError(RuntimeError):
    """Raised when a remote media source provider is unavailable or fails an operation."""


class SourceSession(Protocol):
    """Cancellable acquisition handle bound to one resolved media link."""

    def acquire(self, directory: Path, page: int = 1) -> dict: ...
    def close(self) -> None: ...


class MediaSourceProvider(Protocol):
    """Interface for pluggable remote media download providers."""

    id: str
    name: str

    def is_available(self) -> bool: ...
    def descriptor(self) -> dict: ...
    def matches(self, text: str) -> bool: ...
    def resolve(self, text: str) -> dict: ...
    def open_session(self, link: str) -> SourceSession: ...
    def close(self) -> None: ...


# region Song metadata
def lyric_query(title: str, description: str = "") -> dict[str, str]:
    title = unicodedata.normalize("NFC", title[:1024]).strip()
    description = (description or "")[:16384]

    def field(labels: str) -> str:
        match = re.search(rf"(?i)(?:^|[\s|｜])(?:{labels})[ \t]*[:：][ \t]*([^\r\n|｜]+)", description)
        if not match:
            return ""
        value = re.split(r"\s+(?:演唱|原唱|歌手|翻唱|作词|作曲|编曲|混音|artist|vocals?|title)\s*[:：]", match[1], 1, flags=re.I)[0]
        return "" if "://" in value else value.strip(" \t《》〈〉「」『』")

    song = field(r"歌名|曲名|歌曲名称|歌曲|song(?: title)?|title")
    original = re.search(r"【原创(?:曲)?[/／|｜]([^】]+)】", title)
    if not song and original:
        song = original[1].strip()
    artist = field(r"演唱|歌手|主唱|翻唱|歌唱|唄|唱|歌|vocals?|artist|covered by")
    label = re.search(r"[【\[]([^】\]]+?)(?:[/／]?原创(?:曲)?|翻唱|演唱|cover)[】\]]", title, re.I)
    if not artist and label and label[1] not in ("官方", "全新", "中文", "日文", "中文填词"):
        artist = label[1].strip(" /／")
    if not artist:
        duet = re.match(r"[【\[]([^】\]]+(?:×|\bft\.|\bfeat\.)[^】\]]+)[】\]]", title, re.I)
        artist = duet[1].strip() if duet else ""

    name = re.sub(r"^(?:[【\[][^】\]]+[】\]]\s*)+", "", title).strip() or title
    name = re.sub(r"^(?:\d{1,2}[.、]\s+|.*?(?:EP|主题曲|角色曲|印象曲|热门)\s*[|丨｜]\s*)", "", name, flags=re.I)
    credit = re.search(r"\s+(?:演唱|主唱|唱|vocals?)\s*[:：]\s*([^【\[（(]+)", name, re.I)
    if credit:
        artist = artist or credit[1].strip()
        name = name[:credit.start()]
    quoted = re.search(r"[《〈「『]([^》〉」』]+)[》〉」』]", name)
    if quoted:
        prefix = name[:quoted.start()].strip(" -—–:：")
        if prefix and len(prefix) <= 60 and not re.search(r"[“”！？【】\[\]]", prefix) and any(c.isalnum() for c in prefix):
            artist = artist or prefix
        suffix = re.match(r"\s*[-—–／]\s*([^【\[（(｜|]+)", name[quoted.end():])
        if suffix:
            artist = artist or suffix[1].strip()
        name = quoted[1].split("/", 1)[0] if quoted[1].count("/") > 1 else quoted[1]
    else:
        name = re.split(r"\s*[【\[（(]", name, maxsplit=1)[0].strip() or name
        credit = re.fullmatch(r"(.+?)(?:\s+[-–—]\s*|[-–—]\s+|(?<=[一-鿿])[-—](?=[一-鿿]))(.+)", name)
        if credit:
            first, second = (item.strip() for item in credit.groups())
            if artist.casefold() == second.casefold() or re.search(r"\b(?:ft|feat)\.", second, re.I):
                name, artist = first, artist or second
            else:
                name, artist = second, artist or first
        elif "／" in name:
            name, singer = name.split("／", 1)
            artist = artist or singer.strip()
    song = song or (name.strip() or title)
    artist = artist or field("原唱")
    return {"song": song[:200], "artist": artist[:100]}


def _song_tags(container) -> dict[str, str]:
    stream = next(iter(container.streams.audio), None)
    tags = {key.casefold(): value.strip() for source in (stream, container) if source
            for key, value in source.metadata.items() if value.strip()}
    return {field: tags[key][:limit] for field, key, limit in (("song", "title", 200), ("artist", "artist", 100)) if key in tags}
# endregion


# region Local source
class LocalSource:
    """Acquire local video or audio files without any remote provider dependency."""

    id = "local"
    name = "本地媒体"

    def __init__(self, path: str | Path, runner=None):
        self.path = Path(path).resolve()
        self.runner = runner

    def acquire(self, directory: Path, page: int = 1) -> dict:
        import av
        from ..core.config import Runner

        with av.open(str(self.path)) as container:
            if not container.streams.audio:
                raise ValueError("素材没有可用音轨")
            tags = _song_tags(container)
            if not container.streams.video:
                stream = container.streams.audio[0]
                duration = (
                    float(stream.duration * stream.time_base)
                    if stream.duration is not None
                    else (container.duration or 0) / 1_000_000
                )
            else:
                duration = None
        if duration is not None:
            if not math.isfinite(duration) or not 0 < duration <= 24 * 3600:
                raise ValueError("无法确定音频时长，或素材超过 24 小时")
            video = Path(directory) / "source-video.mp4"
            (self.runner or Runner()).ffmpeg(
                "-f", "lavfi", "-i", "color=c=0x132330:s=1280x720:r=25",
                "-t", f"{duration:.9f}", "-an", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", video,
            )
            return {"title": self.path.stem, "video": video, "audio": self.path, **tags}
        return {"title": self.path.stem, "video": self.path, "audio": self.path, **tags}

    def close(self) -> None:
        pass

    @staticmethod
    def resolve(path: Path, *, title: str | None = None) -> dict:
        import av

        title = title or path.stem
        query = lyric_query(title)
        try:
            with av.open(str(path)) as container:
                query.update(_song_tags(container))
        except (OSError, ValueError, av.FFmpegError):
            pass
        return {"provider": "local", "provider_name": "本地媒体", "title": title,
                "pages": [{"page": 1, "part": title}], **query}
# endregion


# region Provider registry
def default_providers() -> list[MediaSourceProvider]:
    from .downkyi import DownkyiProvider
    from .youtube import YouTubeProvider

    return [DownkyiProvider(), YouTubeProvider()]


class SourceRegistry:
    """Dispatch URL resolution, media downloads, and optional provider auth across registered providers."""

    def __init__(self, providers: list[MediaSourceProvider] | None = None):
        self._providers: list[MediaSourceProvider] = list(default_providers() if providers is None else providers)

    @property
    def providers(self) -> tuple[MediaSourceProvider, ...]:
        return tuple(self._providers)

    def get(self, provider_id: str | None = None) -> MediaSourceProvider | None:
        if provider_id:
            return next((item for item in self._providers if item.id == provider_id), None)
        return self._providers[0] if self._providers else None

    def descriptors(self) -> list[dict]:
        items = []
        for provider in self._providers:
            try:
                items.append(provider.descriptor())
            except Exception:
                items.append({
                    "id": getattr(provider, "id", "unknown"),
                    "name": getattr(provider, "name", "在线媒体源"),
                    "available": False,
                    "unavailable_reason": "该下载源组件不可用，仍可直接上传本地音视频制作。",
                    "auth": {"kind": "none"},
                })
        return items

    def any_available(self) -> bool:
        return any(item.get("available") for item in self.descriptors())

    def _select_for_text(self, text: str) -> MediaSourceProvider:
        matched_unavailable = None
        for provider in self._providers:
            if provider.matches(text):
                if hasattr(provider, "validate_link"):
                    provider.validate_link(text)
                if provider.is_available():
                    return provider
                matched_unavailable = matched_unavailable or provider
        if matched_unavailable is not None:
            reason = matched_unavailable.descriptor().get("unavailable_reason") or f"{matched_unavailable.name} 当前不可用"
            raise SourceProviderError(f"{reason}；可上传本地音视频或替换可用下载源。")
        if len(self._providers) == 1 and hasattr(self._providers[0], "validate_link"):
            # Let the sole configured provider report its domain-specific input validation error.
            self._providers[0].validate_link(text)
        raise ValueError("未找到受支持的在线视频链接")

    def resolve(self, text: str) -> dict:
        provider = self._select_for_text(text)
        result = provider.resolve(text)
        result.setdefault("provider", provider.id)
        result.setdefault("provider_name", provider.name)
        return result

    def prepare(self, text: str, provider_id: str | None = None) -> tuple[str, SourceSession]:
        provider = self.get(provider_id) if provider_id else self._select_for_text(text)
        if provider is None:
            raise ValueError("未知的媒体下载源")
        if not provider.is_available():
            reason = provider.descriptor().get("unavailable_reason") or f"{provider.name} 当前不可用"
            raise SourceProviderError(f"{reason}；可上传本地音视频或替换可用下载源。")
        session = provider.open_session(text)
        label = getattr(session, "label", "") or text.strip()[:80]
        return label, session

    def auth_provider(self, provider_id: str | None = None):
        if provider_id:
            provider = self.get(provider_id)
            if provider is None:
                raise KeyError(provider_id)
            return provider
        return next(
            (p for p in self._providers if getattr(p, "supports_auth", False)),
            self.get(),
        )

    def account_status(self, provider_id: str | None = None) -> dict:
        provider = self.auth_provider(provider_id)
        if provider is None or not getattr(provider, "supports_auth", False):
            return {"available": False, "authenticated": False}
        if not provider.is_available():
            return {
                "provider": provider.id,
                "available": False,
                "authenticated": False,
                "reason": provider.descriptor().get("unavailable_reason"),
            }
        try:
            status = provider.account_status()
            return {"provider": provider.id, "available": True, **status}
        except SourceProviderError as error:
            return {"provider": provider.id, "available": False, "authenticated": False, "reason": str(error)}

    def start_login(self, provider_id: str | None = None) -> dict:
        provider = self.auth_provider(provider_id)
        if provider is None or not getattr(provider, "supports_auth", False):
            raise ValueError("该媒体下载源不需要账号登录")
        if not provider.is_available():
            raise SourceProviderError(provider.descriptor().get("unavailable_reason") or "下载源组件不可用")
        return provider.start_login()

    def poll_login(self, identifier: str, provider_id: str | None = None) -> dict:
        provider = self.auth_provider(provider_id)
        if provider is None or not getattr(provider, "supports_auth", False):
            raise ValueError("该媒体下载源不需要账号登录")
        if not provider.is_available():
            raise SourceProviderError(provider.descriptor().get("unavailable_reason") or "下载源组件不可用")
        return provider.poll_login(identifier)

    def logout(self, provider_id: str | None = None) -> dict:
        provider = self.auth_provider(provider_id)
        if provider is None or not getattr(provider, "supports_auth", False):
            return {"authenticated": False}
        if not provider.is_available():
            return {"authenticated": False}
        return provider.logout()

    def close(self) -> None:
        for provider in self._providers:
            try:
                provider.close()
            except Exception:
                pass
# endregion
