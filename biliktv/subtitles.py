"""Editable lyric projects and local Japanese ruby subtitle rendering."""
import json
import math
import os
import re
import uuid
from pathlib import Path

MODELS = ("turbo", "large-v3", "small")
LANGUAGES = {"自动": None, "日语": "ja", "中文": "zh", "英语": "en"}


def save_project(path, project):
    """Atomically save an editable project without losing the previous revision."""
    validate(project)
    path = Path(path)
    temp = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load_project(path):
    """Load and validate the versioned subtitle project."""
    path = Path(path)
    if path.stat().st_size > 10_000_000:
        raise ValueError("字幕工程过大")
    try:
        project = json.loads(path.read_text(encoding="utf-8"))
        validate(project)
        return project
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("字幕工程格式无效") from error


def validate(project, reviewed=False):
    """Reject invalid timing, missing text and unreviewed exports."""
    if not isinstance(project, dict) or project.get("version") != 1:
        raise ValueError("不支持的字幕工程版本")
    for name in ("title", "language", "video", "audio"):
        if not isinstance(project.get(name), str):
            raise ValueError("字幕工程缺少标题、语言或媒体信息")
    from .pipeline import pitch_filter
    pitch_filter(project.get("key"))
    duration = project.get("duration")
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise ValueError("字幕工程时长无效")
    cues = project.get("cues")
    if not isinstance(cues, list) or len(cues) > 10000:
        raise ValueError("字幕行数无效")
    previous = 0
    for cue in cues:
        if not isinstance(cue, dict):
            raise ValueError("字幕行格式无效")
        start, end = cue.get("start"), cue.get("end")
        if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
            raise ValueError("时间必须是有限的秒数")
        if not 0 <= start < end <= duration + 0.05 or start < previous:
            raise ValueError("字幕时间必须顺序排列、互不重叠且在视频时长内")
        previous = end
        tokens = cue.get("tokens")
        if not isinstance(tokens, list) or not tokens or len(tokens) > 500:
            raise ValueError("字幕行必须包含文字")
        for token in tokens:
            if not isinstance(token, dict):
                raise ValueError("注音格式无效")
            for key in ("text", "ruby"):
                value = token.get(key, "")
                if not isinstance(value, str) or len(value) > 500 or any(ord(c) < 32 for c in value):
                    raise ValueError("每行字幕或注音最多 500 字，不能含换行或控制字符")
        if not cue_text(cue).strip() or len(cue_text(cue)) > 500:
            raise ValueError("每行字幕需要 1 至 500 字")
        if reviewed and cue.get("reviewed") is not True:
            raise ValueError("请逐行审核字幕、注音及时间后再导出")
    if reviewed and not cues:
        raise ValueError("请先添加字幕并完成审核")
    reference = project.get("reference")
    if reference is not None:
        if not isinstance(reference, dict) or not isinstance(reference.get("text"), str) or not isinstance(reference.get("sources"), list):
            raise ValueError("歌词母本格式无效")
        for source in reference["sources"]:
            if not isinstance(source, dict) or any(not isinstance(source.get(k), str) for k in ("title", "url")):
                raise ValueError("歌词母本来源格式无效")


def cue_text(cue):
    """Join the visible lyric text independently of ruby readings."""
    return "".join(t["text"] for t in cue["tokens"])


def annotate(text, language):
    """Generate editable dictionary readings for Japanese kanji groups."""
    if language != "ja":
        return [{"text": text, "ruby": ""}]
    from pykakasi import kakasi
    return [{"text": item["orig"], "ruby": item["hira"] if re.search(r"[\u3400-\u9fff々]", item["orig"]) else ""}
            for item in kakasi().convert(text) if item["orig"]]


def notation(tokens):
    """Format ruby groups as editable text such as {漢字|かんじ}."""
    return "".join("{" + t["text"] + "|" + t["ruby"] + "}" if t.get("ruby") else t["text"] for t in tokens)


