"""CLI entrypoint and module alias for biliktv.api.app."""
import sys
from .api import app as _app

if __name__ == "__main__":
    _app.main()
else:
    sys.modules[__name__] = _app
