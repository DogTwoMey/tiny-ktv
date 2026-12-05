"""Expiring read-only playback sessions for a stage display or OBS browser source."""
import copy
import hashlib
import secrets
import threading
import time


class OutputSessions:
    def __init__(self, studio):
        self.studio = studio
        self.sessions = {}
        self.lock = threading.RLock()

    def create(self, asset_id, state, overlay=False):
        """Bind a short-lived viewer ticket to exactly one playable asset."""
        asset = self.studio.get("asset", asset_id)
        if asset["kind"] not in ("project", "video", "audio"):
            raise ValueError("舞台输出需要选择工程、视频或音频")
        self.studio.media(asset_id)
        with self.lock:
            now = time.time()
            self.sessions = {key: value for key, value in self.sessions.items() if value["expires"] > now}
            if len(self.sessions) >= 32:
                raise ValueError("舞台输出已达上限，请先关闭不用的输出")
            ticket = secrets.token_urlsafe(32)
            self.sessions[ticket] = {"asset_id": asset_id, "expires": now + 12 * 3600,
                                     "overlay": overlay, **state, "updated_at": now}
            return ticket, self.sessions[ticket]["expires"]

    def get(self, ticket):
        """Resolve only a live ticket; it grants no library or editing authority."""
        with self.lock:
            state = self.sessions.get(ticket)
            if not state or state["expires"] <= time.time():
                self.sessions.pop(ticket, None)
                raise KeyError(ticket)
            return copy.deepcopy(state)

    def update(self, ticket, state):
        """Apply an authorized controller heartbeat and validate playlist changes."""
        with self.lock:
            self.get(ticket)
            state = dict(state)
            asset_id = state.pop("asset_id", None)
            if asset_id is not None:
                asset = self.studio.get("asset", asset_id)
                if asset["kind"] not in ("project", "video", "audio"):
                    raise ValueError("舞台输出需要选择工程、视频或音频")
                self.studio.media(asset_id)
                state["asset_id"] = asset_id
            self.sessions[ticket].update(state, updated_at=time.time())
            return self.snapshot(ticket)

    def revoke(self, ticket):
        """Stop future reads and media requests for one viewer ticket."""
        with self.lock:
            self.sessions.pop(ticket, None)

    def snapshot(self, ticket):
        """Expose only presentation data and a bounded extrapolated media clock."""
        state = self.get(ticket)
        asset = self.studio.get("asset", state.pop("asset_id"))
        project = self.studio.project(asset["id"]) if asset["kind"] == "project" else None
        if asset['kind'] == 'video' and asset.get('source_asset_id') and asset.get('production', {}).get('format') == 'video':
            try:
                source = self.studio.project(asset['source_asset_id'])
            except (KeyError, ValueError, OSError):
                source = None
            if source and source['revision'] == asset.get('source_revision'):
                project = copy.deepcopy(source)
                tempo = asset['production']['mix']['tempo']
                project['duration'] /= tempo
                project['key'] = asset['production']['mix']['key']
                for cue in project['cues']:
                    cue['start'] /= tempo
                    cue['end'] /= tempo
                    for word in cue.get('words', []):
                        word['start'] /= tempo
                        word['end'] /= tempo
            else:
                state['presentation_warning'] = '源工程已变化或不可用，请重新导出以显示对应歌词。'
        now = time.time()
        elapsed = max(0, now - state["updated_at"])
        # A disconnected controller must not leave a stage silently running ahead.
        state["stale"] = elapsed >= 10
        if state["playing"]:
            state["time"] += min(elapsed, 10) * state["rate"]
        if project:
            state["time"] = min(state["time"], project["duration"])
        state["playing"] = state["playing"] and not state["stale"]
        state["server_time"] = now
        state["asset"] = {key: asset[key] for key in ("id", "kind", "title")}
        media_version = project.get("preview", "preview.mp4") if project else asset["id"]
        state["media_revision"] = hashlib.sha256(media_version.encode("utf-8")).hexdigest()[:16]
        state["project"] = ({key: project[key] for key in
            ("version", "title", "language", "key", "duration", "cues", "subtitle_style") if key in project} if project else None)
        state["settings"] = {key: value for key, value in self.studio.settings().items()
                             if key in ("lyric_font_size", "lyric_color", "lyric_offset", "show_next_line")}
        return state
