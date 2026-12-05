"""Song harmony analysis, correction preview, and report export endpoints."""
import mimetypes

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response

from ..core.store import Conflict
from ..harmony.analyzer import validate_analysis
from ..harmony.report import analysis_bundle, build_report
from .context import AppContext, get_ctx
from .schemas import HarmonyAnalyzeInput, HarmonySaveInput, HarmonySelectInput

router = APIRouter()


@router.get("/api/assets/{identifier}/harmony")
def harmony(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.harmony(identifier)


@router.post("/api/assets/{identifier}/harmony/analyze", status_code=202)
def analyze_harmony(identifier: str, value: HarmonyAnalyzeInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.analyze_harmony(identifier, value.source, value.model, value.meter_sections)


@router.put("/api/assets/{identifier}/harmony")
def save_harmony(identifier: str, value: HarmonySaveInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.save_harmony(identifier, value.revision, value.analysis)


@router.post("/api/assets/{identifier}/harmony/structure/preview")
def preview_structure(identifier: str, value: HarmonySaveInput, ctx: AppContext = Depends(get_ctx)):
    snapshot = ctx.studio.harmony(identifier)
    if snapshot["revision"] != value.revision or snapshot["source_changed"]:
        raise Conflict("歌曲版本或音源已变化，请重新载入")
    if set(value.analysis) != {"structure_correction"} or not snapshot["analysis"]:
        raise ValueError("预览只接收节拍校正层")
    original = {k: v for k, v in snapshot["analysis"].items() if k != "source"}
    corrected = validate_analysis({**original, **value.analysis})
    return corrected["structure_correction"]


@router.put("/api/assets/{identifier}/harmony/select")
def select_harmony(identifier: str, value: HarmonySelectInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.select_harmony(identifier, value.revision, value.model)


@router.api_route("/api/assets/{identifier}/harmony/audio", methods=["GET", "HEAD"])
def harmony_audio(identifier: str, revision: str | None = None, ctx: AppContext = Depends(get_ctx)):
    path = ctx.studio.harmony_audio(identifier, revision)
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@router.get("/api/assets/{identifier}/analysis/download")
def download_analysis(identifier: str, revision: str, ctx: AppContext = Depends(get_ctx)):
    with ctx.studio.lock:
        asset, project, _, record, current = ctx.studio.harmony_context(identifier)
        if revision != current or ctx.studio.asset_busy(identifier):
            raise Conflict("歌曲正在处理或版本已更新，请重新载入后导出")
        if not record:
            raise ValueError("请先完成歌曲和声分析")
        snapshot = ctx.studio.harmony(identifier)
        if snapshot["source_changed"]:
            raise Conflict("分析音轨已经改变，请重新分析后导出")
        if project and project.get("singer_identity"):
            identity_binding = project["singer_identity"].get("binding", {})
            vocals = ctx.studio.harmony_auxiliary_path(asset, project, "vocals")
            if (
                identity_binding.get("cues_sha256") != ctx.studio.identity_cue_digest(project)
                or identity_binding.get("vocals_sha256") != ctx.studio.source_fingerprint(vocals)
            ):
                raise Conflict("身份分析的音轨或歌词时段已经改变，请重新匹配后导出")
        report = build_report(asset["title"], revision, record["binding"], snapshot, project)
    return Response(
        analysis_bundle(report),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="song-analysis.zip"'},
    )
