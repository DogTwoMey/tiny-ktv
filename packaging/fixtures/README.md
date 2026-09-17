# Alignment verification audio

`alignment.wav` contains two self-authored test sentences synthesized locally with Windows SAPI, Microsoft David Desktop. It contains no song audio or user data.

1. The morning light is shining through the window.
2. We sing together and welcome a brand new day.

The first synthesized waveform starts at 2.000 seconds and ends at 4.854 seconds. The second starts at 5.854 seconds and ends at 8.973 seconds. Total duration is 9.973 seconds, including leading, intermediate and trailing silence. Actual spoken phonemes occupy slightly shorter intervals.

The audible spans measured at an absolute amplitude threshold of 0.001 are 2.110–4.109 seconds and 5.965–8.220 seconds. Verification tolerates 0.15 seconds at the onset and 0.20 seconds at the ending.

Release verification aligns these exact lines on CUDA and CPU, and verifies that adding one second of silence moves the first onset accordingly.

## Mandarin timing verification

`alignment-zh.wav` contains two self-authored Mandarin sentences synthesized with Windows SAPI, Microsoft Huihui Desktop, with the first repeated after the 30-second boundary. It is 40 seconds long, 16 kHz mono; silent gaps separate all three lines.

| Text | Audible start | Audible end |
| --- | ---: | ---: |
| 晨光照在窗前，我们一起唱歌。 | 2.111 | 5.359 |
| 晚风吹过山岗，明天又是晴天。 | 14.146 | 17.469 |
| 晨光照在窗前，我们一起唱歌。 | 32.111 | 35.359 |

Boundaries use amplitude threshold 0.001 on the synthesized source. Full release verification checks default Mandarin transcription, mother-text forced alignment, and alignment after adding one second of leading silence, with maximum onset/offset error below 0.35 seconds on this fixture. This bound is a regression criterion for controlled speech, not a universal song-accuracy promise.

## Kana verification audio

`kana.wav` is the self-authored phrase「あしたへすすもう」synthesized locally with Windows SAPI, Microsoft Haruka Desktop, and resampled to 16 kHz mono. The test lyric intentionally assigns「未来」the dictionary reading「みらい」. The acoustic checker must recognize the opening「あした」and flag disagreement while preserving the saved reading for human review. This is a smoke test of acoustic evidence, not a song-recognition accuracy benchmark; particle and vowel errors are permitted.
