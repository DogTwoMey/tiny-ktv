"""Editable lyric projects and multilingual ruby subtitle rendering."""
import json
import math
import os
import re
import uuid
import copy
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from functools import lru_cache
from bisect import bisect_left, bisect_right

MODELS = ("turbo", "large-v3", "small")
LANGUAGES = {"自动": None, "日语": "ja", "中文": "zh", "英语": "en", "韩语": "ko", "法语": "fr", "西班牙语": "es", "德语": "de", "俄语": "ru", "意大利语": "it", "葡萄牙语": "pt", "泰语": "th"}
ROLES = ("lead", "male", "female", "duet")
ROLE_COLORS = {"male": "#78C8FF", "female": "#FF91C3", "duet": "#C9A1FF"}
STYLE_DEFAULTS = {"mode": "static", "font_size": 48, "color": "#FFD54F", "bottom": 110,
                  "next_line": False, "countdown": False, "font_family": ""}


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
    if "mix_settings" in project:
        from .production import MixSettings
        MixSettings.model_validate(project["mix_settings"])
    if "preview" in project:
        preview_name = project["preview"]
        if not isinstance(preview_name, str) or not preview_name or Path(preview_name).name != preview_name or any(c in preview_name for c in ("/", "\\", ":")) or preview_name in (".", ".."):
            raise ValueError("工程预览需要安全的本地文件名")
    subtitle_style(project)
    duration = project.get("duration")
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise ValueError("字幕工程时长无效")
    cues = project.get("cues")
    if not isinstance(cues, list) or len(cues) > 10000:
        raise ValueError("字幕行数无效")
    previous = 0
    lane_ends = {role: 0 for role in ROLES}
    for cue in cues:
        if not isinstance(cue, dict):
            raise ValueError("字幕行格式无效")
        start, end = cue.get("start"), cue.get("end")
        if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
            raise ValueError("时间必须是有限的秒数")
        role = cue.get("role", "lead")
        if not isinstance(role, str) or role not in ROLES:
            raise ValueError("歌词角色必须是主唱、男声、女声或合唱")
        conflicts = ROLES if role in ("lead", "duet") else ("lead", "duet", role)
        if not 0 <= start < end <= duration + 0.05 or start < previous or any(start < lane_ends[r] for r in conflicts):
            raise ValueError("字幕须按开始时间排列且在视频时长内；仅男声与女声歌词可互相重叠")
        previous = start
        lane_ends[role] = end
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
        validate_words(cue)
        if "word_timing_source" in cue and cue["word_timing_source"] not in ("manual", "aligned"):
            raise ValueError("逐词时间来源无效")
        alignment = cue.get("alignment")
        if alignment is not None:
            if not isinstance(alignment, dict) or type(alignment.get("uncertain")) is not bool:
                raise ValueError("字幕对齐标记无效")
            probability = alignment.get("probability")
            if type(probability) not in (int, float) or not math.isfinite(probability) or not 0 <= probability <= 1:
                raise ValueError("字幕对齐置信度无效")
        reading = cue.get("kana_check")
        if reading is not None:
            if not isinstance(reading, dict) or reading.get("status") not in ("match", "difference", "empty", "unsupported", "long", "unreliable"):
                raise ValueError("假名检查记录无效")
            for key in ("signature", "confirmed_signature", "expected", "heard"):
                if not isinstance(reading.get(key, ""), str) or len(reading.get(key, "")) > 2000:
                    raise ValueError("假名检查记录过长或格式无效")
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


def validate_words(cue):
    """Validate optional acoustic word intervals against the exact visible line."""
    if "words" not in cue:
        return
    words = cue["words"]
    if not isinstance(words, list) or not 1 <= len(words) <= 500:
        raise ValueError("逐字时间轴需要 1 至 500 个有效词组")
    previous = cue["start"]
    for word in words:
        if not isinstance(word, dict) or not isinstance(word.get("text"), str) or not word["text"].strip():
            raise ValueError("逐字时间轴必须包含文字")
        start, end = word.get("start"), word.get("end")
        if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
            raise ValueError("逐字时间必须是有限的秒数")
        if not previous <= start < end <= cue["end"]:
            raise ValueError("逐字时间必须依次排列、不重叠且在本句范围内")
        previous = end
    if "".join(word["text"] for word in words) != cue_text(cue):
        raise ValueError("逐字时间轴与歌词不一致，请重新对齐")


