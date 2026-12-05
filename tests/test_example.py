import time
import zipfile

from biliktv.media.example import create_example
from biliktv.core.studio import Studio


def wait(studio, job):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = studio.get('job', job['id'])
        if result['status'] not in ('queued', 'running'):
            assert result['status'] == 'completed', result.get('error', result)
            return result
        time.sleep(.02)
    raise AssertionError('Example task did not finish')


def test_offline_example_is_independent_editable_playable_and_portable(tmp_path):
    studio = Studio(tmp_path)
    try:
        first = wait(studio, create_example(studio))
        second = wait(studio, create_example(studio))
        assert first['asset_id'] != second['asset_id']
        identifier = first['asset_id']
        project = studio.project(identifier)
        assert len(project['cues']) == 4 and project['practice_bookmarks'][0]['start'] == 4.
        assert studio.media(identifier).is_file()
        assert studio.harmony_audio(identifier).is_file()
        assert not studio.harmony(identifier)['source_changed']
        exported = wait(studio, studio.produce(identifier, {'format': 'project', 'revision': project['revision']}))
        archive = studio.get('asset', exported['asset_id'])
        with zipfile.ZipFile(archive['path']) as package:
            assert 'project.json' in package.namelist()
            assert any(name.startswith('harmony/') for name in package.namelist())
        imported = wait(studio, studio.import_asset(archive['path']))
        assert studio.project(imported['asset_id'])['harmony']['analysis']['segments'] == project['harmony']['analysis']['segments']
    finally:
        studio.close()
