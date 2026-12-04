# 0023. Bookmark files: additive fields keep version 1 and survive rewrites

- Status: accepted
- Date: 2026-12-04

## Context

[ADR 0016](0016-bookmarks-next-to-the-video.md) stores bookmarks in
`<video>.tarkka.json`, format version 1. Up to 0.4.0, a reader refuses any
file whose version is greater than 1, and rewriting a file drops every
field Tarkka does not know. Together these leave a later version two bad
ways to add even an optional field: keep version 1 and have older versions
silently delete the field when they edit a note, or raise the version and
lock older versions out of the file entirely. Once versions are public,
their reading and writing behaviour is in users' hands for good, so the
rule has to be in place before the first public release.

Using another player's bookmark format instead was considered. There is no
common standard for bookmarks with notes: PotPlayer writes `.pbf` files
next to the video, VLC keeps bookmarks in playlists, Kodi in its database,
and mpv scripts each use their own JSON. None is a better exchange format
than a documented one of Tarkka's own; portability is better served by
explicit export to open formats (chapters, WebVTT, Audacity labels; phase 5
ideas in the requirements).

## Decision

- The format is specified in [docs/bookmark-format.md](../bookmark-format.md),
  precisely enough for another program to read and write it: fields and
  types, file naming and the data-folder fallback, the fingerprint
  algorithm with test vectors, and what `time` means relative to the
  file's timestamps.
- **Compatibility rule.**
  - Additive changes keep `"version": 1`: new optional fields at the top
    level, in `video` and in a bookmark.
  - Readers ignore fields they do not know.
  - A rewrite keeps every field Tarkka does not know. Top-level and `video`
    fields are written back as they were; a bookmark's fields stay with the
    bookmark, so editing the note keeps them and deleting the bookmark
    drops them. New bookmarks have none.
  - The version changes only for a change an older reader would misread.
  - A file with a newer version is still refused and never overwritten,
    renamed or moved.
- An additive field must stay correct when a version that does not know it
  edits notes, adds or deletes bookmarks, renames the file after its video
  was renamed, or deletes the file with the last bookmark. Fields that fail
  this (counts, summaries, derived copies of the note, paths, data that
  must outlive the bookmarks) need a new version.
- Deleting the last bookmark still deletes the file, unknown fields and
  all, as ADR 0016 promises that only videos with bookmarks have a file.
  Keeping a file alive for its unknown fields was rejected: a later version
  that writes, say, a top-level field naming the program would make every
  older version leave empty files behind.
- A separate minor version number was not added. Readers would have to
  ignore it, and "unknown fields are kept" already says everything an older
  version needs to know about an additive change.
- Implementation: `Bookmark.extra` holds a bookmark's unknown fields,
  `BookmarkFile` and `Located` hold the top-level and `video` ones, and
  `bookmarks_to_json` writes the known fields first and the unknown ones
  after them, never letting an unknown field replace a known one.

## Consequences

- Later versions can add optional fields (colours, tags, ranges) without
  locking out older versions, which keep the new fields intact.
- Other programs can add fields of their own, preferably with a prefix of
  their own, and Tarkka keeps them.
- Tarkka 0.4.0 and earlier still drop unknown fields when they rewrite a
  file; every later version keeps them.
- Unknown values are written back as they were read; Tarkka does not check
  them.
- Chapter export depends on the definition of `time`: a Matroska chapter
  goes at `time` plus the timeline's start time (mpv's
  `demuxer-start-time`), which is 0 for most files but not all. The file
  does not record the start time; if an exporter needs it without the
  video, it can be added as an optional field under this rule.
