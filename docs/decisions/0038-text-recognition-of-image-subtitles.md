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
  subtitles, scripts other than Latin, and Tesseract 5.5, which the
  packages will bundle.
- Subtitles burned into the picture are another problem: they need the
  region of the picture, and the moving picture behind them makes it hard.
  That is a later idea, not part of P5.2.
