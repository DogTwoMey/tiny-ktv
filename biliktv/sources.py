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
    name = "本地视频"

    def __init__(self, path):
        from pathlib import Path
        self.path = Path(path).resolve()

    def acquire(self, directory, page=1):
        """Use registered local media without copying it into the download stage."""
        return {"title": self.path.stem, "video": self.path, "audio": self.path}

    @staticmethod
    def resolve(path):
        """Describe a previously registered local media file."""
        return {"provider": "local", "title": path.stem, "pages": [{"page": 1, "part": path.stem}]}
