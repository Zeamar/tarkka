# 0017. Media information and the audio level meter

- Status: accepted
- Date: 2026-11-30

## Context

When checking a video it matters what is actually in the file: the real
resolution (the stored frame size, and the size it is shown at when pixels
are not square), the frame rate, the bit depth and colour properties, and
the audio tracks. Another player's codec window was the only way to see
this. A silent video raised a question Tarkka could not answer: does the
file have no audio track, an audio track nobody can decode, or is the
system muted or playing to the wrong device?

The engine knows all of this. mpv 0.37 reports the container
(`file-format`, `file-size`), every track with its codec and container
values (`track-list`: `demux-w/h`, `demux-par`, `demux-fps`,
`demux-channel-count`, `demux-samplerate`, `lang`), the decoded picture
(`video-params`: `w/h`, `dw/dh`, `pixelformat`, `colormatrix`,
`primaries`, `gamma`, `colorlevels`, `rotate`) and the decoded audio
(`audio-params`). An audio filter can measure levels: FFmpeg's `astats`
puts each audio frame's statistics in the filter's metadata
(`af-metadata/<label>`), in dBFS.

Measured on the development machine (mpv 0.37.0, FFmpeg 6.1):

- Levels in mpv's user filter chain (`af`) are taken before mpv's volume
  and mute: the RMS stayed at -21.07 dBFS at volume 100, volume 0, muted,
  volume 30 and at double speed (scaletempo2 comes later, in the output
  chain). The same with the null and the PipeWire output.
- `astats` with only per-channel peak and RMS costs about 0.1 % of one CPU
  core in real time (20 minutes of 48 kHz stereo FLAC filtered in 1.9 s
  instead of 0.6 s without it). It passes the audio through unchanged and
  adds no audible delay.
- The filter sees the audio before it is heard, because mpv filters ahead to
  fill the output buffer (`audio-buffer`, 0.2 s). Against the playback
  position the meter led by 0.25 s (AAC, PipeWire), 0.34 s (FLAC, larger
  frames) and 0.38–0.44 s (null output). The metadata has no timestamp.
- The metadata is that of the latest audio frame only. With PipeWire,
  frames pass the filter one at a time as the output asks for audio: every
  21–23 ms for AAC at 44.1 kHz, with about one wakeup in twelve taking two
  frames at once. The null output takes two frames every 50 ms. Reading the
  property every 40 ms saw 148 of 258 frames, and the sample file's 40 ms
  beep was sometimes missed or caught only by its quieter edge, so the bar
  jumped by different amounts for beeps that sound the same. Reading every
  10 ms saw every frame (except the first of two taken together); a read
  takes 30–60 µs. Observing the property does not help: mpv reports it only
  about 25 times a second, with the video's frames.
- Even with every frame read, a short sound's RMS depends on how it falls
  into the 23 ms frames (about 2 dB for the beep); its peak does not. The
  sample's AAC encoding itself makes the beeps differ by 1–4 dB, which is
  not audible; in the uncompressed source they are identical.
- Adding or removing a labelled filter while playing updates the chain in
  place: other filters keep their state and playback does not stop.
- Without audio, the metadata property is simply unavailable; no warnings.
- An audio track that cannot be decoded (tested with an unknown Matroska
  codec id) stays in `track-list` with `selected: false` and no decoder;
  `aid` becomes `no`. mpv does exactly the same when the audio device cannot
  be opened, and then logs "Could not open/initialize audio device -> no
  sound." `decoder-list` names every codec mpv can decode.

## Decision

- **`Player.media_info`** returns an engine-neutral `MediaInfo` snapshot
  (`tarkka.core.media_info`): path, container name for people, size,
  duration, overall bitrate, video tracks (stored and display size,
  rotation, frame rate, pixel format, bit depth, colour matrix, primaries,
  transfer, range), audio tracks (codec, channels and layout, sample rate,
  language), subtitle tracks, and the audio output. `media_info_changed`
  reports changes. It is valid from `file_loaded` on; details known only
  once decoding starts (the picture format) follow.
- The mpv backend reads the properties afresh whenever one of them changes
  (`track-list`, `video-params`, `audio-params`, `aid`, `vid`,
  `current-ao`), coalescing a burst into one update. The translation is a
  pure function (`backends/mpv/media_info.py`). Bit depth comes from the
  pixel format name; with hardware decoding the surface's inner format
  (`hw-pixelformat`) is used.
