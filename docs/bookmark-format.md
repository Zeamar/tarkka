# Bookmark file format

Tarkka keeps a video's bookmarks in a small JSON file. This document
specifies that file, version 1, so that other programs and scripts can
read and write it. The decisions behind it are in
[ADR 0016](decisions/0016-bookmarks-next-to-the-video.md) (where the file
lives) and [ADR 0023](decisions/0023-bookmark-file-compatibility.md)
(compatibility); the implementation is `src/tarkka/core/bookmarks.py`.

## Example

`holiday.mkv.tarkka.json`, as Tarkka writes it:

```json
{
  "format": "tarkka-bookmarks",
  "version": 1,
  "video": {
    "name": "holiday.mkv",
    "fingerprint": "50732875800f8bfca3bf01ca871e6ce9e9d01118bf802df7f9274b5c888bcd8f"
  },
  "bookmarks": [
    {
      "time": 83.44,
      "note": "Car enters\nfrom the left",
      "created": "2026-11-29T10:00:00+02:00"
    },
    {
      "time": 125.0,
      "note": "",
      "created": "2026-11-29T10:02:13+02:00"
    }
  ]
}
```

## Where the file is

- **Next to the video.** The bookmarks of `holiday.mkv` are in
  `holiday.mkv.tarkka.json` in the same folder: the video's whole file
  name, extension included, followed by `.tarkka.json`.
