# 0016. Bookmarks stored next to the video

- Status: accepted
- Date: 2026-11-29

## Context

Bookmarks with notes (P4.5) are the user's own data, unlike the subtitle
cache. They could live in Tarkka's data folder (`~/.local/share/tarkka`)
or next to the video. A data folder keeps media folders clean, but it is
easily forgotten when backing up or reinstalling, and the bookmarks would
not travel with a video that is moved to another disk or computer. A file
next to the video travels with it, at the cost of one extra file in the
folder. Renaming a video in a file manager does not rename such a file.

## Decision

- A video's bookmarks are stored in **`<video name>.tarkka.json`** in the
  video's folder (`holiday.mkv.tarkka.json`), a visible file that sorts
  next to the video. It is created with the first bookmark and removed with
  the last, so only videos with bookmarks get one. A hidden file would be
  left behind when only the video is moved.
- The file records the video's name and a **content fingerprint**: a hash of
  the size and the first and last megabyte, like the subtitle cache key but
  without the modification time. When a video has no file of its own,
  Tarkka looks in the same folder for a bookmark file with the same
  fingerprint whose video is gone, and renames it to match. An identical
  copy under another name does not take the original's bookmarks.
- When the folder cannot be written to (read-only media, someone else's
  folder), the file goes to `~/.local/share/tarkka/bookmarks/<fingerprint>.json`
  and is found there next time. The Bookmarks panel says where the
  bookmarks are saved.
- A file that cannot be read (damaged, or from a newer version) is never
  overwritten; the panel says so and changes are not saved.
- Files are written atomically (temporary file, then rename), in a worker
  thread, one operation after another; bookmarks added while the file is
  still being read are merged with its contents.
- Format: JSON, `{"format": "tarkka-bookmarks", "version": 1, "video":
  {"name", "fingerprint"}, "bookmarks": [{"time", "note", "created"}]}`,
  times in seconds on the player's timeline. "Export bookmarks…" writes
  plain text (`01:23.456  note`) for use elsewhere.
- **Panel and seek bar.** The Bookmarks panel (`Ctrl+B`) starts as a tab
  behind the transcript: both are lists of moments, and the right column
  keeps its height. Bookmarks are blue marks on the seek bar; hovering over
  one shows its time and the first line of its note. Jumps land exactly on
  the bookmarked frame, without the transcript's pre-roll.
- A dock layout saved before a panel existed would leave a new tabbed panel
  stacked under the others, so the window also saves which panels its
  layout knows (`window/panels`) and puts unknown tabbed panels back into
  their tab.

## Consequences

- Bookmarks survive moving, copying and backing up the video's folder, and
  renaming the video inside it.
- Media folders with bookmarked videos get one small JSON file per video.
- Renaming a video and moving it to another folder at the same time loses
  the link; the file can be renamed by hand.
- Deleting a bookmark with a note asks for confirmation; there is no undo.

## Follow-up 2026-12-04: format specification and compatibility

The file format, including the fingerprint algorithm and what `time` means
relative to the file's timestamps, is specified in
[docs/bookmark-format.md](../bookmark-format.md). How the format may change
is decided in [ADR 0023](0023-bookmark-file-compatibility.md): additive
fields keep version 1, and a rewrite keeps the fields it does not know.
