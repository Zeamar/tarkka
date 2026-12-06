# 0026. A shorter audio dropout where the A–B loop jumps back

- Status: accepted
- Date: 2026-12-06

## Context

Every time the A–B loop jumps from B back to A, the audio drops out
briefly. This happens in every Tarkka version, so it is not caused by the
audio filters (ADR 0017, 0025). Tarkka leaves the looping to mpv
(`ab-loop-a`/`ab-loop-b`, ADR 0015).

**Why mpv drops out.** When playback reaches B, mpv seeks back to A without
flushing the audio output, so the audio still buffered before B keeps
playing during the seek. But with a video track, mpv then holds back the
new audio until the old audio has been played completely ("blocked,
waiting for old audio to play" in `player/audio.c`; the code is the same
from mpv 0.37 to the current master). The audio output therefore runs dry
on every round, and the silence lasts until the sound server next asks for
audio. Files without video loop without any gap, since the hold does not
apply to them.

**Measurement.** Measured on the development machine (mpv 0.37.0, PipeWire
1.0.5, PipeWire's default period of 1024 samples at 48 kHz) by playing loops
into a temporary PipeWire null sink and recording it. The clip's audio is a
level that rises steadily with time, so the recording shows both silence and
any audio that was skipped (`scripts/measure_loop_gap.py`). A 0.6 s loop in
a light 25 fps video:

| Setting                      | Silence per jump | Media played per round |
|------------------------------|-----------------:|-----------------------:|
| mpv's defaults (before)      | 42.7 ms          | all 600 ms             |
| `pipewire-buffer=20` (after) | 10.7 ms          | all 600 ms             |
| no video track               | 0 ms             | all 600 ms             |

The same before and after numbers came from Tarkka's player with the real
video output (libmpv render API in a window). The silence is two PipeWire
periods (2048 samples) and does not depend on the frame rate (10, 25 and
60 fps gave the same), the sample rate or channels, or where the loop is.
mpv's `pulse` output gave 40 ms.

The gap grows when decoding the video from the keyframe before A to A takes
longer than the about 70 ms of old audio that still plays during the seek.
In a deliberately heavy 1080p H.264 clip (noise, keyframes 10 s apart), the
silence was 43–85 ms with A half a second after a keyframe, 128–171 ms
1.5 s after it and 256 ms 3 s after it (107–117 ms and 213 ms with
`pipewire-buffer=20`).

**What did not help.** Each was measured as above:

- mpv options: `gapless-audio` (yes and no), `audio-stream-silence`,
  `cache=yes` (the loop's packets kept in memory), `vd-queue-enable`,
  `video-latency-hacks`, `hr-seek-framedrop=no`: no change.
  `audio-buffer` 0.05 s and 1 s left the light video's 42.7 ms as it was;
  with 1 s the heavy clip's silence varied from round to round (43–256 ms).
  `initial-audio-sync=no` made the rounds longer and stopped the heavy clip
  from looping.
- The loop's seek is always precise (mpv uses an exact seek for the A–B
  loop). A keyframe seek would move the loop start off its frame, which an
  inspection tool cannot do.
- Tarkka doing the jump itself, with an ordinary exact seek when the
  position reaches B: an ordinary seek flushes the audio output instead of
  waiting for it, which was gapless with the light test video but worse
  everywhere else (42.7 ms with the `pulse` output, 85–213 ms with heavier
  videos), because the decoding no longer overlaps the old audio. The end
  of the loop would also depend on how quickly the GUI thread reacts, and
  the frame at B would be shown before the jump.

The only setting that changes the silence is the audio output's period.
mpv asks PipeWire for a latency with `pipewire-buffer` (the stream's
`node.latency`); PipeWire runs the whole graph of that sound card at the
smallest latency any stream asks for, by default rounded down to a power of
two. With 20 ms (960 samples) the period was 512 samples instead of 1024
(seen with `pw-top`):

| `pipewire-buffer`     | Silence per jump |
|-----------------------|-----------------:|
| native (default), 50  | 42.7 ms          |
| 30                    | 21.3 ms          |
| 20, 15                | 10.7 ms          |
| 10                    | 5.3 ms           |
| 5                     | 2.7 ms           |

## Decision

`MpvPlayer` sets mpv's `pipewire-buffer` to 20 ms
(`PIPEWIRE_BUFFER_MS`), when the libmpv knows the option; a libmpv without
PipeWire output (such as the Windows package's) leaves it out
(`supported_options()`, now with a trial value for options that are not
yes/no). The loop itself is still mpv's, with its exact start and end.

20 ms gives a period of 512 samples (10.7 ms at 48 kHz), which is common
for desktop applications, and cuts the dropout by three quarters. A shorter
latency would shorten it further, but would make the sound card's whole
graph wake up every 5 ms or less while Tarkka plays, which a video player
does not need.

## Consequences

- On Linux with PipeWire, the dropout at the loop's jump is about 11 ms
  instead of about 43 ms. It does not disappear: mpv's hold on the new audio
  cannot be turned off.
- With video that is slow to decode and an A far from the keyframe before
  it, the decoding still adds to the gap (hundreds of milliseconds with
  long keyframe intervals and heavy video); no option overlaps it with
  playback.
- While Tarkka plays audio, the sound card's PipeWire graph runs with
  512-sample periods instead of 1024, and other applications on the same
  card follow. mpv's own audio buffer (`audio-buffer`, 0.2 s), which covers
  stalls in mpv itself, is unchanged, and so is the level meter's delay
  (ADR 0017).
- mpv's `pulse` output (used when the libmpv has no PipeWire output or no
  PipeWire server runs) and Windows' WASAPI output keep their own periods.
  The dropout on Windows has not been measured.
- The dropout cannot be measured by the test suite: the null audio output
  does not model a sound server's periods. A test checks that the option is
  set; `scripts/measure_loop_gap.py` repeats the measurement on a Linux
  machine with PipeWire, for example after an mpv update.
- If a later mpv stops holding back the new audio, the loop could become
  gapless; the script shows it.
