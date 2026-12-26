"""Workspace, job queue, media upload, and lyric project endpoints."""
import asyncio
import mimetypes
from pathlib import Path
import tempfile
import time
from typing import Literal
from urllib.parse import unquote
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from ..core.config import PACKAGED
from ..core.store import Conflict
from ..core.preferences import JobRequest
from ..lyrics.lyrics_api import is_configured as online_lyrics_configured
from ..lyrics.subtitles import export_text, write_ass
from ..media.sources import LocalSource
from . import app as app_module
from .context import AppContext, get_ctx
from .schemas import AlignInput, LyricsInput, PathInput, SingerInput, TextInput, UploadInput, WordTimingInput

MEDIA_SUFFIXES = {
    ".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".m4v", ".m4s",
    ".wav", ".flac", ".mp3", ".m4a", ".ogg", ".opus", ".aac",
}

router = APIRouter()


@router.get("/api/state")
def state(ctx: AppContext = Depends(get_ctx)):
    result = ctx.studio.state()
    result["queue"] = ctx.party.snapshot()
    sources = ctx.sources.descriptors()
    result["capabilities"] = {
        "sources": sources,
        "bilibili": any(item.get("available") for item in sources),
        "dlna": bool(ctx.cast_url),
        "lan": bool(ctx.public_url),
        "online_lyrics": online_lyrics_configured(),
        "ai": ctx.studio.ai_dependencies(),
        "output": True,
        "production": True,
        "packaged": PACKAGED,
    }
    return result


