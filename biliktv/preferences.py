"""Validated local defaults shared by every client of a media worker."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    theme: Literal["dark", "light", "system"] = "light"
    default_mode: Literal["all", "none", "male", "female"] = "all"
    default_key: int = Field(default=0, ge=-12, le=12)
    lyrics_source: Literal["online", "transcribe", "import", "none"] = "online"
    language: Literal["auto", "zh", "ja", "en", "ko", "fr", "es", "de", "ru", "it", "pt", "th"] = "auto"
    model: Literal["turbo", "small", "large-v3"] = "turbo"
    singer_mode: Literal["off", "gender", "voices"] = "gender"
    lyric_font_size: int = Field(default=48, ge=24, le=80)
    lyric_color: str = Field(default="#8FB6C6", pattern=r"^#[0-9a-fA-F]{6}$")
    lyric_offset: float = Field(default=0, ge=-10, le=10)
    show_next_line: bool = True
    auto_play_next: bool = True


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    link: str = Field(default="", max_length=16384)
    resolved_title: str | None = Field(default=None, max_length=200)
    upload_id: str | None = Field(default=None, min_length=1, max_length=128)
    page: int = Field(default=1, ge=1, le=10000)
    mode: Literal["all", "none", "male", "female"] = "all"
    key: int = Field(default=0, ge=-12, le=12)
    separation_quality: Literal["standard", "quality"] = "standard"
    separation_model: Literal["vocal", "gender"] | None = None
    lyrics_source: Literal["online", "transcribe", "import", "none"] = "online"
    lyrics_song: str = Field(default="", max_length=200)
    lyrics_artist: str = Field(default="", max_length=100)
    lyrics_text: str = Field(default="", max_length=10000)
    lyrics_format: Literal["txt", "lrc"] | None = None
    language: Literal["auto", "zh", "ja", "en", "ko", "fr", "es", "de", "ru", "it", "pt", "th"] = "auto"
    model: Literal["turbo", "small", "large-v3"] = "turbo"
    singer_mode: Literal["off", "gender", "voices"] = "gender"
