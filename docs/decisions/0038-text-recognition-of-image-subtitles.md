# 0038. Text recognition of image subtitles with Tesseract in FFmpeg

- Status: accepted
- Date: 2026-12-14

## Context

Image-based subtitle tracks are shown but not searchable (P2.9): DVD
subtitles (`dvd_subtitle`, VobSub in rips), DVB subtitles (`dvb_subtitle`,
in TV recordings) and Blu-ray's PGS (`hdmv_pgs_subtitle`). P5.2 asks for
text recognition (OCR), so that they get a transcript like text tracks and
recognised speech (ADR 0034).

**Pictures with times.** FFmpeg draws a bitmap subtitle stream as video
frames when it is used as a filter input (sub2video): an RGBA frame of the
subtitle's canvas when a subtitle appears, and an empty one when it goes.
The times follow `-copyts`, so `Player.start_time` is subtracted as for text
subtitles (ADR 0008). Both FFmpeg 6.1 (Ubuntu 24.04) and the bundled 9.1
did this for DVD and DVB tracks, to the millisecond. DVB sends every
picture twice, and 9.1 adds an empty frame at 0 and one a microsecond
before each start; repeated pictures are one subtitle, and an empty frame
is only an end.

**The canvas of DVB subtitles.** Matroska and MPEG-TS give a DVB track no
size, so FFmpeg sizes the canvas from the largest video stream. Finnish HD
channels send SD subtitles (720x576, the size EN 300 743 gives a stream
without a display definition segment) over 1920x1080 video, and when the
decoder's smaller pictures arrive, FFmpeg 6.1 crashes (segmentation fault)
and 9.1 stretches every picture to the video's size, 2.67 times wider and
1.88 times taller. `-canvas_size 720x576` gives correct pictures with both.
DVD tracks carry their size, and PGS tracks in Matroska normally do.

**Tesseract** (Apache-2.0) is the open-source recognition engine, with
neural network models per language (about 120) in two sizes: tessdata_fast
(8-bit integers) and tessdata_best (floating point). It needs the Leptonica
image library (BSD-2-Clause). FFmpeg has a filter for it, `ocr`, when built
with `--enable-libtesseract`; neither Ubuntu's FFmpeg nor the bundled one
has it.

**Measurements.** Tesseract 5.3.4 (Ubuntu 24.04) with Ubuntu's tessdata_fast
models (the same files as tessdata_fast at commit 8741641, 2024-08-01), on
three tracks of the maintainer's recordings: a DVD rip with Finnish and
Swedish tracks, in a rounded sans-serif with a dark outline, and a film
recorded from Finnish HD television with Finnish DVB subtitles, in a plain
sans-serif on a transparent box. Each picture was recognised once, on one
processor core. Lines picked at random were read by eye as the reference.

| Track | Subtitles | Time | Per line | Right (by eye) |
|---|---|---|---|---|
| DVD, Finnish | 1062 | 17.6 s | 17 ms | 11 of 11 |
| DVD, Swedish | 1060 | 27.0 s | 25 ms | 8 of 8 |
| DVB, Finnish | 851 | 9.0 s | 11 ms | 14 of 14 |

Times are for the chosen preparation: the whole frame, the subtitle's
transparency applied over black, in grey, inverted to dark text on a light
background, recognised as one block of text (page segmentation mode 6).
Other preparations, compared line by line over the whole tracks:

