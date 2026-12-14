"""Pluggable remote media source provider seam, registry, and local file source."""
from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Protocol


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


# Suggest editable song and singer names from public video title and description text.
def lyric_query(title: str, description: str = "") -> dict[str, str]:
    def field(labels: str) -> str:
        match = re.search(rf"(?im)^\s*(?:{labels})\s*[:：]\s*([^\r\n]+)", description)
        return match.group(1).strip().strip("《》「」『』 ") if match else ""

    song = field(r"歌名|曲名|歌曲名称|歌曲|song|title")
    artist = field(r"演唱|歌手|主唱|原唱|vocals?|artist")
    if not song:
        song = re.sub(r"^(?:[【\[][^】\]]+[】\]]\s*)+", "", title).strip()
        song = re.split(r"\s*[【\[（(]", song, maxsplit=1)[0].strip() or title.strip()
    if not artist:
        match = re.match(r"^\s*[【\[](.+?)(?:原创|翻唱|演唱|cover)[】\]]", title, re.I)
        artist = match.group(1).strip() if match else ""
    return {"song": song[:200], "artist": artist[:100]}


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
            return {"title": self.path.stem, "video": video, "audio": self.path}
        return {"title": self.path.stem, "video": self.path, "audio": self.path}

    def close(self) -> None:
        pass

    @staticmethod
    def resolve(path: Path) -> dict:
        return {"provider": "local", "provider_name": "本地媒体", "title": path.stem, "pages": [{"page": 1, "part": path.stem}]}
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
