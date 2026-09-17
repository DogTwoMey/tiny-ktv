# Alignment verification audio

`alignment.wav` contains two self-authored test sentences synthesized locally with Windows SAPI, Microsoft David Desktop. It contains no song audio or user data.

1. The morning light is shining through the window.
2. We sing together and welcome a brand new day.

The first synthesized waveform starts at 2.000 seconds and ends at 4.854 seconds. The second starts at 5.854 seconds and ends at 8.973 seconds. Total duration is 9.973 seconds, including leading, intermediate and trailing silence. Actual spoken phonemes occupy slightly shorter intervals.

The audible spans measured at an absolute amplitude threshold of 0.001 are 2.110–4.109 seconds and 5.965–8.220 seconds. Verification tolerates 0.15 seconds at the onset and 0.20 seconds at the ending.

Release verification aligns these exact lines on CUDA and CPU, and verifies that adding one second of silence moves the first onset accordingly.
