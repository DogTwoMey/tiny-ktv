"""FastAPI application factory, security middleware, and local/LAN CLI entrypoint."""
import argparse
from contextlib import ExitStack, asynccontextmanager
import errno
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
import webbrowser

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from ..core.config import CREATE_NO_WINDOW, DATA_ROOT, ROOT
from ..core.events import EventBus
from ..core.models import ModelDownloads
from ..launcher import _running_worker
from ..core.studio import Conflict, Studio, StudioBusy
from ..media.sources import SourceProviderError, SourceRegistry
from ..room.casting import CastController
from ..room.output import OutputSessions
from ..room.party import GuestAccessDenied, PartyQueue
from . import routes_harmony, routes_production, routes_room, routes_system, routes_workspace
from .context import AppContext


MAX_UPLOAD = 8 * 1024**3
LAN_FALLBACK_PORT = 18930


# region Origin & LAN helpers
def private_url(value: str) -> str:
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


def client_origin(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme == "http":
        return private_url(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("客户端地址需要是完整的 HTTPS 来源或局域网 HTTP 地址")
    if parts.port is not None and not 1 <= parts.port <= 65535:
        raise ValueError("客户端端口无效")
    return value.rstrip("/")


def _wlan_ipv4() -> str | None:
    command = (
        "[Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | "
        "Where-Object { $_.OperationalStatus -eq 'Up' -and $_.NetworkInterfaceType -eq 'Wireless80211' "
        "-and $_.GetIPProperties().GatewayAddresses.Count } | "
        "ForEach-Object { $_.GetIPProperties().UnicastAddresses } | "
        "Where-Object { $_.Address.AddressFamily -eq 'InterNetwork' } | "
        "ForEach-Object { $_.Address.IPAddressToString }"
    )
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, check=True, timeout=5, creationflags=CREATE_NO_WINDOW,
        )
        addresses = result.stdout.decode("ascii").split()
        if len(addresses) == 1:
            return urlsplit(private_url("http://" + addresses[0])).hostname
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def detect_lan_ipv4() -> str | None:
    if sys.platform == "win32" and (address := _wlan_ipv4()):
        return address
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            ip = probe.getsockname()[0]
        address = ipaddress.IPv4Address(ip)
        if any(address in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            return ip
    except OSError:
        pass
    return None
# endregion


# region App factory & security middleware
class StudioStaticFiles(StaticFiles):
    # NOTE: Windows file associations can otherwise make browsers reject scripts and styles.
    media_types = {
        ".html": "text/html; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".webmanifest": "application/manifest+json",
    }

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        media_type = self.media_types.get(Path(full_path).suffix.lower())
        if media_type and response.status_code == 200:
            response.headers["content-type"] = media_type
        return response


def create_app(directory=None, token=None, public_url=None, static_dir=None, cast_url=None, sources: SourceRegistry | None = None) -> FastAPI:
    root = Path(directory or (DATA_ROOT / ".local" / "studio")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    public_url = client_origin(public_url) if public_url else None
    cast_url = private_url(cast_url) if cast_url else (public_url if public_url and public_url.startswith("http:") else None)
    events = EventBus()
    source_registry = sources if sources is not None else SourceRegistry()
    studio = Studio(root, events=events, sources=source_registry)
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

    ctx = AppContext(
        studio=studio,
        events=events,
        token=token,
        sources=source_registry,
        caster=CastController(),
        outputs=OutputSessions(studio),
        party=PartyQueue(studio),
        model_downloads=ModelDownloads(events=events),
        public_url=public_url,
        cast_url=cast_url,
    )

    @asynccontextmanager
    async def lifespan(_):
        yield
        ctx.model_downloads.close()
        ctx.sources.close()
        ctx.studio.close()

    app = FastAPI(title="tiny-ktv Studio", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ctx = ctx
    app.state.studio = ctx.studio
    app.state.sources = ctx.sources
    app.state.token = ctx.token
    app.state.caster = ctx.caster
    app.state.tickets = ctx.tickets
    app.state.outputs = ctx.outputs
    app.state.model_downloads = ctx.model_downloads
    app.state.events = ctx.events

    allowed_hosts = {"127.0.0.1", "localhost", "::1"}
    if public_url:
        allowed_hosts.add(urlsplit(public_url).hostname)
    if cast_url:
        allowed_hosts.add(urlsplit(cast_url).hostname)

    @app.middleware("http")
    async def access(request, call_next):
        if request.url.hostname not in allowed_hosts:
            return JSONResponse({"detail": "访问主机无效"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "不接受跨站请求"}, status_code=403)
        path = request.url.path
        output_read = request.method in ("GET", "HEAD") and re.fullmatch(r"/api/output/[A-Za-z0-9_-]{32,64}/(state|media|font)", path)
        guest_route = (
            (request.method == "GET" and path in ("/api/party/guest/catalog", "/api/party/guest/state", "/api/party/guest/jobs"))
            or (request.method == "POST" and path in ("/api/party/guest/requests", "/api/party/guest/prerender"))
        )
        if guest_route:
            try:
                ctx.party.guest(request.headers.get("x-guest-token", ""), request.headers.get("x-guest-id", ""))
            except PermissionError as error:
                return JSONResponse({"detail": str(error)}, status_code=401)
        health_read = request.method in ("GET", "HEAD") and path == "/api/health"
        if path.startswith("/api/") and not health_read and not path.startswith("/api/cast/media/") and not output_read and not guest_route:
            supplied = request.headers.get("authorization", "").removeprefix("Bearer ")
            query_token_ok = request.method in ("GET", "HEAD") and (
                path == "/api/events"
                or path.endswith(("/media", "/audio", "/download", "/subtitles"))
                or path.startswith("/api/fonts/")
            )
            if query_token_ok:
                supplied = supplied or request.query_params.get("token", "")
            if not secrets.compare_digest(supplied.encode("utf-8"), token.encode("utf-8")):
                return JSONResponse({"detail": "请使用主机提供的连接链接或访问令牌"}, status_code=401)
        if path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH") and path not in ("/api/uploads", "/api/uploads/project", "/api/cast/qr"):
            try:
                length = int(request.headers.get("content-length", "0"))
            except ValueError:
                return JSONResponse({"detail": "请求长度无效"}, status_code=400)
            if length < 0 or length > 2_000_000 or request.headers.get("transfer-encoding"):
                return JSONResponse({"detail": "请求内容过大"}, status_code=413)
        response = await call_next(request)
        if path.startswith("/api/cast/media/"):
            with ctx.ticket_lock:
                record = ctx.tickets.get(path.rsplit("/", 1)[-1])
                if record and request.method == "GET":
                    record["media_http_status"] = response.status_code
                    record["media_client_address"] = request.client.host
                    if response.status_code in (200, 206):
                        record["media_requested"] = True
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'"
        )
        if path.startswith("/api/") or path == "/worker-proof":
            response.headers["Cache-Control"] = "no-store"
        elif not path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response

    @app.exception_handler(Conflict)
    async def conflict(_, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(GuestAccessDenied)
    async def guest_expired(_, error):
        return JSONResponse({"detail": str(error)}, status_code=401)

    @app.exception_handler(ValueError)
    async def invalid(_, error):
        return JSONResponse({"detail": str(error)[:300]}, status_code=400)

    @app.exception_handler(KeyError)
    async def missing(_, __):
        return JSONResponse({"detail": "资源不存在"}, status_code=404)

    @app.exception_handler(SourceProviderError)
    async def source_unavailable(_, error):
        return JSONResponse({"detail": str(error)[:300]}, status_code=503)

    @app.exception_handler(RuntimeError)
    async def unavailable(_, __):
        return JSONResponse({"detail": "服务组件不可用，请检查网络、登录状态及本机组件安装"}, status_code=503)

    app.include_router(routes_workspace.router)
    app.include_router(routes_production.router)
    app.include_router(routes_harmony.router)
    app.include_router(routes_room.router)
    app.include_router(routes_system.router)

    static = Path(static_dir) if static_dir else ROOT / "web" / "dist"
    if static.is_dir():
        app.mount("/", StudioStaticFiles(directory=static, html=True), name="studio")
    else:
        @app.get("/")
        def build_needed():
            return JSONResponse({"detail": "前端尚未构建，请在 web 目录执行 npm ci 和 npm run build"}, status_code=503)
    return app
# endregion


# region Loopback verification & CLI launch
def _open_when_ready(port: int, token: str, cancelled: threading.Event) -> None:
    for _ in range(40):
        if cancelled.is_set():
            return
        if _running_worker(port, token):
            if not cancelled.is_set():
                webbrowser.open(f"http://127.0.0.1:{port}/#token={token}")
            return
        if cancelled.wait(0.25):
            return


def _port_unavailable(exc: OSError) -> bool:
    return exc.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(exc, "winerror", None) in (10048, 10013)


def _listen(stack: ExitStack, host: str, port: int) -> socket.socket:
    listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    if os.name == "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    listener.listen(128)
    return listener


def main() -> None:
    parser = argparse.ArgumentParser(description="tiny-ktv Studio")
    parser.add_argument("--port", type=int)
    parser.add_argument("--lan", action="store_true")
    parser.add_argument("--public-url", help="LAN IPv4 or HTTPS origin reachable by phones and renderers")
    parser.add_argument("--cast-url", help="Private HTTP origin reachable by DLNA renderers when the client uses HTTPS")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    automatic_port = args.port is None and args.public_url is None and args.cast_url is None
    if args.port is None:
        args.port = 8930
    directory = Path(args.data_dir or DATA_ROOT / ".local" / "studio").resolve()
    if not sys.argv[1:] and (directory / "lan.enabled").is_file():
        if detected := detect_lan_ipv4():
            args.lan = True
            args.public_url = f"http://{detected}:{args.port}"
    if not 1 <= args.port <= 65535:
        parser.error("--port 必须介于 1 与 65535 之间")
    if args.public_url and not args.lan:
        parser.error("--public-url 需要配合 --lan 使用")
    if args.lan and not args.public_url:
        detected = detect_lan_ipv4()
        if not detected:
            parser.error("未检测到可用的局域网私有 IPv4 地址，请通过 --public-url 显式指定")
        args.public_url = f"http://{detected}:{args.port}"
    try:
        args.public_url = client_origin(args.public_url) if args.public_url else None
        args.cast_url = private_url(args.cast_url) if args.cast_url else None
    except ValueError as error:
        parser.error(str(error))
    if args.public_url and args.public_url.startswith("http:") and (urlsplit(args.public_url).port or 80) != args.port:
        parser.error("--public-url 的端口必须与 --port 一致")
    if args.cast_url and not args.lan:
        parser.error("--cast-url 需要 --lan")

    lan_host = urlsplit(args.public_url).hostname if args.lan else None
    fallback_url = f"http://{lan_host}:{LAN_FALLBACK_PORT}" if automatic_port and args.lan else args.public_url

    if sys.stdout is None or sys.stderr is None:
        directory.mkdir(parents=True, exist_ok=True)
        log = (directory / "server.log").open("a", encoding="utf-8", buffering=1)
        for stream in ("stdout", "stderr"):
            if getattr(sys, stream) is None:
                setattr(sys, stream, log)

    import uvicorn

    try:
        app = create_app(directory, public_url=args.public_url, cast_url=args.cast_url)
    except StudioBusy:
        for _ in range(10):
            try:
                running = json.loads((directory / "launch.json").read_text(encoding="utf-8"))
                port = running["port"]
                token = (directory / "access.token").read_text(encoding="ascii").strip()
                same_mode = (running.get("public_url") in (args.public_url, fallback_url)
                             and running.get("cast_url") == args.cast_url)
                if type(port) is int and 1 <= port <= 65535 and len(token) >= 24 and _running_worker(port, token):
                    if not same_mode:
                        parser.error("该数据目录的工作室已在运行；更改网络模式前请先停止现有服务")
                    if not args.no_browser:
                        webbrowser.open(f"http://127.0.0.1:{port}/#token={token}")
                    return
            except (OSError, ValueError, KeyError, TypeError):
                pass
            time.sleep(0.1)
        parser.error("已有处理服务占用该数据目录，但工作台尚未就绪，请稍后重试")

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    browser_timer = None
    browser_cancelled = threading.Event()
    launch_path = directory / "launch.json"
    temporary = launch_path.with_suffix(".tmp")
    try:
        with ExitStack() as stack:
            local_port = args.port
            try:
                listeners = [_listen(stack, host, args.port)]
            except OSError as exc:
                if not automatic_port or not _port_unavailable(exc):
                    raise
                # NOTE: 本机应用可能只占用回环端口，投屏仍须沿用防火墙已放行的局域网端口。
                listeners = [_listen(stack, "127.0.0.1", 0)]
                local_port = listeners[0].getsockname()[1]
                if lan_host:
                    try:
                        listeners.append(_listen(stack, lan_host, args.port))
                    except OSError as lan_error:
                        if not _port_unavailable(lan_error):
                            raise
                        listeners.append(_listen(stack, lan_host, LAN_FALLBACK_PORT))
                        args.public_url = fallback_url
                        app.state.ctx.public_url = app.state.ctx.cast_url = fallback_url
            temporary.write_text(
                json.dumps({"port": local_port, "public_url": args.public_url, "cast_url": args.cast_url}),
                encoding="utf-8",
            )
            temporary.replace(launch_path)
            if not args.no_browser:
                browser_timer = threading.Timer(
                    0.2, lambda: _open_when_ready(local_port, app.state.token, browser_cancelled),
                )
                browser_timer.daemon = True
                browser_timer.start()
            service = uvicorn.Server(uvicorn.Config(app, host=host, port=local_port, access_log=False, log_level="warning"))

            def shutdown():
                time.sleep(0.2)
                service.should_exit = True
                app.state.events.close()

            app.state.shutdown_callback = shutdown
            service.run(sockets=listeners)
    finally:
        browser_cancelled.set()
        if browser_timer is not None:
            browser_timer.cancel()
        try:
            launch_path.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)
        finally:
            app.state.studio.close()
# endregion
