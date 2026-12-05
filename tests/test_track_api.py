import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from biliktv.server import create_app
from biliktv.lyrics.subtitles import save_project


def test_project_tracks_expose_only_existing_audio_and_distinct_float_waveforms(tmp_path):
    token = "studio-track-test-access-token"
    app = create_app(tmp_path / "state", token=token)
    folder = tmp_path / "song"
    folder.mkdir()
    (folder / "video.mp4").write_bytes(b"video fixture")
    rate = 16000
    signal = np.sin(2 * np.pi * 220 * np.arange(2 * rate) / rate)
    for name, level in (("source", .7), ("instrumental", .05), ("male", .8), ("female", .3)):
        sf.write(folder / f"{name}.wav", level * signal, rate, subtype="FLOAT")
    save_project(folder / "project.json", {
        "version": 1, "title": "Track test", "language": "zh", "duration": 2, "key": 0,
        "video": "video.mp4", "audio": "instrumental.wav", "cues": [],
        "stems": {name: f"{name}.wav" for name in ("source", "instrumental", "male", "female")},
    })
    asset = app.state.studio.register(folder / "project.json")
    base = f"/api/assets/{asset['id']}"
    try:
        with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000),
                        headers={"Authorization": f"Bearer {token}"}) as client:
            listed = client.get(base + "/production").json()["stems"]
            assert {stem["id"] for stem in listed if stem["available"]} == {
                "source", "instrumental", "male", "female", "processed"}
            peaks = {}
            for name in ("instrumental", "female", "source", "male"):
                response = client.get(f"{base}/tracks/{name}/waveform", params={"bins": 256})
                assert response.status_code == 200, response.text
                data = response.json()
                assert data["duration"] == 2 and len(data["peaks"]) == 256
                peaks[name] = max(data["peaks"])
            assert peaks["instrumental"] < peaks["female"] < peaks["source"] < peaks["male"]

            audio = client.get(f"{base}/tracks/male/audio", headers={"Authorization": ""},
                               params={"token": token})
            assert audio.status_code == 200 and audio.headers["content-type"].startswith("audio/")
            assert audio.content == (folder / "male.wav").read_bytes()
            assert client.head(f"{base}/tracks/male/audio").status_code == 200
            excerpt = client.get(f"{base}/tracks/male/audio", headers={"Range": "bytes=0-31"})
            assert excerpt.status_code == 206 and excerpt.content == audio.content[:32]
            assert client.get(f"{base}/tracks/male/audio", headers={"Authorization": ""}).status_code == 401
            assert client.get(f"{base}/tracks/vocals/audio").status_code == 400
            assert client.get(f"{base}/tracks/unknown/audio").status_code == 400
            assert client.get(f"{base}/tracks/male/waveform", params={"bins": 255}).status_code == 400
    finally:
        app.state.studio.close()
