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

MAX_PROJECT_BYTES = 10_000_000
MODELS = ("turbo", "large-v3", "small")
LANGUAGES = {"自动": None, "日语": "ja", "中文": "zh", "英语": "en", "韩语": "ko", "法语": "fr", "西班牙语": "es", "德语": "de", "俄语": "ru", "意大利语": "it", "葡萄牙语": "pt", "泰语": "th"}
ROLES = ("lead", "male", "female", "duet")
ROLE_COLORS = {"male": "#78C8FF", "female": "#FF91C3", "duet": "#C9A1FF"}
SINGER_PALETTES = {"male": ("#78C8FF", "#69D5C5", "#9CAEFF", "#6CB7E6"),
                   "female": ("#FF91C3", "#F4AD83", "#DCA5F0", "#F1BE77")}
STYLE_DEFAULTS = {"mode": "static", "font_size": 48, "color": "#FFD54F", "bottom": 110,
                  "next_line": False, "countdown": False, "font_family": "", "layout": "ktv", "show_chords": False}


def save_project(path, project):
    """Atomically save an editable project without losing the previous revision."""
    validate(project)
    path = Path(path)
    temp = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
        if temp.stat().st_size > MAX_PROJECT_BYTES:
            raise ValueError("字幕工程过大")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load_project(path):
    """Load and validate the versioned subtitle project."""
    path = Path(path)
    if path.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("字幕工程过大")
    try:
        project = json.loads(path.read_text(encoding="utf-8"))
        validate(project)
        return project
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("字幕工程格式无效") from error


def validate(project, reviewed=False):
    """Reject invalid timing and malformed lyric projects."""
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
    bookmarks = project.get("practice_bookmarks", [])
    if not isinstance(bookmarks, list) or len(bookmarks) > 200:
        raise ValueError("练习书签最多支持 200 项")
    seen = set()
    fields = {"id", "name", "start", "end", "rate", "repeats", "count_in", "bpm", "rest"}
    for bookmark in bookmarks:
        if not isinstance(bookmark, dict) or set(bookmark) != fields:
            raise ValueError("练习书签字段无效")
        identifier, name = bookmark["id"], bookmark["name"]
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", identifier) or identifier in seen:
            raise ValueError("练习书签编号无效或重复")
        seen.add(identifier)
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or any(ord(char) < 32 for char in name):
            raise ValueError("练习书签名称需为 1 至 80 字")
        if any(type(bookmark[key]) not in (int, float) or not math.isfinite(bookmark[key]) for key in ("start", "end", "rate", "bpm", "rest")):
            raise ValueError("练习参数须为有限数值")
        if not 0 <= bookmark["start"] < bookmark["end"] <= duration or not .5 <= bookmark["rate"] <= 1.5:
            raise ValueError("练习区间或速度无效")
        if not 40 <= bookmark["bpm"] <= 240 or not 0 <= bookmark["rest"] <= 30:
            raise ValueError("预备拍或休息时间无效")
        if type(bookmark["repeats"]) is not int or not 1 <= bookmark["repeats"] <= 100 or type(bookmark["count_in"]) is not int or not 0 <= bookmark["count_in"] <= 12:
            raise ValueError("练习次数或预备拍数无效")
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
        singer_id = cue.get("singer_id")
        if singer_id is not None and (not isinstance(singer_id, str) or not re.fullmatch(r"(male|female)-[1-9]\d?", singer_id)
                                      or not singer_id.startswith(role + "-")):
            raise ValueError("演唱者编号与歌词角色不匹配")
        if cue.get("role_source") is not None and cue["role_source"] not in ("auto", "manual"):
            raise ValueError("歌词角色来源无效")
        for field in ("role_score", "singer_score"):
            score = cue.get(field)
            if score is not None and (type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1):
                raise ValueError("演唱者匹配分数无效")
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
        if "timing_blocks" in cue:
            validate_words({**cue, "words": cue["timing_blocks"]})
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
    singers = project.get("singers", {})
    if not isinstance(singers, dict) or len(singers) > 40:
        raise ValueError("演唱者名单无效")
    role_colors = project.get("role_colors", {})
    if not isinstance(role_colors, dict) or any(role not in ROLES or not isinstance(color, str)
                                                or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color)
                                                for role, color in role_colors.items()):
        raise ValueError("歌词角色颜色无效")
    for singer_id, singer in singers.items():
        if not isinstance(singer_id, str) or not re.fullmatch(r"(male|female)-[1-9]\d?", singer_id) or not isinstance(singer, dict):
            raise ValueError("演唱者编号无效")
        name = singer.get("display_name")
        if not isinstance(name, str) or not name.strip() or len(name) > 40 or any(ord(char) < 32 for char in name):
            raise ValueError("演唱者显示名需为 1 至 40 字")
        color = singer.get("color")
        if color is not None and (not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color)):
            raise ValueError("演唱者颜色无效")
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
        cue.pop("timing_blocks", None)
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
    if language != "ja" and not re.search(r"[\u3040-\u309f]", text):
        return [{"text": text, "ruby": ""}]
    from pykakasi import kakasi
    items = kakasi().convert(text)
    for index, item in enumerate(items[:-1]):
        if item["orig"] == "密" and items[index + 1]["orig"].startswith("やか"):
            item["hira"] = "ひそ"
    return [{"text": item["orig"], "ruby": item["hira"] if re.search(r"[\u3400-\u9fff々]", item["orig"]) else ""}
            for item in items if item["orig"]]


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


