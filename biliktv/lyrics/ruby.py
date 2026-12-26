import re
from functools import lru_cache


_KANJI = re.compile(r"([\u3400-\u9fff々]+)")
_KATAKANA_TO_HIRAGANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ") + 1)}


# region Japanese word boundaries
@lru_cache(maxsize=1)
def _converter():
    from pykakasi import kakasi
    return kakasi()


def _dictionary(text, language):
    if not _KANJI.search(text) or language != "ja" and not re.search(r"[ぁ-ゖァ-ヺ]", text):
        return []
    items = _converter().convert(text)
    return [{"text": i["orig"], "ruby": i["hira"] if _KANJI.search(i["orig"]) else ""}
            for i in items if i["orig"]]


def _context_reading(word, reading, before, after):
    if word == "密" and after.startswith("やか"):
        return "ひそ"
    if word == "火照" and after.startswith(("っ", "る", "り", "ら", "れ")):
        return "ほて"
    if word == "日" and (before.endswith(("この", "その", "あの", "ある", "た")) or after.startswith(("が昇", "が沈", "が暮"))):
        return "ひ"
    if word == "人" and before.endswith(("な", "の", "い", "た")):
        return "ひと"
    if word == "君" and after.startswith(("が", "の", "に", "を", "と", "へ", "は", "も", "たち")):
        if not before or not before[-1].isalnum() or re.search(r"[ぁ-ゖ]$", before):
            return "きみ"
    if word == "可愛い" and reading == "かわい":
        return "かわいい"
    return reading


def _words(text, dictionary):
    cursor = 0
    for item in dictionary:
        if not item["ruby"]:
            continue
        word = item["text"]
        start = text.find(word, cursor)
        if start < 0:
            continue
        if start > cursor:
            yield text[cursor:start], ""
        cursor = start + len(word)
        yield word, _context_reading(word, item["ruby"], text[:start], text[cursor:])
    if cursor < len(text):
        yield text[cursor:], ""


def _split_reading(word, reading):
    parts = _KANJI.split(word)
    # NOTE: Only kana within this word constrain the reading; the next word can repeat its final sound.
    anchors = [re.escape(part.translate(_KATAKANA_TO_HIRAGANA)) for part in parts[::2]]
    return re.fullmatch("([ぁ-ゖー]+)".join(anchors), reading)


