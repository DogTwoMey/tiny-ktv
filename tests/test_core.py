import json
import subprocess
from pathlib import Path
import pytest
from biliktv.media.downkyi import Bridge, parse_share
from biliktv.media.pipeline import pitch_filter, safe_name, render
from biliktv.core.config import Runner, Cancelled, ffmpeg_path


def test_share_and_page():
    share = '【【本家竞争赛】人造情感【嗷天】】 https://www.bilibili.com/video/BV1ps411b7A6/?share_source=copy_web&vd_source=secret&p=2”'
    link = parse_share(share)
    assert link.id == 'BV1ps411b7A6'
    assert link.page == 2
    assert 'secret' not in link.url


@pytest.mark.parametrize('value', ['https://bilibili.com.evil.test/video/BV1ps411b7A6/', 'https://evil.test/BV1ps411b7A6', 'https://user@www.bilibili.com/video/BV1ps411b7A6/', 'https://www.bilibili.com/video/BV1ps411b7A6/?p=0'])
def test_reject_invalid_links(value):
    with pytest.raises(ValueError): parse_share(value)


def test_short_link_and_ids():
    assert parse_share('https://b23.tv/abc', lambda _: 'https://www.bilibili.com/video/BV1ps411b7A6/?p=3').page == 3
    assert parse_share('av170001').id == 'av170001'
    assert parse_share('BV1ps411b7A6').page == 1


def test_pitch_validation():
    for key in (-13, 13, 1.5, True):
        with pytest.raises(ValueError): pitch_filter(key)
    assert pitch_filter(0) == 'anull'
    assert 'atempo=' in pitch_filter(-6)
    assert 'atempo=' in pitch_filter(6)
    assert 'atempo=' in pitch_filter(-12)
    assert 'atempo=' in pitch_filter(12)


def test_windows_filename():
    assert '/' not in safe_name('a/b:c?')
    assert safe_name('CON').startswith('tiny-ktv_')


def test_cancelled_does_not_start_process():
    runner = Runner()
    runner.cancelled.set()
    with pytest.raises(Cancelled): runner.run(['not-a-real-command'])


@pytest.mark.parametrize('key', range(-6, 7))
def test_real_video_copy_and_duration(tmp_path, key):
    import numpy as np
    import soundfile as sf
    runner = Runner()
    source, audio, target = [tmp_path / name for name in ('source.mp4', 'audio.wav', 'result.mp4')]
    runner.ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=3', '-c:v', 'libx264', source)
    rate = 44100
    sample = np.sin(2 * np.pi * 440 * np.arange(rate * 3) / rate) * 0.2
    sf.write(audio, sample, rate)
    render(source, audio, target, key, runner)
    def video_hash(path):
        return subprocess.check_output([ffmpeg_path(), '-v', 'error', '-i', str(path), '-map', '0:v', '-c', 'copy', '-f', 'hash', '-hash', 'sha256', '-'])
    assert video_hash(source) == video_hash(target)
    result_audio = tmp_path / 'decoded.wav'
    runner.ffmpeg('-i', target, '-vn', '-ac', '1', result_audio)
    data, sr = sf.read(result_audio)
    assert abs(len(data) / sr - 3) < 0.08
    segment = data[sr:2*sr]
    freq = np.fft.rfftfreq(len(segment), 1/sr)[np.argmax(abs(np.fft.rfft(segment)))]
    assert abs(freq - 440 * 2**(key/12)) < 3
    with pytest.raises(FileExistsError): render(source, audio, target, key, runner)


def test_bridge_protocol_and_no_account_files(tmp_path, monkeypatch):
    from biliktv.core.config import ROOT
    if not (ROOT / '.build/BiliKtv.Bridge.exe').exists():
        pytest.skip('Build bridge first')
    bridge = Bridge()
    monkeypatch.setenv('DOWNKYI_DATA_DIR', str(tmp_path / 'account'))
    monkeypatch.setenv('BILIKTV_DATA_DIR', str(tmp_path / 'session'))
    try:
        assert bridge.call('ping') == {'ready': True}
        assert bridge.call('logout') == {'authenticated': False}
    finally:
        bridge.close()
    assert not list(tmp_path.rglob('*'))


def test_model_resume_and_atomic_publication(tmp_path, monkeypatch):
    import hashlib
    from biliktv.core.models import ensure_file
    model = tmp_path / 'model.onnx'
    data = b'verified-model-data'
    partial = tmp_path / 'model.onnx.part'
    partial.write_bytes(data[:5])
    class Response:
        status_code = 206
        headers = {'Content-Range': f'bytes 5-{len(data)-1}/{len(data)}'}
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def raise_for_status(self): pass
        def iter_content(self, size): yield data[5:]
    def request(url, **kwargs):
        assert kwargs['headers']['Range'] == 'bytes=5-'
        assert not model.exists()
        return Response()
    monkeypatch.setattr('biliktv.core.models.requests.get', request)
    ensure_file(model, 'https://example.test/model', len(data), hashlib.sha256(data).hexdigest())
    assert model.read_bytes() == data
    assert not partial.exists()


def test_reject_corrupt_model(tmp_path, monkeypatch):
    import hashlib
    from biliktv.core.models import ensure_file
    model = tmp_path / 'model.onnx'
    (tmp_path / 'model.onnx.part').write_bytes(b'wrong')
    with pytest.raises(RuntimeError, match='完整性'):
        ensure_file(model, 'https://example.test/model', 5, hashlib.sha256(b'right').hexdigest())
    assert not model.exists()


def test_cancel_stops_inference_child_process(tmp_path):
    import os
    import sys
    import time
    import threading
    if os.name != 'nt':
        pytest.skip('Windows venv launcher regression')
    ready, marker = tmp_path / 'ready', tmp_path / 'orphan'
    child = f"import time; from pathlib import Path; time.sleep(2); Path({str(marker)!r}).write_text('orphan')"
    parent = f"import subprocess,sys; from pathlib import Path; p=subprocess.Popen([sys.executable,'-c',{child!r}]); Path({str(ready)!r}).touch(); p.wait()"
    runner = Runner()
    def cancel_after_ready():
        for _ in range(100):
            if ready.exists():
                runner.cancelled.set()
                return
            time.sleep(0.05)
        runner.cancelled.set()
    thread = threading.Thread(target=cancel_after_ready)
    thread.start()
    with pytest.raises(Cancelled): runner.run([sys.executable, '-c', parent])
    thread.join()
    assert ready.exists()
    time.sleep(2.1)
    assert not marker.exists()
