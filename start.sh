#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
export PYTHONNOUSERSITE=1
exec .venv/bin/python -s -B -X utf8 -m biliktv.server "$@"
