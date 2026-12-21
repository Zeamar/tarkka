# 0040. Watched words and word statistics of a track

- Status: accepted
- Date: 2026-12-18

## Context

Tarkka finds a moment by what is said, but only when the user thinks of
the right word and searches each file for it (P2.6). Following one
subject through many recordings, old home computers for example, calls
for two more things:

1. **Watched words** (P5.20): a standing list of words and phrases, such
   as "Commodore 64", "Amiga 500", "tietokone" and "computer", looked for
   in every file that is opened, so that a passing mention in a video or a
   podcast is found without trying search words in each file. The list
   must be easy to switch off without emptying it, and opening a file must
   not stall the window.
2. **Word statistics** (P5.21): the words of a track by count or
   alphabetically, to see what a film talks about, a click on a word
   searching for it. Common words ("ja", "että", "the") would fill the top
   of such a list.

What shapes the design:

- The search (`core/subtitles/search.py`) is a case-insensitive substring
  match over each line's plain text, whitespace and line breaks folded
  into one space, so that "talo" also finds "talossa". It runs on the GUI
  thread when the query changes; a track folds its lines once
  (`SubtitleTrack.folded()`) and keeps them.
- Text tracks arrive at different times: embedded tracks after FFmpeg's
  extraction or from the cache, subtitle files as mpv lists them, and
  generated tracks (speech transcripts and translations, recognised text
  of image subtitles) that grow while their recognition runs.
  `SubtitleStore` reports them with `tracks_changed` and `track_updated`.
- Subtitle text is small. Measured on the 35 cached tracks of the
  development machine (8 to 5383 lines; the largest has 172 000
  characters), looking for 30 entries:

  | Method | Largest track | All 35 tracks |
  |---|---|---|
  | Per line, as the search does: fold each line, `str.find` each entry | 21 ms folding + 13 ms finding | 135 + 93 ms |
  | One regular expression with the entries as alternatives | 24 ms | 213 ms |
  | The track's lines joined into one string, folded at once, each entry found with `str.find`; exact spans worked out only for the lines that matched | 5.5 ms | 41 ms |

  Python's `re` tries every alternative at every position, so one
  expression is no faster than many finds; folding character by character
  in Python is what costs.
- Counting the words of the largest tracks takes up to 8 ms. Snowball's
  Finnish stemmer (its C library, through `ctypes`) takes about 1.5 µs a
  word form: 11 ms for the 7208 different forms of the largest track. The
  pure-Python generation of the same stemmer, measured when the statistics
  were built, takes about 9 µs a form: 66 ms for that track (7182 forms as
  the statistics count them), 80 ms for the track with the most text
  (6634 forms, 12 µs a form). Importing the package, which loads all its
  stemmers, takes 0.1 s.
- Finnish inflects heavily. Snowball's stemmer joins regular endings
  ("tietokone", "tietokoneen", "tietokoneessa", "tietokoneiden" all give
  "tietokon"; "talo", "talossa", "talojen" give "talo") but not consonant
  gradation or stem changes ("käsi" and "käden", "vesi" and "veden",
  "hevonen" and "hevosen" stay apart). In the Finnish tracks it cut the
  number of different words by about 30 % (7208 forms to 5218 stems), in
  English less (1288 to 1081).
- Finnish writes the endings of abbreviations and numbers after a colon:
  "C64:llä", "Amiga 500:lla".
- Licences: Snowball's stemmers and the material on its site, including
  its stop word lists (which carry no notice of their own), are under the
  3-clause BSD licence. The `snowballstemmer` package on PyPI is the same
  stemmers generated as pure Python (BSD-3-Clause, over 30 languages,
  Finnish included); PyStemmer is the C version (BSD and MIT, wheels for
  Linux and Windows). stopwords-iso (MIT) has longer, more aggressive
  lists. Voikko, a Finnish morphological analyser (MPL 1.1, GPL 2+ or
  LGPL 2.1+), would also join gradated forms, but it is a native library
  with a dictionary, for Finnish only.
- Features reach the program only through their `FeatureContext`
  (ADR 0007).

## Decision

Both belong to the **transcript feature**: its panel already lists and
tints search hits and it owns the seek bar's hit marks, so neither needs a
new `FeatureContext` method. The matching and counting are in `core`
(`core/subtitles/watch.py`, `core/subtitles/words.py`), without Qt
widgets.

The alternatives weighed for the main choices are listed at the end.

### Watched words

- **The list.** Subtitles → Watched words… opens a dialog with a text box,
  one entry per line, and a check box "Look for these words in every
  file". Subtitles → Mark watched words (checkable) switches the same
  setting from the menu. Both are remembered (`features/transcript/`
  `watch_list` and `watch_enabled`). Switched off, nothing is matched and
  the marks go; the list stays. An empty list does nothing.
