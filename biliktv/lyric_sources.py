"""Read lyric sections from explicitly identified Moegirl pages."""
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit
import re
import unicodedata
import requests


class LyricPage(HTMLParser):
    """Extract poem blocks inside the lyrics section, excluding ruby readings."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.blocks, self.parts, self.title, self.document_title = [], [], [], [], []
        self.section = False
        self.depth = None
        self.rows, self.row = [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "h2":
            self.section = False
        if attrs.get("id") in ("歌词", "歌詞", ".E6.AD.8C.E8.AF.8D"):
            self.section = True
        if tag == "br":
            if self.depth is not None:
                self.parts.append("\n")
            return
        if tag in ("area", "base", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"):
            return
        self.stack.append(tag)
        if tag == "tr":
            self.row = []
        if self.section and self.depth is None and "poem" in attrs.get("class", "").split():
            self.depth, self.parts = len(self.stack), []
        elif self.depth is not None and tag in ("p", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "tr" and self.row is not None:
            self.rows.append("".join(self.row))
            self.row = None
        if tag not in self.stack:
            return
        if self.depth is not None and tag in ("p", "div"):
            self.parts.append("\n")
        del self.stack[len(self.stack) - 1 - self.stack[::-1].index(tag):]
        if self.depth is not None and len(self.stack) < self.depth:
            lines = [line.strip() for line in "".join(self.parts).splitlines()]
            self.blocks.append("\n".join(line for line in lines if line))
            self.depth = None

    def handle_data(self, data):
        if self.row is not None and not any(tag in self.stack for tag in ("script", "style", "rt", "rp")):
            self.row.append(data)
        if "title" in self.stack:
            self.document_title.append(data)
        if "h1" in self.stack:
            self.title.append(data)
        if self.depth is not None and not any(tag in self.stack for tag in ("script", "style", "rt", "rp", "sup")):
            self.parts.append(data)


def identity_text(text):
    """Normalize spelling without conflating different singer or edition names."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def page_artists(page):
    """Read singer-labelled metadata rows instead of incidental page mentions."""
    names = []
    for row in page.rows:
        match = re.match(r"\s*(?:演唱|歌手|主唱|原唱|Vocal(?:s)?|Artist)\s*[:：]?\s*(.+)", row, re.I)
        if match:
            names.extend(name.strip() for name in re.split(r"[、,，/&\n]", match[1]) if name.strip())
    return names


def moegirl_reference(song, artist="", url=None, check=lambda: None):
    """Fetch a bounded public wiki page without API credentials or redirects."""
    explicit = url is not None
    url = url or "https://mzh.moegirl.org.cn/" + quote(song, safe="")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in ("mzh.moegirl.org.cn", "zh.moegirl.org.cn", "moegirl.org.cn")
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise ValueError("请输入萌娘百科官方 HTTPS 词条地址")
    check()
    try:
        with requests.get(url, timeout=(5, 20), allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                if explicit:
                    raise RuntimeError(f"百科页面暂不可读取（HTTP {response.status_code}），可在浏览器打开后导入 TXT")
                return None
            body = bytearray()
            for chunk in response.iter_content(65536):
                check()
                body.extend(chunk)
                if len(body) > 2_000_000:
                    raise RuntimeError("百科页面过大，请使用 TXT 导入")
        page = LyricPage()
        page.feed(body.decode("utf-8-sig"))
    except (requests.RequestException, UnicodeError):
        if explicit:
            raise RuntimeError("无法读取百科页面，请在浏览器打开后导入 TXT") from None
        return None
    title = "".join(page.title).strip() or "".join(page.document_title).split(" - 萌娘百科")[0].strip()
    text = "\n\n".join(block for block in page.blocks if block)
    if not text or not title or (not explicit and title.replace(" ", "") != song.replace(" ", "")):
        if explicit:
            raise RuntimeError("页面中未找到可提取的歌词段落，请核对词条或导入 TXT")
        return None
    artists = page_artists(page)
    artist_match = bool(artist) and identity_text(artist) in {identity_text(name) for name in artists}
    if artist and not artist_match and not explicit:
        return None
    check()
    return {"song": title, "artist": artist if artist_match else " / ".join(artists), "requested_artist": artist,
            "artist_match": "match" if artist_match else "unknown" if artist else "not_requested",
            "provider": "Moegirl", "status": "lyrics_found",
            "retrieved_at": datetime.now(timezone.utc).isoformat(), "text": text, "retrieved_text": text,
            "sources": [{"title": title + " - 萌娘百科", "url": url}], "reviewed": False}
