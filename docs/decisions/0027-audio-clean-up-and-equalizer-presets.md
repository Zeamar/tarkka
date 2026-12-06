# 0027. Audio clean-up filters and equalizer presets for listening

- Status: accepted
- Date: 2026-12-06

## Context

The equalizer (ADR 0025) shapes the sound, but recordings that are hard to
understand often carry something that should go rather than be balanced:
low rumble from traffic, wind or handling, the hum of mains electricity,
and steady hiss. The roadmap (P5.14) asked for presets for listening:
clearer speech, less rumble or hum (a high-pass filter, a 50/60 Hz notch)
and noise reduction with FFmpeg's `afftdn`.

The filters were measured with FFmpeg 6.1 (the version mpv 0.37 uses on the
development machine) and then tried live in libmpv:

- **High-pass.** One biquad at 80 Hz falls 12 dB per octave (-8.8 dB at
  50 Hz). Two biquads with the Q values of a 4th-order Butterworth filter
  (0.5412 and 1.3066) fall 24 dB per octave: -16 dB at 50 Hz, -34 dB at
  30 Hz, -0.7 dB at 100 Hz and nothing measurable above 150 Hz.
- **Hum notches.** `bandreject` with Q 10 at the mains frequency and its
  multiples. In single precision a 50 Hz notch at 48 kHz lowers the tone by
  only 33 dB; with `precision=f64` the tone is gone. 0.2 Hz off the mains
  frequency the notch still takes 22 dB, and a 120 Hz tone (a low voice)
  loses 0.6 dB. With Q 5 that tone would lose 2.1 dB.
- **`afftdn`** reduces noise by its `nr` only when its noise floor `nf`
  matches the noise. Asked for 12 dB with noise tracking (`tn=1`), it
  lowered white noise at -55 dBFS by 5.7 dB, at -45 dBFS by 1.7 dB and at
  -35 dBFS by 0.3 dB. Its output is also 21–25 ms late against the
  timestamps, so speech would lag behind the picture.
- **`afwtdn`** (wavelet denoising) with `adaptive=1` estimates the noise
  itself: whatever the noise level, it lowered noise alone by the amount
  set with `percent` (85 %: 16.5 dB), and its output is not delayed. On a
  synthetic voice in pink noise it raised the signal-to-noise ratio by
  2–3 dB at 5 to 25 dB; with the voice below the noise it lowered both.
  It costs about as much CPU as `afftdn`. `anlmdn` was weaker and five
  times as costly.
- All of them can be added and removed while audio plays, in the same
  `af set` as the equalizer and the level meter, without warnings from mpv.
- **Seeks recreate the filters.** mpv frees each lavfi graph when it seeks
  (an A–B loop seeks every time round) and builds it again from the `af`
  text. Gains set with `af-command` (ADR 0025) were lost at every seek: the
  equalizer went back to the gains it was added with.
- **Changing the text instead.** With the gain in the text, `af set`
  recreates only the band whose text changed. Logged per audio frame after
  the band, recreating it gave no larger jump between samples than the
  tone itself, even from -4 to +12 dB; its new biquad takes a few
  milliseconds to reach the new gain. `af-command` replaces the
  coefficients under the running filter and gave jumps up to 1.9 times the
  tone's own.
- **afwtdn learns the noise.** In adaptive mode it takes the noise's
  measure only from frames (8192 samples by default) that look like noise
  alone, and until the first one it removes nothing. A recreated filter
  starts again, so after a seek the noise is heard until the next pause
  long enough for a whole frame: with pink noise alone it began after
  1.5 seconds, and on a test clip with pauses every 2.5 seconds it was
  heard for about 2 seconds after every jump.
  Its strength (`percent`) can change by `af-command` without forgetting
  the noise. Smaller frames or fewer `levels` changed how soon the first
  noise frame was recognised in unpredictable ways, and with `levels` set
  FFmpeg 6.1 crashed at the end of the audio; with the defaults it ran
  without a crash at 15 durations, two sample rates and both strengths.

## Decision

- **Clean-up filters** (`tarkka.core.audio_cleanup.AudioCleanup`), each on
  or off and independent of the equalizer:
  - *Rumble*: cut below 80 Hz with a 4th-order Butterworth high-pass.
  - *Mains hum*: off, 50 Hz or 60 Hz. Notches at the frequency and its
    multiples up to the fourth (50, 100, 150, 200 Hz), Q 10, in double
    precision.
  - *Noise reduction*: off, light or strong, with `afwtdn=adaptive=1`.
    Light removes 50 % of the noise it finds (6 dB lower), strong 82 %
    (15 dB lower). `afwtdn` replaces the `afftdn` the roadmap named,
    because it needs no noise level and keeps the sound in time with the
    picture.
- **Player interface**: `audio_cleanup`, `set_audio_cleanup()` and the
  signal `audio_cleanup_changed`. Like the equalizer, the filters stay when
  another file is opened and are not saved when the program closes.
- **mpv backend**: each filter that is on is one labelled entry
  (`@tarkka-rumble`, `@tarkka-hum`, `@tarkka-noise`) at the front of the
  user filter chain, before the equalizer bands and the level meter, set
  with the same `af set`. Every change of a filter or a gain sets the
  whole chain again, with the equalizer's gains in the text (instead of
  `af-command`, ADR 0025), so the filters mpv recreates after a seek or for
  a new file are the current ones. The noise filter keeps the text it was
  added with while it is on: changing between light and strong sends the
  new `percent` with `af-command`, and the backend sends it again after
  every playback restart and `audio-reconfig`. Turning the level meter on
  or off now also waits for a renderer option change under way, like the
  other synchronous calls (ADR 0021).
- **Equalizer presets** (`EQUALIZER_PRESETS` in `tarkka.core.equalizer`),
  each a set of gains that replaces the current ones:

  | Preset | Bass | 250 | 500 | 1k | 2k | 4k | Treble |
  |--------|-----:|----:|----:|---:|---:|---:|-------:|
  | Flat | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
  | Clearer speech | -9 | -3 | 0 | 0 | +4 | +4 | 0 |
  | Less boom | -4 | -6 | -2 | 0 | 0 | 0 | 0 |
  | Less hiss | 0 | 0 | 0 | 0 | 0 | -3 | -9 |

  One speech preset serves both low and high voices: the consonants that
  carry intelligibility lie in the same 2–4 kHz range for both.
- **Audio panel**: a *Clean-up* box above the equalizer (in the order the
  filters work), and a *Preset* list at the top of the equalizer box. The
  list shows the preset whose gains are set, or "Custom".

## Consequences

- The clean-up filters remove what they remove whether or not it is noise:
  the hum filter also takes the same frequencies out of voices and music,
  and the rumble filter takes away the lowest notes of music.
- `afwtdn` estimates the noise from the audio itself. Where the voice is
  quieter than the noise, it cannot tell them apart and lowers both; the
  light setting limits that to 6 dB. Strong reduction can sound dull.
- Changing a clean-up filter or a gain rebuilds the changed entries of
  mpv's filter chain, in place.
- After every seek, and every time round an A–B loop, the noise reduction
  removes nothing until the next pause. A better noise reduction that
  needs no pauses (a speech model such as FFmpeg's `arnndn`, or a noise
  level measured by the backend) is left for later (P5.15).
- Presets do not include clean-up filters, so choosing one never turns a
  filter on or off behind the user's back.
- The Windows package's FFmpeg 9.1 has the same filters; the Windows job of
  the release builds runs the clean-up integration test against them.
