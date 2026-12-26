"""Editable lyric projects and multilingual ruby subtitle rendering."""
import json
import math
import os
import re
import uuid
import copy
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from functools import lru_cache
from bisect import bisect_left, bisect_right

from .ruby import annotate

MAX_PROJECT_BYTES = 10_000_000
MODELS = ("turbo", "large-v3", "small")
ROLES = ("lead", "male", "female", "duet")
ROLE_COLORS = {"male": "#78C8FF", "female": "#FF91C3", "duet": "#C9A1FF"}
SINGER_PALETTES = {
    "male": ("#78C8FF", "#69D5C5", "#9CAEFF", "#6CB7E6", "#5EEAD4", "#818CF8", "#38BDF8", "#A5B4FC"),
    "female": ("#FF91C3", "#F4AD83", "#DCA5F0", "#F1BE77", "#FB7185", "#C084FC", "#FDBA74", "#F472B6"),
}
STYLE_DEFAULTS = {"mode": "static", "font_size": 48, "color": "#FFD54F", "bottom": 110,
                  "next_line": False, "countdown": True, "font_family": "", "layout": "ktv", "show_chords": False}
HARMONY_LEAD_SECONDS = 2.0
NEXT_LINE_LEAD_SECONDS = 3.0
SINGER_LABELS = {"male": "男声", "female": "女声"}


def is_default_singer_name(singer_id, name):
    role, number = singer_id.split("-", 1)
    label = SINGER_LABELS[role]
    return name.strip() == label or re.sub(r"\s+", "", name) == label + number


def default_singer_names(singer_ids):
    parts = {singer_id: singer_id.split("-", 1) for singer_id in singer_ids}
    counts = Counter(role for role, _ in parts.values())
    return {
        singer_id: SINGER_LABELS[role] + (f" {number}" if counts[role] > 1 else "")
        for singer_id, (role, number) in parts.items()
    }


def save_project(path, project, *, validated=False):
    """Atomically save an editable project without losing the previous revision."""
    if not validated:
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
    try:
        if path.stat().st_size > MAX_PROJECT_BYTES:
            raise ValueError("字幕工程过大")
        project = json.loads(path.read_text(encoding="utf-8"))
        validate(project)
        return project
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError("找不到工程文件，请检查曲库目录或从备份恢复工程") from None
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("字幕工程格式无效") from error


def validate(project, reviewed=False):
    """Reject invalid timing and malformed lyric projects."""
    if not isinstance(project, dict) or project.get("version") != 1:
        raise ValueError("不支持的字幕工程版本")
    for name in ("title", "language", "video", "audio"):
        if not isinstance(project.get(name), str):
            raise ValueError("字幕工程缺少标题、语言或媒体信息")
    if "language_auto" in project and not isinstance(project["language_auto"], bool):
        raise ValueError("自动识别语言设置无效")
    for field in ("song", "artist"):
        if field in project and not isinstance(project[field], str):
            raise ValueError("工程歌名与歌手须为文字")
    from ..media.pipeline import pitch_filter
    pitch_filter(project.get("key"))
    bpm = project.get("bpm")
    if bpm is not None and (type(bpm) not in (int, float) or not 40 <= bpm <= 240):
        raise ValueError("工程拍速须为 40 至 240 BPM")
    if "mix_settings" in project:
        from ..media.production import MixSettings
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
    harmony_end = 0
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
        if is_harmony_cue(cue):
            if not 0 <= start < end <= duration + 0.05 or start < previous or start < harmony_end:
                raise ValueError("字幕须按开始时间排列且在视频时长内；和声歌词之间不可互相重叠")
            previous = start
            harmony_end = end
        else:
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
        if "word_timing_source" in cue and cue["word_timing_source"] not in ("manual", "aligned", "synced_lrc"):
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
    analysis = project.get("singer_analysis", {})
    if not isinstance(analysis, dict):
        raise ValueError("演唱者分析格式无效")
    routes = analysis.get("stem_by_singer", {})
    if not isinstance(routes, dict) or any(
        not isinstance(name, str) or not re.fullmatch(r"(male|female)-[1-9]\d?", name) or stem not in ("male", "female")
        for name, stem in routes.items()
    ):
        raise ValueError("演唱者声轨映射无效")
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
        if any(key in reference and not isinstance(reference[key], str) for key in ("song", "artist")):
            raise ValueError("歌词母本歌名与歌手须为文字")
        for source in reference["sources"]:
            if not isinstance(source, dict) or any(not isinstance(source.get(k), str) for k in ("title", "url")):
                raise ValueError("歌词母本来源格式无效")


