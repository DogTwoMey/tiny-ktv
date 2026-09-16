import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import zipfile
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_builder', ROOT / 'packaging/build_release.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


@pytest.mark.skipif(os.name != 'nt', reason='Windows release extractor')
def test_split_release_extracts_and_rejects_corruption(tmp_path):
    original = tmp_path / 'BiliKTV-test.zip'
    with zipfile.ZipFile(original, 'w') as archive:
        archive.writestr('BiliKTV-test/runtime/app/data.txt', b'payload' * 200)
    parts = builder.split_archive(original, part_size=512)
    template = (ROOT / 'packaging/extract_release.ps1').read_text(encoding='ascii')
    script = template.replace('@ARCHIVE@', original.name).replace('@CHECKSUM@', builder.digest(original)).replace('@PARTS@', str(len(parts)))
    for corrupt in (False, True):
        destination = tmp_path / ('damaged' if corrupt else '解压 test')
        destination.mkdir()
        for part in parts: shutil.copy2(part, destination / part.name)
        if corrupt: (destination / parts[0].name).write_bytes(b'corrupted')
        extract = destination / 'Extract.ps1'
        extract.write_text(script, encoding='ascii')
        result = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(extract)], capture_output=True)
        if corrupt:
            assert result.returncode != 0
            assert not (destination / 'BiliKTV-test').exists()
        else:
            assert result.returncode == 0, result.stderr
            assert (destination / 'BiliKTV-test/runtime/app/data.txt').read_bytes() == b'payload' * 200
