from pathlib import Path
import logging
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from biliktv.runtime import media_environment
from biliktv.separate import prepare_models, VOCAL_MODEL, GENDER_MODEL

os.environ.update(media_environment())
from audio_separator.separator import Separator
models = prepare_models("male")
separator = Separator(log_level=logging.ERROR, model_file_dir=str(models))
for model in (VOCAL_MODEL, GENDER_MODEL):
    separator.load_model(model_filename=model)
from biliktv.transcribe import prepare_model
prepare_model("turbo")
from biliktv.kana_check import prepare_model as prepare_kana
from biliktv.models import ensure_file
kana_folder = prepare_kana()
ensure_file(kana_folder / "LICENSE.txt",
    "https://raw.githubusercontent.com/nyosegawa/hiragana-asr/f78b27ce0b897d2a5db217275c6730fc53b1fcaa/LICENSE",
    10761, "e7c1a298edbcd37f9ba9d4e30c16ce572136e42933fa4ee48bd2df8db623a7ca")
print("Separation weights, metadata, Whisper turbo and kana ASR are ready.", flush=True)