def invalidate_word_timing(cue, original=None):
    """Discard acoustic timing after text or boundary edits; ruby edits keep it."""
    if original is None or any(cue[key] != original[key] for key in ("start", "end")) or cue_text(cue) != cue_text(original):
        cue.pop("words", None)
        cue.pop("word_timing_source", None)
        cue.pop("alignment", None)
        cue["reviewed"] = False
    elif cue["tokens"] != original["tokens"]:
        cue["reviewed"] = False


def aligned_words(cue, source_words):
    """Retain model intervals only when every lyric character has acoustic support."""
    target, cursor, words, pending = cue_text(cue), 0, [], ""
    try:
        for source in source_words:
            content = "".join(source["word"].split())
            if not content:
                continue
            start, end = round(float(source["start"]), 3), round(float(source["end"]), 3)
            if not math.isfinite(start) or not math.isfinite(end) or start > end:
                return []
            begin = cursor
            for char in content:
                while cursor < len(target) and target[cursor].isspace():
                    cursor += 1
                if cursor == len(target) or target[cursor] != char:
                    return []
                cursor += 1
            text = target[begin:cursor]
            if start == end:
                if any(char.isalnum() for char in content):
                    return []
                if words:
                    words[-1]["text"] += text
                else:
                    pending += text
            else:
                words.append({"text": pending + text, "start": start, "end": end})
                pending = ""
        if target[cursor:].strip() or not words or pending:
            return []
        words[-1]["text"] += target[cursor:]
        validate_words({**cue, "words": words})
    except (KeyError, TypeError, ValueError, OverflowError):
        return []
    return words


def annotate(text, language):
    """Generate editable dictionary readings for Japanese kanji groups."""
    if language != "ja":
        return [{"text": text, "ruby": ""}]
    from pykakasi import kakasi
    return [{"text": item["orig"], "ruby": item["hira"] if re.search(r"[\u3400-\u9fff々]", item["orig"]) else ""}
            for item in kakasi().convert(text) if item["orig"]]


