"""Audit Windows PE binaries inside a release bundle against an explicit OS system DLL allowlist."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

WINDOWS_SYSTEM_DLLS = {
    "advapi32.dll",
    "avicap32.dll",
    "avrt.dll",
    "bcrypt.dll",
    "bcryptprimitives.dll",
    "cabinet.dll",
    "cfgmgr32.dll",
    "combase.dll",
    "comctl32.dll",
    "comdlg32.dll",
    "credui.dll",
    "crypt32.dll",
    "cryptbase.dll",
    "cryptsp.dll",
    "cryptui.dll",
    "d2d1.dll",
    "d3d11.dll",
    "d3d12.dll",
    "d3d9.dll",
    "dbgcore.dll",
    "dbghelp.dll",
    "dcomp.dll",
    "dhcpcsvc.dll",
    "dhcpcsvc6.dll",
    "dnsapi.dll",
    "dwmapi.dll",
    "dwrite.dll",
    "dxgi.dll",
    "dxva2.dll",
    "evr.dll",
    "fwpuclnt.dll",
    "gdi32.dll",
    "gdiplus.dll",
    "glu32.dll",
    "hid.dll",
    "httpapi.dll",
    "imagehlp.dll",
    "imm32.dll",
    "iphlpapi.dll",
    "kernel32.dll",
    "ksuser.dll",
    "mf.dll",
    "mfcore.dll",
    "mfplat.dll",
    "mfplay.dll",
    "mfreadwrite.dll",
    "mmdevapi.dll",
    "mpr.dll",
    "msacm32.dll",
    "mscms.dll",
    "mscoree.dll",
    "msi.dll",
    "msugli.dll",
    "msvcrt.dll",
    "msvfw32.dll",
    "mswsock.dll",
    "ncrypt.dll",
    "netapi32.dll",
    "normaliz.dll",
    "ntdll.dll",
    "ole32.dll",
    "oleacc.dll",
    "oleaut32.dll",
    "opengl32.dll",
    "pdh.dll",
    "powrprof.dll",
    "profapi.dll",
    "propsys.dll",
    "psapi.dll",
    "rasadhlp.dll",
    "rpcrt4.dll",
    "rstrtmgr.dll",
    "rtworkq.dll",
    "schannel.dll",
    "secur32.dll",
    "setupapi.dll",
    "shcore.dll",
    "shell32.dll",
    "shlwapi.dll",
    "sspicli.dll",
    "ucrtbase.dll",
    "uiautomationcore.dll",
    "urlmon.dll",
    "user32.dll",
    "userenv.dll",
    "usp10.dll",
    "uxtheme.dll",
    "version.dll",
    "wevtapi.dll",
    "winhttp.dll",
    "wininet.dll",
    "winmm.dll",
    "winspool.drv",
    "wintrust.dll",
    "wlanapi.dll",
    "wldap32.dll",
    "ws2_32.dll",
    "wsock32.dll",
    "wtsapi32.dll",
}

OPTIONAL_DRIVER_DLLS = {
    "nvcuda.dll",
    "nvfatbinaryloader.dll",
    "nvml.dll",
    "opencl.dll",
    "vulkan-1.dll",
}

REDISTRIBUTABLE_PREFIXES = (
    "msvcp",
    "vcruntime",
    "vcomp",
    "concrt",
    "cudart",
    "cudnn",
    "cublas",
    "cufft",
    "curand",
    "cusolver",
    "cusparse",
    "nvrtc",
    "nvjitlink",
)


def is_allowed_external_dll(name: str) -> bool:
    if name.startswith(("api-ms-", "ext-ms-")):
        return True
    if name.startswith(REDISTRIBUTABLE_PREFIXES):
        return False
    return name in WINDOWS_SYSTEM_DLLS or name in OPTIONAL_DRIVER_DLLS


def audit_bundle(bundle_root: Path) -> dict:
    import pefile

    root = Path(bundle_root).resolve()
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".exe", ".dll", ".pyd")]
    available = {p.name.lower() for p in files}
    missing: dict[str, list[str]] = {}
    count = 0

    for path in files:
        try:
            pe = pefile.PE(str(path), fast_load=True)
            pe.parse_data_directories(directories=[1, 13])
        except pefile.PEFormatError:
            continue
        count += 1
        entries = list(getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])) + list(getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", []))
        for entry in entries:
            if not entry.dll:
                continue
            name = entry.dll.decode("ascii", errors="ignore").lower()
            if name not in available and not is_allowed_external_dll(name):
                missing.setdefault(name, []).append(path.relative_to(root).as_posix())
        pe.close()

    return {
        "ok": not missing,
        "native_files": count,
        "unbundled_non_system_dependencies": missing,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("report", type=Path)
    options = parser.parse_args()
    report = audit_bundle(options.bundle)
    options.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report), flush=True)
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
