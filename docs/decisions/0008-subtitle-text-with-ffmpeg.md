# 0008. Subtitle text with FFmpeg, aligned to the engine's timeline, cached

- Status: accepted
- Date: 2026-11-29

## Context

The transcript and search need the whole text of a subtitle track with
timings. mpv shows subtitles but does not hand out a whole track as text
([0001](0001-libmpv-as-playback-engine.md)). Embedded tracks come in many
formats (SubRip, ASS, WebVTT, mov_text, …), external files in even more.
Long videos are large files, so reading them must not block the UI and should
not be repeated every time a file is opened.

Two findings shaped the details:

- One FFmpeg run can write each subtitle stream to its own output. Given
  pipes (`pipe:N`) as outputs, all text tracks are extracted in a single
  pass over the file with no temporary files; video and audio are not
  decoded. The 180 s sample file took 0.04 s.
- FFmpeg and mpv do not agree on where the timeline starts for every file.
  FFmpeg subtracts the smallest start time of all streams (which can be
  negative because of audio encoder delay); mpv subtracts the demuxer's
  start time. In a test file whose timestamps start at 10 s, FFmpeg's default
  output was 11 ms off from what mpv showed, and with other muxing the
  difference was the whole 10 s.

## Decision

- **Embedded tracks:** `ffprobe` lists the subtitle streams; one `ffmpeg`
  run converts every text stream to SRT, each into its own pipe, with
  `-copyts` so the times are the file's own timestamps. The store subtracts
  `Player.start_time` (the timestamp the engine shows as 0.0; mpv's
  `demuxer-start-time`). If the single pass fails, each stream is retried on
  its own so one bad stream does not hide the others. On platforms without
  `pass_fds` (Windows) each stream gets its own pass.
- **SRT as the exchange format.** One parser serves FFmpeg's output and
  external `.srt` files. Formatting is removed for display and search
  (HTML-like tags, ASS override blocks, `\N`, `\h`, vector drawings).
- **External files** are the ones the engine lists (same base name via
  mpv's `sub-auto`, or dropped onto the window). `.srt` files are parsed
  directly, with the encoding detected from a byte order mark, UTF-8, or
  Windows-1252 as the fallback (common for older Finnish subtitle files).
  Other text formats go through `ffmpeg -sub_charenc`. No extra library
  such as pysubs2 is needed.
- **Image-based tracks** (PGS, VobSub, DVB) are listed but marked as not
  searchable; unknown codecs are listed as unsupported rather than risked.
- **Cache:** one JSON file per media file in `~/.cache/tarkka/subtitles/`,
  keyed by SHA-256 over the size, the modification time and the first and
  last megabyte. The key does not depend on the path, so a moved file still
  hits. Times are stored as file timestamps (before the shift). The cache
  is limited to 100 MB; when that is exceeded, the least recently used
  entries are removed (a hit refreshes an entry). Entries are written
  atomically.
- All of this runs in worker threads. Results reach the GUI thread through a
  queued signal; results for a file that is no longer open are dropped, and
  opening another file kills the running FFmpeg.

## Consequences

- FFmpeg (`ffmpeg` and `ffprobe`) becomes a runtime dependency. Without it,
  playback still works, external `.srt` files still appear in the
  transcript, and the panel explains why embedded subtitles are missing.
  Release packages will bundle FFmpeg.
- Extraction time is bounded by disk speed; a 2-hour film on a slow disk may
  take several seconds the first time, then the cache makes it instant.
  Progress is shown from the timestamps of the cues read so far (FFmpeg's
  own progress output does not advance for subtitle-only outputs).
- A different engine must provide `Player.start_time` correctly for its
  timeline, or embedded cues will be shifted.
- The cache holds subtitle text of the videos the user opened, in the user's
  own cache directory.