def replace_lyrics(project, text):
    """Preserve reference lines and estimate their times from aligned ASR intervals."""
    validate(project)
    if not project["cues"]:
        raise ValueError("请先生成带时间轴的字幕，再整首替换歌词")
    if (project.get("reference") or {}).get("status", "lyrics_found") != "lyrics_found":
        raise ValueError("当前检索结果尚未取得歌词，请先导入正确版本的歌词")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    text = "\n".join(lines)
    if not text or len(text) > 10000:
        raise ValueError("母本需要包含歌词，整首最多 10000 字")
    if any(len(line) > 500 for line in lines):
        raise ValueError("母本单行超过 500 字，请先在歌词母本中换行")

    def units(value):
        return [(index, char) for index, original in enumerate(value)
                for char in unicodedata.normalize("NFKC", original).casefold() if char.isalnum()]

    old_lines = ["".join(char for _, char in units(cue_text(cue))) for cue in project["cues"]]
    old = "".join(old_lines)
    target = units(text)
    if not old or len(old) > 10000 or not target:
        raise ValueError("识别文本或母本缺少可匹配文字，或超过 10000 字")
    matcher = SequenceMatcher(None, old, "".join(char for _, char in target), autojunk=False)
    offsets = [0] * (len(old) + 1)
    for _, a, b, c, d in matcher.get_opcodes():
        if a == b:
            offsets[a] = d
        else:
            for index in range(a, b + 1):
                offsets[index] = c + round((index - a) * (d - c) / (b - a))
    boundaries, cursor = [0], 0
    for line in old_lines[:-1]:
        cursor += len(line)
        index = offsets[cursor]
        position = target[index][0] if index < len(target) else len(text)
        previous = target[index - 1][0] + 1 if index else 0
        newline = text.rfind("\n", previous, position)
        boundaries.append(newline + 1 if newline >= 0 else position)
    boundaries.append(len(text))

    # Map each reference line to the ASR intervals covering its text.
    starts, ends, cursor = [], [], 0
    for line in lines:
        starts.append(cursor)
        ends.append(cursor + len(line))
        cursor += len(line) + 1
    timings = [None] * len(lines)
    roles = [set() for _ in lines]
    for cue, start, end in zip(project["cues"], boundaries, boundaries[1:]):
        if end <= start:
            continue
        parts = [(i, max(1, len(units(text[max(start, starts[i]):min(end, ends[i])]))))
                 for i in range(bisect_right(ends, start), bisect_left(starts, end))]
        total = sum(weight for _, weight in parts)
        elapsed = 0
        for i, weight in parts:
            a = cue["start"] + (cue["end"] - cue["start"]) * elapsed / total
            elapsed += weight
            b = cue["start"] + (cue["end"] - cue["start"]) * elapsed / total
            timings[i] = (min(timings[i][0], a), max(timings[i][1], b)) if timings[i] else (a, b)
            roles[i].add(cue.get("role", "lead"))

    result = copy.deepcopy(project)
    result["cues"] = []
    for line, timing, singers in zip(lines, timings, roles):
        if timing is None or round(timing[0], 3) >= round(timing[1], 3):
            raise ValueError("母本分行过密，无法分配有效时间，请合并短行后重试")
        cue = {"start": round(timing[0], 3), "end": round(timing[1], 3),
               "tokens": annotate(line, project["language"]), "reviewed": False}
        role = next(iter(singers)) if len(singers) == 1 else "duet"
        if role != "lead":
            cue["role"] = role
        result["cues"].append(cue)
    validate(result)
    return result, matcher.ratio()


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


@lru_cache(maxsize=1)
def font_catalog():
    """Map installed font families to bounded font files, without accepting paths."""
    from PIL import ImageFont
    folders = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
               Path(os.environ.get("LOCALAPPDATA", "~")) / "Microsoft/Windows/Fonts",
               Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path("~/Library/Fonts").expanduser(),
               Path("/usr/share/fonts"), Path("~/.local/share/fonts").expanduser()]
    result = {}
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            try:
                if path.suffix.lower() not in (".ttf", ".otf", ".ttc") or not 0 < path.stat().st_size <= 40_000_000:
                    continue
                family = ImageFont.truetype(str(path), 16).getname()[0]
                if len(family) <= 100 and not re.search(r"[,{}\\\r\n\x00]", family):
                    result.setdefault(family, path.resolve())
            except (OSError, ValueError):
                continue
    return result


def font_path(language="ja", family=""):
    """Select an installed CJK font for the recognized subtitle language."""
    if family:
        path = font_catalog().get(family)
        if path is None:
            raise ValueError("工程字体未安装，请在画面样式中重新选择字体")
        return path
    override = os.environ.get("BILIKTV_FONT")
    if override:
        path = Path(override).expanduser()
        if not path.is_file():
            raise RuntimeError("BILIKTV_FONT 指定的字体文件不存在")
        return path
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    names = ("msyh.ttc", "simhei.ttf", "simsun.ttc") if language.startswith("zh") else ("meiryo.ttc", "YuGothM.ttc", "msgothic.ttc", "msyh.ttc")
    if language.startswith("ko"):
        names = ("malgun.ttf", "malgunsl.ttf", *names)
    elif language.startswith("th"):
        names = ("leelawui.ttf", "leelawad.ttf", *names)
    elif not language.startswith(("ja", "zh")):
        names = ("segoeui.ttf", "arial.ttf", *names)
    mac = ("PingFang.ttc", "STHeiti Medium.ttc", "ヒラギノ角ゴシック W3.ttc") if language.startswith("zh") else ("ヒラギノ角ゴシック W3.ttc", "Hiragino Sans GB.ttc", "PingFang.ttc")
    candidates = [fonts / name for name in names]
    candidates += [Path("/System/Library/Fonts") / name for name in mac]
    for folder in ("/usr/share/fonts/opentype/noto", "/usr/share/fonts/truetype/noto", "~/.local/share/fonts", "~/Library/Fonts"):
        candidates += [Path(folder).expanduser() / name for name in ("NotoSansCJK-Regular.ttc", "NotoSansJP-Regular.ttf", "NotoSansSC-Regular.ttf")]
    for path in candidates:
        if path.is_file():
            return path
    raise RuntimeError("请安装 Noto Sans CJK 字体，或用 BILIKTV_FONT 指定中日文字体文件")