@router.get("/api/events")
async def events(ctx: AppContext = Depends(get_ctx)):
    return StreamingResponse(
        ctx.events.stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/api/examples", status_code=202)
def example(ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.create_example()


@router.post("/api/resolve")
def resolve(value: TextInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.sources.resolve(value.text)


async def _receive_upload(request: Request, ctx: AppContext, *, project: bool = False) -> dict:
    filename = Path(unquote(request.headers.get("x-filename", "video.mp4")).replace("\\", "/")).name
    if Path(filename).suffix.lower() not in ({".zip"} if project else MEDIA_SUFFIXES) or len(filename) > 240:
        raise ValueError("请选择 ZIP 工程包" if project else "请选择支持的音视频文件")
    identifier = uuid.uuid4().hex
    target = ctx.studio.uploads / (identifier + Path(filename).suffix.lower())
    part = target.with_suffix(".part")
    size = 0
    registered = False
    try:
        with part.open("xb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > app_module.MAX_UPLOAD:
                    raise HTTPException(413, "单个文件最多 8 GB")
                handle.write(chunk)
        if not size:
            raise ValueError("上传文件为空")
        part.rename(target)
        ctx.studio.put(
            "upload",
            {
                "id": identifier,
                "path": str(target),
                "title": Path(filename).stem,
                "created_at": time.time(),
                "kind": "project" if project else "media",
            },
        )
        registered = True
        result = {"id": identifier, "title": Path(filename).stem}
        if not project:
            metadata = await asyncio.to_thread(LocalSource.resolve, target, title=result["title"])
            result.update(song=metadata["song"], artist=metadata["artist"])
        return result
    finally:
        part.unlink(missing_ok=True)
        if not registered:
            target.unlink(missing_ok=True)


@router.post("/api/uploads", status_code=201)
async def upload(request: Request, ctx: AppContext = Depends(get_ctx)):
    return await _receive_upload(request, ctx)


@router.post("/api/uploads/project", status_code=201)
async def upload_project(request: Request, ctx: AppContext = Depends(get_ctx)):
    return await _receive_upload(request, ctx, project=True)


@router.post("/api/assets/import-upload", status_code=202)
def import_uploaded(value: UploadInput, ctx: AppContext = Depends(get_ctx)):
    upload_rec = ctx.studio.get("upload", value.upload_id)
    if upload_rec.get("kind") != "project":
        raise ValueError("请选择已上传的工程包")
    return ctx.studio.import_asset(upload_rec["path"])


@router.post("/api/assets/import", status_code=202)
def import_asset(value: PathInput, request: Request, ctx: AppContext = Depends(get_ctx)):
    if request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "主机路径导入只能在处理主机上操作；远程设备请直接上传文件")
    return ctx.studio.import_asset(value.path)


@router.delete("/api/assets/{identifier}", status_code=204)
def delete_asset(identifier: str, ctx: AppContext = Depends(get_ctx)):
    ctx.studio.delete_asset(identifier)


@router.post("/api/assets/{identifier}/exports/delete")
def delete_exports(identifier: str, identifiers: list[str], ctx: AppContext = Depends(get_ctx)):
    with ctx.studio.lock:
        selected = set(identifiers)
        for entry in ctx.party.snapshot()["entries"]:
            if entry["status"] in ("current", "preparing", "queued", "pending") and (
                entry["asset_id"] in selected or entry.get("prepared_asset_id") in selected
            ):
                raise Conflict("所选成品正在欢唱队列中，请先从队列移除")
        return {"failed": ctx.studio.delete_exports(identifier, identifiers)}


@router.post("/api/jobs", status_code=202)
def generate(value: JobRequest, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.generate(value)


@router.post("/api/jobs/{identifier}/cancel")
def cancel(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.cancel(identifier)


@router.post("/api/jobs/{identifier}/retry", status_code=202)
def retry(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.retry(identifier)


@router.post("/api/assets/{identifier}/workspace")
def open_workspace(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.open_workspace(identifier)


@router.get("/api/assets/{identifier}/project")
def get_project(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.project(identifier)


@router.put("/api/assets/{identifier}/edits")
def edit_project(identifier: str, value: dict, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.edit_project(identifier, value)


@router.put("/api/assets/{identifier}/project")
def save_project_route(identifier: str, value: dict, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.save(identifier, value)


@router.post("/api/assets/{identifier}/lyrics")
def import_lyrics(identifier: str, value: LyricsInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.import_lyrics(identifier, value.text, value.reference, value.trust_master,
                                    format=value.format, revision=value.revision)


@router.post("/api/assets/{identifier}/word-timing")
async def word_timing(identifier: str, value: WordTimingInput, ctx: AppContext = Depends(get_ctx)):
    future = await asyncio.to_thread(ctx.studio.suggest_word_timing, identifier, value.index, value.revision)
    return await asyncio.wrap_future(future)


@router.post("/api/assets/{identifier}/align", status_code=202)
def align(identifier: str, value: AlignInput | None = None, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.align(identifier, value.model_dump(exclude_none=True, exclude_unset=True) if value else None)


@router.post("/api/assets/{identifier}/video-lyrics", status_code=202)
def video_lyrics(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.video_lyrics(identifier)


@router.post("/api/assets/{identifier}/singers", status_code=202)
def singers(identifier: str, value: SingerInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.identify_singers(identifier, value.mode)


@router.post("/api/assets/{identifier}/export", status_code=202)
def export(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.export(identifier)


@router.get("/api/assets/{identifier}/waveform")
def waveform(
    identifier: str,
    bins: int = 800,
    source: Literal["review", "harmony"] = "review",
    revision: str | None = None,
    ctx: AppContext = Depends(get_ctx),
):
    return ctx.studio.waveform(identifier, bins, source, revision)


@router.api_route("/api/assets/{identifier}/media", methods=["GET", "HEAD"])
def media(identifier: str, ctx: AppContext = Depends(get_ctx)):
    path = ctx.studio.media(identifier)
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@router.api_route("/api/assets/{identifier}/audio", methods=["GET", "HEAD"])
def audio(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return FileResponse(ctx.studio.media(identifier, audio=True), media_type="audio/wav")


@router.get("/api/assets/{identifier}/download")
def download(identifier: str, ctx: AppContext = Depends(get_ctx)):
    path = ctx.studio.media(identifier)
    return FileResponse(path, filename=path.name)


@router.get("/api/assets/{identifier}/subtitles")
def subtitles(identifier: str, format: str = "srt", ctx: AppContext = Depends(get_ctx)):
    project = ctx.studio.project(identifier)
    if format not in ("srt", "lrc", "ass"):
        raise ValueError("字幕格式必须是 SRT、LRC 或 ASS")
    project.pop("revision", None)
    project.pop("source_fingerprint", None)
    with tempfile.TemporaryDirectory(dir=ctx.studio.root) as folder:
        path = Path(folder) / ("lyrics." + format)
        (write_ass if format == "ass" else export_text)(project, path)
        return Response(
            path.read_bytes(),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="lyrics.{format}"'},
        )
