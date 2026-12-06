# 0025. One audio equalizer, with bass and treble as its outer bands

- Status: accepted
- Date: 2026-12-06

## Context

Recordings of speech often need help to be understood: rumble and boom in
the bass, dull or muffled voices, hiss. The roadmap had two ideas for this:
bass and treble controls (P5.13) and a simple equalizer with presets for
listening (P5.14). Built one after the other, both would control the same
frequencies. Two sets of controls side by side add up in ways that are
hard to follow, and replacing the first with the second later would change
what users have learnt.

mpv runs FFmpeg's audio filters in its user filter chain (`af`), before its
own volume and mute. FFmpeg's biquad filters cover what an equalizer needs:
`lowshelf` and `highshelf` (the same as `bass` and `treble`) and
`equalizer` (a peaking band). Measured on the development machine (mpv
0.37.0, FFmpeg 6.1), with a 1 kHz tone and the level meter's `astats`
after the filters:

- A band's gain changes live with `af-command <label> g <dB> <filter>`:
  +6 dB on the 1 kHz band raised the level by exactly 6.00 dB, -6 dB
  lowered it by 6.00 dB. The audio keeps playing.
- The command's last argument, the filter inside the label's graph, is
  needed. With the default target `all`, FFmpeg passes the command to
  every filter of the graph and returns the answer of the last one, which
  does not know the command. mpv then reports an error, although the gain
  has changed.
- Adding or removing another labelled filter (the level meter) keeps the
  equalizer filters and the gains set by `af-command`.
- A new file rebuilds the chain from the `af` option, whose text still
  holds the gains the filters were added with. The gains set later by
  `af-command` are lost, and mpv reports `audio-reconfig` while the new
  file's audio starts.
- The biquads work in the format of their input, so 16-bit audio would
  clip inside a boosted band. With `precision=f32` they work in floating
  point, and mpv's volume, later in the chain, can still bring a boosted
  signal down before the output.

## Decision

- **One equalizer with seven bands.** The outer bands are the bass and
  treble controls, so there are no separate ones:

  | Band | Filter | Frequency |
  |------|--------|-----------|
  | Bass | `lowshelf` | 100 Hz |
  | 250 | `equalizer`, one octave wide | 250 Hz |
  | 500 | `equalizer` | 500 Hz |
  | 1k | `equalizer` | 1 kHz |
  | 2k | `equalizer` | 2 kHz |
  | 4k | `equalizer` | 4 kHz |
  | Treble | `highshelf` | 8 kHz |

  Each band ranges from -12 to +12 dB in steps of 1 dB. The list of bands
  is in `tarkka.core.equalizer`.
- **Player interface**: `equalizer_gains` (one gain per band),
  `set_equalizer_gains()` and the signal `equalizer_changed`. The gains are
  kept when another file is opened, like the image adjustments, and are not
  saved when the program closes.
- **mpv backend**: each band is a labelled filter,
  `@tarkka-eq-<n>:lavfi=[<filter>=f=<Hz>:g=<dB>…:precision=f32]`. While
  every band is at 0 dB the filters are not in the chain at all, so a flat
  equalizer leaves the audio untouched. The first band moved away from 0 dB
  sets the whole user filter chain with one `af set`: the seven bands at
  the current gains, then the level meter if it is on. One `af pre` with
  several filters would also do, but mpv 0.37 warns that this is
  deprecated. Later changes are sent with `af-command` to the changed bands
  only, and a flat equalizer sets the chain again without them. After
  every `audio-reconfig` (a new file, another audio track) the backend
  sends all gains again. These calls wait for a renderer option change that
  is under way, like other synchronous calls (ADR 0021). (Superseded by
  ADR 0027: mpv also recreates the filters from the `af` text after every
  seek, so every change now sets the chain with the gains in the text.)
- **Level meter after the equalizer**: the meter's filter is now the last
  entry of the chain, which the backend sets as a whole (`af set`) when the
  meter is turned on or off, instead of inserted at the front (`af pre`,
  ADR 0017). The meter thus shows the level after the equalizer, which is
  what mpv's volume receives.
- **Audio panel** (built-in feature `audio`, key `A`): seven vertical
  sliders with their values in dB and a Reset button. It starts as a tab
  with the Transcript and Bookmarks panels; `A` brings it to the front
  (P1.12).
- **Presets for listening** (clearer speech, less rumble or hum, noise
  reduction) come next, in the same panel. They set the bands and switch
  filters that are not equalizer bands: a high-pass filter, a 50/60 Hz notch
  and FFmpeg's `afftdn`. (ADR 0027 made the filters clean-up controls of
  their own beside the presets, and uses `afwtdn` instead of `afftdn`.)

## Consequences

- Bass and treble are the outer sliders. Those who want no more than tone
  controls leave the others at 0.
- A band boosted on loud material can go above full scale. mpv's chain
  works in floating point from the equalizer on, so turning the volume down
  avoids clipping. The meter shows the level after the equalizer. There is
  no automatic headroom: it would make the whole sound quieter whenever a
  band is raised.
- The first band moved away from 0 dB, and Reset, rebuild mpv's filter
  chain once. mpv does this in place, without stopping the audio.
- A new file plays its first moment of audio, before `audio-reconfig` has
  been handled, with the gains the filters were added with. The difference
  is milliseconds long.
- The Windows package builds FFmpeg 9.1 and mpv 0.42 with all of FFmpeg's
  audio filters, so the same filters are there. The Windows job of the
  release builds runs the equalizer's integration test against them.