def _tokens(words, locked=()):
    tokens = []
    for index, (word, reading) in enumerate(words):
        if index in locked:
            tokens.append({"text": word, "ruby": reading})
            continue
        match = _split_reading(word, reading) if reading else None
        parts = _KANJI.split(word) if match else [word]
        for i, part in enumerate(parts):
            if not part:
                continue
            if i % 2:
                tokens.append({"text": part, "ruby": match[i // 2 + 1]})
            elif tokens and not tokens[-1]["ruby"]:
                tokens[-1]["text"] += part
            else:
                tokens.append({"text": part, "ruby": ""})
    return tokens


def annotate(text, language):
    if language == "ko" and re.search(r"[가-힣]", text):
        from korean_romanizer import Romanizer

        return [{"text": word, "ruby": Romanizer(word).romanize() if i % 2 else ""}
                for i, word in enumerate(re.split(r"([가-힣]{1,64})", text)) if word]
    return _tokens(_words(text, _dictionary(text, language)))
# endregion


# region Vocal reading selection
@lru_cache(maxsize=1024)
def _readings(word):
    from pykakasi.kanji import Itaiji, Kanwa
    key = Itaiji().convert(word)
    entries = (Kanwa().load(key) or {}).get(key, ()) if key else ()
    readings = [kana for kana, condition in entries if not condition]
    readings.extend({"私": ("あたし",), "運命": ("さだめ",), "今夜": ("こよい",),
                     "未来": ("あした",), "現在": ("いま",), "本気": ("まじ",)}.get(word, ()))
    return tuple(r for r in dict.fromkeys(readings) if _split_reading(word, r))[:8]


def _editable_words(cue, text, dictionary):
    original = cue["tokens"]
    words = list(_words(text, dictionary))
    plain = len(original) == 1 and not original[0].get("ruby") and not cue.get("reviewed")
    if plain or original == dictionary or original == _tokens(words):
        return words, set()

    defaults = {}
    offset = 0
    for item in dictionary:
        if item["ruby"]:
            defaults[offset] = item
        offset += len(item["text"])

    words, locked = [], set()
    offset = 0
    for i, token in enumerate(original):
        word, reading = token["text"], token.get("ruby", "")
        if defaults.get(offset) == token:
            reading = _context_reading(word, reading, text[:offset], text[offset + len(word):])
        elif reading:
            locked.add(i)
        words.append((word, reading))
        offset += len(word)
    return words, locked


def _phrases(words, locked):
    sounds = [reading or text for text, reading in words]
    phrases = ["".join(sounds)]
    choices = {}
    for i, (word, reading) in enumerate(words):
        if not reading or i in locked:
            continue
        for candidate in _readings(word):
            if candidate == reading:
                continue
            choices.setdefault(i, {})[len(phrases)] = candidate
            phrases.append("".join([*sounds[:i], candidate, *sounds[i + 1:]]))
    return phrases, choices


def _score_phrases(model):
    import torch
    import whisper
    from whisper.tokenizer import get_tokenizer

    tokenizer = get_tokenizer(multilingual=True, num_languages=model.num_languages, language="ja")
    prefix = list(tokenizer.sot_sequence_including_notimestamps)
    device = model.device

    def encode(clip):
        mel = whisper.log_mel_spectrogram(whisper.pad_or_trim(clip), n_mels=model.dims.n_mels).to(device)
        return model.embed_audio((mel.half() if device.type == "cuda" else mel).unsqueeze(0))

    silence = None

    @torch.inference_mode()
    def score(clip, phrases):
        nonlocal silence
        sequences = [prefix + tokenizer.encode(phrase, disallowed_special=()) + [tokenizer.eot] for phrase in phrases]
        if max(map(len, sequences)) > min(128, model.dims.n_text_ctx):
            return []
        if silence is None:
            silence = encode(clip * 0)
        features = torch.cat([encode(clip), silence])
        scores = []
        for start in range(0, len(sequences), 4):
            batch = sequences[start:start + 4]
            size = max(map(len, batch))
            ids = torch.tensor([s + [tokenizer.eot] * (size - len(s)) for s in batch], device=device)
            ids = ids.repeat(2, 1)
            logits = model.logits(ids[:, :-1], features.repeat_interleave(len(batch), dim=0))
            likelihood = logits.log_softmax(-1).gather(-1, ids[:, 1:, None]).squeeze(-1)
            for seq, sung, quiet in zip(batch, *likelihood.cpu().chunk(2)):
                span = slice(len(prefix) - 1, len(seq) - 1)
                scores.append((sung[span].sum().item(), quiet[span].sum().item(), sung[span].mean().item()))
        return scores

    return score


def _select_reading(choices, scores):
    ranked = sorted([0, *choices], key=lambda i: scores[i][0], reverse=True)
    best = ranked[0]
    voice, quiet, mean = scores[best]
    if best == 0 or mean < -2.5 or voice <= quiet:
        return None
    # NOTE: A shorter spelling can win even without audio. Require a margin over both the rivals and the silent prior.
    if all(voice - scores[j][0] >= 4 and voice - quiet - (scores[j][0] - scores[j][1]) >= 4 for j in ranked[1:]):
        return choices[best]
    return None


def refine_readings(model, cues, language, audio):
    score = None
    changed = 0
    for cue in cues:
        text = "".join(t["text"] for t in cue["tokens"])
        dictionary = _dictionary(text, language)
        if not dictionary:
            continue
        words, locked = _editable_words(cue, text, dictionary)
        cue["tokens"] = _tokens(words, locked)
        flags = cue.get("alignment") or {}
        if audio is None or flags.get("estimated") or flags.get("uncertain"):
            continue
        if len(text) > 128 or cue["end"] - cue["start"] > 29:
            continue
        phrases, choices = _phrases(words, locked)
        if not choices:
            continue
        clip = audio[max(0, round((cue["start"] - .13) * 16000)):round((cue["end"] + .13) * 16000)]
        if len(clip) < 320 or abs(clip).max() < .01:
            continue
        if score is None:
            score = _score_phrases(model)
        scores = score(clip, phrases)
        if not scores:
            continue
        for i, alternatives in choices.items():
            reading = _select_reading(alternatives, scores)
            if reading:
                words[i] = words[i][0], reading
                changed += 1
        cue["tokens"] = _tokens(words, locked)
    return changed
# endregion
