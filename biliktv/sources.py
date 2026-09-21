"""Source providers keep platform resolution outside the media pipeline."""
from .links import parse_share, resolve_short_link
from .runtime import Bridge


class BilibiliSource:
    id = "bilibili"
    name = "哔哩哔哩"

    def __init__(self, bridge=None, link=None):
        self.bridge = bridge or Bridge()
        self.link = link

    def resolve(self, text):
        """Return canonical source metadata without signed URLs or credentials."""
        link = parse_share(text, resolve_short_link)
        result = self.bridge.call("resolve", id=link.id)
        return {"provider": self.id, "link": link.url, "title": result["title"], "selected_page": link.page,
                "pages": [{"page": p["page"], "part": p["title"]} for p in result["pages"]]}

    def close(self):
        """Interrupt only the provider process owned by this instance."""
        self.bridge.close()

    def acquire(self, directory, page=1):
        """Download source streams into the job-owned workspace."""
        if self.link is None:
            raise ValueError("缺少已解析的视频链接")
        return self.bridge.call("download", id=self.link.id, page=page, directory=str(directory))


class LocalSource:
    id = "local"
    name = "本地媒体"

    def __init__(self, path, runner=None):
        from pathlib import Path
        self.path = Path(path).resolve()
        self.runner = runner

    def acquire(self, directory, page=1):
        """Keep local media intact and provide a compact canvas for audio sources."""
        import av
        import math
        from pathlib import Path
        from .runtime import Runner
        with av.open(str(self.path)) as container:
            if not container.streams.audio:
                raise ValueError("素材没有可用音轨")
            if not container.streams.video:
                stream = container.streams.audio[0]
                duration = float(stream.duration * stream.time_base) if stream.duration is not None else (container.duration or 0) / 1_000_000
            else:
                duration = None
        if duration is not None:
            if not math.isfinite(duration) or not 0 < duration <= 24 * 3600:
                raise ValueError("无法确定音频时长，或素材超过 24 小时")
            video = Path(directory) / "source-video.mp4"
            (self.runner or Runner()).ffmpeg("-f", "lavfi", "-i", "color=c=0x132330:s=1280x720:r=25",
                "-t", f"{duration:.9f}", "-an", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", video)
            return {"title": self.path.stem, "video": video, "audio": self.path}
        return {"title": self.path.stem, "video": self.path, "audio": self.path}

    @staticmethod
    def resolve(path):
        """Describe a previously registered local media file."""
        return {"provider": "local", "title": path.stem, "pages": [{"page": 1, "part": path.stem}]}