def imported_cues(text, duration, language, format="txt"):
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 10000:
        raise ValueError("歌词需要包含文字，整首最多 10000 字")
    if format == "txt":
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        step = duration / len(lines)
        return [{"start": round(i * step, 3), "end": round((i + 1) * step, 3),
                 "tokens": annotate(line, language), "reviewed": False,
                 "alignment": {"uncertain": True, "estimated": True, "probability": 0}}
                for i, line in enumerate(lines)]
    if format != "lrc":
        raise ValueError("请选择 TXT 或 LRC 歌词")
    offset_match = re.search(r"\[offset:([+-]?\d+)\]", text, re.I)
    offset = int(offset_match[1]) / 1000 if offset_match else 0
    timed = []
    for line in text.splitlines():
        tags = list(re.finditer(r"\[(\d+):(\d{1,2})(?:\.(\d{1,3}))?\]", line))
        lyric = re.sub(r"\[[^\]]*\]", "", line).strip()
        if not lyric:
            continue
        for tag in tags:
            if int(tag[2]) >= 60:
                raise ValueError("LRC 秒数必须小于 60")
            start = round(int(tag[1]) * 60 + int(tag[2]) + float("0." + (tag[3] or "0")) + offset, 3)
            timed.append((start, lyric))
    timed.sort(key=lambda row: row[0])
    if not timed or any(start < 0 or start >= duration or i and start <= timed[i - 1][0]
                        for i, (start, _) in enumerate(timed)):
        raise ValueError("LRC 时间须递增、没有重复且位于歌曲内")
    return [{"start": start, "end": timed[i + 1][0] if i + 1 < len(timed) else duration,
             "tokens": parse_notation(lyric), "reviewed": False}
            for i, (start, lyric) in enumerate(timed)]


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
    if style["layout"] not in ("center", "ktv") or type(style["show_chords"]) is not bool:
        raise ValueError("歌词布局或和弦设置无效")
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
        if sum(widths) <= width * (0.82 if style["layout"] == "ktv" else 0.92):
            break
        size -= 2
    if sum(widths) > width * (0.82 if style["layout"] == "ktv" else 0.92):
        raise ValueError("字幕行过长，请拆分为多行并调整时间")
    gap = max(80, style["font_size"] + 40) if style["next_line"] else 0
    if cue.get("role") == "male":
        gap += max(100, round(style["font_size"] * 1.8))
    x = (width - sum(widths)) / 2
    if style["layout"] == "ktv":
        x = width * .05 if style.get("_side", "left") == "left" else width * .95 - sum(widths)
    y = height - max(style["bottom"], size + 30) - gap
    return base, ruby, [(t, (x := x + w) - w / 2, y) for t, w in zip(cue["tokens"], widths)]


