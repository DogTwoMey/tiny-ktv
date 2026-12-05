import re
from dataclasses import dataclass
from urllib.parse import urlsplit, parse_qs, urljoin


@dataclass(frozen=True)
class VideoLink:
    id: str
    page: int = 1

    @property
    def url(self):
        return f"https://www.bilibili.com/video/{self.id}/?p={self.page}"


def parse_share(text: str, resolve_short=None) -> VideoLink:
    text = text.strip()
    if len(text) > 16384:
        raise ValueError("分享内容过长")
    raw = re.fullmatch(r"(BV[0-9A-Za-z]{10}|av[0-9]+)", text)
    if raw:
        return VideoLink(raw[1])
    urls = re.findall(r"https?://[^\s<>\"“”‘’【】]+", text)
    for value in urls:
        value = value.rstrip("。，、；;！!？?）)]}")
        url = urlsplit(value)
        if url.username or url.password or url.port not in (None, 80, 443):
            continue
        if url.hostname == "b23.tv":
            if resolve_short is None:
                raise ValueError("短链接需要联网展开")
            return parse_share(resolve_short(value), None)
        if url.hostname not in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
            continue
        match = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10}|av[0-9]+)/?", url.path)
        if match:
            try:
                page = int(parse_qs(url.query).get("p", ["1"])[0])
            except ValueError:
                raise ValueError("分 P 编号必须是正整数") from None
            if page < 1:
                raise ValueError("分 P 编号必须是正整数")
            return VideoLink(match[1], page)
    raise ValueError("未找到有效的哔哩哔哩视频链接、BV 号或 av 号")


def resolve_short_link(url: str) -> str:
    import requests
    # No browser cookies, no account credentials, validate BEFORE every request.
    for _ in range(5):
        parts = urlsplit(url)
        if parts.hostname in ("www.bilibili.com", "m.bilibili.com", "bilibili.com"):
            return url
        if parts.hostname != "b23.tv" or parts.username or parts.password or parts.port not in (None, 443):
            raise ValueError("短链接跳转到了不受信任的站点")
        url = "https://b23.tv" + parts.path + ("?" + parts.query if parts.query else "")
        with requests.get(url, allow_redirects=False, timeout=20, stream=True) as response:
            if response.status_code not in (301, 302, 303, 307, 308):
                raise ValueError("无法展开该短链接")
            url = urljoin(url, response.headers.get("Location", ""))
    raise ValueError("短链接跳转次数过多")