def cue_text(cue):
    """Join the visible lyric text independently of ruby readings."""
    return "".join(t["text"] for t in cue["tokens"])


_HARMONY_PREFIX_RE = re.compile(
    r"^[\[\【\(（\s]*(?:和声|合音|伴唱|背景音?|垫音|回声|backing(?:\s+vocals?)?|harmony|ad-?lib)\s*[:：\]\】\)）]\s*",
    re.IGNORECASE,
)
_PAREN_GROUP_RE = re.compile(r"\([^()]*\)|（[^（）]*）")


def is_harmony_text(text):
    """Check whether a lyric line is parenthesized or tagged as background harmony."""
    stripped = text.strip()
    if not stripped:
        return False
    if _HARMONY_PREFIX_RE.match(stripped):
        return True
    if stripped[0] in "(（" and stripped[-1] in ")）":
        return not any(char.isalnum() for char in _PAREN_GROUP_RE.sub("", stripped))
    return False


def is_harmony_cue(cue):
    """Check whether a cue represents background harmony or ad-lib vocals."""
    tokens = cue.get("tokens") if isinstance(cue, dict) else None
    if not isinstance(tokens, list) or not tokens or any(not isinstance(t, dict) or not isinstance(t.get("text"), str) for t in tokens):
        return False
    return is_harmony_text(cue_text(cue))


def strip_harmony_markup(text):
    """Extract sung text inside harmony wrappers for local gap alignment."""
    cleaned = _HARMONY_PREFIX_RE.sub("", text.strip())
    while len(cleaned) >= 2 and (
        (cleaned[0] == "(" and cleaned[-1] == ")") or (cleaned[0] == "（" and cleaned[-1] == "）")
    ):
        inner = cleaned[1:-1].strip()
        if not inner:
            break
        cleaned = inner
    return cleaned


