import os
from pathlib import Path
import shutil
import subprocess
import zipfile
import pytest

from scripts.archive_utils import file_sha256, split_archive, write_extractors
from scripts.audit_native import is_allowed_external_dll

ROOT = Path(__file__).resolve().parents[1]


def test_native_audit_allowlist_blocks_vc_and_cuda_redistributables():
    for name in ("kernel32.dll", "avicap32.dll", "cabinet.dll", "imagehlp.dll", "msi.dll", "msvcrt.dll"):
        assert is_allowed_external_dll(name) is True
    assert is_allowed_external_dll("api-ms-win-crt-runtime-l1-1-0.dll") is True
    assert is_allowed_external_dll("nvcuda.dll") is True
    assert is_allowed_external_dll("vcruntime140.dll") is False
    assert is_allowed_external_dll("msvcp140.dll") is False
    assert is_allowed_external_dll("cudart64_13.dll") is False
    assert is_allowed_external_dll("tbb12.dll") is False


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell release extractor")
def test_split_release_extracts_and_rejects_corruption(tmp_path):
    original = tmp_path / "tiny-ktv-test.zip"
    with zipfile.ZipFile(original, "w") as archive:
        archive.writestr("tiny-ktv-test/runtime/app/data.txt", b"payload" * 200)
    parts = split_archive(original, part_bytes=512)
    assert len(parts) >= 2
    expected = file_sha256(original)

    for corrupt in (False, True):
        destination = tmp_path / ("damaged" if corrupt else "解压 test")
        destination.mkdir()
        for part in parts:
            shutil.copy2(part, destination / part.name)
        if corrupt:
            (destination / parts[0].name).write_bytes(b"corrupted")
        write_extractors(destination, ROOT / "packaging/extract_release.ps1", original.name, expected, len(parts))
        assert (destination / "Extract-tiny-ktv.cmd").is_file()
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(destination / "Extract-tiny-ktv.ps1")],
            capture_output=True,
        )
        if corrupt:
            assert result.returncode != 0
            assert not (destination / "tiny-ktv-test").exists()
        else:
            assert result.returncode == 0, result.stderr
            assert (destination / "tiny-ktv-test/runtime/app/data.txt").read_bytes() == b"payload" * 200
