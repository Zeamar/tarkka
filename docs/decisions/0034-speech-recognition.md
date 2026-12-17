# 0034. Speech recognition with whisper.cpp through FFmpeg

- Status: accepted
- Date: 2026-12-09

## Context

P5.1 asks for a searchable transcript of media without subtitles, which
can also be saved as SRT. The transcript is Tarkka's main tool, so its
lines must start where the speech starts: a click on a line jumps there.
Recognition has to run on the user's machine, with no audio sent
anywhere, in both packages, and in the background while the video plays.

OpenAI's Whisper models (MIT) are the established open models for this,
with good results in many languages. whisper.cpp (MIT) runs them on the
processor, and with GPU backends. A model is one file of 32 MB to 3 GB.

Three ways to run whisper.cpp were considered:

1. **FFmpeg's `whisper` filter**, in FFmpeg since 8.0 and in the bundled
   9.1. It needs FFmpeg configured with `--enable-whisper` and linked with
   whisper.cpp. Tarkka already runs FFmpeg in workers for subtitles and
   loudness (ADR 0008, ADR 0029).
2. **whisper.cpp's `whisper-cli`** as one more bundled program, fed with
   audio decoded by FFmpeg.
3. **Python packages**: pywhispercpp ships prebuilt whisper.cpp binaries;
   faster-whisper needs CTranslate2 and ONNX Runtime binaries, models in its
   own format, and CUDA's large libraries for a GPU. Neither is built from
   pinned sources like the other bundled media libraries
   (ADR 0024, ADR 0031).

Measured on a Ryzen 9 7950X with whisper.cpp 1.9.6 and FFmpeg 9.1, CPU
only, against *Tears of Steel* (12 min, English, with its subtitles as the
reference) and the first chapters of two LibriVox audiobooks read in
Finnish (with the Project Gutenberg texts as the reference):

- The filter as released transcribes everything in its queue, music too:
  the end credits turned into dozens of repetitions of an invented
  sentence. Its voice activity detection (VAD, Silero) only chooses where
  to cut the queue, so a piece that starts with a long pause gives its
  first lines the start of the piece: lines started up to 13 s early, 19
  of 48 by more than 2 s.
- `whisper-cli` with whisper.cpp's own VAD was fast but dropped words and
  merged lines into long ones (word error rate around 40 %).
- The filter with a patch that skips audio without speech (below) invented
  nothing in the credits, and the median error of the lines' start times
  was 0.3 to 0.4 s.

With the patch, word error rate and time (16 threads; 4 threads in
brackets for *Tears of Steel*):

| Model | File | *Tears of Steel* | Finnish, non-native reader (19 min) | Finnish, native reader (29 min) |
|---|---|---|---|---|
| base | 148 MB | 35 %, 19 s (20 s) | 45 %, 101 s | 36 %, 129 s |
| small (q5_1) | 190 MB | 22 %, 30 s (74 s) | 28 %, 124 s | 19 %, 173 s |
| large-v3-turbo (q5_0) | 574 MB | 23 %, 134 s (266 s) | 12 %, 254 s | 9 %, 386 s |

Most of the English "errors" are not errors: the subtitles leave out the
opening countdown, spell names differently and write numbers as words.
For English the small model is enough; Finnish needs large-v3-turbo.
Dense Finnish speech runs at about 4.5 times real time on 16 threads and
1.5 times on 4, so on a typical laptop processor recognition takes about
as long as the recording. Every whisper.cpp call encodes a 30 s window
however short its audio is, so the patch collects speech into pieces of up
to 25 s. Finnish talk shows and a podcast with slang and overlapping
speech gave readable transcripts with some misheard words; a children's
programme with jingles got a few invented one-word lines ("Kiitos.").

## Decision

**Tarkka recognises speech with FFmpeg's `whisper` filter, with whisper.cpp
built into the bundled FFmpeg and a patch that skips audio without speech.
The models are downloaded on request and never bundled.**

### Engine

- whisper.cpp is built by `packaging/build_media.py` from pinned sources
  as shared libraries, for the processor only for now. The CPU backend is
  built in variants chosen at run time, so the packages use AVX2 or
  AVX-512 where the processor has them and still run on older ones.
