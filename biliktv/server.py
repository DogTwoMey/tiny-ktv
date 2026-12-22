"""CLI entrypoint and module alias for biliktv.api.app."""
import sys
from .api import app as _app

if __name__ == "__main__":
    if sys.platform == "win32":
        import ctypes
        import os

        if os.getenv("BILIKTV_BUNDLE_ROOT"):
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateMutexW.restype = ctypes.c_void_p
            if not kernel.CreateMutexW(None, False, "tiny-ktv.Studio.Running"):
                raise ctypes.WinError(ctypes.get_last_error())
    _app.main()
else:
    sys.modules[__name__] = _app
