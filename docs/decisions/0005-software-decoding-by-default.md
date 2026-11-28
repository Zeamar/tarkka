# 0005. Software decoding by default

- Status: accepted
- Date: 2026-11-28

## Context

mpv can decode video on the GPU (`hwdec`), which lowers CPU load. On the
development machine (NVIDIA GeForce RTX 5060 Ti, Linux Mint 22.3, libmpv
0.37, FFmpeg 6.1), `hwdec=auto-safe` selects NVDEC, and frames shown right
after a seek contain corrupted horizontal bands that are not in the video. The
same frame decoded in software, by mpv or by FFmpeg directly, is clean.

Tarkka is an inspection tool: users seek a lot and look closely at single
frames. A wrong frame is worse than a busy CPU, and modern CPUs decode 1080p
and 4K H.264/HEVC in real time without trouble.

## Decision

Decode in **software by default** (`hwdec=no`). Hardware decoding stays
available with the `--hwdec MODE` command line option (for example
`--hwdec auto-safe`), and later as a setting.

## Consequences

- Correct frames on every system, at the cost of higher CPU usage.
- Very high resolution or high frame rate material (8K, 4K at 120 fps) may
  stutter on slower CPUs; such users can enable hardware decoding.
- Revisit when the libmpv/FFmpeg versions in common distributions are newer;
  the corruption may be specific to this driver and library combination.
