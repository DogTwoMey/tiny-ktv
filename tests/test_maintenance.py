from pathlib import Path

import pytest

from biliktv.core.system import clean_files, restore_files, storage_snapshot
from biliktv.core.studio import Studio
from biliktv.lyrics.subtitles import save_project


@pytest.fixture(autouse=True)
def local_model_cache(tmp_path, monkeypatch):
    monkeypatch.setattr('biliktv.core.config.MODEL_ROOT', tmp_path / 'models')


def test_installer_counts_downloads_in_user_model_cache(tmp_path, monkeypatch):
    monkeypatch.setattr("biliktv.core.config.PACKAGED", True)
    monkeypatch.setattr("biliktv.core.config.DATA_ROOT", tmp_path)
    cache = tmp_path / ".models"
    cache.mkdir()
    (cache / "model.pt").write_bytes(b"model")
    studio = Studio(tmp_path / "studio")
    try:
        snapshot = storage_snapshot(studio)
        assert snapshot["directories"]["models"] == str(cache.resolve())
        assert snapshot["bytes"]["models"] == 5
    finally:
        studio.close()


def test_cleanup_protects_shared_media_and_preserves_unknown_project_files(tmp_path):
    studio = Studio(tmp_path)
    try:
        shared = studio.output / 'shared.wav'
        shared.write_bytes(b'shared audio')
        orphan = studio.output / 'orphan.wav'
        orphan.write_bytes(b'orphan output')
        folder = studio.output / 'project'
        folder.mkdir()
        (folder / 'private-notes.txt').write_text('private')
        (folder / 'audio.wav').write_bytes(b'audio')
        (folder / 'video.mp4').write_bytes(b'video')
        project = {'version': 1, 'title': 'Test', 'language': 'en', 'duration': 2., 'key': 0,
                   'video': 'video.mp4', 'audio': 'audio.wav', 'cues': []}
        save_project(folder / 'project.json', project)
        studio.register(folder / 'project.json')
        studio.register(shared)
        snapshot = storage_snapshot(studio)
        assert [c['path'] for c in snapshot['candidates']] == ['orphan.wav']
        with pytest.raises(ValueError):
            clean_files(studio, snapshot['cleanup_revision'], ['../shared.wav'])
        cleaned = clean_files(studio, snapshot['cleanup_revision'], ['orphan.wav'])
        assert not orphan.exists() and shared.exists()
        orphan.write_bytes(b'new output')
        with pytest.raises(ValueError, match='已有'):
            restore_files(studio, cleaned['id'])
        assert orphan.read_bytes() == b'new output'
        orphan.unlink()
        restore_files(studio, cleaned['id'])
        assert orphan.read_bytes() == b'orphan output'
        assert (folder / 'private-notes.txt').read_text() == 'private'
    finally:
        studio.close()


def test_unreadable_output_is_reported_and_never_becomes_cleanup_candidate(tmp_path, monkeypatch):
    studio = Studio(tmp_path)
    try:
        unreadable = studio.output / 'inaccessible.wav'
        unreadable.write_bytes(b'protected')
        original = Path.stat
        def read_stat(path, *, follow_symlinks=True):
            if path == unreadable and follow_symlinks:
                raise OSError('inaccessible')
            return original(path, follow_symlinks=follow_symlinks)
        monkeypatch.setattr(Path, 'stat', read_stat)
        snapshot = storage_snapshot(studio)
        assert snapshot['unreadable']['library'] == 1
        assert not snapshot['candidates']
        assert unreadable.read_bytes() == b'protected'
    finally:
        studio.close()


def test_active_jobs_and_changed_cleanup_preview_block_moves(tmp_path):
    studio = Studio(tmp_path)
    try:
        orphan = studio.output / 'orphan.wav'
        orphan.write_bytes(b'old')
        snapshot = storage_snapshot(studio)
        orphan.write_bytes(b'changed output')
        with pytest.raises(ValueError, match='变化'):
            clean_files(studio, snapshot['cleanup_revision'], ['orphan.wav'])
        studio.put('job', {'id': 'active', 'status': 'running', 'created_at': 0})
        assert storage_snapshot(studio)['candidates'] == []
        assert orphan.exists()
    finally:
        studio.close()