def subtitle_style(project):
    """Read compatible subtitle settings and reject invalid ASS parameters."""
    supplied = project.get("subtitle_style", {})
    if not isinstance(supplied, dict):
        raise ValueError("字幕样式格式无效")
    style = {**STYLE_DEFAULTS, **supplied}
    if style["mode"] not in ("static", "sweep", "karaoke") or not isinstance(style["color"], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", style["color"]):
        raise ValueError("字幕模式或颜色无效")
    for field, low, high in (("font_size", 24, 80), ("bottom", 60, 240)):
        if type(style[field]) is not int or not low <= style[field] <= high:
            raise ValueError("字幕字号或底部距离超出范围")
    if any(type(style[field]) is not bool for field in ("next_line", "countdown")):
        raise ValueError("字幕提示设置无效")
    family = style["font_family"]
    if not isinstance(family, str) or len(family) > 100 or re.search(r"[,{}\\\r\n\x00]", family):
        raise ValueError("字幕字体名称无效")
    return style


@lru_cache(maxsize=64)
def load_font(path, size):
    """Reuse measured fonts during playback previews."""
    from PIL import ImageFont
    return ImageFont.truetype(str(path), size)


def layout(cue, width=1280, height=720, language="ja", style=None):
    """Lay out centered lyric groups with readings directly above each group."""
    style = style or STYLE_DEFAULTS
    size = style["font_size"]
    while size >= 16:
        base = load_font(font_path(language, style.get("font_family", "")), size)
        ruby = load_font(font_path(language, style.get("font_family", "")), max(9, size // 2))
        widths = [max(base.getlength(t["text"]), ruby.getlength(t.get("ruby", ""))) + 3 for t in cue["tokens"]]
        if sum(widths) <= width * 0.92:
            break
        size -= 2
    if sum(widths) > width * 0.92:
        raise ValueError("字幕行过长，请拆分为多行并调整时间")
    gap = max(80, style["font_size"] + 40) if style["next_line"] else 0
    if cue.get("role") == "male":
        gap += max(100, round(style["font_size"] * 1.8))
    x, y = (width - sum(widths)) / 2, height - max(style["bottom"], size + 30) - gap
    return base, ruby, [(t, (x := x + w) - w / 2, y) for t, w in zip(cue["tokens"], widths)]


def preview(cue, language="ja", style=None, progress=0, full_frame=False):
    """Render a ruby layout preview using the same text measurements as export."""
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", (1280, 720 if full_frame else 240), "#17202d")
    draw = ImageDraw.Draw(picture)
    style = {**(style or STYLE_DEFAULTS)}
    style["color"] = ROLE_COLORS.get(cue.get("role"), style["color"])
    base, ruby, groups = layout(cue, language=language, style=style)
    for token, x, y in groups:
        top = y if full_frame else {"male": 65, "female": 170}.get(cue.get("role"), 90)
        fill = style["color"] if cue.get("role", "lead") != "lead" and (style["mode"] == "static" or style["mode"] == "karaoke" and not cue.get("words")) else "white"
        draw.text((x, top), token["text"], font=base, fill=fill, anchor="mt", stroke_width=2, stroke_fill="black")
        draw.text((x, top - ruby.size - 8), token.get("ruby", ""), font=ruby, fill="white", anchor="mt", stroke_width=1, stroke_fill="black")
    if style["mode"] == "sweep" and groups:
        overlay = picture.copy()
        paint = ImageDraw.Draw(overlay)
        for token, x, y in groups:
            top = y if full_frame else {"male": 65, "female": 170}.get(cue.get("role"), 90)
            paint.text((x, top), token["text"], font=base, fill=style["color"], anchor="mt", stroke_width=2, stroke_fill="black")
            paint.text((x, top - ruby.size - 8), token.get("ruby", ""), font=ruby, fill=style["color"], anchor="mt", stroke_width=1, stroke_fill="black")
        left, right = lyric_bounds(base, ruby, groups)
        edge = max(0, min(1280, round(left + (right - left) * max(0, min(1, progress)))))
        picture.paste(overlay.crop((0, 0, edge, picture.height)), (0, 0))
    elif style["mode"] == "karaoke" and cue.get("words"):
        position = cue["start"] + max(0, min(1, progress)) * (cue["end"] - cue["start"])
        offset = 0
        for token, x, y in groups:
            overlay = picture.copy()
            ImageDraw.Draw(overlay).text((x, y if full_frame else {"male": 65, "female": 170}.get(cue.get("role"), 90)), token["text"], font=base,
                                        fill=style["color"], anchor="mt", stroke_width=2, stroke_fill="black")
            cursor, left = "", x - base.getlength(token["text"]) / 2
            for text, start, end in word_fragments(cue, offset, len(token["text"])):
                fraction = max(0, min(1, (position - start) / (end - start)))
                begin = left + base.getlength(cursor)
                cursor += text
                edge = begin + (left + base.getlength(cursor) - begin) * fraction
                a, b = max(0, math.floor(begin)), min(1280, math.ceil(edge))
                if fraction > 0 and b > a:
                    picture.paste(overlay.crop((a, 0, b, picture.height)), (a, 0))
            offset += len(token["text"])
    return picture


def lyric_bounds(base, ruby, groups):
    """Return the full horizontal lyric extent used by the sweep mask."""
    spans = [(x - max(base.getlength(t["text"]), ruby.getlength(t.get("ruby", ""))) / 2 - 3,
              x + max(base.getlength(t["text"]), ruby.getlength(t.get("ruby", ""))) / 2 + 3) for t, x, _ in groups]
    return min(a for a, _ in spans), max(b for _, b in spans)


def preview_scene(project, position, full_frame=False):
    """Render the active lyric, approaching line and gap countdown at a playhead."""
    from PIL import Image, ImageDraw, ImageChops
    style = subtitle_style(project)
    picture = Image.new("RGB", (1280, 720 if full_frame else 240), "#17202d")
    current = [c for c in project["cues"] if c["start"] <= position < c["end"]]
    upcoming = next((c for c in project["cues"] if c["start"] > position), None)
    for cue in current:
        rendered = preview(cue, project["language"], style, (position - cue["start"]) / (cue["end"] - cue["start"]), full_frame)
        mask = ImageChops.difference(rendered, Image.new("RGB", rendered.size, "#17202d")).convert("L").point(lambda p: 255 if p else 0)
        picture.paste(rendered, (0, 0), mask)
    draw = ImageDraw.Draw(picture)
    if upcoming and upcoming["start"] - position <= 3:
        if style["next_line"] and len(current) < 2:
            base, ruby, groups = layout(upcoming, language=project["language"],
                                        style={**style, "font_size": 32, "next_line": False})
            for token, x, y in groups:
                top = y if full_frame else 195
                draw.text((x, top), token["text"], font=base,
                          fill="#acb9ca", anchor="mt", stroke_width=2, stroke_fill="black")
                draw.text((x, top - ruby.size - 8), token.get("ruby", ""), font=ruby,
                          fill="#acb9ca", anchor="mt", stroke_width=1, stroke_fill="black")
        if style["countdown"] and not current:
            top = 720 - style["bottom"] - 80 if full_frame else 90
            draw.text((110, top), str(math.ceil(upcoming["start"] - position)), font=load_font(font_path(project["language"], style["font_family"]), 48), fill=style["color"], anchor="mt")
    return picture


def cue_warning(cue):
    """Describe timing/readability risks that deserve a listening pass."""
    from .kana_check import check_status
    length = len(cue_text(cue).replace(" ", ""))
    duration = cue["end"] - cue["start"]
    alignment = cue.get("alignment") or {}
    return "、".join(label for yes, label in ((alignment.get("uncertain"), "时间待打点" if alignment.get("estimated") else "对齐待核"),
                       (bool(cue.get("kana_check")) and check_status(cue) != "读音已听审", "读音待核"),
                       (duration < .6, "过短"), (length > 45, "长句"), (length / max(duration, .001) > 12, "偏快")) if yes)


def shift_cues(project, indices, seconds):
    """Move selected timings atomically, preserving gaps and invalidating review."""
    result = copy.deepcopy(project)
    for index in indices:
        cue = result["cues"][index]
        cue.update(start=round(cue["start"] + seconds, 3), end=round(cue["end"] + seconds, 3), reviewed=False)
        for word in cue.get("words", []):
            word.update(start=round(word["start"] + seconds, 3), end=round(word["end"] + seconds, 3))
        cue.pop("alignment", None)
    result["cues"].sort(key=lambda c: c["start"])
    validate(result)
    return result


def export_text(project, path):
    """Export reviewed ASS, SRT or LRC with original line order and repetitions."""
    validate(project, reviewed=True)
    path = Path(path)
    if path.suffix.lower() == ".ass":
        return write_ass(project, path)
    def stamp(seconds):
        ms = round(seconds * 1000)
        return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"
    if path.suffix.lower() == ".srt":
        body = "\n\n".join(f"{i}\n{stamp(c['start'])} --> {stamp(c['end'])}\n{cue_text(c)}" for i, c in enumerate(project["cues"], 1))
    elif path.suffix.lower() == ".lrc":
        body = "\n".join(f"[{round(c['start']*100)//6000:02}:{round(c['start']*100)//100%60:02}.{round(c['start']*100)%100:02}]{cue_text(c)}" for c in project["cues"])
    else:
        raise ValueError("请选择 ASS、SRT 或 LRC 格式")
    path.write_text(body + "\n", encoding="utf-8-sig")


def ass_text(text):
    """Keep user text from becoming ASS control sequences."""
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def ass_time(seconds):
    """Format centisecond subtitle timestamps."""
    ticks = round(seconds * 100)
    return f"{ticks // 360000}:{ticks // 6000 % 60:02}:{ticks // 100 % 60:02}.{ticks % 100:02}"


def word_fragments(cue, offset, length):
    """Intersect timed words with a ruby token without inventing word boundaries."""
    cursor = 0
    for word in cue.get("words", []):
        end = cursor + len(word["text"])
        start_at, end_at = max(offset, cursor), min(offset + length, end)
        if start_at < end_at:
            yield word["text"][start_at - cursor:end_at - cursor], word["start"], word["end"]
        cursor = end


def karaoke_text(cue, offset, length):
    """Build escaped ASS syllables with silent gaps and actual model intervals."""
    parts, previous, origin = [], 0, round(cue["start"] * 100)
    for text, start, end in word_fragments(cue, offset, length):
        a, b = round(start * 100) - origin, round(end * 100) - origin
        if a > previous:
            parts.append(f"{{\\k{a - previous}}}")
        parts.append(f"{{\\kf{b - a}}}" + ass_text(text))
        previous = b
    return "".join(parts)


def write_ass(project, path):
    """Build positioned ASS events for approved lyrics and ruby readings."""
    validate(project, reviewed=True)
    from PIL import ImageFont
    style = subtitle_style(project)
    family = ImageFont.truetype(str(font_path(project["language"], style["font_family"])), 48).getname()[0]
    rgb = style["color"][1:]
    color = "&H" + rgb[4:6] + rgb[2:4] + rgb[:2] + "&"
    lines = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1280", "PlayResY: 720", "WrapStyle: 2", "",
             "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             f"Style: Default,{family},48,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,8,0,0,0,1", "",
             "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    def event(start, end, text, tags, layer=0, markup=False):
        lines.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{{{tags}}}" + (text if markup else ass_text(text)))
    for index, cue in enumerate(project["cues"]):
        rgb = ROLE_COLORS.get(cue.get("role"), style["color"])[1:]
        color = "&H" + rgb[4:6] + rgb[2:4] + rgb[:2] + "&"
        base, ruby, groups = layout(cue, language=project["language"], style=style)
        left, right = lyric_bounds(base, ruby, groups)
        milliseconds = round((cue["end"] - cue["start"]) * 1000)
        offset = 0
        for token, x, y in groups:
            for text, font, top in ((token["text"], base, y), (token.get("ruby", ""), ruby, y - ruby.size - 8)):
                if text:
                    # NOTE: libass sizes the font by line height; Pillow uses em pixels.
                    size = sum(font.getmetrics())
                    top -= font.getbbox(text)[1]
                    tags = f"\\an8\\pos({x:.2f},{top})\\fs{size}"
                    timed = style["mode"] == "karaoke" and bool(cue.get("words")) and font is base
                    content = karaoke_text(cue, offset, len(text)) if timed else text
                    role_color = cue.get("role", "lead") != "lead" and (style["mode"] == "static" or style["mode"] == "karaoke" and not cue.get("words"))
                    event(cue["start"], cue["end"], content, tags + (f"\\1c{color}\\2c&HFFFFFF&" if timed else f"\\1c{color}" if role_color else ""), markup=timed)
                    if style["mode"] == "sweep":
                        sweep = f"\\1c{color}\\clip({int(left)},0,{int(left)},720)\\t(0,{milliseconds},\\clip({int(left)},0,{math.ceil(right)},720))"
                        event(cue["start"], cue["end"], text, tags + sweep, 1)
            offset += len(token["text"])
        lead = max(project["cues"][index - 1]["start"] if index else 0, cue["start"] - 3)
        if style["next_line"] and lead < cue["start"]:
            base, ruby, groups = layout(cue, language=project["language"],
                                        style={**style, "font_size": 32, "next_line": False})
            for token, x, y in groups:
                for text, font, top in ((token["text"], base, y), (token.get("ruby", ""), ruby, y - ruby.size - 8)):
                    if text:
                        top -= font.getbbox(text)[1]
                        event(lead, cue["start"], text, f"\\an8\\pos({x:.2f},{top})\\fs{sum(font.getmetrics())}\\1c&HCAB9AC&")
        if style["countdown"]:
            lead = max(lead, project["cues"][index - 1]["end"] if index else 0)
            for count in (3, 2, 1):
                start, end = max(lead, cue["start"] - count), cue["start"] - count + 1
                if start < end:
                    font = load_font(font_path(project["language"], style["font_family"]), 48)
                    top = 720 - style["bottom"] - 80 - font.getbbox(str(count))[1]
                    event(start, end, str(count), f"\\an8\\pos(110,{top})\\fs{sum(font.getmetrics())}\\1c{color}")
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
        if not asset.is_relative_to(folder) or asset == folder or not asset.is_file():
            raise ValueError("字幕工程媒体缺失或路径不在工程目录中")
        assets.append(asset)
    ass = folder / f".subtitle-{uuid.uuid4().hex}.ass"
    try:
        write_ass(project, ass)
        target = folder.parent / f"{folder.name}_{uuid.uuid4().hex[:8]}.mp4"
        family = subtitle_style(project)["font_family"]
        options = {"fontsdir": font_path(project["language"], family).parent} if family else {}
        return render(*assets, target, project["key"], runner, subtitles=ass, **options)
    finally:
        ass.unlink(missing_ok=True)