def parse_notation(text):
    """Parse explicit ruby groups without interpreting executable markup."""
    tokens = []
    for part in re.split(r"(\{[^{}|]+\|[^{}|]+\})", text):
        if not part:
            continue
        if part.startswith("{") and re.fullmatch(r"\{[^{}|]+\|[^{}|]+\}", part):
            base, reading = part[1:-1].split("|")
            tokens.append({"text": base, "ruby": reading})
        else:
            if "{" in part or "}" in part:
                raise ValueError("注音格式为 {漢字|かんじ}；普通花括号请使用全角字符")
            tokens.append({"text": part, "ruby": ""})
    return tokens


def font_path():
    """Use an installed CJK font with Japanese glyph coverage."""
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for name in ("meiryo.ttc", "YuGothM.ttc", "msgothic.ttc", "msyh.ttc"):
        if (fonts / name).exists():
            return fonts / name
    raise RuntimeError("请安装 Windows 日语补充字体后再预览或导出字幕")


def layout(cue, width=1280, height=720):
    """Lay out centered lyric groups with readings directly above each group."""
    from PIL import ImageFont
    size = 48
    while size >= 16:
        base = ImageFont.truetype(str(font_path()), size)
        ruby = ImageFont.truetype(str(font_path()), max(9, size // 2))
        widths = [max(base.getlength(t["text"]), ruby.getlength(t.get("ruby", ""))) + 3 for t in cue["tokens"]]
        if sum(widths) <= width * 0.92:
            break
        size -= 2
    if sum(widths) > width * 0.92:
        raise ValueError("字幕行过长，请拆分为多行并调整时间")
    x, y = (width - sum(widths)) / 2, height - 110
    return base, ruby, [(t, (x := x + w) - w / 2, y) for t, w in zip(cue["tokens"], widths)]


def preview(cue):
    """Render a ruby layout preview using the same text measurements as export."""
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", (1280, 180), "#17202d")
    draw = ImageDraw.Draw(picture)
    base, ruby, groups = layout(cue)
    for token, x, _ in groups:
        draw.text((x, 90), token["text"], font=base, fill="white", anchor="mt", stroke_width=2, stroke_fill="black")
        draw.text((x, 55), token.get("ruby", ""), font=ruby, fill="white", anchor="mt", stroke_width=1, stroke_fill="black")
    return picture


def ass_text(text):
    """Keep user text from becoming ASS control sequences."""
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def ass_time(seconds):
    """Format centisecond subtitle timestamps."""
    ticks = round(seconds * 100)
    return f"{ticks // 360000}:{ticks // 6000 % 60:02}:{ticks // 100 % 60:02}.{ticks % 100:02}"


def write_ass(project, path):
    """Build positioned ASS events for approved lyrics and ruby readings."""
    validate(project, reviewed=True)
    from PIL import ImageFont
    family = ImageFont.truetype(str(font_path()), 48).getname()[0]
    lines = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1280", "PlayResY: 720", "WrapStyle: 2", "",
             "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             f"Style: Default,{family},48,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,8,0,0,0,1", "",
             "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for cue in project["cues"]:
        base, ruby, groups = layout(cue)
        for token, x, y in groups:
            for text, font, top in ((token["text"], base, y), (token.get("ruby", ""), ruby, y - ruby.size - 8)):
                if text:
                    # NOTE: libass sizes the font by line height; Pillow uses em pixels.
                    size = sum(font.getmetrics())
                    top -= font.getbbox(text)[1]
                    lines.append(f"Dialogue: 0,{ass_time(cue['start'])},{ass_time(cue['end'])},Default,,0,0,0,,"
                                 + f"{{\\an8\\pos({x:.2f},{top})\\fs{size}}}" + ass_text(text))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def export_project(path, runner):
    """Burn approved subtitles into a new MP4 while preserving project assets."""
    from .pipeline import render
    project = load_project(path)
    validate(project, reviewed=True)
    folder = Path(path).resolve().parent
    assets = []
    for name in ("video", "audio"):
        asset = (folder / project[name]).resolve()
        if asset.parent != folder or not asset.is_file():
            raise ValueError("字幕工程媒体缺失或路径不在工程目录中")
        assets.append(asset)
    ass = folder / f".subtitle-{uuid.uuid4().hex}.ass"
    try:
        write_ass(project, ass)
        target = folder.parent / f"{folder.name}_{uuid.uuid4().hex[:8]}.mp4"
        return render(*assets, target, project["key"], runner, subtitles=ass)
    finally:
        ass.unlink(missing_ok=True)
