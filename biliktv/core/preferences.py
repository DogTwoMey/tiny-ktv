"""Validated local preferences and creation job request schemas."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

LanguageCode = Literal["auto", "zh", "ja", "en", "ko", "fr", "es", "de", "ru", "it", "pt", "th"]
WhisperModelId = Literal["turbo", "small", "large-v3"]


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    theme: Literal["dark", "light", "system"] = "light"
    default_mode: Literal["all", "none", "male", "female"] = "all"
    default_key: int = Field(default=0, ge=-12, le=12)
    lyrics_source: Literal["online", "transcribe", "import", "video", "none"] = "transcribe"
    language: LanguageCode = "auto"
    model: WhisperModelId = "turbo"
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
    lyrics_source: Literal["online", "transcribe", "import", "video", "none"] = "transcribe"
    lyrics_song: str = Field(default="", max_length=200)
    lyrics_artist: str = Field(default="", max_length=100)
    lyrics_text: str = Field(default="", max_length=100000)
    lyrics_format: Literal["txt", "lrc"] | None = None
    language: LanguageCode = "auto"
    model: WhisperModelId = "turbo"
    singer_mode: Literal["off", "gender", "voices"] = "gender"

    @model_validator(mode="after")
    def check_lyric_length(self):
        if self.lyrics_format != "lrc" and len(self.lyrics_text) > 10000:
            raise ValueError("纯文本歌词最多 10000 字")
        return self
