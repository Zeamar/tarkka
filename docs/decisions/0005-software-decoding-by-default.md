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

## Follow-up investigation (2026-11-29)

The decision stands. Later measurements located the fault more precisely.
Method: open the 720p sample in Tarkka's window, pause, seek exactly to
several positions in a row, grab the widget's framebuffer after each seek
and compare it pixel by pixel with software decoding. This was done on the
real display (`xcb`) and on the `offscreen` platform. NVIDIA driver 595.

- **The decoded frames are correct.** mpv's screenshots of the decoded image
  (`screenshot-to-file <file> video`) are identical for software decoding,
  NVDEC, NVDEC copy-back and VDPAU, inside Tarkka too. The mpv command-line
  player (`vo=null` and `vo=gpu`) and python-mpv without Qt show no
  corruption either.
- **The fault is in rendering.** The bands appear only when mpv draws a
  hardware-decoded frame through the render API into Tarkka's
  `QOpenGLWidget`. NVDEC, NVDEC copy-back and VDPAU are corrupted in exactly
  the same way, and the result is identical on every run.
- **Only the two-plane format is affected.** Hardware decoders deliver NV12
  (a luma plane and one interleaved chroma plane); software decoding of the
  same file delivers three-plane yuv420p. Converting to yuv420p before
  rendering (`vf=format=yuv420p`) removes the corruption.
- **It depends on the chroma scaler.** With mpv's default (`cscale` follows
  `scale=lanczos`) the first seek after loading is clean and frames get
  increasingly corrupted from the second or third seek on. With
  `cscale=bilinear` (or `gpu-dumb-mode=yes`) every compared frame matched
  software decoding, on both platforms and with NVDEC interop too.
- **It depends on the OpenGL context version.** Qt's default context (4.6
  compatibility on the real display) and a 4.6 core context show it. A 3.3
  core context did not on the real display, but did on `offscreen`.
- **`Qt.AA_ShareOpenGLContexts` is not the cause.** The same frames are
  corrupted with and without it. An earlier test suggested otherwise because
  it compared only the first seek after loading, the one seek that is
  usually clean.

Conclusions:

- The GPU is not failing. The corruption is deterministic and bit-for-bit
  repeatable, and the hardware decoder's output itself is correct.
- The likely cause is a driver or mpv 0.37 bug in multi-pass chroma scaling
  of two-plane textures in an OpenGL 4.x context.
- With hardware decoding enabled, Tarkka now scales chroma bilinearly
  ([ADR 0010](0010-bilinear-chroma-with-hardware-decoding.md)). When
  revisiting this, verify with the method above, using several seeks per run.
