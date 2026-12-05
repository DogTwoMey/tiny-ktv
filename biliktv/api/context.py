"""Shared application state injected into FastAPI routers."""
from dataclasses import dataclass, field
import threading

from fastapi import Request

from ..core.config import Bridge
from ..core.events import EventBus
from ..core.models import ModelDownloads
from ..core.studio import Studio
from ..room.casting import CastController
from ..room.output import OutputSessions
from ..room.party import PartyQueue


@dataclass
class AppContext:
    studio: Studio
    events: EventBus
    token: str
    account: Bridge
    caster: CastController
    outputs: OutputSessions
    party: PartyQueue
    model_downloads: ModelDownloads
    public_url: str | None = None
    cast_url: str | None = None
    tickets: dict[str, dict] = field(default_factory=dict)
    ticket_lock: threading.Lock = field(default_factory=threading.Lock)
    qr_lock: threading.Lock = field(default_factory=threading.Lock)
    qr_id: str | None = None
    qr_created: float = 0.0


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx
