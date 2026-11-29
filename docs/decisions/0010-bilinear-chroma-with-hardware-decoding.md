# 0010. Bilinear chroma scaling with hardware decoding

- Status: accepted
- Date: 2026-11-29

## Context

Hardware decoding (`--hwdec`) produced frames with corrupted horizontal
bands after seeks on the development machine. The investigation is in the
follow-up section of [ADR 0005](0005-software-decoding-by-default.md). The
decoded frames were correct. The fault appeared when mpv rendered two-plane
NV12 frames, which hardware decoders deliver, with its default chroma
scaler (`cscale` following `scale=lanczos`) into Qt's OpenGL 4.x context.
With `cscale=bilinear`, every compared frame matched software decoding.

Until now the `--hwdec` option was a trap: it was documented, but on an
affected system it silently gave wrong pictures.

## Decision

Whenever hardware decoding is enabled (`hwdec` is anything but `no`),
`MpvPlayer` sets `cscale=bilinear`. Software decoding stays the default
(ADR 0005) and keeps mpv's default chroma scaler.

Verification on the real display: after twelve paused exact seeks in one
run, NVDEC, `auto-safe` (which picked NVDEC) and NVDEC copy-back produced
frames whose largest difference from software decoding with the same
scaler was 1/255 in one colour channel, which is rounding. Before the
change, the same frames differed in bands across up to 1.7 % of the
picture.

## Consequences

- `--hwdec` gives correct frames on the affected system.
- With hardware decoding, chroma is scaled a little more softly than mpv's
  default. Chroma is stored at half resolution in common video, so the
  difference is hardly visible. mpv's lightweight default profile also uses
  bilinear chroma scaling.
- The zoom and scaling settings of phase 3 (P3.3) must keep `cscale=bilinear`
  while hardware decoding is on, or the corruption returns. A test checks
  that the player sets it.
- Systems that never had the fault pay the small quality cost too. The
  setting can be relaxed once a fixed driver or mpv version is confirmed
  with the method in ADR 0005.