- FFmpeg is configured with `--enable-whisper`, and
  `packaging/patches/ffmpeg-whisper-skip-non-speech.patch` is applied to
  it. The patch drops queued audio without speech, starts each piece
  200 ms before its first speech, collects speech until a 3 s pause or
  25 s, and cuts a full queue at its last pause rather than inside a word.
  The patched source is part of the corresponding source (ADR 0024). The
  patch is offered to FFmpeg and dropped once FFmpeg has an equivalent.
- whisper.cpp is an entry in `packaging/dependencies.toml` with upstream
  notices (ADR 0030).

### Recognition

- A worker runs FFmpeg with the filter on the chosen audio track, with
  `-copyts` (ADR 0008), at a low priority and leaving two logical
  processors free. The filter writes each line to standard output as
  JSON (start and end in milliseconds, text, language) as soon as it is
  recognised.
- The lines appear in the Transcript panel as they come, with the
  progress and a Stop button; the video can be watched meanwhile.
- The language is the audio track's language tag when it has one, and is
  otherwise detected once at the start; the user can choose it before
  starting. Translation is not offered: Whisper translates only into
  English, and large-v3-turbo cannot translate at all. (ADR 0039 offers
  translation into English with the models that can.)
- The result is a transcript track like the subtitle tracks, kept in the
  subtitle cache like extracted subtitles (ADR 0008), so reopening the
  file is instant. "Save as SRT…" writes it next to the video or
  elsewhere.
- Running from source, recognition works when the FFmpeg found has the
  `whisper` filter; otherwise the action says that the release packages
  include it.

### Models

- Three models are offered: Fast (base, 148 MB), Balanced (small,
  190 MB) and Accurate (large-v3-turbo, 574 MB). The VAD model (0.9 MB) is
  downloaded with the first of them. Accurate is suggested for every
  language but English. (ADR 0036 adds a fourth, Thorough.)
- They are downloaded from the Hugging Face repositories
  `ggerganov/whisper.cpp` and `ggml-org/whisper-vad` at a pinned revision.
  Tarkka's source holds each file's SHA-256; a download goes to a
  temporary file and is used only after the check.
- They are kept in Tarkka's data folder, `~/.local/share/tarkka/models`
  on Linux and `%LOCALAPPDATA%\tarkka\models` on Windows, not next to the
  program: the AppImage cannot be written to, and the unpacked zip may not
  be writable either.
- A Speech models window lists the models with their sizes and offers
  Download or Delete for each, the space they take, and Open folder, so
  that a model tried once does not stay forgotten on the disk. The user
  guide says where they are.
- The download is the only network access in Tarkka, and it happens only
  when the user asks for it. No audio or information about the user's
  files is sent.

## Consequences

- The packages grow by about 7 MB, 19 MB unpacked: whisper.cpp and its
  CPU backend in 14 variants for processors from SSE 4.2 to AVX-512.
- Recognition is heavy for the processor. Finnish with the Accurate model
  takes about as long as the recording on a laptop. A GPU backend (Vulkan,
  which works with the usual graphics drivers on both platforms) is the
  next step, in an ADR of its own once it has been built and measured.
- Whisper still invents a little (a one-word line on a jingle, a sentence
  repeated once) and mishears slang. The transcript is for finding and
  following speech, not an exact record.
- Media inside archives cannot be recognised, since FFmpeg cannot read
  them (ADR 0033).
- The patch has to be kept working with each FFmpeg update until FFmpeg
  takes it or something like it.
- The tests use a fake FFmpeg for the worker and the parsing; one
  integration test in the AppImage job and in the Windows job runs the
  built FFmpeg with the tiny model, which CI downloads at its pinned
  revision and caches. The test copies the models into a folder named
  with ä, since whisper.cpp built with mingw-w64 could not open them under
  a Windows user name with ä or ö (a patch fixes it). The Windows job takes
  its speech clip from a Linux job, since the bundled FFmpeg has no
  libflite to synthesise it.

