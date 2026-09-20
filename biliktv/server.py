"""Authenticated local HTTP interface for the BiliKTV studio and mobile remote."""
import argparse
import base64
import io
import hmac
import http.client
import ipaddress
import json
import os
import secrets
import socket
import threading
import time
import uuid
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .preferences import JobRequest, Preferences
from .runtime import DATA_ROOT, PACKAGED, ROOT, Bridge
from .sources import BilibiliSource
from .studio import Conflict, Studio, StudioBusy

MAX_UPLOAD = 8 * 1024**3
MEDIA_SUFFIXES = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".m4v", ".m4s"}


class TextInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=16384)


class PathInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1, max_length=4096)


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    song: str = Field(min_length=1, max_length=200)
    artist: str = Field(default="", max_length=100)


class CastInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: str = Field(min_length=1, max_length=128)
    asset_id: str = Field(min_length=1, max_length=128)


class ControlInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: str = Field(min_length=1, max_length=128)
    action: str = Field(pattern=r"^(play|pause|stop|state)$")


def private_url(value):
    """Validate a literal LAN origin before exposing renderer media URLs."""
    parts = urlsplit(value)
    try:
        address = ipaddress.IPv4Address(parts.hostname or "")
        allowed = any(address in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
        port = parts.port
    except ValueError:
        allowed, port = False, None
    if not allowed or parts.scheme != "http" or parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("局域网地址必须是本机私有 IPv4 HTTP 地址，例如 http://192.168.1.10:8930")
    return f"http://{parts.hostname}" + (f":{port}" if port else "")


def client_origin(value):
    """Accept an explicit HTTPS browser origin or a private LAN HTTP origin."""
    parts = urlsplit(value)
    if parts.scheme == "http":
        return private_url(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("客户端地址需要是完整的 HTTPS 来源或局域网 HTTP 地址")
    if parts.port is not None and not 1 <= parts.port <= 65535:
        raise ValueError("客户端端口无效")
    return value.rstrip("/")


def create_app(directory=None, token=None, public_url=None, static_dir=None, cast_url=None):
    """Create one local worker; a single process owns its durable job queue."""
    root = Path(directory or (DATA_ROOT / ".local" / "studio")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    public_url = client_origin(public_url) if public_url else None
    cast_url = private_url(cast_url) if cast_url else (public_url if public_url and public_url.startswith("http:") else None)
    studio = Studio(root)
    token_path = root / "access.token"
    try:
        if token is None:
            if token_path.exists():
                token = token_path.read_text(encoding="ascii").strip()
            else:
                token = secrets.token_urlsafe(32)
                with open(token_path, "x", encoding="ascii", opener=lambda p, f: os.open(p, f, 0o600)) as handle:
                    handle.write(token)
        if len(token) < 24:
            raise ValueError("访问令牌至少需要 24 个字符")
    except BaseException:
        studio.close()
        raise
    account = Bridge()
    qr_id = None
    qr_created = 0
    qr_lock = threading.Lock()
    from .casting import CastController
    caster = CastController()
    tickets = {}
    ticket_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(_):
        yield
        account.close()
        studio.close()

    app = FastAPI(title="BiliKTV Studio", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.studio, app.state.token, app.state.caster = studio, token, caster
    app.state.tickets = tickets
    allowed_hosts = {"127.0.0.1", "localhost", "::1"}
    if public_url:
        allowed_hosts.add(urlsplit(public_url).hostname)
    if cast_url:
        allowed_hosts.add(urlsplit(cast_url).hostname)

    @app.middleware("http")
    async def access(request, call_next):
        """Require a local/LAN host, same-origin requests and a private access token."""
        if request.url.hostname not in allowed_hosts:
            return JSONResponse({"detail": "访问主机无效"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "不接受跨站请求"}, status_code=403)
        path = request.url.path
        if path.startswith("/api/") and not path.startswith("/api/cast/media/"):
            supplied = request.headers.get("authorization", "").removeprefix("Bearer ")
            if request.method in ("GET", "HEAD") and path.endswith(("/media", "/audio", "/download", "/subtitles")):
                supplied = supplied or request.query_params.get("token", "")
            if not secrets.compare_digest(supplied.encode("utf-8"), token.encode("utf-8")):
                return JSONResponse({"detail": "请使用主机提供的连接链接或访问令牌"}, status_code=401)
            if request.method in ("POST", "PUT", "PATCH") and path != "/api/uploads":
                try:
                    length = int(request.headers.get("content-length", "0"))
                except ValueError:
                    return JSONResponse({"detail": "请求长度无效"}, status_code=400)
                if length < 0 or length > 2_000_000 or request.headers.get("transfer-encoding"):
                    return JSONResponse({"detail": "请求内容过大"}, status_code=413)
        response = await call_next(request)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(Conflict)
    async def conflict(_, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(ValueError)
    async def invalid(_, error):
        return JSONResponse({"detail": str(error)[:300]}, status_code=400)

    @app.exception_handler(KeyError)
    async def missing(_, __):
        return JSONResponse({"detail": "资源不存在"}, status_code=404)

    @app.exception_handler(RuntimeError)
    async def unavailable(_, __):
        return JSONResponse({"detail": "服务组件不可用，请检查网络、登录状态及本机组件安装"}, status_code=503)

    @app.get("/api/state")
    def state():
        result = studio.state()
        bridge_folder = ROOT / ("runtime/bridge" if PACKAGED else ".build")
        result["capabilities"] = {"bilibili": any(bridge_folder.glob("BiliKtv.Bridge*")), "dlna": bool(cast_url)}
        return result

    @app.get('/worker-proof')
    def worker_proof(request: Request, challenge: str = ''):
        """Prove the running loopback worker owns the local token without disclosing it."""
        if (request.client.host not in ('127.0.0.1', '::1') or not 16 <= len(challenge) <= 128
                or any(char not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for char in challenge)):
            raise HTTPException(404, '资源不存在')
        proof = hmac.digest(token.encode('utf-8'), ('BiliKTV-worker:' + challenge).encode('ascii'), 'sha256').hex()
        return JSONResponse({'proof': proof}, headers={'Cache-Control': 'no-store'})

    @app.put("/api/settings")
    def preferences(value: Preferences):
        return studio.settings(value.model_dump())

    @app.post('/api/shutdown', status_code=202)
    def shutdown(background: BackgroundTasks):
        """Acknowledge shutdown before asking the owning server to stop gracefully."""
        callback = getattr(app.state, 'shutdown_callback', None)
        if not callable(callback):
            raise HTTPException(503, '此工作台由外部服务托管，请通过启动它的程序停止服务')
        background.add_task(callback)
        return {'status': 'shutting_down'}

    @app.get("/api/network")
    def network():
        return {"lan": bool(public_url), "public_url": public_url,
                "connect_url": public_url + "/#token=" + token if public_url else None}

    @app.post("/api/resolve")
    def resolve(value: TextInput):
        source = BilibiliSource()
        try:
            return source.resolve(value.text)
        finally:
            source.close()

    @app.post("/api/uploads", status_code=201)
    async def upload(request: Request):
        filename = Path(unquote(request.headers.get("x-filename", "video.mp4")).replace("\\", "/")).name
        if Path(filename).suffix.lower() not in MEDIA_SUFFIXES or len(filename) > 240:
            raise ValueError("请选择支持的视频文件")
        identifier = uuid.uuid4().hex
        target = studio.uploads / (identifier + Path(filename).suffix.lower())
        part = target.with_suffix(".part")
        size = 0
        registered = False
        try:
            with part.open("xb") as handle:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "单个视频最多 8 GB")
                    handle.write(chunk)
            if not size:
                raise ValueError("视频文件为空")
            part.rename(target)
            studio.put("upload", {"id": identifier, "path": str(target), "title": Path(filename).stem,
                                  "created_at": time.time()})
            registered = True
            return {"id": identifier, "title": Path(filename).stem}
        finally:
            part.unlink(missing_ok=True)
            if not registered:
                target.unlink(missing_ok=True)

    @app.post("/api/jobs", status_code=202)
    def generate(value: JobRequest):
        return studio.generate(value)

    @app.post("/api/jobs/{identifier}/cancel")
    def cancel(identifier: str):
        return studio.cancel(identifier)

    @app.post("/api/assets/import", status_code=202)
    def import_asset(value: PathInput, request: Request):
        if request.client.host not in ("127.0.0.1", "::1"):
            raise HTTPException(403, "主机路径导入只能在处理主机上操作；手机请上传视频")
        path = Path(value.path).expanduser().resolve()
        if path.suffix.lower() not in (".json", ".mp4") or not path.is_file():
            raise ValueError("请选择已有的字幕工程 JSON 或 MP4 成品")
        if path.suffix.lower() == ".json":
            from .subtitles import load_project
            project = load_project(path)
            studio.project_media(path, project, "video")
            studio.project_media(path, project, "audio")

        def action(runner, progress, _):
            if path.suffix.lower() == ".json":
                progress("准备工程播放预览…")
                studio.preview(path, runner)
            return studio.register(path)

        return studio.submit(path.stem, action)

    @app.get("/api/assets/{identifier}/project")
    def project(identifier: str):
        return studio.project(identifier)

    @app.put("/api/assets/{identifier}/project")
    def save_project(identifier: str, value: dict):
        return studio.save(identifier, value)

    @app.post("/api/assets/{identifier}/lyrics")
    def lyrics(identifier: str, value: TextInput):
        return studio.import_lyrics(identifier, value.text)

    @app.post("/api/assets/{identifier}/align", status_code=202)
    def align(identifier: str):
        return studio.align(identifier)

    @app.post("/api/assets/{identifier}/export", status_code=202)
    def export(identifier: str):
        return studio.export(identifier)

    @app.api_route("/api/assets/{identifier}/media", methods=["GET", "HEAD"])
    def media(identifier: str):
        return FileResponse(studio.media(identifier), media_type="video/mp4")

    @app.api_route("/api/assets/{identifier}/audio", methods=["GET", "HEAD"])
    def audio(identifier: str):
        return FileResponse(studio.media(identifier, audio=True), media_type="audio/wav")

    @app.get("/api/assets/{identifier}/download")
    def download(identifier: str):
        path = studio.media(identifier)
        return FileResponse(path, filename=path.name)

    @app.get("/api/assets/{identifier}/subtitles")
    def subtitles(identifier: str, format: str = "srt"):
        from .subtitles import export_text, write_ass
        import tempfile
        from fastapi.responses import Response
        project = studio.project(identifier)
        if format not in ("srt", "lrc", "ass"):
            raise ValueError("字幕格式必须是 SRT、LRC 或 ASS")
        with tempfile.TemporaryDirectory(dir=studio.root) as folder:
            path = Path(folder) / ("lyrics." + format)
            (write_ass if format == "ass" else export_text)(project, path)
            return Response(path.read_bytes(), media_type="text/plain; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="lyrics.{format}"'})

    @app.get("/api/account")
    def account_status():
        return account.call("session")

    @app.post("/api/account/qr")
    def account_qr():
        nonlocal qr_id, qr_created
        import qrcode
        with qr_lock:
            result = account.call("login")
            qr_id, qr_created = uuid.uuid4().hex, time.monotonic()
            buffer = io.BytesIO()
            qrcode.make(result["qr"]).save(buffer, format="PNG")
            return {"id": qr_id, "image": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")}

    @app.get("/api/account/qr/{identifier}")
    def account_poll(identifier: str):
        with qr_lock:
            if identifier != qr_id or time.monotonic() - qr_created > 180:
                return {"authenticated": False, "code": 86038}
            return account.call("poll")

    @app.delete("/api/account")
    def logout():
        nonlocal qr_id
        with qr_lock:
            qr_id = None
            return account.call("logout")

    @app.get("/api/lyrics/config")
    def lyrics_config():
        from .lyrics_api import load_config
        config = load_config()
        for provider in config["providers"].values():
            provider["configured"] = bool(provider.get("api-token"))
            provider["api-token"] = ""
        return config

    @app.put("/api/lyrics/config")
    def save_lyrics_config(value: dict):
        from .lyrics_api import PROVIDERS, load_config, save_config
        current = load_config()
        if not isinstance(value.get("providers", {}), dict):
            raise ValueError("歌词服务配置格式无效")
        if value.get("provider") not in PROVIDERS or value.get("search_provider") not in PROVIDERS:
            raise ValueError("请选择支持的歌词服务")
        current.update(provider=value["provider"], search_provider=value["search_provider"])
        for name, provider in value.get("providers", {}).items():
            if name not in PROVIDERS or not isinstance(provider, dict):
                raise ValueError("歌词服务配置格式无效")
            endpoint = provider.get("endpoint")
            if isinstance(endpoint, str) and endpoint and urlsplit(endpoint).netloc != urlsplit(current["providers"][name]["endpoint"]).netloc:
                current["providers"][name]["api-token"] = ""
            for field in ("model", "endpoint", "api-token"):
                item = provider.get(field, "")
                if not isinstance(item, str) or len(item) > 4096 or any(ord(c) < 32 for c in item):
                    raise ValueError("歌词服务配置格式无效")
                if item:
                    if field == "endpoint":
                        parts = urlsplit(item)
                        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
                            raise ValueError("歌词服务地址需要使用 HTTPS")
                    current["providers"][name][field] = item
            if provider.get("clear_token") is True:
                current["providers"][name]["api-token"] = ""
        save_config(current)
        return lyrics_config()

    @app.post("/api/lyrics/search")
    def search_lyrics(value: SearchInput):
        from .lyrics_api import load_config, search_reference
        song, artist = value.song, value.artist
        if not isinstance(song, str) or not isinstance(artist, str) or not song.strip() or len(song) + len(artist) > 300:
            raise ValueError("请填写歌名，歌名与歌手合计不超过 300 字")
        return search_reference(load_config(), song, artist)

    @app.get("/api/cast/devices")
    def devices():
        if not cast_url:
            raise ValueError("请在主机以局域网模式启动服务后搜索投屏设备")
        return {"devices": caster.discover()}

    @app.post("/api/cast")
    def cast(value: CastInput):
        if not cast_url:
            raise ValueError("投屏需要局域网模式及可被电视访问的主机地址")
        identifier = value.asset_id
        asset = studio.get("asset", identifier)
        if asset["kind"] != "video":
            raise ValueError("请先审核歌词并导出 KTV 视频，再进行投屏")
        studio.media(identifier)
        address = caster.device_address(value.device_id)
        ticket = secrets.token_urlsafe(32)
        with ticket_lock:
            for key in list(tickets):
                if tickets[key]["expires"] < time.time():
                    tickets.pop(key)
            if len(tickets) >= 100:
                raise ValueError("投屏会话数量已达上限，请稍后再试")
            tickets[ticket] = {"asset_id": identifier, "expires": time.time() + 6 * 3600, "address": address}
        try:
            return caster.cast(value.device_id, cast_url + "/api/cast/media/" + ticket, asset["title"])
        except Exception:
            with ticket_lock:
                tickets.pop(ticket, None)
            raise

    @app.post("/api/cast/control")
    def control(value: ControlInput):
        return caster.control(value.device_id, value.action)

    @app.api_route("/api/cast/media/{ticket}", methods=["GET", "HEAD"])
    def cast_media(ticket: str, request: Request):
        with ticket_lock:
            record = tickets.get(ticket)
            if not record or record["expires"] < time.time() or record.get("address") != request.client.host:
                raise HTTPException(404, "投屏链接已过期")
        response = FileResponse(studio.media(record["asset_id"]), media_type="video/mp4")
        response.headers["transferMode.dlna.org"] = "Streaming"
        response.headers["contentFeatures.dlna.org"] = "DLNA.ORG_OP=01;DLNA.ORG_CI=0"
        return response

    static = Path(static_dir) if static_dir else ROOT / "web" / "dist"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="studio")
    else:
        @app.get("/")
        def build_needed():
            return JSONResponse({"detail": "前端尚未构建，请在 web 目录执行 npm ci 和 npm run build"}, status_code=503)
    return app


# Verify loopback ownership before giving a browser the persisted access token.
def _running_worker(port, token):
    challenge = secrets.token_urlsafe(24)
    expected = hmac.digest(token.encode('utf-8'), ('BiliKTV-worker:' + challenge).encode('ascii'), 'sha256').hex()
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=0.3)
    timer, response = None, None
    try:
        connection.connect()
        transport = connection.sock

        def expire():
            try:
                transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(0.6, expire)
        timer.daemon = True
        timer.start()
        connection.request('GET', '/worker-proof?challenge=' + challenge, headers={'Connection': 'close'})
        response = connection.getresponse()
        payload = response.read(1025)
        if response.status != 200 or len(payload) > 1024:
            return False
        proof = json.loads(payload).get('proof')
        return isinstance(proof, str) and proof.isascii() and secrets.compare_digest(proof, expected)
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        if timer is not None:
            timer.cancel()
        if response is not None:
            response.close()
        connection.close()


def main():
    """Launch the cross-platform local studio with optional explicit LAN access."""
    import uvicorn
    parser = argparse.ArgumentParser(description="BiliKTV Studio")
    parser.add_argument("--port", type=int, default=8930)
    parser.add_argument("--lan", action="store_true")
    parser.add_argument("--public-url", help="LAN IPv4 origin reachable by phones and renderers")
    parser.add_argument("--cast-url", help="Private HTTP origin reachable by DLNA renderers when the client uses HTTPS")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('--port 必须介于 1 与 65535 之间')
    if args.lan != bool(args.public_url):
        parser.error("--lan 与 --public-url 必须一起使用")
    try:
        args.public_url = client_origin(args.public_url) if args.public_url else None
        args.cast_url = private_url(args.cast_url) if args.cast_url else None
    except ValueError as error:
        parser.error(str(error))
    if args.public_url and args.public_url.startswith("http:") and (urlsplit(args.public_url).port or 80) != args.port:
        parser.error("--public-url 的端口必须与 --port 一致")
    if args.cast_url and not args.lan:
        parser.error("--cast-url 需要 --lan")
    directory = Path(args.data_dir or DATA_ROOT / ".local" / "studio").resolve()
    try:
        app = create_app(directory, public_url=args.public_url, cast_url=args.cast_url)
    except StudioBusy:
        for _ in range(10):
            try:
                running = json.loads((directory / "launch.json").read_text(encoding="utf-8"))
                port = running["port"]
                token = (directory / "access.token").read_text(encoding="ascii").strip()
                same_mode = running.get("public_url") == args.public_url and running.get("cast_url") == args.cast_url
                if type(port) is int and 1 <= port <= 65535 and len(token) >= 24 and _running_worker(port, token):
                    if not same_mode:
                        parser.error("该数据目录的工作室已在运行；更改网络模式前请先停止现有服务")
                    if not args.no_browser:
                        webbrowser.open(f"http://127.0.0.1:{port}/#token={token}")
                    return
            except (OSError, ValueError, KeyError, TypeError):
                pass
            time.sleep(0.1)
        parser.error('已有处理服务占用该数据目录，但工作台尚未就绪，请稍后重试')
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    browser_timer = None
    browser_cancelled = threading.Event()
    launch_path = directory / 'launch.json'
    temporary = launch_path.with_suffix('.tmp')
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((host, args.port))
            listener.listen(128)
            temporary.write_text(json.dumps({"port": args.port, "public_url": args.public_url,
                "cast_url": args.cast_url}), encoding="utf-8")
            temporary.replace(launch_path)
            if not args.no_browser:
                # The token stays in the URL fragment and never enters HTTP access logs.
                browser_timer = threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{args.port}/#token={app.state.token}")
                                                if _running_worker(args.port, app.state.token) and not browser_cancelled.is_set() else None)
                browser_timer.daemon = True
                browser_timer.start()
            service = uvicorn.Server(uvicorn.Config(app, host=host, port=args.port, access_log=False, log_level="warning"))

            def shutdown():
                """Allow the response to arrive before Uvicorn starts lifespan cleanup."""
                time.sleep(0.2)
                service.should_exit = True

            app.state.shutdown_callback = shutdown
            service.run(sockets=[listener])
    finally:
        browser_cancelled.set()
        if browser_timer is not None:
            browser_timer.cancel()
        try:
            launch_path.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)
        finally:
            app.state.studio.close()


if __name__ == "__main__":
    main()
