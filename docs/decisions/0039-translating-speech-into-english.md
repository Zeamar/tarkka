# 0039. Translating speech into English with Whisper

- Status: accepted
- Date: 2026-12-17

## Context

Speech recognition (ADR 0034) makes a searchable transcript in the spoken
language. For speech in a language the user cannot read, such as a Russian
video, that transcript is of little use: it had to be saved as SRT and
translated elsewhere by hand.

Whisper's models are trained for two tasks, transcribing and translating
any of their languages into English, and FFmpeg's `whisper` filter (in the
bundled FFmpeg 9.1) passes the second on with its `translate` option. That
needs no new download, library or network access. It translates only into
English; translating any text track (subtitles, text recognised from image
subtitles, transcripts) into other languages needs another engine, such
as OPUS-MT through CTranslate2 or a translation model through llama.cpp,
and is a later step with its own record.

ADR 0034 left translation out because Whisper translates only into
English and large-v3-turbo, Tarkka's Accurate model, cannot translate:
OpenAI documents it as not trained for translation. Whether the other
models translate well enough to offer was measured by hand: four Finnish
clips, each recognised by each model as Tarkka runs it (Silero VAD, the
skip patch, beam search for Thorough, language Finnish, 30 threads on a
Ryzen 9 7950X), once with `translate=1` and once without, and the English
read against the Finnish transcript:

- casual conversation in dialect, partly overlapping (104 s);
- the start of a LibriVox audiobook chapter, read (150 s);
- a radio talk show (150 s);
- a television programme (120 s).

| Model | Translation | Time, translated / not (four clips, 524 s) |
|---|---|---|
| base (Fast) | Not worth reading: one sentence repeated up to eight times, invented talk ("you're going to have a good time"), about half of the audiobook's lines left in Finnish. | 84 / 61 s |
| small q5_1 (Balanced) | The gist of clear speech, loosely: names garbled, details invented ("he ordered a cup of coffee and a glass of wine" for cooks and butlers bringing food and drink). Conversation in dialect mostly lost. | 77 / 74 s |
| large-v3-turbo q5_0 (Accurate) | No translation: a good Finnish transcript, with ": " or "- " in front of many lines and several sentences run into one. | 121 / 123 s |
| large-v3 q5_0, beam 5 (Thorough) | Faithful in most lines; mistakes in rare words and names. The conversation in dialect could be followed ("It's not enough to just stretch a little and do 500 push-ups and then game on"). | 204 / 240 s |

Translating took about as long as recognising with the same model. The
times are rough, since other work ran on the machine meanwhile; base took
longer translated because it repeated itself.

The filter reports the language it detected or was given with each line
also when it translates, so the spoken language is known.

## Decision

**Speech recognition can translate the speech into English with Whisper
itself, as a choice in the Recognise speech dialog, offered with Thorough
and Balanced. The translation is a transcript track of its own beside the
one in the spoken language.**

- The dialog has a choice **Text in: The spoken language / English
  (translated)**. It is not remembered: each recognition starts in the
  spoken language. For English speech it is turned off.
- `SpeechModel.translates` says which models are offered for it: Balanced
  and Thorough. Fast and Accurate are listed as "(does not translate)" and
  cannot be chosen while a translation is asked for. Thorough is the
  suggested model, and is chosen when the remembered model does not
  translate; with Balanced the dialog says that it translates loosely.
  When no downloaded model translates, Start is off and the dialog names
  the models that do.
- The filter gets `translate=1`. Everything else (voice activity
  detection, beam search, the graphics card) is as for a transcript.
- The translation is a generated track with the key `speech:en` and the
  language tag `en`, titled **Speech (Russian → English)**, or **Speech
  (translated into English)** until the language is detected. The
  transcript in the spoken language keeps the key `speech`. Recognising
  again replaces only the track of the same kind, so a file can have both.
- The transcript cache keeps the translation apart, in
  `<key>.speech-en.json` beside `<key>.speech.json`, and both come back
  when the file is opened again.
- Subtitles → Save transcript as SRT asks which one to save when both
  exist, and suggests `<video>.en.srt` for the translation, so that it
  does not take the place of the transcript's `<video>.srt`.

## Consequences

- Speech in any of Whisper's languages can be followed in English without
  another program, as fast as it can be recognised.
- Only into English. Translating any text track into another language
  remains a later step (another engine, its own record).
- Translating with Thorough means its download (1.08 GB) and its pace:
  about one and a half times the length of the recording on a typical
  laptop processor, a fraction of that on a graphics card (ADR 0037).
- Whisper's translation is rough: rare words and names come out wrong and
  small models invent. It is for following what is said, not an exact
  translation; the user guide says so.
- Only Finnish was measured, a language with less training data than
  Russian, German or Spanish, for which the smaller models may translate
  better. Balanced is offered on that chance; Fast stays out.
- The tests check the filter option, the dialog's choice, the separate
  track and cache entry, and saving, with the fake FFmpeg.
