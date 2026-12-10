# 0036. A Thorough speech model: large-v3 with beam search

- Status: accepted
- Date: 2026-12-10

## Context

Speech recognition (ADR 0034) offers three models, and Accurate
(large-v3-turbo, q5_0) is the one for languages other than English. On read
Finnish it makes few errors, but casual speech (mumbling, slang, people
talking over each other) still gives lines in which the right words cannot
be made out. whisper.cpp could do better in two ways the filter did not
use: the full large-v3 model, of which turbo is a cut-down version (4
decoder layers instead of 32), and beam search, which keeps several
candidate sequences while decoding. FFmpeg's `whisper` filter always
decodes greedily.

The variants were compared with a study build of the filter that has a
beam size option, on the processor with 16 threads, with Silero VAD and
the skip patch as Tarkka runs them:

- a Finnish audiobook read by a native reader, its first 10 minutes
  (951 words), scored by word error rate against the book's text;
- two recordings of casual, partly overlapping Finnish conversation,
  2 min 16 s together, transcribed by hand as spoken (196 words). Each
  reference word was classed as exact, guessable (a written form of a
  spoken word such as *kauan* for *kaua*, a compound written in two, a
  close spelling), wrong or missing, and words the model added as extra.
  The figure compared is the share of errors the right word cannot be
  guessed from: (wrong + missing + extra) / words. Missing words that only
  repeat their neighbour, or the filler *niinku*, were not counted, since
  Whisper leaves such words out by design.

| Variant | Audiobook WER | Conversation, unrecoverable | Time, conversation (136 s) |
|---|---|---|---|
| base (Fast) | – | 54 % | 9 s |
| small q5_1 (Balanced) | – | 34 % | 12 s |
| large-v3-turbo q5_0 (Accurate) | 9.3 % | 22.2 % (2 runs) | 29 s |
| large-v3-turbo q5_0, beam 5 | 8.4 % | 23.0 % | 31 s |
| large-v3-turbo q5_0, no VAD | – | 31 % | 24 s |
| large-v3 q5_0 / q8_0 / f16, greedy | 9.1 / 8.7 / 8.9 % | 25.5 % each | 36–44 s |
| large-v3 q5_0 / q8_0 / f16, beam 5 | 8.1 % (q8_0) | 19.3 % (6 runs) | 43–50 s |
| large-v3 q8_0, beam 5, noise reduction 6 / 15 dB | – | 20.9 / 21.4 % | 43 s |

The same audio with 5 ms of silence in front, an inaudible change, moved
a result by 1.5 to 2.5 points (4 or 5 words), so differences smaller than
that are chance; the rows with several runs give their mean. Read with
that in mind:

- Full large-v3 with beam search was the best on both kinds of speech,
  with about 13 % fewer errors than Accurate on each. Two words at the
  start of one recording, which turbo turned into nonsense in every run,
  it got right or nearly right in all six runs. The quantization made no
  difference beyond chance.
- Full large-v3 decoding greedily was worse than turbo on conversation:
  it left out more words. Without beam search it is not worth its cost.
- Beam search with turbo helped on the audiobook but not on conversation.
- Running the audio through Tarkka's noise reduction first had no
  consistent effect, and in all four such runs the model added a
  "Kiitos." at the start of one recording.
- Fine-tuned Finnish versions of large-v3 exist, but they are published as
  Transformers checkpoints that would have to be converted and hosted, and
  they were not measured.

## Decision

**A fourth model, Thorough, is offered: Whisper large-v3 (q5_0) decoded
with beam search of width 5. A patch gives FFmpeg's `whisper` filter the
option for it.**

- `packaging/patches/ffmpeg-whisper-beam-search.patch`, applied after the
  skip patch, adds the filter option `beam_size` (1 to 16, default 1).
  Above 1 the filter asks whisper.cpp for beam search of that width; at 1
  it decodes greedily as before.
- `SpeechModel.beam_size` says how a model decodes: 5 for Thorough, 1 for
  the others. Accurate keeps greedy decoding, since beam search did not
  help it on conversation.
- The model file is `ggml-large-v3-q5_0.bin` (1.08 GB) from the same
  pinned revision of `ggerganov/whisper.cpp` as the others. It is the
  quantization published there, and q8_0 or f16 measured no better.
- Accurate stays the suggested model for languages other than English:
  Thorough takes about 1.6 times as long and is a download twice the size,
  for a gain that matters most in hard speech.
- An FFmpeg without the patch (running from source with another FFmpeg)
  decodes Thorough greedily, with a warning in the log, rather than
  failing.

## Consequences

- Thorough takes about one and a half times as long as Accurate: on a
  typical laptop processor about one and a half times the length of the
  recording.
- The patch has to be kept working with each FFmpeg update, like the skip
  patch.
- Casual speech still has words no model gets: slang and words said fast
  were wrong in every variant. The transcript remains for finding and
  following speech.
- The tests check the option with the fake FFmpeg and with a model that
  asks for beam search; the integration test with the tiny model also runs
  the built FFmpeg with beam search.
