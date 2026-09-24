"""Pinned model assets shared by inference, explicit downloads and offline packs."""
from .runtime import DATA_ROOT, MODEL_ROOT, PACKAGED
from .research_models import RESEARCH_MODELS

RESEARCH_FILES = {name: size for spec in RESEARCH_MODELS.values() for name, _, size, _ in spec['files']}

UVR = 'https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/'
SEPARATOR = 'https://github.com/nomadkaraoke/python-audio-separator/releases/download/model-configs/'
METADATA = 'https://raw.githubusercontent.com/TRvlvr/application_data/3826b05b570dbd4fbedbc807758803b35348ba1b/'
WHISPER = 'https://openaipublic.azureedge.net/main/whisper/models/'
VOCAL_MODEL = 'UVR-MDX-NET-Inst_HQ_3.onnx'
GENDER_MODEL = 'bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt'

# Each tuple is (relative path, URL, bytes, SHA-256).
VOCAL_FILES = (
    (VOCAL_MODEL, UVR + VOCAL_MODEL, 66759214, '317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc'),
    ('download_checks.json', METADATA + 'filelists/download_checks.json', 28267, 'd3622e1fa19c161d3cf704927711b453d593a3f1eb0f2e0838c3136907935151'),
    ('mdx_model_data.json', METADATA + 'mdx_model_data/model_data_new.json', 15358, '1aca8f9bcc57233bc714029663a9ec2345d9c7721f91e5e08f46392a879c6a9a'),
    ('vr_model_data.json', METADATA + 'vr_model_data/model_data_new.json', 4380, '6a2021b9aa355c10f845b68c73944d47bd9e1fdf37b8a584b14ce8f88b09bb2f'),
)
GENDER_FILES = VOCAL_FILES + (
    (GENDER_MODEL, SEPARATOR + GENDER_MODEL, 527119779, '3cf11736d1b42a11ae55d8299316585921477dd2a671b24b663660846ca9861b'),
    ('config_chorus_male_female_bs_roformer.yaml', SEPARATOR + 'config_chorus_male_female_bs_roformer.yaml', 1847, '363ef6bef5f0fd89b69e6e0f90dcc102dec6aaeb6e55790cae1796bebdf5097e'),
)
WHISPER_WEIGHTS = {
    'small': ('small.pt', 483617219, '9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794'),
    'turbo': ('large-v3-turbo.pt', 1617941637, 'aff26ae408abcba5fbf8813c21e62b0941638c5f6eebfb145be0c9839262a19a'),
    'large-v3': ('large-v3.pt', 3087371615, 'e5b1a55b89c1367dacf97e3e19bfd829a01529dbfdeefa8caeb59b3f1b81dadb'),
}
KANA_MODEL_ID = 'sakasegawa/japanese-wav2vec2-large-hiragana-ctc'
KANA_REVISION = 'd30d246cd24a225821d03d183de7bb2e769e18df'
KANA_FILES = {
    'best-medium-ep5-inference.pt': (KANA_MODEL_ID, KANA_REVISION, 631542555, '1c8d97f2c01560da21df4095cea800f0b6f12dd1269c8e2233e6db659b502e14'),
    'config.json': ('reazon-research/japanese-wav2vec2-large', '55969d3700533972fcc4ff0e3747f0bc3c21e4c1', 2044, 'd629fa61c03867a32667073d781b6ef1cd3fb08afe667affdfa8fc92ed330792'),
    'preprocessor_config.json': ('reazon-research/japanese-wav2vec2-large', '55969d3700533972fcc4ff0e3747f0bc3c21e4c1', 214, '60ca5a31e13f69ee2fbf147504c8676db5f6398fd7a6b12294341dff838edfcf'),
}
CATALOG = {
    **RESEARCH_MODELS,
    'vocal': {'label': '伴奏 / 人声分离', 'source': 'GitHub · UVR', 'description': '基础分离，包含推理配置。', 'files': VOCAL_FILES},
    'gender': {'label': '男声 / 女声分离', 'source': 'GitHub · audio-separator', 'description': '包含基础分离模型；已缓存文件会复用。', 'files': GENDER_FILES},
    **{key: {'label': f'歌词识别 {key}', 'source': 'OpenAI · Whisper',
             'description': '多语歌词识别与本地时间对齐。',
             'files': ((f'whisper/{name}', WHISPER + digest + '/' + name, size, digest),)}
       for key, (name, size, digest) in WHISPER_WEIGHTS.items()},
    'kana': {'label': '日语假名声学校验', 'source': 'Hugging Face · hiragana ASR',
             'description': '用于高级原生字幕工具的日语声学校验。',
             'files': tuple((f'kana-asr/{name}', f'https://huggingface.co/{repo}/resolve/{revision}/{name}', size, digest)
                            for name, (repo, revision, size, digest) in KANA_FILES.items())},
}


def model_path(name):
    """Resolve the same cache used by source and portable inference workers."""
    bundled = MODEL_ROOT / name
    if PACKAGED and name in RESEARCH_FILES:
        if not bundled.is_file() or bundled.stat().st_size != RESEARCH_FILES[name]:
            return DATA_ROOT / '.models' / name
    if PACKAGED and name.startswith('whisper/'):
        expected = next(size for filename, size, _ in WHISPER_WEIGHTS.values() if name == 'whisper/' + filename)
        if not bundled.is_file() or bundled.stat().st_size != expected:
            return DATA_ROOT / '.models' / name
    if PACKAGED and name.startswith('kana-asr/') and not (MODEL_ROOT / 'kana-asr').is_dir():
        return DATA_ROOT / '.models' / name
    return bundled


def prepare(identifier, **kwargs):
    """Prepare a complete model including the metadata needed offline."""
    from .models import ensure_file
    spec = CATALOG[identifier]
    if not spec['files'] or spec.get('download_unavailable'):
        raise ValueError(spec.get('download_unavailable') or '模型下载清单尚未准备')
    for name, url, size, digest in spec['files']:
        ensure_file(model_path(name), url, size, digest, **kwargs)
