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