- **Matching**. An entry is found only as a whole: "Commodore 64" as
  that phrase, with any whitespace or a line break between its words,
  never as "64" alone and never across two lines. As in the search, case
  and formatting do not matter and an entry is found anywhere in a word,
  so "tietokone" finds "tietokoneella" and "kotitietokone". An entry in
  double quotes is found only as a whole word, with no letter or digit
  right before or after it: `"ST"` finds "ST" and "ST:llä" but not
  "first". The search field takes the same quotes, so an entry searched
  by hand finds the same lines; a quoted search still finds text that
  stands in quotes in the subtitles.
- **Every text track**: each entry is looked for in every text track of
  the file (embedded, external, speech transcript and translation,
  recognised text). Entries have no language.
- **When.** A track is matched when it becomes ready, and a growing track
  again when it gets new lines, at most once a second. Watched words never
  start a recognition; an image track without recognised text has nothing
  to match.
- **Without stalling the window.** Matching runs on the GUI thread one
  track per turn of the event loop (a zero-time timer), with the
  whole-track find measured above; a track of more than 2000 lines is
  matched in parts of 2000. The folded text is not kept: a track is
  matched again only when its lines change (a new list or more lines) or
  the list does, and folding a part again costs less than keeping a second
  copy of every track's text. A worker thread is not needed for a few
  milliseconds a track, and it would have to copy the text out (workers
  never touch tracks).
- **Showing**:
  - The seek bar and the timeline strip mark watched words in violet
    (group `watch`), apart from orange search hits, blue bookmarks and the
    green A–B loop. Hovering a mark names the entries found there.
  - In the Transcript panel a line with a watched word has a violet bar at
    its right edge (the left edge marks the playing line), so a line can
    show a search hit's tint and a watched word at once; its tooltip names
    the entries.
  - Under the search field a row names the entries **found in this file**,
    not the whole list, with their number of lines, most lines first:
    "Watched: tietokone (5) · Commodore 64 (2)". It is hidden while
    nothing is found or watching is off. It stays one line however many
    entries are found: those that do not fit the panel's width go into a
    "+6 more" button whose menu lists them all with their counts.
    Clicking an entry, in the row or in the menu, searches for it, which
    lists its lines with their context and lets `F3` visit them. The count
    covers every track; the tooltip gives it per track.
  - `Ctrl+F3` and `Ctrl+Shift+F3` (Subtitles → Next / Previous watched
    word) go to the next or previous line with any watched word, in any
    track, with the usual pre-roll.
  - Once the file's tracks have loaded, if anything was found, a message on
    the video names the entries ("Watched words: Commodore 64 (2),
    tietokone (5)"), once per file. Lines found later, in a transcript
    being recognised, update the marks and the row without a message.

### Word statistics

- **Where**: a **Words** panel (View → Words), docked by default as a
  tab beside Transcript, Bookmarks and Audio. It lists the words of the
  Transcript panel's track and follows that panel's choice. Clicking a
  word searches for it in the Transcript panel and brings that panel to
  the front; the Words panel keeps its order and scroll position for the
  way back.
- **Words** are runs of letters and digits, joined by an inner hyphen or
  apostrophe ("VIC-20", "don't"). An ending after a colon counts with the
  word before it ("C64:llä" as "C64"). Case is folded, and the list shows
  each word's most common spelling ("Amiga", "BASIC"). Words of one letter
  are left out.
- **Common words** are hidden with a stop word list for the track's
  language: Snowball's lists, shipped as text files with their licence,
  with a few words of speech that written lists lack ("joo", "no", "okei";
  "yeah", "okay", "gonna"). The language comes from the track's tag; an
  untagged track takes the language whose list covers most of its words,
  or none. A word can be hidden from the list's context menu (remembered),
  and "Show common words" shows everything.
- **Word forms**: "Group word forms", on by default for languages that
  Snowball stems, joins the forms with the same stem. A group shows its
  most common form and the total count, and its forms in the tooltip. A
  click searches for the longest beginning that all its forms share, which
  the substring search finds in each of them. This adds the dependency
  `snowballstemmer` (pure Python, BSD-3-Clause); its licence goes into the
  packages' licence texts (PK.4).
- **Order and filter**: by count (the default) or alphabetically, by
  clicking a column header; a filter field narrows the list. A line at the
  bottom gives the number of words and of different words.
- **In a worker thread.** Counting and stemming get plain strings and
  return plain tuples through a queued signal with a generation number,
  as `SubtitleStore` does, so results for another track or file are
  dropped and no Qt object reaches the worker (ADR 0028). A growing track
  is counted again when it pauses for two seconds.
- The context menu also has **Add to watched words**.

## Consequences

- A mention of a watched word is marked when the file opens, in any
  language that the list has the word in, without a search.
- Matching costs a few milliseconds a track, spread over the event loop;
  the window never waits for it. A list of hundreds of entries costs more
  (each entry is one pass over the track) but still well under the time of
  one frame per track; the tests time a large synthetic track.
- Found anywhere in a word, short entries find too much ("kone" inside
  "tietokone", "ST" inside "first"); quotes are the remedy, and the
  dialog's hint says so. Names that are ordinary words elsewhere ("Amiga",
  Spanish for a female friend) are found in those languages too.
