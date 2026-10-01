import bisect
import csv
import io
import json
import struct
import zipfile


# region Time events
def rhythm_events(analysis):
    structure = analysis.get("structure") or {}
    bars = structure.get("bars", [])
    starts = [bar["start"] for bar in bars]
    meters = structure.get("meter_sections", [])
    points = structure.get("beats", [])[1:-1]
    beats = []
    for position, time in enumerate(points):
        index = bisect.bisect_right(starts, time) - 1
        bar = bars[index] if index >= 0 else None
        beats.append({"time_s": time, "bar_number": index + 1 if bar else None,
                      "beat_in_bar": position - bisect.bisect_left(points, bar["start"]) + 1 if bar else None,
                      "is_downbeat": bool(bar and abs(bar["start"] - time) < 1e-6),
                      "review_status": "pending"})
    tempos = []
    for index, (start, end) in enumerate(zip(points, points[1:])):
        tempos.append({"start_s": 0.0 if index == 0 else start,
                       "end_s": analysis["duration"] if index == len(points) - 2 else end,
                       "bpm": 60 / (end - start), "beat_unit": "quarter_note",
                       "beat_unit_source": "manual_meter" if meters and start >= meters[0]["start"] else "assumed",
                       "interpolation": "constant", "review_status": "pending"})
    return beats, tempos, [{"start_s": m["start"], "numerator": m["numerator"],
                            "denominator": m["denominator"], "review_status": "manual"} for m in meters]


def chord_events(segments, method):
    return [{"start_s": s["start"], "end_s": s["end"], "root": s["root"],
             "quality": s["quality"], "bass": s.get("bass"), "label": s.get("symbol"),
             "resolution_status": "no_chord_or_unknown" if s["quality"] == "N" else "candidate",
             "score": s["confidence"], "score_type": "uncalibrated_model_score", "score_is_probability": False,
             "source_model": method, "review_status": "reviewed" if s.get("reviewed") else "pending"}
            for s in segments]


def vocal_events(project):
    identity = project.get("singer_identity")
    if identity:
        return [{**e, "start_s": e["start"], "end_s": e["end"]} for e in identity["events"]]
    events = []
    for index, cue in enumerate(project.get("cues", [])):
        status = ("insufficient_evidence" if (cue.get("alignment") or {}).get("estimated") else
                  "overlap_detected" if cue.get("role") == "duet" else
                  "known_identity" if cue.get("singer_id") and cue.get("role_source") == "manual" else
                  "candidate_identity" if cue.get("singer_id") else "unknown_identity")
        events.append({"cue_index": index, "start_s": cue["start"], "end_s": cue["end"],
                       "singer_id": cue.get("singer_id"), "role": cue.get("role", "lead"), "status": status,
                       "score": cue.get("singer_score"), "score_type": "uncalibrated_spectral_similarity",
                       "score_is_probability": False,
                       "review_status": "reviewed" if cue.get("role_source") == "manual" else "pending"})
    return events


def build_report(title, revision, binding, snapshot, project=None):
    analysis = snapshot["analysis"]
    structure = analysis.get("structure") or {}
    beats, tempos, meters = rhythm_events(analysis)
    keys = [{"start_s": b["start"], "end_s": b["end"], **b["key"],
             "score_type": "uncalibrated_key_margin", "score_is_probability": False,
             "review_status": "pending"} for b in structure.get("bars", []) if b.get("key")]
    modulations = [{"start_s": b["start_s"], "from_key": {k: a[k] for k in ("root", "mode")},
                    "to_key": {k: b[k] for k in ("root", "mode")},
                    "status": "local_key_change_candidate", "review_status": "pending"}
                   for a, b in zip(keys, keys[1:]) if (a["root"], a["mode"]) != (b["root"], b["mode"])]
    vocals = vocal_events(project or {})
    unresolved = [{"start_s": e["start_s"], "end_s": e["end_s"], "reason_codes": [e["status"]]} for e in vocals
                  if e["status"] in ("unknown_identity", "overlap_detected", "insufficient_evidence")]
    return {"schema_version": "1.0", "title": title, "revision": revision,
            "audio": {"duration_s": analysis["duration"], "source_sha256": binding["fingerprint"],
                      "source_selector": binding["selector"]},
            "timebase": {"unit": "seconds", "origin": "original_audio_start", "interval_convention": "[start,end)"},
            "notation_policy": {"bar_numbering": "analysis_interval_one_based", "beat_indexing": "one_based",
                                "pickup_classification": "not_inferred"},
            "identity_annotations": [{"cue_index": i, "start_s": c["start"], "end_s": c["end"],
                                      "role": c.get("role", "lead"), "singer_id": c.get("singer_id"),
                                      "source": c.get("role_source"), "overlap_state": c.get("overlap_state")}
                                     for i, c in enumerate((project or {}).get("cues", []))],
            "lyric_singers": (project or {}).get("singers", {}),
            "vocal_events": vocals, "identities": (project or {}).get("singer_identity", {}).get("identities", []),
            "beats": beats, "tempo_events": tempos, "meter_events": meters,
            "bars": structure.get("bars", []), "local_key_events": keys, "modulation_events": modulations,
            "rhythm_change_events": [], "rhythm_change_status": "not_calculated",
            "chord_events": chord_events(analysis["segments"], analysis["method"]),
            "raw_chord_events": chord_events(structure.get("raw_chords", []), analysis["method"]),
            "decoded_chord_events": chord_events(structure.get("decoded_chords", []), analysis["method"]),
            "pitch_trace": structure.get("pitch_trace", []), "unresolved_regions": unresolved,
            "provenance": {"source_binding": binding, "harmony_evidence": structure.get("evidence"),
                           "identity_receipt": (project or {}).get("singer_identity", {}).get("receipt"),
                           "reviewed_chords": [s for s in analysis["segments"] if s.get("reviewed")],
                           "reviewed_key": analysis["key"] if (analysis.get("key") or {}).get("reviewed") else None},
            "harmony_analyses": snapshot["analyses"], "warnings": analysis["warnings"]}
