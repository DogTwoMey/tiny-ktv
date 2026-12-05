"""Settings, model preparation, account QR login, online lyrics config, and maintenance endpoints."""
import base64
import hmac
import io
from shutil import which
import time
from urllib.parse import urlsplit
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from ..core import config as runtime_config
from ..core.models import DownloadBusy, operation_status
from ..core.preferences import Preferences
from ..core.system import clean_files, diagnostic_report, restore_files, storage_snapshot
from ..lyrics import lyrics_api
from ..lyrics.subtitles import font_catalog
from .context import AppContext, get_ctx
from .schemas import CleanupInput, LyricsConfigInput, SearchInput

router = APIRouter()


@router.get("/worker-proof")
def worker_proof(request: Request, challenge: str = "", ctx: AppContext = Depends(get_ctx)):
    if (
        request.client.host not in ("127.0.0.1", "::1")
        or not 16 <= len(challenge) <= 128
        or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in challenge)
    ):
        raise HTTPException(404, "资源不存在")
    proof = hmac.digest(ctx.token.encode("utf-8"), ("BiliKTV-worker:" + challenge).encode("ascii"), "sha256").hex()
    return JSONResponse({"proof": proof}, headers={"Cache-Control": "no-store"})


@router.put("/api/settings")
def save_preferences(value: Preferences, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.settings(value.model_dump())


@router.get("/api/network")
def network(ctx: AppContext = Depends(get_ctx)):
    return {
        "lan": bool(ctx.public_url),
        "public_url": ctx.public_url,
        "connect_url": ctx.public_url + "/#token=" + ctx.token if ctx.public_url else None,
    }


@router.post("/api/shutdown", status_code=202)
def shutdown(request: Request, background: BackgroundTasks):
    callback = getattr(request.app.state, "shutdown_callback", None)
    if not callable(callback):
        raise HTTPException(503, "此工作台由外部服务托管，请通过启动它的程序停止服务")
    background.add_task(callback)
    return {"status": "shutting_down"}


@router.get("/api/diagnostics")
def diagnostics(ctx: AppContext = Depends(get_ctx)):
    return diagnostic_report(ctx.studio, ctx.outputs)


@router.get("/api/maintenance/storage")
def storage(ctx: AppContext = Depends(get_ctx)):
    with ctx.studio.lock:
        return storage_snapshot(ctx.studio)


@router.post("/api/maintenance/cleanup")
def cleanup(value: CleanupInput, ctx: AppContext = Depends(get_ctx)):
    return clean_files(ctx.studio, value.revision, value.paths)


@router.post("/api/maintenance/restore/{identifier}")
def restore_cleanup(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return restore_files(ctx.studio, identifier)


@router.get("/api/capabilities")
def capabilities(ctx: AppContext = Depends(get_ctx)):
    dependencies = ctx.studio.ai_dependencies()
    snapshot = ctx.model_downloads.snapshot()
    try:
        media_ready = which(runtime_config.ffmpeg_path()) is not None
    except (ImportError, OSError, RuntimeError):
        media_ready = False
    return {
        **snapshot,
        "operations": operation_status(snapshot["models"], dependencies, media_ready),
        "compute_policy": "gpu_first",
        "packaged": runtime_config.PACKAGED,
        "dependencies": dependencies,
        "online_lyrics": lyrics_api.is_configured(),
        "output": {"stage": True, "obs_browser": True, "dlna": bool(ctx.cast_url)},
        "export": ["video", "audio", "stems", "project"],
    }


@router.post("/api/models/{identifier}/download", status_code=202)
def download_model(identifier: str, ctx: AppContext = Depends(get_ctx)):
    try:
        return ctx.model_downloads.start(identifier)
    except DownloadBusy as error:
        raise HTTPException(409, str(error)) from None


@router.delete("/api/models/{identifier}/download")
def cancel_model(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.model_downloads.cancel(identifier)


@router.get("/api/fonts")
def fonts():
    return {"families": sorted(font_catalog())}


@router.api_route("/api/fonts/{family}", methods=["GET", "HEAD"])
def font_file(family: str):
    path = font_catalog().get(family)
    if path is None:
        raise KeyError(family)
    return FileResponse(path)


@router.get("/api/account")
def account_status(ctx: AppContext = Depends(get_ctx)):
    return ctx.account.call("session")


@router.post("/api/account/qr")
def account_qr(ctx: AppContext = Depends(get_ctx)):
    import qrcode

    with ctx.qr_lock:
        result = ctx.account.call("login")
        ctx.qr_id = uuid.uuid4().hex
        ctx.qr_created = time.monotonic()
        buffer = io.BytesIO()
        qrcode.make(result["qr"]).save(buffer, format="PNG")
        return {
            "id": ctx.qr_id,
            "image": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
        }


@router.get("/api/account/qr/{identifier}")
def account_poll(identifier: str, ctx: AppContext = Depends(get_ctx)):
    with ctx.qr_lock:
        if identifier != ctx.qr_id or time.monotonic() - ctx.qr_created > 180:
            return {"authenticated": False, "code": 86038}
        return ctx.account.call("poll")


@router.delete("/api/account")
def logout(ctx: AppContext = Depends(get_ctx)):
    with ctx.qr_lock:
        ctx.qr_id = None
        return ctx.account.call("logout")


def _redacted_lyrics_config() -> dict:
    config = lyrics_api.load_config()
    for provider in config["providers"].values():
        provider["configured"] = bool(provider.get("api-token"))
        provider["api-token"] = ""
    return config


@router.get("/api/lyrics/config")
def get_lyrics_config():
    return _redacted_lyrics_config()


@router.put("/api/lyrics/config")
def save_lyrics_config(value: LyricsConfigInput, ctx: AppContext = Depends(get_ctx)):
    current = lyrics_api.load_config()
    current.update(provider=value.provider, search_provider=value.search_provider)
    for name, patch in value.providers.items():
        target = current["providers"][name]
        if patch.endpoint and urlsplit(patch.endpoint).netloc != urlsplit(target["endpoint"]).netloc:
            target["api-token"] = ""
        if patch.model:
            target["model"] = patch.model
        if patch.endpoint:
            target["endpoint"] = patch.endpoint
        if patch.api_token:
            target["api-token"] = patch.api_token
        if patch.clear_token:
            target["api-token"] = ""
    lyrics_api.save_config(current)
    ctx.events.publish("state")
    return _redacted_lyrics_config()


@router.post("/api/lyrics/search")
def search_lyrics(value: SearchInput):
    return lyrics_api.search_reference(lyrics_api.load_config(), value.song, value.artist, version=value.version)
