# 0041. Editing recognised text

- Status: accepted
- Date: 2026-12-24

## Context

Tarkka makes three kinds of text track itself: a transcript of the speech
(ADR 0034), its translation into English (ADR 0039) and the text
recognised in image subtitles (ADR 0038). All three are searched, marked
with watched words, counted in the Words panel, shown on screen
(ADR 0035) and saved as SRT. Their mistakes go everywhere with them, and so
far the only way to correct them was to save the track as SRT and edit it
in a subtitle editor, after which Tarkka's own track still held the
mistakes. The mistakes are of a few kinds:

- Whisper hears a name or a rare word as another word, and nearly always
  as the same one ("Sean" for "Shaun"), so one correction is needed in
  many lines.
- Whisper writes lines that nobody said: thanks for watching over music,
  a sentence repeated in a silence, sound descriptions such as
  "[music playing]".
- Text recognition slips in fewer than one line in a hundred (ADR 0038),
  in single letters (l for I, a missing letter of a colloquial word).

Requirement P5.16 asks for light editing: correct a line's text, replace a
word in every line, delete lines. Timing, splitting and merging lines and
styles stay with subtitle editors such as Subtitle Edit or Aegisub.

What shapes the design:

- The tracks are generated tracks of the `SubtitleStore`, owned by the
  service that made them (`SpeechService`, `OcrService`). Their cues hold
  plain text: no formatting markup, the text and the plain text alike.
  Changing a track's cues and calling `track_changed()` already reaches
  everything that reads it: the Transcript panel and its search, the
  watched words, the Words panel and the subtitles on screen, which mpv
  gets again as a whole (ADR 0035).
- Finished tracks are kept in the subtitle cache (`.speech.json`,
  `.speech-en.json`, `.text.json`), named by a key made from the media
  file's size, modification time and both ends. The cache has a size limit
  of 100 MB, past which the entries used least recently are removed, and
  it lies in the platform's cache folder, which cleaning tools may empty.
  Only finished recognition is kept: a stopped one lasts until another
  file is opened. Lost recognition can be made again; lost corrections
  cannot.
- Bookmarks (ADR 0016) are the user's own work about a file. When they
  cannot be written next to the video, they go to Tarkka's data folder,
  named by the file's content alone (size and both ends, not the
  modification time), so that a copied or touched file keeps them.
- A click on a line of the Transcript panel jumps there; a bookmark's note
  is edited by a double-click, in a small dialog.
- The search finds a case-insensitive substring, a whole word in double
  quotes, and alternatives separated by `|` (ADR 0040), and reports each
  hit's span in the line's text.
- Panel widgets do not take keyboard focus, so that single-key shortcuts
  reach the player. Tarkka has no undo so far. `core/` may not use
  `QtGui`, where Qt's `QUndoStack` lives.

## Decision

### What can be edited

The text of the tracks Tarkka makes: speech transcripts, their
translations and recognised text, each on its own. The file's own
subtitles, embedded or in a subtitle file, are never edited: they belong
to the file, and a subtitle editor is the tool for them. A track can be
edited once its recognition has finished or been stopped, not while lines
are still coming.

An edited track says so in its title ("Speech (Finnish, edited)"), in the
panel's track list and wherever the title is shown.

### Correcting a line

A double-click on a line, or Edit line… in the line's right-click menu,
opens a small dialog with the line's times and its text, which may have
several lines. The click before the double-click jumps to the line as
before, and the list goes on following the video behind the dialog.
Emptying the text deletes the line, as does Delete line in the right-click
menu. The menu is offered only on tracks that can be edited.

### Replacing and deleting through the search

Replacing and deleting many lines start from the search, which already
shows what will be affected:

- **Replace hits…** (also Ctrl+H) asks for the new text and says how many
  hits in how many lines of the panel's track it replaces. Each hit's span
  is replaced by the text as typed, so `"Sean"` replaced with "Shaun"
  corrects every whole word "Sean", "sean" included.
- **Delete lines with hits** deletes every line of the panel's track that
  has a hit, after a question that gives the number of lines, since a
  short search word easily finds more than meant.

Both act on the panel's track only, also when the search covers all
tracks, and are offered only when that track can be edited and has hits.

### Undo and restoring