def place_harmony_cues_in_gaps(primary_cues, all_lines, harmony_flags, duration, language, aligned_overrides=None):
    """Place harmony cues on their independent lane without trimming regular lyrics."""
    aligned_overrides = aligned_overrides or {}
    cues = []
    p_cursor = 0
    total = len(all_lines)
    idx = 0
    last_harmony_end = 0.0
    while idx < total:
        if not harmony_flags[idx]:
            cues.append(primary_cues[p_cursor])
            p_cursor += 1
            idx += 1
            continue
        run_start = idx
        while idx < total and harmony_flags[idx]:
            idx += 1
        run_indices = list(range(run_start, idx))
        count = len(run_indices)

        left_cue = primary_cues[p_cursor - 1] if p_cursor > 0 else None
        right_cue = primary_cues[p_cursor] if p_cursor < len(primary_cues) else None
        gap_start = left_cue["end"] if left_cue is not None else 0.0
        gap_end = right_cue["start"] if right_cue is not None else float(duration)
        min_allowed_start = max(last_harmony_end, left_cue["start"] if left_cue is not None else 0.0)
        max_allowed_end = min(float(duration), gap_end)

        # NOTE: Bound estimated harmony duration so unaligned chants do not span long interludes.
        line_texts = [cue_text(all_lines[i]) if isinstance(all_lines[i], dict) else all_lines[i] for i in run_indices]
        weights = [
            max(0.6, min(2.2, 0.18 * max(1, sum(c.isalnum() for c in strip_harmony_markup(txt)))))
            for txt in line_texts
        ]
        weight_sum = sum(weights)
        free_start = max(gap_start, last_harmony_end)
        if max_allowed_end - free_start >= 0.35 * count:
            win_start = free_start
            win_end = max_allowed_end
        elif left_cue is not None and max_allowed_end > min_allowed_start + 0.05 * count:
            lead_pad = min(0.4, (left_cue["end"] - left_cue["start"]) * 0.25)
            win_end = max_allowed_end
            win_start = max(min_allowed_start, round(left_cue["start"] + lead_pad, 3), round(win_end - weight_sum, 3))
        else:
            win_start = max(last_harmony_end, min(free_start, float(duration) - 0.02 * count))
            win_end = min(float(duration), max(max_allowed_end, win_start + 0.02 * count))

        avail = max(0.001 * count, win_end - win_start)
        span = min(avail, weight_sum)
        cursor_time = win_start
        for offset, (line_idx, w) in enumerate(zip(run_indices, weights)):
            override = aligned_overrides.get(line_idx)
            if (
                override is not None
                and override["start"] >= max(last_harmony_end, min_allowed_start)
                and override["end"] <= duration
                and override["start"] < override["end"]
            ):
                cues.append(override)
                last_harmony_end = override["end"]
                cursor_time = max(cursor_time, override["end"])
                continue
            rem_weight = sum(weights[offset:])
            rem_span = min(max(0.001 * (count - offset), win_end - cursor_time), span * (rem_weight / weight_sum))
            piece = rem_span * (w / rem_weight)
            c_start = round(max(last_harmony_end, cursor_time), 3)
            c_end = round(min(float(duration), max(c_start + 0.02, min(win_end, c_start + piece))), 3)
            raw_entry = all_lines[line_idx]
            tokens = copy.deepcopy(raw_entry["tokens"]) if isinstance(raw_entry, dict) else annotate(raw_entry, language)
            item = {
                "start": c_start,
                "end": c_end,
                "tokens": tokens,
                "reviewed": False,
                "alignment": {"uncertain": True, "estimated": True, "probability": 0.0},
            }
            if isinstance(raw_entry, dict) and raw_entry.get("role_source") == "manual" and raw_entry.get("role"):
                item["role"] = raw_entry["role"]
                item["role_source"] = "manual"
                if raw_entry.get("singer_id"):
                    item["singer_id"] = raw_entry["singer_id"]
            cues.append(item)
            last_harmony_end = c_end
            cursor_time = c_end
    cues.sort(key=lambda c: (c["start"], 1 if is_harmony_cue(c) else 0))
    return cues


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


def _map_reference_lines(project, lines):
    """Map sequential lyric lines onto existing cue intervals via character alignment."""
    text = "\n".join(lines)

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
    manual_roles = [False] * len(lines)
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
            if cue.get("role_source") == "manual":
                manual_roles[i] = True

    mapped = []
    for line, timing, singers, is_manual in zip(lines, timings, roles, manual_roles):
        if timing is None or round(timing[0], 3) >= round(timing[1], 3):
            raise ValueError("母本分行过密，无法分配有效时间，请合并短行后重试")
        cue = {"start": round(timing[0], 3), "end": round(timing[1], 3),
               "tokens": annotate(line, project["language"]), "reviewed": False}
        role = next(iter(singers)) if len(singers) == 1 else "duet"
        if role != "lead":
            cue["role"] = role
            cue["role_source"] = "manual" if is_manual else "auto"
        mapped.append(cue)
    return mapped, matcher.ratio()


def replace_lyrics(project, text):
    """Preserve reference lines and estimate their times without letting harmony lines split regular cues."""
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

    harmony_flags = [is_harmony_text(line) for line in lines]
    old_primary = [cue for cue in project["cues"] if not is_harmony_cue(cue)]
    result = copy.deepcopy(project)
    if any(harmony_flags) and not all(harmony_flags) and old_primary:
        primary_lines = [line for line, is_h in zip(lines, harmony_flags) if not is_h]
        primary_cues, ratio = _map_reference_lines({**project, "cues": old_primary}, primary_lines)
        result["cues"] = place_harmony_cues_in_gaps(
            primary_cues, lines, harmony_flags, project["duration"], project["language"]
        )
    else:
        result["cues"], ratio = _map_reference_lines(project, lines)

    def timing_key(cue):
        return cue["start"], cue["end"], cue_text(cue), cue.get("role", "lead")

    locked = {timing_key(cue): cue for cue in project["cues"]
              if cue.get("word_timing_source") in ("manual", "synced_lrc") or cue.get("timing_blocks")}
    for i, cue in enumerate(result["cues"]):
        if original := locked.get(timing_key(cue)):
            result["cues"][i] = {**copy.deepcopy(original), "reviewed": False}
    validate(result)
    return result, ratio


