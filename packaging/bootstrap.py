"""Entry point for the private, isolated Python runtime in a release."""
import os
from pathlib import Path
import sys

APP = Path(__file__).resolve().parent
ROOT = APP.parent.parent
sys.path.insert(0, str(APP))
os.environ["BILIKTV_BUNDLE_ROOT"] = str(ROOT)
os.environ["TCL_LIBRARY"] = str(ROOT / "runtime/python/tcl/tcl8.6")
os.environ["TK_LIBRARY"] = str(ROOT / "runtime/python/tcl/tk8.6")
os.environ["NUMBA_CACHE_DIR"] = str(Path(os.environ.get("BILIKTV_DATA_DIR", str(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BiliKTV"))) / "numba-cache")
if "--offline" in sys.argv or os.environ.get("BILIKTV_OFFLINE_TEST") == "1":
    # Inherited by separation children; prove inference never needs a network call.
    os.environ["BILIKTV_OFFLINE_TEST"] = "1"
    import socket
    def blocked(*args, **kwargs):
        raise RuntimeError("Network access attempted during offline release verification")
    socket.socket.connect = blocked
    socket.create_connection = blocked

if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "app"
    if action == "app":
        from biliktv.server import main
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        main()
    elif action == "legacy":
        from biliktv.app import main
        main()
    elif action == "separate":
        from biliktv.separate import separate
        separate(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5] if len(sys.argv) > 5 else "standard")
    elif action == "verify":
        from release_verify import main
        main(sys.argv[2:])
    elif action == "transcribe":
        from biliktv.transcribe import transcribe
        transcribe(sys.argv[2], sys.argv[3], sys.argv[4], None if sys.argv[5] == "auto" else sys.argv[5])
    elif action == "align":
        from biliktv.alignment import main
        main(sys.argv[2:])
    elif action == "kana-check":
        from biliktv.kana_check import check_audio
        check_audio(*sys.argv[2:])
    else:
        raise ValueError("Unknown release entry point")