- With two subtitle tracks, one mention can count twice (once per track);
  the row's tooltip shows the counts per track.
- Snowball's Finnish stemmer leaves gradated forms apart ("käsi",
  "käden"), so the word statistics split some Finnish words into two or
  three groups; the forms of a group are still found by its search. Voikko
  could join them later, for Finnish only.
- `snowballstemmer` is a new dependency; pure Python, so the packages need
  no new native files. At 66 to 80 ms for the largest tracks, in a worker,
  its speed is enough; PyStemmer, with the same interface, would be the
  remedy otherwise.
- The search field's quotes change one thing for existing searches: a
  quoted query now finds the word without the quotes too.
- The tests check matching (phrases, quotes, a line break inside a phrase,
  no match across lines, Finnish colon endings), slicing on a large track,
  updates of a growing track, the marks and the row, the stop word lists,
  grouping and the worker's dropped results, with `FakePlayer`.

## Alternatives considered

1. **Every track or languages per entry.** Each entry could carry a
   language (fi, en, any) and be looked for only in tracks of that
   language. That removes some noise ("Amiga" in Spanish), but many
   subtitle files have no language tag, and a list of interests is mostly
   names that do not change between languages. It can be added later as
   an option of the entry.
2. **How an entry is found.**
   - Anywhere in a word, quotes for whole words (chosen): consistent with
     the search, finds Finnish endings and compounds ("kotitietokone").
   - At the start of a word, endings allowed: "Amiga" does not match inside
     another word, but "tietokone" misses "kotitietokone", and a Finnish
     list is full of compounds.
   - Whole words only: misses every inflected form ("tietokoneella"),
     unless each form is listed.
   - Snowball stems for the watch list too: joins regular endings but not
     gradation, and needs the language of each track.
3. **Where the list is edited.**
   - A dialog with a text box, one entry per line (chosen): quick to
     type or paste a long list, easy to copy elsewhere.
   - A dialog with a table, Add and Remove buttons and a "whole word"
     check box per entry: more familiar, slower for a long list.
   - Inside the Transcript panel, as a section or a tab: always at hand,
     but the panel already holds the track choice, search field, results
     and transcript.
4. **How watched words look beside search hits.**
   - Violet marks, a bar at the line's right edge, the row of entries,
     `Ctrl+F3`, a message on opening (chosen).
   - The same orange as search hits: fewer colours, but watched words and
     a search could not be told apart, and both are often present.
   - The watched words themselves highlighted inside the transcript line,
     as the results list highlights a search match: shows which word
     matched, at the cost of drawing each line as rich text; the tooltip
     names the entries instead.
   - No message on opening: quieter, but a mention could pass unnoticed
     when the seek bar is hidden in fullscreen.
   - One menu button ("Watched words: 8 found") instead of the row of
     found entries: smaller still, but the entries are not seen without
     opening it. The row keeps to one line, with the rest behind
     "+N more", so a long list does not take more room either way.
5. **Common words in the statistics.**
   - Snowball's stop word lists with a few words of speech (chosen):
     small, BSD-licensed, cover pronouns and auxiliary verbs in all their
     forms.
   - stopwords-iso (MIT): longer lists that also hide some ordinary words a
     film may be about.
   - No stop words, only the user's hidden words: nothing to ship, but the
     top of the list is "ja", "on", "se" in every Finnish film.
6. **Inflected forms in the statistics.**
   - Snowball stems, a switch (chosen).
   - Every form separately: exact, but a Finnish word's count is spread
     over ten forms.
   - Voikko: joins all forms of Finnish words, but adds a native library
     and a dictionary to each package, for one language.
7. **Where the statistics are shown.**
   - A Words panel tabbed with the transcript (chosen): stays at hand,
     updates while a transcript grows, can be moved beside the transcript.
   - A separate window from the transcript panel's options menu: simpler,
     but it covers the video or must be moved aside.
   - A page inside the Transcript panel, in place of the search results:
     saves a panel, but crowds the one that is already the busiest.