## Follow-up 2026-12-10: voice activity detection runs once over the audio

The filter checks its queue whenever about 0.6 s of audio has arrived, and
the skip patch ran Silero over the whole queue at every check. With speech
collected into pieces of up to 25 s, each sample of continuous speech was
classified about twenty times: in 10 minutes of an audiobook or a talk
show the VAD took about 50 s, two fifths of a run with Accurate.

The patch now keeps Silero's probabilities, one per 32 ms window, until
the filter cuts its queue, and classifies only the audio added since.
Silero carries a state from window to window, which whisper.cpp starts
afresh where its input starts, so a window's probability depends on all
the audio before it in the queue; going on from the state after the last
window gives each window the probability it had before. A partial window
at the end is classified from a copy of the state, which is then put back.
whisper.cpp's API can neither copy the state nor find the speech in
probabilities the caller kept, so a third whisper.cpp patch,
`packaging/patches/whisper-vad-incremental.patch`, adds both. Leaving the
partial window out would have needed no whisper.cpp patch, but it changed
the result: a speech onset at the end of the queue was then sometimes too
short to count, the filter dropped the queue up to its last 0.6 s, and the
later pieces were cut elsewhere, which changes the text.

Before and after, on the processor with 16 threads:

| Audio | VAD (whisper.cpp's own count) | Accurate | Thorough |
|---|---|---|---|
| The two conversation recordings of ADR 0036 (136 s) | 5.3 → 0.55 s | 29.8 → 25.2 s | 46.3 → 41.4 s |
| A Finnish audiobook, first 10 minutes | 54 → 2.4 s | 131.4 → 81.5 s | 221.2 → 170.4 s |

The pieces sent to whisper (start and length, to the sample) and the text
were the same in every run: those above, and the Fast model on the first
10 minutes of 15 files, about two hours of audio (*Tears of Steel*, two
audiobooks, two talk shows, a podcast, a children's programme, a quiz
show, a long recording and the sample media of
`scripts/make_sample_media.py`). The VAD now takes about 0.4 % of the
audio's duration, against 2 to 9 % before; this matters most on a
graphics card, where it was two thirds of a run.

The skip patch now needs whisper.cpp with that patch, and both have to be
kept working when either is updated; whisper.cpp could take the new
functions, which are small additions to its VAD API.

## Follow-up 2026-12-11: the progress is an estimate

The progress came from the time FFmpeg reports it has passed on. That time
stands still while whisper.cpp recognises a piece of speech and then jumps
past it, and the last piece is recognised after the last jump. On a
recording of a minute or two the percentage therefore stood still for each
whisper.cpp call (about half a minute on a six-core office PC with
Accurate) and moved in steps of a fifth or more, and it could show 45 %
while only the last piece was left. On a feature film the steps are about
3 % and were not noticed.

`ProgressEstimate` now goes on between FFmpeg's steps at the pace of the
run so far, at most one piece (25 s of audio) beyond the reported time,
never backwards, and below 100 % until FFmpeg reports the end; before the
first piece is done it assumes a slow pace. On the 104 s test recording
with four threads the percentage now grows every few seconds instead of
standing still for ten; the end of a short recording still comes as a
jump when its last piece is longer than the pace so far suggests, since
nothing tells how long that piece is. Exact progress would need the filter
to report it, a change to the patch that this does not need.

## Follow-up 2026-12-12: the progress counts from FFmpeg's first report

On a broadcast recording (MPEG-TS) whose timestamps start more than an hour
in, the percentage stayed at 0 % for the whole run. `ProgressEstimate`
subtracted the file's start time from FFmpeg's reported time, assuming that
with `-copyts` FFmpeg reports it in the file's timestamps. It does not:
FFmpeg 6.1 and 9.1 report it from the first timestamp they pass on, so the
position came out negative. (For a file that starts below zero, they report
the file's timestamps until these pass zero and count from there.) On files
that start at zero, as most do, the two agree, which is why this went
unnoticed. The estimate now counts from FFmpeg's first report, whatever the
file's start time. The recognised lines are not affected: their times come
from the filter, in the file's timestamps.
