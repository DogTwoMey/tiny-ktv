"""Strict Pydantic request schemas for HTTP endpoints."""
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HarmonyModelName = Literal["spectral", "chordmini-btc", "chordmini-chordnet", "chordformer", "crema", "structured"]
LyricProviderName = Literal["Qwen", "OpenAI", "Gemini", "DeepSeek", "Grok"]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TextInput(StrictInput):
    text: str = Field(min_length=1, max_length=16384)


class LyricsInput(StrictInput):
    text: str = Field(min_length=1, max_length=100000)
    format: Literal["txt", "lrc"] = "txt"
    revision: str | None = Field(default=None, min_length=1, max_length=128)
    reference: dict | None = None
    trust_master: bool = False

    @model_validator(mode="after")
    def check_plain_length(self):
        if self.format == "txt" and len(self.text) > 10000:
            raise ValueError("纯文本歌词最多 10000 字")
        return self


class UploadInput(StrictInput):
    upload_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class PathInput(StrictInput):
    path: str = Field(min_length=1, max_length=4096)


class HyperSyncConsent(StrictInput):
    noncommercial: bool
    revision: str = Field(min_length=1, max_length=96)


class SearchInput(StrictInput):
    song: str = Field(min_length=1, max_length=200)
    artist: str = Field(default="", max_length=100)
    version: str = Field(default="", max_length=120)
    duration: float = Field(default=0, ge=0, le=86400)

    @model_validator(mode="after")
    def non_blank_song(self):
        if not self.song.strip() or len(self.song) + len(self.artist) > 300:
            raise ValueError("请填写歌名，歌名与歌手合计不超过 300 字")
        return self


class CastTrust(StrictInput):
    device_id: str = Field(min_length=1, max_length=128)
    address: str = Field(min_length=7, max_length=15)


class CastInput(StrictInput):
    device_id: str = Field(min_length=1, max_length=128)
    asset_id: str = Field(min_length=1, max_length=128)


class ControlInput(StrictInput):
    device_id: str = Field(min_length=1, max_length=128)
    action: Literal["play", "pause", "stop", "state"]
    manual_stop: bool = False


class PlaybackInput(StrictInput):
    time: float = Field(default=0, ge=0, le=86400, allow_inf_nan=False)
    playing: bool = False
    rate: float = Field(default=1, ge=0.5, le=2, allow_inf_nan=False)
    asset_id: str | None = Field(default=None, min_length=1, max_length=128)


class OutputInput(PlaybackInput):
    asset_id: str = Field(min_length=1, max_length=128)
    overlay: bool = False


class ProductionInput(StrictInput):
    revision: str | None = Field(default=None, min_length=1, max_length=128)
    format: Literal["video", "audio", "stems", "project"]
    mix: dict = Field(default_factory=dict)
    burn_subtitles: bool = False
    count_in: dict | None = None


class SeparationInput(StrictInput):
    mode: Literal["all", "male", "female", "harmony"] = "all"
    quality: Literal["standard", "quality"] = "standard"
    model_id: Literal["vocal", "karaoke", "gender"] | None = None
    split_voices: bool = False
    split_harmony: bool = False


class StemInput(StrictInput):
    upload_id: str = Field(min_length=1, max_length=128)
    name: Literal["drums", "bass", "other", "guitar", "keys", "harmony"]


class MixPreviewInput(StrictInput):
    revision: str | None = Field(default=None, min_length=1, max_length=128)
    mix: dict = Field(default_factory=dict)
    start: float = Field(default=0, ge=0, allow_inf_nan=False)


class AlignInput(StrictInput):
    indices: list[Annotated[int, Field(ge=0)]] | None = Field(default=None, min_length=1, max_length=10000)
    role: Literal["lead", "male", "female", "duet"] | None = None
    cached_only: bool = False
    trust_master: bool | None = None
    words_only: bool = False
    revision: str | None = None


class WordTimingInput(StrictInput):
    index: int = Field(ge=0)
    revision: str = Field(min_length=1, max_length=128)


class SingerInput(StrictInput):
    mode: Literal["gender", "voices", "references"] = "gender"


class HarmonyAnalyzeInput(StrictInput):
    source: Literal["auto", "source", "instrumental"] = "auto"
    model: HarmonyModelName = "spectral"
    meter_sections: list[dict] = Field(default_factory=list, max_length=64)


class HarmonySaveInput(StrictInput):
    revision: str = Field(min_length=1, max_length=128)
    analysis: dict


class HarmonySelectInput(StrictInput):
    revision: str = Field(min_length=1, max_length=128)
    model: HarmonyModelName


class CleanupInput(StrictInput):
    revision: str = Field(min_length=64, max_length=64)
    paths: list[str] = Field(min_length=1, max_length=500)


class ProviderPatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)

    model: str = Field(default="", max_length=4096)
    endpoint: str = Field(default="", max_length=4096)
    api_token: str = Field(default="", alias="api-token", max_length=4096)
    clear_token: bool = False
    configured: bool | None = None

    @field_validator("model", "endpoint", "api_token")
    @classmethod
    def no_control_chars(cls, value: str) -> str:
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("歌词服务配置格式无效")
        return value.strip()

    @field_validator("endpoint")
    @classmethod
    def https_endpoint(cls, value: str) -> str:
        if value:
            parts = urlsplit(value)
            if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError("歌词服务地址须为不含凭据、查询参数和片段的 HTTPS 地址")
        return value


class LyricsConfigInput(StrictInput):
    provider: LyricProviderName
    search_provider: LyricProviderName
    providers: dict[LyricProviderName, ProviderPatchInput] = Field(default_factory=dict)