def chord_label(segment):
    """Name a confirmed chord segment for lyric-side captions."""
    names = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
    suffix = {"maj": "", "min": "m", "7": "7", "maj7": "maj7", "min7": "m7", "dim": "dim", "sus2": "sus2", "sus4": "sus4"}
    root, quality = segment.get("root"), segment.get("quality")
    return names[root] + suffix[quality] if type(root) is int and 0 <= root < 12 and quality in suffix else ""


def cue_color(project, cue, style):
    """Resolve a singer's lyric color consistently for preview and export."""
    role = cue.get("role", "lead")
    singer_id = cue.get("singer_id")
    singer = project.get("singers", {}).get(singer_id, {}) if singer_id else {}
    configured = singer.get("color") or project.get("role_colors", {}).get(role)
    if configured:
        return configured
    palette = SINGER_PALETTES.get(role)
    if palette:
        number = int(singer_id.split("-")[1]) if singer_id else 1
        return palette[(number - 1) % len(palette)]
    return ROLE_COLORS.get(role, style["color"])


def preview(cue, language="ja", style=None, progress=0, full_frame=False):
    """Render a ruby layout preview using the same text measurements as export."""
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", (1280, 720 if full_frame else 240), "#17202d")
    draw = ImageDraw.Draw(picture)
    style = {**(style or STYLE_DEFAULTS)}
    style["color"] = style.get("_cue_color") or ROLE_COLORS.get(cue.get("role"), style["color"])
    base, ruby, groups = layout(cue, language=language, style=style)
    for token, x, y in groups:
        top = y if full_frame else {"male": 65, "female": 170}.get(cue.get("role"), 90)
        fill = style["color"] if style.get("_has_role_color", cue.get("role", "lead") != "lead") and (style["mode"] == "static" or style["mode"] == "karaoke" and not cue.get("words")) else "white"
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


def cue_side(cue, index, style):
    """Place successive KTV lines on alternating sides."""
    if style["layout"] == "ktv":
        return "right" if index % 2 else "left"
    return "left" if cue.get("role") == "male" or cue.get("role") not in ("male", "female") and index % 2 == 0 else "right"


def gap_countdown_start(cues, index):
    """Return the three-second cue after an instrumental gap longer than 20 seconds."""
    if index == 0:
        return None
    next_start = cues[index]["start"]
    previous_end = max(cue["end"] for cue in cues[:index])
    return next_start - 3 if next_start - previous_end > 20 else None


