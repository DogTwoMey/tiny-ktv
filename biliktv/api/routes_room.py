"""Party singing queue, mobile guest jukebox, second-screen output, and DLNA casting endpoints."""
import base64
import io
import mimetypes
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from ..lyrics.subtitles import font_path
from ..room.casting import MAX_QR_UPLOAD, read_cast_qr
from ..room.party import GuestRender, GuestRequest, PartyClock, QueueCommand
from .context import AppContext, get_ctx
from .schemas import CastInput, CastTrust, ControlInput, OutputInput, PlaybackInput, TextInput

router = APIRouter()


# region Party room & guests
@router.get("/api/party/queue")
def singing_queue(ctx: AppContext = Depends(get_ctx)):
    return ctx.party.snapshot()


@router.post("/api/party/queue")
def change_queue(value: QueueCommand, ctx: AppContext = Depends(get_ctx)):
    result = ctx.party.command(value.model_dump())
    ctx.events.publish("queue")
    return result


@router.get("/api/party/sessions")
def party_sessions(ctx: AppContext = Depends(get_ctx)):
    now = time.time()
    return [
        {k: s[k] for k in ("id", "expires", "revoked")}
        for s in ctx.studio.records("party_session")
        if s["expires"] > now and not s["revoked"]
    ]


@router.post("/api/party/clock", status_code=204)
def update_party_clock(value: PartyClock, ctx: AppContext = Depends(get_ctx)):
    ctx.party.update_clock(value.model_dump())


@router.post("/api/party/sessions")
def create_party_session(request: Request, ctx: AppContext = Depends(get_ctx)):
    import qrcode

    session, guest_token = ctx.party.create_session()
    base = ctx.public_url or str(request.base_url).rstrip("/")
    url = base + "/?page=guest#guest=" + guest_token
    buffer = io.BytesIO()
    qrcode.make(url).save(buffer, format="PNG")
    return {
        **session,
        "url": url,
        "qr": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
    }


@router.delete("/api/party/sessions/{identifier}", status_code=204)
def end_party_session(identifier: str, ctx: AppContext = Depends(get_ctx)):
    with ctx.studio.lock:
        session = ctx.studio.get("party_session", identifier)
        session["revoked"] = True
        ctx.studio.put("party_session", session)


@router.get("/api/party/guest/catalog")
def guest_catalog(ctx: AppContext = Depends(get_ctx)):
    return ctx.party.catalog()


@router.get("/api/party/guest/state")
def guest_status(request: Request, ctx: AppContext = Depends(get_ctx)):
    return ctx.party.guest_state(request.headers.get("x-guest-token", ""), request.headers.get("x-guest-id", ""))


@router.post("/api/party/guest/requests")
def guest_request(request: Request, value: GuestRequest, ctx: AppContext = Depends(get_ctx)):
    result = ctx.party.request_song(request.headers.get("x-guest-token", ""), request.headers.get("x-guest-id", ""), value.model_dump())
    ctx.events.publish("queue")
    return result


@router.get("/api/party/guest/jobs")
def guest_jobs(request: Request, ctx: AppContext = Depends(get_ctx)):
    return ctx.party.guest_jobs(request.headers.get("x-guest-token", ""), request.headers.get("x-guest-id", ""))


@router.post("/api/party/guest/prerender", status_code=202)
def guest_prerender(request: Request, value: GuestRender, ctx: AppContext = Depends(get_ctx)):
    return ctx.party.prerender(request.headers.get("x-guest-token", ""), request.headers.get("x-guest-id", ""), value.model_dump())
# endregion


# region Stage output sessions
@router.post("/api/output", status_code=201)
def create_output(value: OutputInput, request: Request, ctx: AppContext = Depends(get_ctx)):
    ticket, expires = ctx.outputs.create(value.asset_id, value.model_dump(exclude={"asset_id", "overlay"}), value.overlay)
    base = ctx.public_url or str(request.base_url).rstrip("/")
    return {
        "ticket": ticket,
        "expires": expires,
        "url": base + "/?output=" + ticket + ("&overlay=1" if value.overlay else ""),
    }


@router.put("/api/output/{ticket}")
def update_output(ticket: str, value: PlaybackInput, ctx: AppContext = Depends(get_ctx)):
    return ctx.outputs.update(ticket, value.model_dump(exclude_none=True))


@router.delete("/api/output/{ticket}")
def revoke_output(ticket: str, ctx: AppContext = Depends(get_ctx)):
    ctx.outputs.revoke(ticket)
    return {"revoked": True}