# endregion


# region Export
def tempo_midi(tempos, meters):
    if not tempos:
        raise ValueError("没有足够的检测拍点用于导出速度轨")
    ticks_per_quarter = 960
    events = []
    elapsed_ticks = 0.0
    for tempo in tempos:
        microseconds = round(60_000_000 / tempo["bpm"])
        if not 1 <= microseconds <= 0xFFFFFF:
            raise ValueError("速度超出标准 MIDI 范围")
        events.append((round(elapsed_ticks), b"\xff\x51\x03" + microseconds.to_bytes(3, "big")))
        for meter in meters:
            if tempo["start_s"] <= meter["start_s"] < tempo["end_s"]:
                tick = elapsed_ticks + (meter["start_s"] - tempo["start_s"]) * ticks_per_quarter * 1_000_000 / microseconds
                events.append((round(tick), bytes((0xFF, 0x58, 4, meter["numerator"], 2, 24, 8))))
        elapsed_ticks += (tempo["end_s"] - tempo["start_s"]) * ticks_per_quarter * 1_000_000 / microseconds

    def variable(value):
        result = [value & 0x7F]
        while value > 0x7F:
            value >>= 7
            result.insert(0, (value & 0x7F) | 0x80)
        return bytes(result)

    track, previous = bytearray(), 0
    for tick, message in sorted(events, key=lambda event: event[0]):
        track.extend(variable(tick - previous) + message)
        previous = tick
    track.extend(variable(max(previous, round(elapsed_ticks)) - previous) + b"\xff\x2f\x00")
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks_per_quarter) + b"MTrk" + struct.pack(">I", len(track)) + track


def csv_value(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def csv_text(rows):
    buffer = io.StringIO(newline="")
    columns = list(dict.fromkeys(key for row in rows for key in row))
    if columns:
        writer = csv.DictWriter(buffer, fieldnames=columns)
        writer.writeheader()
        writer.writerows({key: csv_value(value) for key, value in row.items()} for row in rows)
    return buffer.getvalue().encode("utf-8-sig")


def analysis_bundle(report):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("analysis.json", json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
        for field in ("vocal_events", "identity_annotations", "beats", "tempo_events", "meter_events", "bars", "chord_events",
                      "raw_chord_events", "decoded_chord_events", "local_key_events", "modulation_events", "pitch_trace"):
            archive.writestr(field + ".csv", csv_text(report[field]))
        if report["tempo_events"]:
            archive.writestr("tempo-meter.mid", tempo_midi(report["tempo_events"], report["meter_events"]))
        summary = (f"# {report['title']}\n\n时间基准为原音频起点，区间为 [start,end)。\n\n"
                   f"和弦事件：{len(report['chord_events'])}；检测拍点：{len(report['beats'])}；"
                   f"人工拍号段：{len(report['meter_events'])}；身份事件：{len(report['vocal_events'])}。\n\n"
                   "analysis.json 保存模型来源、原始证据、当前校正和各模型结果；CSV 按事件类别拆分。\n\n"
                   "速度轨逐拍计算，未设置拍号的区间按四分音符解释拍点，首尾延续最近速度；"
                   "拍号 MIDI 仅包含人工设置。小节编号表示分析区间，弱起尚待确认。\n\n"
                   "局部调性变化输出为待复核候选；分数未校准为正确概率。\n")
        archive.writestr("README.md", summary)
    return buffer.getvalue()
# endregion