- **Data folder fallback.** When the video's folder cannot be written to,
  the file is `tarkka/bookmarks/<fingerprint>.json` in the user's data
  folder: `$XDG_DATA_HOME` (by default `~/.local/share`) on Linux,
  `%LOCALAPPDATA%` on Windows. `<fingerprint>` is the video's
  [fingerprint](#fingerprint).
- **Finding it.** When a video is opened, Tarkka uses the first of these
  that exists:
  1. the file next to the video;
  2. a `*.tarkka.json` file in the video's folder whose
     `video.fingerprint` is the video's fingerprint and whose `video.name`
     no longer exists in that folder (the video was renamed). Tarkka
     renames that file to match the video and writes the new name into
     `video.name` the next time it saves. A file whose video still exists
     belongs to that video, even if the content is identical;
  3. the file in the data folder.
- **Lifetime.** Tarkka creates the file with a video's first bookmark and
  deletes it when the last bookmark is deleted, so only videos with
  bookmarks have one.
- **Encoding.** UTF-8 JSON without a byte order mark. Tarkka writes it
  indented by two spaces, with non-ASCII characters as they are, and a
  final newline. It writes a temporary file in the same folder and renames
  it over the old one, so a reader never sees half a file; other writers
  should do the same.

## Fields

The file is a JSON object.

| Field | Type | Meaning |
|-------|------|---------|
| `format` | string | Always `"tarkka-bookmarks"`. Required. |
| `version` | integer | `1`. Required. See [Compatibility](#compatibility). |
| `video` | object | The video the bookmarks belong to (below). |
| `bookmarks` | array of objects | The bookmarks (below). A missing or empty array means no bookmarks. |

`video`:

| Field | Type | Meaning |
|-------|------|---------|
| `name` | string | The video's file name, without the folder, when the file was last written. Used to recognise a file whose video was renamed. |
| `fingerprint` | string | The video's [fingerprint](#fingerprint): 64 lowercase hexadecimal digits. |

Each bookmark:

| Field | Type | Meaning |
|-------|------|---------|
| `time` | number | The bookmarked moment in seconds on Tarkka's timeline; see [Time](#time). Required. Tarkka writes at most six decimals and reads a negative time as 0. |
| `note` | string | The note, possibly several lines separated by `\n`. Its first line is the bookmark's title (shown on the seek bar). Missing means `""`. |
| `created` | string | When the bookmark was made: ISO 8601 local time with the UTC offset, to the second (`2026-11-29T10:00:00+02:00`). For the record only; Tarkka does not interpret it. Missing means `""`. |

Tarkka writes the bookmarks sorted by `time` and sorts them again when it
reads a file, so readers need not rely on the order. Tarkka never creates
two bookmarks less than 0.01 s apart (it treats them as the same frame);
other writers should not either.

A reader refuses a file that is not a JSON object, whose `format` is not
`"tarkka-bookmarks"`, whose `version` is not an integer or is greater than
the version it knows, or that has a bookmark that is not an object or whose
`time` is not a number. Tarkka shows such a file as unreadable and never
overwrites it.

## Time

`time` is a position on Tarkka's playback timeline, in seconds: the
presentation timestamp of the bookmarked frame minus the start of the
timeline.

```
timestamp in the file = time + start time
```

Tarkka plays through mpv, and its timeline is mpv's: mpv shows the start
of a file as 0.0 (`rebase-start-time`, on by default) and reports that
start as its `demuxer-start-time` property. Tarkka calls it
`Player.start_time` and subtracts it from subtitle times read with FFmpeg
too ([ADR 0008](decisions/0008-subtitle-text-with-ffmpeg.md)). A bookmark
records mpv's `time-pos` for the frame on screen, which is that frame's
timestamp on this timeline, and Tarkka returns to it with an exact seek.

For most MP4 and Matroska files the start time is 0, and `time` is the
file's own timestamp. It is not always 0, and it is not always the first
frame's timestamp. Measured with mpv 0.37 and FFmpeg 6.1 on files made by
FFmpeg:

| File | First video frame (FFmpeg) | `demuxer-start-time` | `time` of the first frame |
|------|---------------------------:|---------------------:|--------------------------:|
| Matroska, timestamps from 0 | 0.000 | 0.000 | 0.000 |
| Matroska, timestamps from 10 s | 10.000 | 10.000 | 0.000 |
| MPEG-TS (audio starts at 1.400) | 1.411 | 1.400 | 0.011 |
| MP4, edit list delaying the start by 10 s | 10.000 | 0.000 | 10.000 |

FFmpeg's `format.start_time` is not a substitute: for the MP4 above
`ffprobe` reports 9.976, which includes the audio encoder delay. A script
can ask mpv for the value Tarkka uses:

```bash
mpv --no-config --vo=null --ao=null --frames=1 --quiet --term-playing-msg='start=${=demuxer-start-time}' video.mkv
```

The bookmark file does not record the start time.

**Chapters.** mpv moves Matroska chapter marks by the same start time: in
the Matroska file whose timestamps start at 10 s, a chapter stored at 10 s
is shown at 0. A Matroska chapter made from a bookmark therefore goes at
`time + start time`; for most files that is simply `time`. Other chapter
formats need the same check against the programs that read them.

## Fingerprint

The fingerprint identifies the video's content independently of its name,
folder and modification time. It is the SHA-256 digest, as 64 lowercase
hexadecimal digits, of:

1. the file's size in bytes as ASCII decimal digits followed by a colon
   (`"3145728:"`);
2. the first 1 MiB (1 048 576 bytes) of the file, or the whole file if it
   is smaller;
3. only when the file is larger than 2 MiB (2 097 152 bytes): the last
   1 MiB of the file.

A file of 1 to 2 MiB is hashed by its size and first megabyte only.

```python
import hashlib
import os

def fingerprint(path):
    size = os.path.getsize(path)
    digest = hashlib.sha256(f"{size}:".encode("ascii"))
    with open(path, "rb") as file:
        digest.update(file.read(1 << 20))
        if size > 2 << 20:
            file.seek(-(1 << 20), os.SEEK_END)
            digest.update(file.read(1 << 20))
    return digest.hexdigest()
```

The same in a shell:

```bash
size=$(stat -c %s video.mkv); { printf '%s:' "$size"; head -c 1048576 video.mkv; [ "$size" -gt 2097152 ] && tail -c 1048576 video.mkv; } | sha256sum
```

Test vectors:

| Content | Size | Fingerprint |
|---------|-----:|-------------|
| `hello` (5 bytes, no newline) | 5 | `a3a285698dc7dbfe23947339ee187d471f643617f88b4af70209bb1a01edd9d9` |
| zero bytes | 1 572 864 | `7da15061cbe9f4913956ea85c8bc72fadb74b3224e4f21ee337823299f9abefc` |
| zero bytes | 3 145 728 | `50732875800f8bfca3bf01ca871e6ce9e9d01118bf802df7f9274b5c888bcd8f` |

## Compatibility

- **Additive changes keep version 1.** A new optional field at the top
  level, in `video` or in a bookmark does not change `version`.
- **Readers ignore fields they do not know.** They refuse a file whose
  `version` is greater than the one they know.
- **Writers keep fields they do not know.** A program that rewrites a file
  keeps every field it does not know:
  - top-level and `video` fields are written back as they were;
  - a bookmark's fields stay with that bookmark: editing its note keeps
    them, deleting the bookmark drops them. A new bookmark has none.

  Tarkka writes the fields it knows first and the others after them, in
  their original order. Deleting the last bookmark deletes the file, and
  everything in it.
- **A file with a newer version is left alone.** It is never overwritten,
  renamed or moved; Tarkka says it cannot read the file and does not save
  changes.
- **`version` changes only for a change an older reader would misread**:
  a field that changes meaning, unit or type, a field that is renamed or
  removed, or a new field without which the others would be misunderstood.

A new field can be added under version 1 only if it stays correct when a
program that does not know it edits a note, adds or deletes bookmarks,
renames the file after the video was renamed (and updates `video.name`),
or deletes the file with its last bookmark. Counts, summaries, copies of
the note, paths, or data that must outlive the bookmarks do not qualify.

Other programs that add fields of their own should give them a prefix of
their own (`"myscript:rating"`), so that they never collide with a field a
later Tarkka adds.
