"""Fail a release when a PE import requires an unbundled non-system DLL."""
import argparse
import json
import os
from pathlib import Path
import pefile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("report", type=Path)
    options = parser.parse_args()
    root = options.bundle.resolve()
    files = [p for p in root.rglob("*") if p.suffix.lower() in (".exe", ".dll", ".pyd")]
    available = {p.name.lower() for p in files}
    system = Path(os.environ["SystemRoot"]) / "System32"
    missing = {}
    count = 0
    for path in files:
        try:
            pe = pefile.PE(str(path), fast_load=True)
            pe.parse_data_directories(directories=[1, 13])
        except pefile.PEFormatError:
            continue
        count += 1
        entries = getattr(pe, "DIRECTORY_ENTRY_IMPORT", []) + getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])
        for entry in entries:
            name = entry.dll.decode().lower()
            if name not in available and name not in {"nvcuda.dll", "nvml.dll"} and not name.startswith(("api-ms-", "ext-ms-")):
                # Installed VC redistributables are not part of Windows itself.
                if name.startswith(("msvcp", "vcruntime", "vcomp", "concrt", "cudart", "cudnn", "cublas", "cufft", "curand", "cusolver", "cusparse", "nvrtc", "nvjitlink")) or not (system / name).exists():
                    missing.setdefault(name, []).append(str(path.relative_to(root)))
        pe.close()
    report = {"ok": not missing, "native_files": count, "unbundled_non_system_dependencies": missing}
    options.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report), flush=True)
    if missing:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