- **Audio status** (`MediaInfo.audio_status`): no audio track; audio tracks
  but none playing → cannot be decoded, unless mpv logged that the audio
  device could not be opened and a track has a decoder → no audio output;
  otherwise playing. Tarkka never turns the audio off itself, so a track
  that is not playing has failed. Whether a track's codec has a decoder at
  all comes from `decoder-list`, which tells "no decoder for ac4" from "the
  decoder failed".
- **Levels**: `Player.set_audio_metering(True)` inserts
  `@tarkka-level:lavfi=[astats=metadata=1:reset=1:measure_perchannel=Peak_level+RMS_level:measure_overall=none]`
  at the front of the user filter chain (`af pre`), and `af remove` takes
  it out again, leaving any other filter alone. (Since ADR 0025 the
  whole chain is set with `af set`, the meter last, after the equalizer.) While audio plays, the
  backend reads the result every 10 ms, so that no audio frame is skipped,
  skips unchanged results (no new audio between reads, at the end, after a
  seek) and emits `audio_levels_changed(AudioLevels)` for each reading
  **delayed by mpv's `audio-buffer`** (0.2 s), so the meter follows what is
  heard to within 0.05–0.15 s. Readings still waiting when playback pauses
  or seeks are dropped.
- **Media information window** (built-in feature `media_info`): `I` and
  View → Media information… open and close a window with the file, each
  video and audio track and the subtitles, problems marked with a warning,
  and a Copy button for the text. `I` follows mpv's own "i" for its
  information overlay. It is a window rather than a panel because the
  information is looked up now and then, not watched, and panels are hidden
  in fullscreen. It opens without taking the keyboard, so the player's keys
  keep working; it follows the next file while open.
- **Resolution on 1:1**: choosing 1:1 shows "1:1 · 1280 × 720" on the
  video, with the stored size and rotation when they differ
  ("1:1 · 768 × 576 (stored 720 × 576)").
- **Level meter** (built-in feature `audio_meter`) on the control bar,
  right of the volume slider, so it sits next to the volume and mute it is
  to be told apart from, and stays visible in fullscreen. One thin bar per
  channel (a silent channel shows): RMS as a bright bar, the peak as a dim
  bar beyond it, and a white mark that stays at the highest peak for 1.5 s.
  The mark touches the peak bar it marks, as on other meters; a first
  version drew the peak only as the mark, which then ran ahead of the RMS
  bar with a gap and looked like a fault. Bars rise at once and fall at
  20 dB/s; the scale runs from -60 to 0 dBFS, green, then amber from -12,
  red from -3. Instead of
  bars it says "no audio", "can't decode" or "no output", and the full
  reason appears on the video when a file opens and when the meter is
  clicked (clicking also reads the levels out and says if Tarkka is muted).
  There is no tooltip, which over the control bar covers the cursor.
  View → Audio level meter hides it and stops the measuring.
- **`FeatureContext.add_control_bar_widget()`** gives features a place for
  small indicators on the control bar; the meter is its first user
  (ADR 0007: built-ins use only the feature interface).

## Consequences

- A silent file is explained at once: "No audio track", "Audio cannot be
  decoded: no decoder for …", "No audio output: …", or a meter that moves
  while Tarkka is muted, which points at the system's mixer or routing.
- The meter shows the file's signal, not what reaches the speakers. A
  wrong output device inside PipeWire or a muted system mixer is not
  detected; the meter only shows that Tarkka delivers audio.
- The 0.2 s delay assumes mpv's default buffer; a device with a much larger
  latency makes the meter lead slightly. Reading every 10 ms costs well
  under 1 % of a CPU core. An output that hands mpv several frames at once
  (the null output) shows only the last of them, and a short sound's RMS
  varies with the frame boundaries; the meter is for "is there a signal",
  not for mastering.
- The audio output failure is recognised from mpv's log text, which a
  future mpv could change; the status then reads "cannot be decoded".
- The `af` property now belongs to the player; a future feature that adds
  audio filters must add labelled filters (`af add`) rather than replace the
  list.
