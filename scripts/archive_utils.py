"""Split >2 GiB release archives into GitHub-Release-safe parts with self-verifying extractors."""
from __future__ import annotations

import hashlib
from pathlib import Path

DEFAULT_PART_BYTES = 1900 * 1024 * 1024
CHUNK_BYTES = 8 * 1024 * 1024


# Split a large archive into numbered .001, .002, ... parts under 2 GiB each.
def split_archive(archive: Path, *, part_bytes: int = DEFAULT_PART_BYTES) -> list[Path]:
    archive = Path(archive)
    if part_bytes <= 0:
        raise ValueError("part_bytes must be positive")
    parts: list[Path] = []
    with archive.open("rb") as src:
        index = 1
        while True:
            first = src.read(min(CHUNK_BYTES, part_bytes))
            if not first:
                break
            part = archive.with_name(f"{archive.name}.{index:03d}")
            written = 0
            with part.open("wb") as dst:
                dst.write(first)
                written += len(first)
                while written < part_bytes:
                    chunk = src.read(min(CHUNK_BYTES, part_bytes - written))
                    if not chunk:
                        break
                    dst.write(chunk)
                    written += len(chunk)
            parts.append(part)
            index += 1
    return parts


# Compute SHA-256 digest of a file on disk.
def file_sha256(path: Path) -> str:
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# Emit PowerShell + double-click CMD extractors for multi-part Windows archives.
def write_extractors(output_dir: Path, template_ps1: Path, archive_name: str, expected_sha256: str, part_count: int) -> list[Path]:
    output_dir = Path(output_dir)
    ps1_text = (
        Path(template_ps1)
        .read_text(encoding="utf-8")
        .replace("@ARCHIVE@", archive_name)
        .replace("@CHECKSUM@", expected_sha256)
        .replace("@PARTS@", str(part_count))
    )
    ps1_path = output_dir / "Extract-BiliKTV.ps1"
    ps1_path.write_text(ps1_text, encoding="utf-8", newline="\r\n")

    cmd_path = output_dir / "Extract-BiliKTV.cmd"
    cmd_path.write_text(
        "@echo off\r\n"
        "setlocal\r\n"
        'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Extract-BiliKTV.ps1"\r\n'
        "if errorlevel 1 pause\r\n",
        encoding="utf-8",
        newline="\r\n",
    )
    return [ps1_path, cmd_path]