def preview_scene(project, position, full_frame=False):
    """Render the active lyric, approaching line and gap countdown at a playhead."""
    from PIL import Image, ImageDraw, ImageChops
    style = subtitle_style(project)
    picture = Image.new("RGB", (1280, 720 if full_frame else 240), "#17202d")
    current = [c for c in project["cues"] if c["start"] <= position < c["end"]]
    upcoming = next((c for c in project["cues"] if c["start"] > position), None)
    for cue in current:
        index = project["cues"].index(cue)
        side = cue_side(cue, index, style)
        cue_style = {**style, "_side": side, "_cue_color": cue_color(project, cue, style),
                     "_has_role_color": cue.get("role", "lead") != "lead" or "lead" in project.get("role_colors", {})}
        rendered = preview(cue, project["language"], cue_style, (position - cue["start"]) / (cue["end"] - cue["start"]), full_frame)
        mask = ImageChops.difference(rendered, Image.new("RGB", rendered.size, "#17202d")).convert("L").point(lambda p: 255 if p else 0)
        picture.paste(rendered, (0, 0), mask)
    draw = ImageDraw.Draw(picture)
    if style["show_chords"] and current:
        segments = (project.get("harmony") or {}).get("analysis", {}).get("segments", [])
        segment = next((item for item in segments if item["start"] <= position < item["end"] and chord_label(item)), None)
        if segment:
            font = load_font(font_path(project["language"], style["font_family"]), 28)
            for cue in current:
                index = project["cues"].index(cue)
                side = cue_side(cue, index, style)
                base, ruby, groups = layout(cue, language=project["language"], style={**style, "_side": side})
                left, _ = lyric_bounds(base, ruby, groups)
                top = max(12, groups[0][2] - ruby.size - 55) if full_frame else {"male": 12, "female": 115}.get(cue.get("role"), 35)
                draw.text((max(40, left), top), chord_label(segment), font=font,
                          fill="#FFE29B", stroke_width=1, stroke_fill="black")
    if upcoming:
        if style["next_line"] and len(current) < 2 and (upcoming["start"] - position <= 3 or style["layout"] == "ktv" and current):
            index = project["cues"].index(upcoming)
            side = cue_side(upcoming, index, style)
            base, ruby, groups = layout(upcoming, language=project["language"],
                                        style={**style, "font_size": 32, "next_line": False, "_side": side})
            singer = project.get("singers", {}).get(upcoming.get("singer_id"), {})
            if singer:
                bounds = lyric_bounds(base, ruby, groups)
                x = max(40, bounds[0]) if side == "left" else min(1240, bounds[1])
                top = (groups[0][2] - ruby.size - 35) if full_frame else 155
                font = load_font(font_path(project["language"], style["font_family"]), 22)
                draw.text((x, top), singer["display_name"], font=font, fill="#acb9ca",
                          anchor="lt" if side == "left" else "rt", stroke_width=1, stroke_fill="black")
            for token, x, y in groups:
                top = y if full_frame else 195
                draw.text((x, top), token["text"], font=base,
                          fill="#acb9ca", anchor="mt", stroke_width=2, stroke_fill="black")
                draw.text((x, top - ruby.size - 8), token.get("ruby", ""), font=ruby,
                          fill="#acb9ca", anchor="mt", stroke_width=1, stroke_fill="black")
        countdown_start = gap_countdown_start(project["cues"], project["cues"].index(upcoming))
        if style["countdown"] and not current and countdown_start is not None and countdown_start <= position < upcoming["start"]:
            dots = " ".join("●" for _ in range(math.ceil(upcoming["start"] - position)))
            top = 720 - style["bottom"] - 80 if full_frame else 90
            font = load_font(font_path(project["language"], style["font_family"]), 48)
            left = (1280 - font.getlength("● ● ●")) / 2
            draw.text((left + font.getlength(dots) / 2, top), dots, font=font, fill=style["color"], anchor="mt")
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
    """Move selected timings atomically, preserving gaps and word timing."""
    result = copy.deepcopy(project)
    for index in indices:
        cue = result["cues"][index]
        cue.update(start=round(cue["start"] + seconds, 3), end=round(cue["end"] + seconds, 3), reviewed=False)
        for word in [*cue.get("words", []), *cue.get("timing_blocks", [])]:
            word.update(start=round(word["start"] + seconds, 3), end=round(word["end"] + seconds, 3))
        cue.pop("alignment", None)
    result["cues"].sort(key=lambda c: c["start"])
    validate(result)
    return result


