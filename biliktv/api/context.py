"""Shared application state injected into FastAPI routers."""
from dataclasses import dataclass, field
import threading

from fastapi import Request

from ..core.events import EventBus
from ..core.models import ModelDownloads
from ..core.studio import Studio
from ..media.sources import SourceRegistry
from ..room.casting import CastController
from ..room.output import OutputSessions
from ..room.party import PartyQueue


@dataclass
class AppContext:
    studio: Studio
    events: EventBus
    token: str
    sources: SourceRegistry
    caster: CastController
    outputs: OutputSessions
    party: PartyQueue
    model_downloads: ModelDownloads
    public_url: str | None = None
    cast_url: str | None = None
    tickets: dict[str, dict] = field(default_factory=dict)
    trusted_cast: dict[str, str] | None = None
    cast_lock: threading.Lock = field(default_factory=threading.Lock)
    ticket_lock: threading.Lock = field(default_factory=threading.Lock)


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx
