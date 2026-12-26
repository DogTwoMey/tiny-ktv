"""Settings, model preparation, media source provider auth, online lyrics config, and maintenance endpoints."""
import hmac
import sys
from shutil import which
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from .. import __version__
from ..core import config as runtime_config
from ..core.models import DownloadBusy, operation_status, requested_models
from ..core.preferences import Preferences
from ..core.system import check_windows_update, clean_files, diagnostic_report, restore_files, storage_snapshot
from ..lyrics import lyrics_api
from ..lyrics.subtitles import font_catalog
from .context import AppContext, get_ctx
from .schemas import CleanupInput, HyperSyncConsent, LyricsConfigInput, SearchInput

router = APIRouter()
WINDOWS_VERSION = __version__ if sys.platform == "win32" and runtime_config.PACKAGED else None


# region Worker & runtime system
@router.get("/api/health")
def health():
    return {"status": "ok"}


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
def network(request: Request, ctx: AppContext = Depends(get_ctx)):
    local = request.client.host in ("127.0.0.1", "::1")
    return {
        "lan": bool(ctx.public_url),
        "lan_on_start": (ctx.studio.root / "lan.enabled").is_file(),
        "local": local,
        "windows_version": WINDOWS_VERSION if local else None,
        "public_url": ctx.public_url,
        "connect_url": ctx.public_url + "/#token=" + ctx.token if ctx.public_url else None,
    }


@router.put("/api/network/startup")
def set_startup(request: Request, enabled: bool = Body(strict=True), ctx: AppContext = Depends(get_ctx)):
    if request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "请在本机调整启动模式")
    flag = ctx.studio.root / "lan.enabled"
    if enabled:
        flag.touch()
    else:
        flag.unlink(missing_ok=True)
    return {"lan_on_start": flag.is_file()}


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


@router.post("/api/maintenance/check-update")
def check_update(request: Request):
    if request.client.host not in ("127.0.0.1", "::1") or not WINDOWS_VERSION:
        raise HTTPException(403, "请在 Windows 主机的工作室内检查更新")
    try:
        return check_windows_update(WINDOWS_VERSION)
    except (OSError, ValueError):
        raise HTTPException(502, "暂时无法读取 GitHub 正式版信息，请检查网络或稍后再试。") from None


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
# endregion


# region Models & capabilities
@router.get("/api/capabilities")
def capabilities(
    ctx: AppContext = Depends(get_ctx),
    check: Literal["align", "align-words", "gender", "voices", "references", "retry"] | None = None,
    target: str = "",
):
    dependencies = ctx.studio.ai_dependencies()
    snapshot = ctx.model_downloads.snapshot()
    if check:
        if not target:
            raise ValueError("缺少工程或任务标识")
        snapshot["requested_operations"] = requested_models(ctx.studio, check, target)
    try:
        media_ready = which(runtime_config.ffmpeg_path()) is not None
    except (ImportError, OSError, RuntimeError):
        media_ready = False
    return {
        **snapshot,
        "operations": operation_status(snapshot["models"], dependencies, media_ready),
        "sources": ctx.sources.descriptors(),
        "compute_policy": "gpu_first",
        "packaged": runtime_config.PACKAGED,
        "dependencies": dependencies,
        "online_lyrics": lyrics_api.is_configured(),
        "output": {"stage": True, "obs_browser": True, "dlna": bool(ctx.cast_url)},
        "export": ["video", "audio", "stems", "project"],
    }


@router.post("/api/models/hypersync/consent")
def hypersync_consent(value: HyperSyncConsent, ctx: AppContext = Depends(get_ctx)):
    return ctx.model_downloads.set_hypersync_consent(value.noncommercial, value.revision)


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
# endregion


# region Source provider authentication & online lyrics
@router.get("/api/providers")
def list_providers(ctx: AppContext = Depends(get_ctx)):
    return {"providers": ctx.sources.descriptors()}


@router.get("/api/providers/{provider_id}/account")
def provider_account_status(provider_id: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.account_status(provider_id)


@router.post("/api/providers/{provider_id}/account/qr")
def provider_account_qr(provider_id: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.start_login(provider_id)


@router.get("/api/providers/{provider_id}/account/qr/{identifier}")
def provider_account_poll(provider_id: str, identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.poll_login(identifier, provider_id)


@router.delete("/api/providers/{provider_id}/account")
def provider_logout(provider_id: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.logout(provider_id)


@router.get("/api/account")
def account_status(provider: str | None = None, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.account_status(provider)


@router.post("/api/account/qr")
def account_qr(provider: str | None = None, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.start_login(provider)


@router.get("/api/account/qr/{identifier}")
def account_poll(identifier: str, provider: str | None = None, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.poll_login(identifier, provider)


@router.delete("/api/account")
def logout(provider: str | None = None, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.logout(provider)


@router.get("/api/lyrics/config")
def get_lyrics_config(include_presets: bool = False):
    config = lyrics_api.redacted_config()
    if include_presets:
        config["presets"] = lyrics_api.PROVIDERS
    return config


@router.put("/api/lyrics/config")
def save_lyrics_config(value: LyricsConfigInput, ctx: AppContext = Depends(get_ctx)):
    saved = lyrics_api.update_config(value.provider, value.search_provider, value.providers)
    ctx.events.publish("state")
    return saved


@router.post("/api/lyrics/search")
def search_lyrics(value: SearchInput):
    found = lyrics_api.search_reference(
        lyrics_api.load_config(), value.song, value.artist, version=value.version, duration=value.duration,
    )
    return {**found, "candidates": found["candidates"][:5]}
# endregion