def _import_tokens(text, language):
    if "{" not in text and "}" not in text:
        return annotate(text, language)
    result = []
    for token in parse_notation(text):
        result.extend([token] if token["ruby"] else annotate(token["text"], language))
    return result


_LRC_TIME = r"(\d{1,5}):(\d{1,2}(?:\.\d{1,3})?)"
_LRC_LINE_TAG = re.compile(r"\[" + _LRC_TIME + r"\]")
_LRC_WORD_TAG = re.compile("<" + _LRC_TIME + ">")


def validate_lyrics_text(text, format="txt"):
    limit = 100000 if format == "lrc" else 10000
    if not isinstance(text, str) or len(text) > limit or not text.strip():
        raise ValueError(f"歌词需要包含文字，整首最多 {limit} 字")


def strip_lrc_word_tags(text: str) -> str:
    return _LRC_WORD_TAG.sub("", text)


def _lrc_time(tag, offset=0):
    seconds = float(tag[2])
    if seconds >= 60:
        raise ValueError("LRC 秒数必须小于 60")
    return round(int(tag[1]) * 60 + seconds + offset, 3)


def lrc_rows(text: str, duration: float, *, include_breaks=False) -> list[tuple[float, str, float]]:
    validate_lyrics_text(text, "lrc")
    offset_match = re.search(r"\[offset:([+-]?\d{1,9})\]", text, re.I)
    offset = int(offset_match[1]) / 1000 if offset_match else 0
    timed, breaks = [], set()
    total = expanded = 0
    for line in text.removeprefix("\ufeff").splitlines():
        tags = list(_LRC_LINE_TAG.finditer(line))
        if not tags:
            continue
        lyric = re.sub(r"\[[^\[\]]*\]", "", line).strip()
        plain = strip_lrc_word_tags(lyric).strip()
        if not plain:
            if include_breaks and line.strip() == tags[0][0]:
                stop = _lrc_time(tags[0], offset)
                if 0 < stop < duration:
                    breaks.add(stop)
            continue
        total += len(tags) * (len(plain) + 1)
        expanded += len(tags) * len(lyric)
        if expanded > 100000:
            raise ValueError("LRC 展开后含时间标签最多 100000 字")
        if total - 1 > 10000:
            raise ValueError("LRC 展开后歌词最多 10000 字")
        base = _lrc_time(tags[0])
        for tag in tags:
            start = _lrc_time(tag, offset)
            timed.append((start, lyric, round(start - base, 3)))
    if timed and breaks:
        breaks.difference_update(start for start, _, _ in timed)
        timed.extend((stop, "", 0.) for stop in breaks)
    timed.sort(key=lambda row: row[0])
    if not timed or any(not 0 <= start < duration or i and start <= timed[i - 1][0]
                        for i, (start, _, _) in enumerate(timed)):
        raise ValueError("LRC 时间须递增、没有重复且位于歌曲内")
    return timed


def _lrc_cue(start, end, lyric, shift, language):
    plain = strip_lrc_word_tags(lyric).strip()
    if re.search(r"<\d+:", plain):
        raise ValueError("LRC 逐字时间格式应为 <分:秒.毫秒>")
    cue = {"start": start, "end": end, "tokens": _import_tokens(plain, language), "reviewed": False}
    if len(cue_text(cue)) > 500:
        raise ValueError("每行字幕最多 500 字")
    tags = list(_LRC_WORD_TAG.finditer(lyric))
    if not tags:
        return cue

    words, cursor = [], 0
    for tag in [*tags, None]:
        boundary = _lrc_time(tag, shift) if tag else end
        if not start <= boundary <= end:
            raise ValueError("LRC 逐字时间必须依次排列且位于本句范围内")
        part = lyric[cursor:tag.start() if tag else None]
        if part.strip():
            visible = "".join(token["text"] for token in parse_notation(part))
            words.append({"text": visible, "start": start, "end": boundary})
        elif words:
            words[-1]["text"] += part
        if tag:
            start, cursor = boundary, tag.end()
    words[0]["text"] = words[0]["text"].lstrip()
    words[-1]["text"] = words[-1]["text"].rstrip()
    cue.update(end=words[-1]["end"], words=words, word_timing_source="synced_lrc")
    validate_words(cue)
    return cue