- **Undo** (Ctrl+Z) takes back the last edit, of whichever track, and
  **Redo** (Ctrl+Shift+Z, or the platform's own key) makes it again. A
  replacement or a deletion of many lines is one step. The steps last
  until another file is opened or the media is closed. In a text field,
  such as the search field, the keys undo typing, as they always do there.
- **Restore the recognised text**, in the panel's options menu, takes
  back every edit of the panel's track after a question, also those of
  earlier sessions. It is a step of its own, so Undo brings the edits back
  within the session.

### Keeping the edits

An edited track is kept in Tarkka's data folder
(`~/.local/share/tarkka/edits` on Linux, `%LOCALAPPDATA%\tarkka\edits` on
Windows) rather than in the cache: Tarkka never trims or empties that
folder. Its files are named by the media file's content, as bookmarks in
the data folder are, so a copied, moved or touched file keeps its edits.
Each holds the whole edited track and the recognised text it was made
from, with what the cache holds about the track (stream, language, model),
so it does not depend on the cache entry, and the recognised text can be
restored after the cache has dropped it. A stopped transcript that is
edited is kept too, with its note ("stopped"): edits are never dropped
without the user knowing.

When a file is opened, the service that makes a kind of track looks for
an edited one first and uses it instead of the cached one. Saving runs in
a worker thread, after each edit, as the cache's saving does.

Recognising a track again replaces it, and the dialog that starts it says
so when the track has been edited. The edits are deleted when the new
recognition starts.

### Where the code goes

- `core/subtitles/edits.py`: the edits as functions on cue lists
  (changing a line's text, replacing spans, deleting lines), the undo
  history, and the files in the data folder. No Qt widgets or `QtGui`.
- `SubtitleStore` applies an edit to a track, reports it as any change,
  and keeps the undo history of the current media. A track can be edited
  when the feature that made it says so; that feature keeps the edits as
  above.
- The Transcript panel offers the actions; Undo, Redo and Replace hits are
  window actions in the Subtitles menu, so that their keys work while the
  panel has no focus and appear in Help → Keyboard shortcuts.

## Consequences

- Corrected text is what is searched, watched, counted, shown on screen
  and saved as SRT; nothing else needs to know that a track was edited.
- Every edit sends the whole track to mpv again (ADR 0035). For the
  largest transcripts that is a few hundred kilobytes, done at once since
  the track is complete. The search folds the track's text again (21 ms
  for the largest track measured in ADR 0040), and the watched words and
  the Words panel go over it again, as when a track arrives.
- A replacement puts in the text as typed. Searching is case-insensitive,
  so an ordinary word at the start of a sentence loses its capital letter
  when replaced; names, the main reason to replace, are written with one
  anyway.
- The data folder grows only with edited tracks, about the size of their
  SRT twice over (edited and recognised). Removing a file's edits is
  Restore the recognised text; nothing else removes them.
- A file whose content changes (re-encoded, remuxed, tags rewritten) loses
  its edits as it loses its cached tracks and bookmarks in the data
  folder. Saving as SRT next to the video keeps the corrected text with
  the file; Tarkka then also lists that SRT as a subtitle file.
- Editing does not change timing, split or merge lines, or touch styles.

## Alternatives considered

- **Rewriting the cache entry with the edited text.** Simplest, but the
  cache may drop it or be emptied, which is harmless for recognition that
  can be repeated and not for the user's corrections; the recognised text
  could not be restored, and a stopped transcript has no cache entry.
- **Keeping the edits next to the video**, as bookmarks are where
  possible. A transcript is far larger than bookmarks and would fill media
  folders with files; Save as SRT already writes the text there when the
  user wants it.
- **Keeping a list of edits** to apply to the recognised text when the
  file is opened. It would keep the recognised text without storing it
  twice, but an edit list breaks when the recognised text differs, and the
  whole track is small.
- **Editing a line in place in the list.** Quicker for a short
  correction, but the list scrolls to follow the video, so following would
  have to stop for every edit, and a line editor in the list would take
  the keys that the player's shortcuts need; the dialog matches the
  bookmarks' notes.
- **A find-and-replace dialog of its own**, as in text editors. It would
  bring a second way of matching text with its own options (whole words,
  case), while the search already has whole words and alternatives and
  lists the hits before anything is replaced.
- **Restoring only, without undo.** Less work, but a replacement or a
  deletion that went wrong could then be taken back only together with
  every other edit.
- **Editing the file's own subtitles too.** Those already have their
  editors; changing them inside Tarkka would leave the file and Tarkka
  disagreeing about the file's subtitles.

## Follow-up 2026-12-24: the hits' capitals

Replacing each hit with the text as typed turned out to break sentences:
the search ignores case, so replacing a common word that also starts
sentences, typed in small letters, left those sentences starting with a
small letter, and the hits with and without a capital cannot be searched
apart. The Replace hits dialog therefore has **Match each hit's
capitals**, on whenever it opens: a hit in capitals (two letters or
more) gets the text in capitals, and a hit that starts with a capital
gets the text's first letter as one; the text is otherwise as typed
(`edits.matched_case()`). A name typed with its capital stays as typed in
every hit, and a track recognised in capitals keeps them. Turning the
option off changes the capitals themselves ("Internet" to "internet").

Capitalising the first word of each line was not chosen: a sentence
often goes on in the next line or cue, where a small letter is right,
and tracks recognised in small letters or in capitals would get capitals
in the wrong places. The hit's own capital already tells where a
sentence starts, since recognition gets the capitals right more often
than the word.

Redo is Ctrl+Shift+Z or Ctrl+Y, the keys of Linux desktops and Windows.