- **White text on black** (the frame as it is): the same text, but twice
  as slow, and short lines on an empty frame came out as rubbish with
  either mode 3 (the `tesseract` program's default) or 6: "METE" for
  "Vad?" twice and "LUCIECCE" once in the Swedish track, with confidences
  of 13 and 6.
- **Cropped to the text**, inverted, mode 6: as fast, and different from
  the whole frame in 1 line of 2973 ("senii" for "se nii"). Cropping gains
  nothing.
- **Cropped and enlarged twice**, the usual advice for small text, with or
  without a threshold to black and white: worse. 14 to 19 lines of each DVD
  track changed, nearly all into errors ("Valimo" for "Vaimo", "Ar" for
  "Är", "Itse" for "itse"); the DVB track changed in 2 lines, both wrong.
- **tessdata_best** (fin 14.4 MB, swe 14.3 MB, against 7.9 and 4.2 MB):
  different in 3, 1 and 0 lines of the three tracks; in the Finnish DVD
  track two of those were new errors, in the Swedish one a fix. 1.4 to 1.6
  times as slow.

Where the preparations disagreed, under 1 % of the lines, one of them had
a slip, and the chosen one keeps some: the colloquial Finnish "oo" read as
"00" (3 times of 18 in the DVD's Finnish track), a small letter for a
capital, "|" for a dash, a space in or out next to a quotation mark. Low
confidence marks the rubbish but not the slips, which mostly scored above
60.

**The same preparation in FFmpeg.** `premultiply=inplace=1,format=gray,negate`
makes those frames from the sub2video output; Tesseract read them as above
(no error in the lines read by eye; 6 and 3 lines of the DVD tracks
different from the cropped version, each right about as often). Without
`premultiply`, `format=gray` ignores the transparency, and the DVB track's
box turns grey under the text: 40 to 73 % of the characters were wrong.

**FFmpeg's `ocr` filter** recognises each frame with the library's default
page segmentation, which is mode 6, and passes the text and each word's
confidence on as frame metadata (`lavfi.ocr.text`,
`lavfi.ocr.confidence`). Its options are the model folder, the languages,
and a character whitelist and blacklist. The whitelist's default is ASCII
letters, digits and punctuation, which leaves out ä, ö, å and every other
letter.

## Decision

1. **Recognition runs in FFmpeg's `ocr` filter**, with Leptonica and
   Tesseract built into the bundled FFmpeg by `build_media.py` from pinned
   sources, as whisper.cpp is (ADR 0034). One FFmpeg run per track, at low
   priority in a worker:
   `[0:s:N]premultiply=inplace=1,format=gray,negate,ocr=datapath=…:language=…:whitelist=`
   followed by a filter that prints the metadata, with `-copyts`. The
   empty `whitelist=` lets every character of the model through.
2. **DVB tracks get `-canvas_size`**: the size of the stream's display
   definition segment, or 720x576 without one, as EN 300 743 and FFmpeg's
   decoder have it. Other tracks use the size FFmpeg reports.
3. **Repeated pictures are one subtitle.** Frames whose text equals the
   one before belong to the same subtitle, and an empty frame ends it. A
   subtitle whose text is empty is dropped.
4. **The result is a generated subtitle track** (ADR 0035) for the image
   track: in the subtitle cache, searchable, followed by the Transcript
   panel, shown on the video in place of the pictures if chosen, and saved
   as SRT, as recognised speech is.
5. **Models are tessdata_fast**, downloaded on request at a pinned commit
   and checked with SHA-256, as the Whisper models are, and chosen from the
   track's language tag (ISO 639-2, with the bibliographic codes mapped to
   Tesseract's names: `ger` → `deu`, `fre` → `fra`, `dut` → `nld`, …); a
   track without a known language asks.
6. **Test media is drawn**, not recorded: `tests/vobsub.py` draws text with
   Qt into DVD subpictures, and FFmpeg's `dvbsub` encoder turns them into
   DVB subtitles over HD video, with the same missing size as a TV
   recording. `scripts/make_sample_media.py` makes both kinds for trying
   the feature by hand.

Three ways were considered:

1. **FFmpeg's `ocr` filter** (chosen). It does what the measurements found
   best, its only drawback being the whitelist default. The work stays in a
   separate process, so a crash in the recogniser does not take the player
   with it, as with whisper.cpp; progress, Stop and errors work as for
   speech, and the packages gain no program, only the two libraries.
2. **libtesseract in Tarkka's process** through ctypes, FFmpeg passing raw
   frames and their times through a pipe. It would allow cropping and
   another segmentation mode, neither of which helped, and would run from
   source with a distribution's libtesseract; but a fault in native code
   would end the player, and the frames and times need their own protocol.
3. **The `tesseract` program over image files** written by FFmpeg: a second
   program in the packages, Leptonica built with PNG support, and thousands
   of temporary files per track, for nothing the filter lacks.

## Consequences

- Leptonica and Tesseract join `build_media.py` and
  `packaging/dependencies.toml` for both platforms, with their notices. The
  Apache licence is compatible with version 3 of the (L)GPL only, so with
  Tesseract linked in, the bundled FFmpeg is configured with
  `--enable-version3` and distributed under LGPL-3.0-or-later (FFmpeg's "or
  later" allows it); Tarkka itself is GPL-3.0-or-later.
- Running from source, recognition needs an FFmpeg with the `ocr` filter:
  the built one (`build/media/linux/out`), as for speech recognition.
- A recognised track keeps the slips above, fewer than one line in a
  hundred as far as the comparisons show, until transcripts can be edited
  (P5.16).
- FFmpeg's `dvbsub` encoder writes `height >> 1` rows in each field, so a
  picture an odd number of rows high loses its last row; the tests expect
  that of the DVB tracks they make. Pictures from broadcasters are not
  affected.
- Not tested: PGS (FFmpeg cannot make it, and no sample was at hand), HD
  DVB subtitles with a display definition segment, italic or coloured
  subtitles, and scripts other than Latin. Tesseract 5.5, which the
  packages bundle, is compared in the follow-up below.
- Subtitles burned into the picture are another problem: they need the
  region of the picture, and the moving picture behind them makes it hard.
  That is a later idea, not part of P5.2.

## Follow-up 2026-12-14: Tesseract in the packages

`build_media.py` builds Leptonica 1.87.0 and Tesseract 5.5.5 as shared
libraries into both packages' FFmpeg, which is configured with
`--enable-libtesseract --enable-version3`.

**What is left out.** Leptonica has no image format library (zlib, PNG,
GIF, JPEG, TIFF, WebP, OpenJPEG): the filter hands it pixels in memory.
Tesseract has no training tools, curl, libarchive, OpenMP, TIFF support,
debug viewer or legacy engine; tessdata_fast models are LSTM networks only, which
Tesseract then uses alone. Its AVX, AVX2, AVX-512, FMA and SSE4.1 code is
chosen at run time, as whisper.cpp's is. Leptonica's messages are compiled
out (`MINIMUM_SEVERITY=6`): without image libraries it wrote eight lines
to standard error at every start (no TIFF for its bitmap fonts) and one for
every line of text (a debug picture in BMP for want of PNG), among FFmpeg's
own errors. Tesseract's messages, such as a missing model, still come.

**Licence.** FFmpeg's configure lists libtesseract neither with the
libraries that need version 3 nor with the GPL ones, so it builds without
`--enable-version3` and would call the result LGPL 2.1. `build_media.py`
gives the option itself, `dependencies.toml` names FFmpeg's licence
LGPL-3.0-or-later with its `COPYING.LGPLv3`, and `tests/test_build_media.py`
checks both.

**Building.** The sources needed four things from the build:

- Tesseract links Winsock as `Ws2_32`; mingw-w64's import library is
  `libws2_32.a`, which a case-sensitive file system does not find by that
  name. A patch spells it in lower case.
- On Windows, Leptonica names its pkg-config file after the build type
  (`lept_Release.pc`), and Tesseract's requires `lept`; the build renames it.
- Tesseract's CMake asks whether Leptonica reads TIFF by running a test
  program, which a cross build cannot; the build gives the answer (no).
- On Linux, Tesseract's pkg-config file names Leptonica only as a private
  requirement and the built libraries have no RUNPATH, so FFmpeg's
  configure gets `-Wl,-rpath-link` to link its test program.

On Windows Tesseract is compiled with the flag whisper.cpp has against GCC
bug 54412 (aligned AVX moves to a stack GCC cannot align), since its AVX
code has the same exposure.

**A model folder named with letters outside ASCII.** Tesseract opens the
model with `fopen()`, which on Windows takes the name in the ANSI code page,
while FFmpeg passes `datapath` on in UTF-8. Under Wine, a model in a folder
named `Tärkeä` failed with "Error opening data file", and Windows keeps the
models in the user's profile, whose name can be anything. Three fixes were
considered:

1. **A patch** (chosen): Tesseract's `LoadDataFromFile`, through which the
   model is read, turns a UTF-8 name into UTF-16 and opens it with
   `_wfopen()`; a name that is not UTF-8 is opened as before. The fix sits
   where the fault is and asks nothing of the caller.
2. **A relative `datapath`**, FFmpeg running in the models' folder: works
   without a patch, as ggml's backend folder does (ADR 0037), but ties the
   run's folder to the models and leaves the trap for every caller.
3. **The folder's 8.3 short name**: Windows can turn short names off for a
   volume, so there may be none.

`tests/test_ocr_filter.py` copies the models into a folder named `Tärkeä`;
under Wine it fails without the patch and passes with it, and the release
workflow runs it on Windows.

**Characters.** The test subtitles come back exactly, ä and ö included,
except the en dash: neither tessdata_fast's Finnish model (whose
characters beyond ASCII are £ « » Ä Ö ä ö — ” €; no å, no “) nor the
English one has it, so a dialogue dash is read as another dash: a hyphen
when the tests draw it in DejaVu Sans (5.3 reads it so too), an em dash in
Arial, which they use on Windows. An empty `whitelist=` lets the model's
every character through, and the filter's default would drop ä and ö; the
tests check both.

**5.5 against 5.3.** Every picture of the three tracks above was recognised
by the built filter and, from the filter's own frames, by Ubuntu's 5.3.4
through its C API. 5 of 2891 distinct pictures differed. In the Finnish
DVD track, 5.5 read "oo" as "00", "terve!" as "tervel" and "Siitä" as
"siitä", and 5.3 read "Är" as "Ar"; in the Swedish one, 5.3 read "Är" as
"År", and both put a mark before a line that has none ("-" and "|"). The
DVB track's texts were all the same. These are the slips above, neither
version better. A whole track took 13.0 s in the filter on one core,
reading the file included, for the Finnish DVD track, and 14.4 s for the
DVB track, whose pictures come twice and are recognised twice.

**Size.** Linux: libleptonica 2.18 MB and libtesseract 3.37 MB, libavfilter
4 kB more, about 2.1 MB compressed (zstd). Windows: 1.86 and 2.96 MB, about
2.3 MB in the zip. The models are not bundled.

**For the program (part 3).** FFmpeg 9.1's null muxer reports
"non monotonically increasing dts" at error level for sub2video frames
that share a time (an empty frame and the picture after it); the run
succeeds, so error-level lines alone are not a failure. Of frames with one
time, the last counts.

## Follow-up 2026-12-15: recognition in the program

Subtitles → Recognise text in image subtitles…, and a Recognise text…
button that the Transcript panel shows with an image track, open a dialog
that chooses the track and the language. The text goes into a generated
track for that image track (key `text:stream:N`), so each image track can
have its own, and a finished one is kept in the subtitle cache folder
(`<key>.text.json`, one entry per stream). Any track the panel shows, the
recognised ones included, is saved as SRT from the panel's options menu.

**Models.** The program offers tessdata_fast's 110 present-day languages,
each pinned with its size and SHA-256 at commit 8741641. To record the
checksums, every file was downloaded once and checked against the
commit's own Git hashes. Left out are the historical languages and
scripts (Middle English and French, Ancient Greek, Latin, Sanskrit, old
Italian, Spanish and Georgian, Fraktur), vertical writing and the
orientation and equation models. They are kept in a `tessdata` folder in
the speech models' folder, which is the filter's `datapath`. A missing
model is downloaded when recognition starts, after the dialog has named
its size and source (its button then reads "Download and recognise"), and
Subtitles → Text recognition models… lists the downloaded models with
Delete and downloads any language beforehand, to keep it at hand. One
queue serves both, so that they never write the same file.

**Languages.** A track's tag is matched as ISO 639-2/T, 639-2/B (`ger`,
`fre`, `dut`) or 639-1, with script and region subtags choosing a model
(`zh-TW` → `chi_tra`, `sr-Latn` → `srp_latn`, `nob` → `nor`). The dialog
always asks, with that language chosen; a track without a known language
gets the language chosen last, and the dialog says that the track does not
tell. The recognised track takes the image track's tag as its language, or
for a track without one the chosen model's (`chi` of `chi_sim`), and the
player gets that language with the text (`sub-add`'s `lang`), so the
Subtitles menu tells two recognised tracks apart as the panel does. A run
that finds no text (a DVD track without pictures) leaves no track.

**The DVB canvas.** The display definition segment is read from the
track's first eight packets, copied to FFmpeg's data muxer. Both FFmpeg's
`dvbsub` encoder and the Finnish HD channel of the recording measured above
send one, giving 720x576; a track without one gets 720x576 as decided.

**Times.** The `metadata` filter prints `pts_time` with six significant
digits, only tenths of a second from 10 000 s on, where broadcast
recordings often start. The graph ends in `settb=AVTB`, and `pts` is read
in microseconds.

**Subtitles from frames.** Decision 3 is `CueBuilder`: a frame with the
text of the one before goes on with its subtitle, and the next frame with
other text ends it (an empty frame ends it only). The worker hands
subtitles to the program in batches every 0.3 s. Only the exit code tells
a failure, and the message is FFmpeg's or Tesseract's first error line
other than the harmless "non monotonically increasing dts". The program's
run read the DVB track above into 851 subtitles in 14.4 s, as many as the
measurements found.

**Not done.** Only image tracks inside the media file are offered: a
separate image subtitle file (VobSub `.idx`/`.sub`, PGS `.sup`) would be
FFmpeg's input itself, with its own timing against the video. Merging
back-to-back identical cues in text subtitle tracks, which some
recordings have, is a separate change.
