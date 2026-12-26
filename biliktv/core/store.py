"""SQLite record store, single-worker directory lock, and cached project summaries."""
import errno
import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path


class Conflict(ValueError):
    """Raised when an optimistic concurrency check or resource lease fails."""


class StudioBusy(RuntimeError):
    """Raised when another worker process already holds the studio directory lock."""


# Acquire a non-blocking OS file lock retained for the worker lifetime.
def acquire_worker_lock(path: Path):
    handle = path.open("a+b")
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError as error:
        handle.close()
        if error.errno in (errno.EACCES, errno.EAGAIN):
            raise StudioBusy("该数据目录已有处理服务运行，请打开已有工作台或使用其他数据目录") from None
        raise


_NOTE_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_TRACK_KINDS = ("instrumental", "harmony", "male", "female", "drums", "bass", "guitar", "keys", "other")


class ProjectSummaryCache:
    """Cache parsed project readiness and revision hashes by file stat signature."""

    def __init__(self):
        self._entries: dict[str, tuple[tuple[int, int, bool], dict]] = {}

    def summarize(self, path_str: str) -> dict | None:
        from ..lyrics.subtitles import load_project

        path = Path(path_str)
        try:
            stat = path.stat()
            preview_sig = self._entries.get(path_str)
            if preview_sig is not None:
                cached_key, cached_summary = preview_sig
                playable_exists = (path.parent / cached_summary["preview_name"]).is_file()
                if cached_key == (stat.st_mtime_ns, stat.st_size, playable_exists):
                    return cached_summary
            raw = path.read_bytes()
            project = load_project(path)
            preview_name = project.get("preview", "preview.mp4")
            playable = (path.parent / preview_name).is_file()
            cues = project["cues"]
            harmony_analysis = (project.get("harmony") or {}).get("analysis") or {}
            segments = harmony_analysis.get("segments", [])
            stems = project.get("stems") or {}
            stem_kinds = [k for k in _TRACK_KINDS if isinstance(stems.get(k), str) and stems[k]]
            mix = project.get("mix_settings") or {}
            mix_key = mix.get("key", project.get("key", 0))
            mix_tempo = mix.get("tempo", 1.0)
            key_obj = harmony_analysis.get("key")
            musical_key = (
                f"{_NOTE_NAMES[key_obj['root']]}{'m' if key_obj.get('mode') == 'minor' else ''}"
                if isinstance(key_obj, dict) and type(key_obj.get("root")) is int and 0 <= key_obj["root"] < 12
                else None
            )
            reference = project.get("reference") or {}
            song = (reference.get("song") or project.get("song") or "").strip() or None
            artist = (reference.get("artist") or project.get("artist") or "").strip() or None
            word_timed_count = sum(bool(cue.get("words")) for cue in cues)
            reviewed_count = sum(
                bool(cue.get("reviewed"))
                and not bool(
                    (cue.get("alignment") or {}).get("estimated")
                    or (cue.get("alignment") or {}).get("uncertain")
                    or (cue.get("alignment") or {}).get("word_detail") == "unavailable"
                )
                for cue in cues
            )
            todo = {
                "import": int(not cues),
                "align": sum(bool((cue.get("alignment") or {}).get("estimated")) for cue in cues),
                "lyrics-review": len(cues) - reviewed_count,
                "harmony-review": sum(not seg.get("reviewed") for seg in segments),
            }
            readiness = ["可编辑", "可播放" if playable else "媒体不可用"]
            if not cues:
                readiness.append("待添加歌词")
            elif todo["align"] > 0:
                readiness.append("待对齐")
            if todo["lyrics-review"] > 0 or todo["harmony-review"] > 0:
                readiness.append("待复核")
            summary = {
                "revision": hashlib.sha256(raw).hexdigest(),
                "edited_at": stat.st_mtime,
                "preview_name": preview_name,
                "duration": project["duration"],
                "language": project["language"],
                "song": song,
                "artist": artist,
                "cue_count": len(cues),
                "word_timed_count": word_timed_count,
                "reviewed_count": reviewed_count,
                "has_stems": bool(stems.get("instrumental")),
                "stem_kinds": stem_kinds,
                "singers": project.get("singers") or {},
                "singer_count": len(project.get("singers") or {}),
                "has_harmony": bool(segments),
                "musical_key": musical_key,
                "mix_key": int(mix_key) if type(mix_key) in (int, float) else 0,
                "mix_tempo": round(float(mix_tempo), 2) if type(mix_tempo) in (int, float) else 1.0,
                "readiness": readiness,
                "todo": todo,
            }
            if len(self._entries) >= 512:
                self._entries.clear()
            self._entries[path_str] = ((stat.st_mtime_ns, stat.st_size, playable), summary)
            return summary
        except (ValueError, OSError):
            self._entries.pop(path_str, None)
            return None

    def invalidate(self, path: str | Path) -> None:
        self._entries.pop(str(path), None)


_MEDIA_DIRECTORIES = {
    "asset": ("library", "recordings"),
    "upload": ("uploads",),
    "practice_recording": ("recordings",),
    "recipe": ("library", "uploads"),
}


def _relocated_path(kind: str, record: dict, previous: Path | None, root: Path) -> Path | None:
    if kind == "recipe" and record.get("operation") != "import":
        return None
    if not isinstance(record.get("path"), str):
        return None
    path = Path(record["path"])
    if not path.is_absolute() or ".." in path.parts:
        return None
    origin = previous or next((p for p in path.parents if p.parts[-2:] == (".local", "studio")), None)
    if origin is None or origin == root or not path.is_relative_to(origin):
        return None
    relative = path.relative_to(origin)
    if len(relative.parts) < 2 or relative.parts[0] not in _MEDIA_DIRECTORIES[kind]:
        return None
    target = root / relative
    try:
        if previous is None and (path.exists() or not target.is_file()):
            return None
        return target if target.resolve() == target else None
    except (OSError, RuntimeError, ValueError):
        return None


class RecordStore:
    """Thread-safe JSON document store backed by a local SQLite database."""

    def __init__(self, db_path: Path, lock: threading.RLock):
        self.lock = lock
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id))")

    def _write(self, kind: str, record: dict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO records VALUES (?, ?, ?)",
            (kind, record["id"], json.dumps(record, ensure_ascii=False)),
        )

    def put(self, kind: str, record: dict) -> dict:
        with self.lock, self.db:
            self._write(kind, record)
        return record

    def relocate_media(self, root: Path) -> None:
        with self.lock, self.db:
            try:
                previous = Path(self.get("storage", "root")["path"])
            except KeyError:
                previous = None
            if previous == root:
                return
            for kind in _MEDIA_DIRECTORIES:
                for record in self.records(kind):
                    target = _relocated_path(kind, record, previous, root)
                    if target is not None:
                        self._write(kind, {**record, "path": str(target)})
            self._write("storage", {"id": "root", "path": str(root)})

    def get(self, kind: str, identifier: str) -> dict:
        with self.lock:
            row = self.db.execute("SELECT data FROM records WHERE kind=? AND id=?", (kind, identifier)).fetchone()
        if row is None:
            raise KeyError(identifier)
        return json.loads(row[0])

    def records(self, kind: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT data FROM records WHERE kind=?", (kind,)).fetchall()
        return sorted((json.loads(row[0]) for row in rows), key=lambda item: item.get("created_at", 0), reverse=True)

    def close(self) -> None:
        self.db.close()