def imported_cues(text, duration, language, format="txt"):
    if format == "lrc":
        rows = lrc_rows(text, duration, include_breaks=True)
        return [_lrc_cue(start, rows[i + 1][0] if i + 1 < len(rows) else duration, lyric, shift, language)
                for i, (start, lyric, shift) in enumerate(rows) if lyric]
    if format != "txt":
        raise ValueError("请选择 TXT 或 LRC 歌词")
    validate_lyrics_text(text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    step = duration / len(lines)
    return [{"start": round(i * step, 3), "end": round((i + 1) * step, 3),
             "tokens": _import_tokens(line, language), "reviewed": False,
             "alignment": {"uncertain": True, "estimated": True, "probability": 0}}
            for i, line in enumerate(lines)]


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
    harmony = is_harmony_cue(cue)
    size = max(18, round(style["font_size"] * 0.75)) if harmony else style["font_size"]
    max_ratio = 0.88 if harmony else (0.82 if style["layout"] == "ktv" else 0.92)
    while size >= 16:
        base = load_font(font_path(language, style.get("font_family", "")), size)
        ruby = load_font(font_path(language, style.get("font_family", "")), max(9, size // 2))
        widths = [max(base.getlength(t["text"]), ruby.getlength(t.get("ruby", ""))) + 3 for t in cue["tokens"]]
        if sum(widths) <= width * max_ratio:
            break
        size -= 2
    if sum(widths) > width * max_ratio:
        raise ValueError("字幕行过长，请拆分为多行并调整时间")
    gap = max(80, style["font_size"] + 40) if style["next_line"] else 0
    if harmony:
        gap += max(76, round(style["font_size"] * 1.55))
    elif cue.get("role") == "male":
        gap += max(100, round(style["font_size"] * 1.8))
    x = (width - sum(widths)) / 2
    if style["layout"] == "ktv" and not harmony:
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
    if is_harmony_cue(cue) and cue.get("role_source") != "manual":
        return "#DFD2FF"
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
    next_start = cues[index]["start"]
    if index == 0:
        return max(0, next_start - 3) if next_start > 0 else None
    previous_end = max(cue["end"] for cue in cues[:index])
    return next_start - 3 if next_start - previous_end > 20 else None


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
    for word in cue.get("words") or cue.get("timing_blocks", []):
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


def export_timeline(project, tempo, offset=0):
    snapshot = copy.deepcopy(project)
    for key in ("revision", "source_fingerprint", "practice_bookmarks"):
        snapshot.pop(key, None)
    snapshot["duration"] = snapshot["duration"] / tempo + offset

    def retime(item):
        item["start"] = item["start"] / tempo + offset
        item["end"] = item["end"] / tempo + offset

    for cue in snapshot["cues"]:
        retime(cue)
        for word in [*cue.get("words", []), *cue.get("timing_blocks", [])]:
            retime(word)
    for segment in ((snapshot.get("harmony") or {}).get("analysis") or {}).get("segments", []):
        retime(segment)
    return snapshot


def write_ass(project, path, *, count_in=None):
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
    lead = count_in.seconds if count_in else 0

    def event(start, end, text, tags, layer=0, markup=False, offset=lead):
        lines.append(f"Dialogue: {layer},{ass_time(start + offset)},{ass_time(end + offset)},Default,,0,0,0,,{{{tags}}}" + (text if markup else ass_text(text)))

    if lead:
        tags = r"\an5\pos(640,360)\fs168\b1\bord0\shad0"
        if count_in.beats:
            bars = sum(beat == 1 for _, beat in count_in.beats)
            bar = 0
            for index, (start, beat) in enumerate(count_in.beats):
                end = count_in.beats[index + 1][0] if index + 1 < len(count_in.beats) else lead
                if beat == 1:
                    bar += 1
                event(start, end, str(beat), tags + (r"\1c&H8CEB80&" if beat == 1 else ""), offset=0)
                if bars > 1:
                    event(start, end, f"{bar} / {bars}", r"\an5\pos(640,490)\fs44\bord0\shad0", offset=0)
        else:
            for number in range(math.ceil(lead), 0, -1):
                event(max(0, lead - number), lead - number + 1, str(number), tags, offset=0)

    regular_indices = [i for i, item in enumerate(project["cues"]) if not is_harmony_cue(item)]
    regular_rank = {idx: pos for pos, idx in enumerate(regular_indices)}
    regular_cues = [project["cues"][i] for i in regular_indices]
    harmony_indices = [i for i, item in enumerate(project["cues"]) if is_harmony_cue(item)]
    voices = [cue for cue in project["cues"] if cue.get("role") in ("male", "female")
              and (cue.get("role_source") == "manual" or not is_harmony_cue(cue))]
    defaults = default_singer_names(cue["singer_id"] for cue in voices if cue.get("singer_id"))
    solo = len({cue["role"] for cue in voices}) <= 1 and len(defaults) <= 1
    for index, cue in enumerate(project["cues"]):
        harmony = is_harmony_cue(cue)
        rgb = cue_color(project, cue, style)[1:]
        color = "&H" + rgb[4:6] + rgb[2:4] + rgb[:2] + "&"
        side = "center" if harmony else cue_side(cue, regular_rank[index], style)
        base, ruby, groups = layout(cue, language=project["language"], style={**style, "_side": side})
        left, right = lyric_bounds(base, ruby, groups)
        singer_id = cue.get("singer_id")
        singer_label = project.get("singers", {}).get(singer_id, {}).get("display_name")
        if not singer_label or is_default_singer_name(singer_id, singer_label):
            singer_label = None if solo else defaults.get(singer_id)
        if harmony and cue.get("role_source") != "manual":
            top = max(20, groups[0][2] - ruby.size - 28)
            event(cue["start"], cue["end"], "和声", f"\\an8\\pos(640,{top:.0f})\\fs22\\1c{color}", 2)
        elif singer_label:
            x = 640 if harmony else (max(40, left) if side == "left" else min(1240, right))
            anchor = 8 if harmony else (7 if side == "left" else 9)
            top = max(20, groups[0][2] - ruby.size - (90 if style["show_chords"] and not harmony else 35))
            event(cue["start"], cue["end"], singer_label,
                  f"\\an{anchor}\\pos({x:.0f},{top:.0f})\\fs26\\1c{color}", 2)
        milliseconds = round((cue["end"] - cue["start"]) * 1000)
        mode = style["mode"]
        if mode == "karaoke" and not (cue.get("words") or cue.get("timing_blocks")):
            confirmed = cue.get("reviewed") and not (cue.get("alignment") or {}).get("estimated")
            mode = "sweep" if confirmed else "static"
        offset = 0
        for token, x, y in groups:
            for text, font, top in ((token["text"], base, y), (token.get("ruby", ""), ruby, y - ruby.size - 8)):
                if text:
                    # NOTE: libass sizes the font by line height; Pillow uses em pixels.
                    size = sum(font.getmetrics())
                    top -= font.getbbox(text)[1]
                    tags = f"\\an8\\pos({x:.2f},{top})\\fs{size}"
                    timed = mode == "karaoke" and font is base
                    content = karaoke_text(cue, offset, len(text)) if timed else text
                    role_color = mode == "static" and (harmony or cue.get("role", "lead") != "lead" or "lead" in project.get("role_colors", {}))
                    event(cue["start"], cue["end"], content, tags + (f"\\1c{color}\\2c&HFFFFFF&" if timed else f"\\1c{color}" if role_color else ""), markup=timed)
                    if mode == "sweep":
                        sweep = f"\\1c{color}\\clip({int(left)},0,{int(left)},720)\\t(0,{milliseconds},\\clip({int(left)},0,{math.ceil(right)},720))"
                        event(cue["start"], cue["end"], text, tags + sweep, 1)
            offset += len(token["text"])
        if style["show_chords"] and not harmony:
            for item in (project.get("harmony") or {}).get("analysis", {}).get("segments", []):
                label = chord_label(item)
                start, end = max(cue["start"], item["start"]), min(cue["end"], item["end"])
                if label and start < end:
                    x = max(40, left)
                    top = max(20, groups[0][2] - ruby.size - 55)
                    event(start, end, label, f"\\an8\\pos({x:.0f},{top:.0f})\\fs32\\1c&H9BE2FF&")
        prev_harmony = next((project["cues"][i] for i in reversed(harmony_indices) if i < index), None)
        harm_lead = max(0.0, prev_harmony["end"] if prev_harmony else 0.0, cue["start"] - HARMONY_LEAD_SECONDS)
        est_placeholder = (cue.get("alignment") or {}).get("estimated") and cue["end"] - cue["start"] < 0.5
        if harmony and not est_placeholder and harm_lead < cue["start"]:
            if cue.get("role_source") != "manual":
                top = max(20, groups[0][2] - ruby.size - 28)
                event(harm_lead, cue["start"], "和声", f"\\an8\\pos(640,{top:.0f})\\fs22\\1c&HCAB9AC&\\1a&H38&\\fad(220,0)", 2)
            elif singer_label:
                top = max(20, groups[0][2] - ruby.size - 35)
                event(harm_lead, cue["start"], singer_label,
                      f"\\an8\\pos(640,{top:.0f})\\fs26\\1c&HCAB9AC&\\1a&H38&\\fad(220,0)", 2)
            for token, x, y in groups:
                for text, font, top in ((token["text"], base, y), (token.get("ruby", ""), ruby, y - ruby.size - 8)):
                    if text:
                        size = sum(font.getmetrics())
                        top -= font.getbbox(text)[1]
                        event(harm_lead, cue["start"], text,
                              f"\\an8\\pos({x:.2f},{top})\\fs{size}\\1c&HCAB9AC&\\1a&H38&\\fad(220,0)")
        prev_regular = next((project["cues"][i] for i in reversed(regular_indices) if i < index), None)
        lead = max(prev_regular["start"] if prev_regular else 0, cue["start"] - NEXT_LINE_LEAD_SECONDS)
        if style["layout"] == "ktv" and prev_regular and cue["start"] <= prev_regular["end"] + NEXT_LINE_LEAD_SECONDS:
            lead = prev_regular["start"]
        if not harmony and prev_regular and style["next_line"] and lead < cue["start"]:
            base, ruby, groups = layout(cue, language=project["language"],
                                        style={**style, "font_size": 32, "next_line": False, "_side": side})
            preview_left, preview_right = lyric_bounds(base, ruby, groups)
            if singer_label:
                x = max(40, preview_left) if side == "left" else min(1240, preview_right)
                top = max(20, groups[0][2] - ruby.size - 35)
                event(lead, cue["start"], singer_label,
                      f"\\an{7 if side == 'left' else 9}\\pos({x:.0f},{top:.0f})\\fs22\\1c&HCAB9AC&")
            for token, x, y in groups:
                for text, font, top in ((token["text"], base, y), (token.get("ruby", ""), ruby, y - ruby.size - 8)):
                    if text:
                        top -= font.getbbox(text)[1]
                        event(lead, cue["start"], text, f"\\an8\\pos({x:.2f},{top})\\fs{sum(font.getmetrics())}\\1c&HCAB9AC&")
        countdown_start = gap_countdown_start(regular_cues, regular_rank[index]) if style["countdown"] and not harmony else None
        if countdown_start is not None:
            step = (cue["start"] - countdown_start) / 3
            font = load_font(font_path(project["language"], style["font_family"]), 38)
            left = (1280 - font.getlength("● ● ●")) / 2
            top = 720 - style["bottom"] - 80
            for count in (3, 2, 1):
                start, end = cue["start"] - count * step, cue["start"] - (count - 1) * step
                dots = " ".join("●" for _ in range(count))
                x = left + font.getlength(dots) / 2
                if ass_time(start) != ass_time(end):
                    event(start, end, dots, f"\\an8\\pos({x:.0f},{max(12, top)})\\fs{sum(font.getmetrics())}\\1c{countdown_color}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
