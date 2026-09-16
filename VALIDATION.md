# Validation record

Validated locally on Windows, 2026-09-16.

- .NET SDK 10.0.401 Release publish of the bridge and actual DownKyi Core / Infrastructure project references: passed with warnings treated as errors.
- Live local HTTP regression: a server-issued synthetic session cookie is not retained for a subsequent request; a redirect is returned to the caller rather than followed automatically. This prevents hidden pooled cookies surviving logout and cross-host credential forwarding.
- Python 3.12.4, pinned environment in `requirements.lock`: 16 tests passed, including cancellation of a real child process through the Windows virtual-environment launcher.
- FFmpeg integration at -3, 0, +3 semitones: expected tone frequency within 3 Hz, duration within 0.08 seconds, exact SHA-256 equality of copied encoded video stream.
- Real UVR MDX model inference on a synthetic audio fixture: passed.
- Real BS Roformer male/female inference on the same fixture: produced both stems and remixed output successfully. A synthetic fixture proves execution and shape compatibility, not perceptual separation quality on duets.
- Live Bilibili API: the user-supplied `BV1ps411b7A6` resolved successfully; QR login generation succeeded, then the unauthenticated session was explicitly cleared. QR contents were not printed or saved.
- End-to-end example: downloaded the 852×480 stream available without login, extracted audio, ran full vocal removal, and exported the 255-second karaoke video locally. The output file is excluded from Git.
- Desktop: Tkinter window startup, defaults and live rendering checked. Initial height was increased after observing clipped bottom controls.

User scan confirmation, authenticated high-resolution entitlements, and male/female perceptual quality on real duet recordings still need user validation. No Bilibili account credentials were requested from the user or loaded from an existing application.

## Portable Windows release

Release `0.1.0` was built from clean commit `b7d3a81df67f8fac960749873b95d6b823c4d191` on Windows 11 Pro x64, build 10.0.26200.

- Installed 70 pinned packages into a fresh build environment; included CPython 3.12.4, Tcl/Tk, self-contained .NET, FFmpeg, VC/TBB libraries and both model weights with metadata.
- Audited regular and delay-load imports of 665 PE executables/libraries: no missing non-system DLL dependencies. This caught and corrected dependencies that the development machine initially supplied globally.
- Moved the bundle to a new directory containing Chinese characters and spaces. Started the real packaged `BiliKTV.exe` with developer paths removed and .NET locations set to nonexistent directories.
- Confirmed isolated Python paths and native ML modules reside inside the bundle. Queried Windows' loaded-module paths to confirm VC and TBB runtimes were loaded from the bundle.
- Initialized the complete Tk desktop, and exercised the self-contained bridge's ping/logout protocol without retaining a session.
- Verified every bundled model and metadata hash. Blocked Python socket connections for the verifier and its inference children.
- Exported real three-second synthetic videos with retained vocals, full vocal removal, male-only removal and female-only removal, each shifted +3 semitones; verified resolution, audio stream and duration.
- All checks passed. Each bundle contains `verification.json`, `native-audit.json`, build provenance, source snapshots and per-file SHA-256 hashes.

Windows 10 is the intended additional target, but was not tested on a separate Windows 10 machine or clean VM. PE dependency auditing checks DLL availability; it does not replace testing OS-specific exports and hardware requirements on target systems. The release is unsigned and uses CPU inference.

## Version 0.1.1: pitch range extension

Validated on Windows 11 x64, 2026-09-17, from clean application commit `55fa0a333dc4fc00593171a648292a9f419ade8b`.

- Extended the shared UI/backend range to -6 through +6 semitones; zero remains the default. Values outside this range and noninteger values are rejected.
- All 26 tests passed. Real FFmpeg tests cover every one of the 13 pitch settings, checking tone frequency within 3 Hz, duration within 0.08 seconds and byte-identical encoded video streams.
- The packaged desktop exposes all 13 settings. Its isolated, relocated runtime passed native-library and model-integrity checks; all 665 native files passed dependency auditing.
- With Python networking blocked, the packaged executable exported retained-vocal videos at both -6 and +6 and all three vocal-removal modes at +6. Boundary tone frequencies, resolution, duration and audio presence passed verification.
- The complete Windows x64 bundle includes the same offline models and runtimes as 0.1.0. Target Windows 10 still requires separate machine validation.

## GPU-first and persistent login (0.1.2)

Validated on 2026-09-17 with Python 3.12.13 and .NET SDK 10.0.301:

- 32 Python tests passed, including actual bridge protocol, all pitch settings, cancellation, GPU selection/error handling and Windows PowerShell split-archive extraction/corruption rejection.
- Bridge Release build and security executable passed. Synthetic DPAPI credentials survive storage recreation, are not plaintext, recover from corruption and are deleted by logout; HTTP credentials remain scoped to the provider and redirects remain explicit.
- Both real models ran on GPU: ONNX CUDAExecutionProvider for the vocal model and CUDA PyTorch parameters for BS Roformer. ONNX automatic execution fallback is disabled after session validation.
- Real Bilibili source BV1DuZFBbEdE downloaded using the application bridge. Identical 30-second vocal input, three runs per backend: CPU median 152.67 seconds, CUDA median 20.70 seconds (7.38x). See BENCHMARK.md and benchmark.json for input hashes, parameters and limitations.
- Login persistence was verified with synthetic credentials; a real account QR scan and restart remains an interactive acceptance check. No existing browser or DownKyi account was imported.

The published portable bundle carries its own verification.json, verification-cpu.json and native-audit.json. These generated receipts describe that exact package's relocation, offline exports, backend selection and DLL audit.