A later step, not decided here: rank words by how much more often they
occur in this track than in the other tracks in the subtitle cache, so
that names and topics rise to the top without stop word lists.

## Follow-up 2026-12-18: building the word statistics

Details settled while building the Words panel, measured on the same 35
cached tracks:

- **Spoken forms.** Snowball's Finnish list is written Finnish: in speech
  transcripts and colloquial subtitles the top of the list was "mä",
  "mulla", "oon", "mun", "sä" and "tää". The words of speech therefore
  also include the spoken forms of words the list has (pronouns,
  demonstratives, "olla") and a few more fillers ("niinku", "öö";
  "wanna", "gotta", "um", "uh"). Ordinary words that written lists also
  leave in ("ihan", "sitten", "kyllä") stay listed, as alternative 5 chose.
- **Guessing the language.** A language's stop words were 22 to 59 % of
  the words of a track in that language and at most 11 % in a track of
  another; an untagged track takes the language whose list covers most,
  if it covers at least 15 %.
- **Wrong tags.** Two of the 35 tracks were tagged with the wrong
  language: Finnish text tagged Dutch (Dutch stop words 3 % of its words,
  Finnish 33 %) and English tagged Russian (0 % against 51 %). Taken as
  tagged, they would hide no common words and stem Finnish as Dutch. A tag
  therefore gives way when another language's stop words are at least
  twice as common in the track (and at least 15 % of its words); the
  totals line then shows the language as guessed. A short text can share
  frequent words between languages (Finnish and Dutch "ja"), so the test
  is relative rather than a floor for the tagged language alone. A tag
  without a stop word list (Estonian, say) cannot be checked and is kept.
- **Searching a word.** A group is searched by the beginning its forms
  share, as decided. A single form is searched as a whole word, in
  quotes, so that the hits are the lines it was counted in rather than
  also longer words ("art" in "party"). Add to watched words adds the word
  or the shared beginning without quotes, so that other files' inflected
  forms are found. (Groups changed in the follow-up of 2026-12-21.)
- **Counted when seen.** The pure-Python stemmer holds the GIL for its
  60 to 80 ms, and a growing transcript would be counted at every pause,
  so the panel counts only while it is on screen. A dock that is a tab
  behind another stays visible to Qt; the panel checks its visible region
  and counts when its tab is chosen.
- **No key.** Every free single key is taken or near one (`W` shows the
  waveform), so the panel is opened from the View menu or its tab.

## Follow-up 2026-12-21: a group is searched by its forms

The Windows check of 0.10.0 found a group's click finding far more
than the group: "Anna" (forms "Anna", "annakaan", "antako") searched for
"an" and found 406 lines of a Finnish film's subtitles for the group's 12.
Measured on those subtitles (912 lines, 332 groups in the default view),
in 72 groups a click found more than one and a half times the group's own
lines. Snowball's Finnish stemmer cuts short words down to two or three
letters ("anna", "antako" → "an"; "onni", "onko" → "on"), and so short a
beginning is found inside many words ("ihan", "liian", "varmaan"). A
longer beginning helps less than it seems: 16 of the 98 groups whose
forms share five letters still over-matched, and "Minähän" with
"minäkin" share "Minä", found in 101 lines for their 2.

- **Alternatives in a query.** The search takes alternatives separated
  by `|`, each read as before (quotes for a whole word); a line is a hit
  when any of them is found, and the spans of all of them are merged for
  highlighting. A watched entry may hold alternatives as well and counts
  as one entry, so that an entry is still matched like a search query.
- **A group is searched by its forms**, each in quotes:
  `"Anna" | "annakaan" | "antako"`. The hits are exactly the lines the
  group was counted in, whether or not the stemmer joined the right words,
  and the search field shows what was searched. The tooltip and the
  context menu say "all 3 forms" rather than spelling the query out; the
  measured film's largest group has 10 forms.
- **Add to watched words** adds a group's forms without quotes, joined by
  `|`, so that longer forms are still found in other files. A form that
  contains another of the group is left out ("tietokone" finds
  "tietokoneessa"), which turns a well-formed group back into one word.

Alternatives considered:

1. Correcting groups by hand, a list of exceptions per language: endless,
   and every exception a guess about words the list has not seen.
2. A hidden set of words behind the click, with the field showing the
   group's name: the field would show a query that finds other lines when
   typed again.
3. A dictionary-based analyser, such as Voikko for Finnish, which knows
   that "anna" is a form of "antaa" and "onni" not one of "olla": better
   groups, but a native library and dictionary per language, a decision
   of its own. The alternatives syntax would serve it unchanged.

Consequence: `|` in a search or a watched entry always separates
alternatives, so a literal "|" can no longer be searched for; subtitles
hardly contain one.
