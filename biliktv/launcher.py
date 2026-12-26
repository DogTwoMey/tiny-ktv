"""Windows Studio status window and local worker readiness check."""
import hmac
import http.client
import json
import secrets
import socket
import threading


def _running_worker(port: int, token: str) -> bool:
    challenge = secrets.token_urlsafe(24)
    expected = hmac.digest(token.encode("utf-8"), ("BiliKTV-worker:" + challenge).encode("ascii"), "sha256").hex()
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=0.3)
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
        connection.request("GET", "/worker-proof?challenge=" + challenge, headers={"Connection": "close"})
        response = connection.getresponse()
        payload = response.read(1025)
        if response.status != 200 or len(payload) > 1024:
            return False
        proof = json.loads(payload).get("proof")
        return isinstance(proof, str) and proof.isascii() and secrets.compare_digest(proof, expected)
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        if timer is not None:
            timer.cancel()
        if response is not None:
            response.close()
        connection.close()


def main() -> int:
    import argparse
    import os
    from pathlib import Path
    import subprocess
    import sys
    from urllib.parse import urlsplit

    from .core.config import DATA_ROOT

    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--port")
    args, _ = parser.parse_known_args()
    directory = (args.data_dir or DATA_ROOT / ".local/studio").resolve()
    log_path = directory / "server.log"
    print("tiny-ktv Studio · 正在启动…", flush=True)
    directory.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log:
        offset = log.tell()
        worker = subprocess.Popen(
            [sys.executable, "-E", "-s", "-B", "-X", "utf8",
             "-m", "biliktv.server", *sys.argv[1:]],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    for _ in range(150):
        if worker.poll() is not None:
            break
        try:
            launch = json.loads((directory / "launch.json").read_text(encoding="utf-8"))
            port = launch["port"]
            token = (directory / "access.token").read_text(encoding="ascii").strip()
            if type(port) is int and 1 <= port <= 65535 and len(token) >= 24 and _running_worker(port, token):
                origin = urlsplit(launch.get("public_url") or "")
                lan = f" · 局域网端口 {origin.port}" if origin.scheme == "http" and origin.port else ""
                print(f"工作室已就绪 · 本机端口 {port}{lan}\n"
                      "可以最小化或关闭此窗口，服务将继续运行。再次双击 start.cmd 可打开工作室。\n"
                      "停止服务：工作室 → 设置 → 网络与维护 → 停止 tiny-ktv 服务。", flush=True)
                break
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            worker.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            continue
        break
    else:
        print(f"服务尚未就绪，请检查日志：{log_path}", flush=True)
    code = worker.wait()
    if code:
        with log_path.open("rb") as log:
            log.seek(max(offset, log.seek(0, os.SEEK_END) - 4096))
            failure = log.read()
        error = failure.rpartition(b"[WinError ")[2].partition(b"]")[0]
        if error in (b"10048", b"10013"):
            target = f"端口 {args.port}" if args.port else "自动选择的端口"
            reason = "端口已被占用" if error == b"10048" else "Windows 拒绝绑定，请检查系统保留端口和权限"
            hint = "可直接双击 start.cmd 自动选择端口。" if args.port else ""
            print(f"无法监听{target}（WinError {error.decode()}）：{reason}。{hint}")
        print(f"工作室服务已退出（代码 {code}）。日志：{log_path}")
    return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
