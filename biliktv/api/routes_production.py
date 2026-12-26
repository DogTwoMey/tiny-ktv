"""Stem mixing, production exports, and vocal practice recording endpoints."""
import mimetypes
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from ..core.store import Conflict
from ..media.production import describe
from ..media.recordings import PracticeRecordings, RecordingInput, RecordingOffset
from .context import AppContext, get_ctx
from .schemas import MixPreviewInput, ProductionInput, SeparationInput, StemInput

router = APIRouter()


@router.get("/api/assets/{identifier}/production")
def production(identifier: str, ctx: AppContext = Depends(get_ctx)):
    project = ctx.studio.project(identifier)
    info = describe(Path(ctx.studio.get("asset", identifier)["path"]), project)
    singers = sorted({cue["singer_id"] for cue in project["cues"] if cue.get("singer_id")})
    return {**info, "revision": project["revision"], "cue_count": len(project["cues"]), "singer_ids": singers,
            "stem_by_singer": project.get("singer_analysis", {}).get("stem_by_singer", {})}


@router.api_route("/api/assets/{identifier}/tracks/{track_id}/audio", methods=["GET", "HEAD"])
def track_audio(identifier: str, track_id: str, ctx: AppContext = Depends(get_ctx)):
    path = ctx.studio.track_audio(identifier, track_id)
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@router.get("/api/assets/{identifier}/tracks/{track_id}/waveform")
def track_waveform(identifier: str, track_id: str, bins: int = 800, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.track_waveform(identifier, track_id, bins)


@router.post("/api/assets/{identifier}/produce", status_code=202)
def produce(identifier: str, value: ProductionInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.produce(identifier, value.model_dump())


@router.post("/api/assets/{identifier}/preview-mix", status_code=202)
def preview_mix(identifier: str, value: MixPreviewInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.preview_mix(identifier, value.mix, value.start, value.revision)


@router.post("/api/assets/{identifier}/separate", status_code=202)
def separate(identifier: str, value: SeparationInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.separate(
        identifier,
        value.mode,
        value.quality,
        value.model_id,
        value.split_voices,
        value.split_harmony,
    )


@router.post("/api/assets/{identifier}/stems", status_code=202)
def attach_stem(identifier: str, value: StemInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.studio.attach_stem(identifier, value.upload_id, value.name)


@router.get("/api/assets/{identifier}/practice-recordings")
def practice_recordings(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return PracticeRecordings(ctx.studio).list(identifier)


@router.api_route("/api/assets/{identifier}/practice-reference/audio", methods=["GET", "HEAD"])
def recording_reference(identifier: str, revision: str, ctx: AppContext = Depends(get_ctx)):
    project, path = PracticeRecordings(ctx.studio).source(identifier)
    if project["revision"] != revision:
        raise Conflict("歌曲版本已变化，请重新载入后回听")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@router.post("/api/assets/{identifier}/practice-recordings", status_code=202)
def attach_practice_recording(identifier: str, value: RecordingInput, ctx: AppContext = Depends(get_ctx)):
    return PracticeRecordings(ctx.studio).attach(identifier, value.model_dump())


@router.put("/api/practice-recordings/{identifier}")
def recording_offset(identifier: str, value: RecordingOffset, ctx: AppContext = Depends(get_ctx)):
    return PracticeRecordings(ctx.studio).set_offset(identifier, value.offset)


@router.post("/api/practice-recordings/{identifier}/pitch", status_code=202)
def recording_pitch(identifier: str, ctx: AppContext = Depends(get_ctx)):
    return PracticeRecordings(ctx.studio).analyze(identifier)
