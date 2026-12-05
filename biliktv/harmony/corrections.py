import copy
import math

from .harmony_structure import make_bars


def derive_correction(analysis, correction):
    structure = analysis.get("structure")
    if not structure:
        raise ValueError("节拍校正需要已有结构化分析")
    duration = analysis["duration"]
    edges = correction["beats"]
    if (len(edges) < 2 or edges[0] != 0 or abs(edges[-1] - duration) > 1e-6
            or any(not math.isfinite(a) or not 0 <= a < b <= duration for a, b in zip(edges, edges[1:]))):
        raise ValueError("校正拍点须严格递增，从零覆盖到歌曲末尾")
    edge_set = set(edges)
    sections = correction["meter_sections"]
    if (any(s["start"] not in edge_set or s["start"] >= duration for s in sections)
            or any(a["start"] >= b["start"] for a, b in zip(sections, sections[1:]))):
        raise ValueError("首拍与拍号变化须位于不同的歌曲拍点")
    bars = make_bars(edges, [b["start"] for b in structure["bars"]], sections)
    boundaries = {bar["start"] for bar in bars} | {duration}
    previous = 0
    for interval in correction["local_keys"]:
        if not previous <= interval["start"] < interval["end"] <= duration or interval["start"] not in boundaries or interval["end"] not in boundaries:
            raise ValueError("局部调性须有序、无重叠并覆盖完整小节")
        previous = interval["end"]
    for bar in bars:
        original = next((b for b in structure["bars"] if b["start"] <= bar["start"] < b["end"]), None)
        bar["key"] = copy.deepcopy(original["key"]) if original else None
        override = next((k for k in correction["local_keys"] if k["start"] <= bar["start"] < k["end"]), None)
        if override:
            bar["key"] = {**override["key"], "confidence": 1., "reviewed": True}
    return {**correction, "bars": bars}


def effective_structure(analysis, require_confirmed=False):
    correction = analysis.get("structure_correction")
    if correction:
        if require_confirmed and not correction["confirmed"]:
            raise ValueError("节拍校正尚未确认应用，请先在和声页复核并保存")
        return {**analysis["structure"], "beats": correction["beats"], "bars": correction["bars"],
                "meter_sections": correction["meter_sections"], "manual": True}
    return analysis.get("structure")
