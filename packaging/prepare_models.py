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
print("Separation weights, metadata and Whisper turbo are ready.", flush=True)
