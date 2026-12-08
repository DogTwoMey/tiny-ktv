"""Song harmony analysis, correction preview, and report export endpoints."""
import mimetypes

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response

from .context import AppContext, get_ctx
from .schemas import HarmonyAnalyzeInput, HarmonySaveInput, HarmonySelectInput

router = APIRouter()


@router.get("/api/assets/{identifier}/harmony")
def harmony(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.harmony_service.snapshot(identifier)


@router.post("/api/assets/{identifier}/harmony/analyze", status_code=202)
def analyze_harmony(identifier: str, value: HarmonyAnalyzeInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.harmony_service.analyze(identifier, value.source, value.model, value.meter_sections)


@router.put("/api/assets/{identifier}/harmony")
def save_harmony(identifier: str, value: HarmonySaveInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.harmony_service.save(identifier, value.revision, value.analysis)


@router.post("/api/assets/{identifier}/harmony/structure/preview")
def preview_structure(identifier: str, value: HarmonySaveInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.harmony_service.preview_structure(identifier, value.revision, value.analysis)


@router.put("/api/assets/{identifier}/harmony/select")
def select_harmony(identifier: str, value: HarmonySelectInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.harmony_service.select(identifier, value.revision, value.model)


@router.api_route("/api/assets/{identifier}/harmony/audio", methods=["GET", "HEAD"])
def harmony_audio(identifier: str, revision: str | None = None, ctx: AppContext = Depends(get_ctx)):
    path = ctx.studio.harmony_service.listening_audio(identifier, revision)
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@router.get("/api/assets/{identifier}/analysis/download")
def download_analysis(identifier: str, revision: str, ctx: AppContext = Depends(get_ctx)):
    return Response(
        ctx.studio.harmony_service.export_bundle(identifier, revision),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="song-analysis.zip"'},
    )