@router.get("/api/output/{ticket}/state")
def output_state(ticket: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.outputs.snapshot(ticket)


@router.api_route("/api/output/{ticket}/media", methods=["GET", "HEAD"])
def output_media(ticket: str, asset: str | None = None, revision: str | None = None, ctx: AppContext = Depends(get_ctx)):
    session = ctx.outputs.get(ticket)
    if (asset is not None and asset != session["asset_id"]) or (
        revision is not None and revision != ctx.outputs.snapshot(ticket)["media_revision"]
    ):
        raise KeyError(ticket)
    path = ctx.studio.media(session["asset_id"])
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@router.api_route("/api/output/{ticket}/font", methods=["GET", "HEAD"])
def output_font(ticket: str, ctx: AppContext = Depends(get_ctx)):
    session = ctx.outputs.get(ticket)
    project = ctx.studio.project(session["asset_id"])
    return FileResponse(font_path(project["language"], project.get("subtitle_style", {}).get("font_family", "")))
# endregion


# region DLNA & KTV room casting
@router.post("/api/cast/qr")
async def cast_qr(request: Request):
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_QR_UPLOAD:
            raise HTTPException(413, "二维码图片最多 10 MB")
        content.extend(chunk)
    return await run_in_threadpool(read_cast_qr, bytes(content))


@router.post("/api/cast/connect")
def connect_cast(value: TextInput, ctx: AppContext = Depends(get_ctx)):
    if not ctx.cast_url:
        raise ValueError("请在运行 tiny-ktv 的主机上以局域网模式启动服务，再连接包厢")
    return ctx.caster.connect(value.text)


@router.get("/api/cast/devices")
def devices(ctx: AppContext = Depends(get_ctx)):
    if not ctx.cast_url:
        raise ValueError("请在主机以局域网模式启动服务后搜索投屏设备")
    return {"devices": ctx.caster.discover()}


@router.get("/api/cast/trust")
def cast_trust(ctx: AppContext = Depends(get_ctx)):
    return ctx.trusted_cast


@router.put("/api/cast/trust")
def trust_screen(value: CastTrust, ctx: AppContext = Depends(get_ctx)):
    with ctx.cast_lock:
        if not ctx.cast_url or ctx.caster.device_address(value.device_id) != value.address:
            raise ValueError("大屏 IP 与已连接的设备不一致，请重新扫码或发现设备")
        with ctx.ticket_lock:
            if ctx.trusted_cast != value.model_dump():
                ctx.tickets.clear()
                ctx.trusted_cast = value.model_dump()
        return ctx.trusted_cast


@router.delete("/api/cast/trust", status_code=204)
def forget_screen(ctx: AppContext = Depends(get_ctx)):
    with ctx.cast_lock, ctx.ticket_lock:
        ctx.trusted_cast = None
        ctx.tickets.clear()


def _trusted_address(ctx: AppContext, device_id: str) -> str:
    if not ctx.trusted_cast or ctx.trusted_cast["device_id"] != device_id:
        raise HTTPException(403, "请先在投屏面板确认并信任当前大屏 IP")
    return ctx.trusted_cast["address"]


@router.post("/api/cast")
def cast(value: CastInput, ctx: AppContext = Depends(get_ctx)):
    if not ctx.cast_url:
        raise ValueError("投屏需要局域网模式及可被电视访问的主机地址")
    identifier = value.asset_id
    asset = ctx.studio.get("asset", identifier)
    if asset["kind"] != "video":
        raise ValueError("请先导出 KTV 视频，再进行投屏")
    ctx.studio.media(identifier)
    with ctx.cast_lock:
        address = _trusted_address(ctx, value.device_id)
        return _send_video(ctx, value, asset["title"], address)


def _send_video(ctx: AppContext, value: CastInput, title: str, address: str):
    ticket = secrets.token_urlsafe(32)
    now = time.time()
    with ctx.ticket_lock:
        for key in list(ctx.tickets):
            if ctx.tickets[key]["expires"] < now:
                ctx.tickets.pop(key)
        if len(ctx.tickets) >= 100:
            raise ValueError("投屏会话数量已达上限，请稍后再试")
        ctx.tickets[ticket] = {"asset_id": value.asset_id, "device_id": value.device_id, "expires": now + 6 * 3600, "address": address}
    try:
        return ctx.caster.cast(value.device_id, ctx.cast_url + "/api/cast/media/" + ticket, title)
    except Exception:
        with ctx.ticket_lock:
            ctx.tickets.pop(ticket, None)
        raise


@router.post("/api/cast/control")
def control(value: ControlInput, ctx: AppContext = Depends(get_ctx)):
    with ctx.cast_lock:
        _trusted_address(ctx, value.device_id)
        # NOTE: 旧页面切歌前会自动请求 stop，只有手动停止按钮会带上明确标记。
        if value.action == "stop" and not value.manual_stop:
            raise HTTPException(409, "请刷新页面后使用大屏遥控区的停止按钮。")
        result = ctx.caster.control(value.device_id, value.action)
    if value.action == "state":
        with ctx.ticket_lock:
            record = next(
                (item for item in reversed(list(ctx.tickets.values())) if item.get("device_id") == value.device_id and item["expires"] > time.time()),
                None,
            )
            result.update(
                media_requested=bool(record and record.get("media_requested")),
                media_http_status=record.get("media_http_status") if record else None,
                media_client_address=record.get("media_client_address") if record else None,
                asset_id=record.get("asset_id") if record else None,
            )
    return result


@router.api_route("/api/cast/media/{ticket}", methods=["GET", "HEAD"])
def cast_media(ticket: str, request: Request, ctx: AppContext = Depends(get_ctx)):
    with ctx.ticket_lock:
        record = ctx.tickets.get(ticket)
        if not record or record["expires"] < time.time() or record.get("address") != request.client.host:
            raise HTTPException(404, "投屏链接已过期")
    response = FileResponse(ctx.studio.media(record["asset_id"]), media_type="video/mp4")
    response.headers["transferMode.dlna.org"] = "Streaming"
    response.headers["contentFeatures.dlna.org"] = "DLNA.ORG_OP=01;DLNA.ORG_CI=0"
    return response
# endregion