def export_text(project, path):
    """Export ASS, SRT or LRC with original line order and repetitions."""
    validate(project)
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
    """Build positioned ASS lyric, ruby and optional chord events."""
    validate(project)
    from PIL import ImageFont
    style = subtitle_style(project)
    family = ImageFont.truetype(str(font_path(project["language"], style["font_family"])), 48).getname()[0]
    rgb = style["color"][1:]
    color = "&H" + rgb[4:6] + rgb[2:4] + rgb[:2] + "&"
    countdown_color = color
    lines = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1280", "PlayResY: 720", "WrapStyle: 2", "",
             "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             f"Style: Default,{family},48,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,8,0,0,0,1", "",
             "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    def event(start, end, text, tags, layer=0, markup=False):
        lines.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{{{tags}}}" + (text if markup else ass_text(text)))
    for index, cue in enumerate(project["cues"]):
        rgb = cue_color(project, cue, style)[1:]
        color = "&H" + rgb[4:6] + rgb[2:4] + rgb[:2] + "&"
        side = cue_side(cue, index, style)
        base, ruby, groups = layout(cue, language=project["language"], style={**style, "_side": side})
        left, right = lyric_bounds(base, ruby, groups)
        singer_id = cue.get("singer_id")
        singer = project.get("singers", {}).get(singer_id, {}) if singer_id else {}
        if singer:
            x = max(40, left) if side == "left" else min(1240, right)
            anchor = 7 if side == "left" else 9
            top = max(20, groups[0][2] - ruby.size - (90 if style["show_chords"] else 35))
            event(cue["start"], cue["end"], singer["display_name"],
                  f"\\an{anchor}\\pos({x:.0f},{top:.0f})\\fs26\\1c{color}", 2)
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
                    role_color = (cue.get("role", "lead") != "lead" or "lead" in project.get("role_colors", {})) and (style["mode"] == "static" or style["mode"] == "karaoke" and not cue.get("words"))
                    event(cue["start"], cue["end"], content, tags + (f"\\1c{color}\\2c&HFFFFFF&" if timed else f"\\1c{color}" if role_color else ""), markup=timed)
                    if style["mode"] == "sweep":
                        sweep = f"\\1c{color}\\clip({int(left)},0,{int(left)},720)\\t(0,{milliseconds},\\clip({int(left)},0,{math.ceil(right)},720))"
                        event(cue["start"], cue["end"], text, tags + sweep, 1)
            offset += len(token["text"])
        if style["show_chords"]:
            for item in (project.get("harmony") or {}).get("analysis", {}).get("segments", []):
                label = chord_label(item)
                start, end = max(cue["start"], item["start"]), min(cue["end"], item["end"])
                if label and start < end:
                    x = max(40, left)
                    top = max(20, groups[0][2] - ruby.size - 55)
                    event(start, end, label, f"\\an8\\pos({x:.0f},{top:.0f})\\fs32\\1c&H9BE2FF&")
        lead = max(project["cues"][index - 1]["start"] if index else 0, cue["start"] - 3)
        if style["next_line"] and lead < cue["start"]:
            base, ruby, groups = layout(cue, language=project["language"],
                                        style={**style, "font_size": 32, "next_line": False, "_side": side})
            preview_left, preview_right = lyric_bounds(base, ruby, groups)
            preview_ranges = [(lead, cue["start"])]
            if style["layout"] == "ktv" and index:
                previous = project["cues"][index - 1]
                previous_end = min(previous["end"], cue["start"])
                if previous_end >= lead:
                    preview_ranges = [(previous["start"], cue["start"])]
                elif previous["start"] < previous_end:
                    preview_ranges.insert(0, (previous["start"], previous_end))
            for start, end in preview_ranges:
                if singer:
                    x = max(40, preview_left) if side == "left" else min(1240, preview_right)
                    top = max(20, groups[0][2] - ruby.size - 35)
                    event(start, end, singer["display_name"],
                          f"\\an{7 if side == 'left' else 9}\\pos({x:.0f},{top:.0f})\\fs22\\1c&HCAB9AC&")
                for token, x, y in groups:
                    for text, font, top in ((token["text"], base, y), (token.get("ruby", ""), ruby, y - ruby.size - 8)):
                        if text:
                            top -= font.getbbox(text)[1]
                            event(start, end, text, f"\\an8\\pos({x:.2f},{top})\\fs{sum(font.getmetrics())}\\1c&HCAB9AC&")
        countdown_start = gap_countdown_start(project["cues"], index)
        if style["countdown"] and countdown_start is not None:
            for count in (3, 2, 1):
                start, end = cue["start"] - count, cue["start"] - count + 1
                dots = " ".join("●" for _ in range(count))
                font = load_font(font_path(project["language"], style["font_family"]), 48)
                left = (1280 - font.getlength("● ● ●")) / 2
                x = left + font.getlength(dots) / 2
                top = 720 - style["bottom"] - 80 - font.getbbox(dots)[1]
                event(start, end, dots, f"\\an8\\pos({x:.0f},{top})\\fs{sum(font.getmetrics())}\\1c{countdown_color}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def export_project(path, runner):
    """Burn approved subtitles into a new MP4 while preserving project assets."""
    from .pipeline import render
    project = load_project(path)
    validate(project)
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
