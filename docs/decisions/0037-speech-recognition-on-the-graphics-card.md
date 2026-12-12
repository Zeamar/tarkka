# 0037. Speech recognition on the graphics card with Vulkan

- Status: accepted
- Date: 2026-12-11

## Context

Speech recognition (ADR 0034) runs whisper.cpp on the processor. With the
Accurate model it takes about as long as the recording on a typical laptop
processor, and Thorough (ADR 0036) one and a half to two times as long.
whisper.cpp's ggml library also has backends for graphics cards: CUDA for
NVIDIA, HIP for AMD, SYCL for Intel, Metal for Apple, and Vulkan, which
works with the graphics drivers of all three PC vendors on Linux and
Windows.

whisper.cpp 1.9.6 with Tarkka's patches was built as `build_media.py`
builds it, plus `GGML_VULKAN=ON` and Ubuntu 24.04's shader compiler (glslc
2023.8), and run through the bundled FFmpeg's `whisper` filter on the two
conversation recordings of ADR 0036 (136 s of Finnish), with Silero VAD and
16 filter threads as Tarkka runs it. Time is the whole FFmpeg process,
summed over both files; graphics card runs are the median of three, with a
spread of ±0.1 s. NVIDIA driver 595, Mesa 25.2 (RADV) for the integrated
GPU.

| Device | Accurate | Thorough | Peak GPU memory (A / T) |
|---|---|---|---|
| Ryzen 9 7950X, 16 threads | 24.7 s | 41.2 s | – |
| GeForce RTX 5060 Ti | 3.2 s | 7.5 s | 0.9 / 2.1 GB |
| GeForce RTX 5060 Ti, empty shader cache | 9.2 s | 15.0 s | |
| The 7950X's integrated GPU (2 compute units) | 65.6 s | 137.3 s | 0.9 / 2.1 GB of system memory |

- **Speed.** The discrete card was 7.7 times (Accurate) and 5.5 times
  (Thorough) as fast as 16 processor threads: 43 and 18 times real time,
  against 5.5 and 3.3. Before the VAD follow-up of ADR 0034 the card took
  7.9 and 12.5 s, of which the VAD, which runs on the processor, took 5.3 s;
  it now takes 0.6 s. Loading the model takes under half a second on
  either device.
- **First run.** The driver compiles ggml's shaders on the first run and
  keeps them in its cache (NVIDIA's in `~/.cache/nvidia`), which adds 2 to
  4 s to each run until it is filled: after installing Tarkka or updating
  the driver.
- **Text.** Each device gives the same text on every run, but the card's
  differs a little from the processor's (it computes in 16-bit floating
  point): Accurate by 1 and 5 words of 130 and 45, Thorough by 7 and 19.
  Accuracy was the same within the spread of ADR 0036 (about ±2.5 points):
  words that cannot be guessed, Accurate 21.4 % on the processor and 21.9 %
  on the card, Thorough 15.8 % and 19.4 %. Thorough's mean over three runs
  on cards (NVIDIA, NVIDIA with the audio shifted by 5 ms, AMD) was 20.2 %,
  against 19.3 % over its six runs on the processor in ADR 0036. Telling
  them apart would need more test material. The transcripts were the same
  byte for byte before and after the VAD follow-up, on every device.
- **A weak integrated GPU is slower than the processor.** The 7950X's has
  2 compute units and took 2.7 times (Accurate) and 3.3 times (Thorough) as
  long as the processor. Laptop
  integrated GPUs (Radeon 780M, Intel Xe and Arc) have several times as
  many, but how they compare with their own processors is not known.
- **Memory.** Accurate needs 0.9 GB of graphics memory, Thorough 2.1 GB
  (five beams). An integrated GPU takes it from system memory.
- **Without a usable device** whisper.cpp runs on the processor without a
  word: no device (`GGML_VK_VISIBLE_DEVICES` empty), no Vulkan driver, or
  a ggml-vulkan library that cannot load because `libvulkan.so.1` or
  `vulkan-1.dll` is missing all gave the processor's text and time, exit
  status 0 and nothing at FFmpeg's `error` log level.
- **Start-up.** Loaded, the Vulkan backend lists the Vulkan devices at
  start-up whether or not it is used (30 to 50 ms), and ggml loads every
  backend in the program's folder. FFmpeg with the backend and no model
  stops at once with an error, after ggml has written its device lines to
  standard error, whatever FFmpeg's log level:

  ```
  ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 Ti (NVIDIA) | uma: 0 | fp16: 1 | ... | matrix cores: KHR_coopmat
  ggml_vulkan: 1 = AMD Ryzen 9 7950X 16-Core Processor (RADV RAPHAEL_MENDOCINO) (radv) | uma: 1 | ...
  ```

  That took 0.08 s; `uma: 1` marks an integrated GPU. ggml lists
  dedicated and integrated GPUs, not software renderers such as llvmpipe.
- **Size.** `libggml-vulkan.so` is 33 MB stripped, nearly all of it the
  compiled shaders (SPIR-V), which compress well: about 10 MB in the
  Windows zip (deflate) and 5 to 7 MB in the AppImage (zstd in squashfs).
  The packages are now 66 MB (Windows zip, 166 MB unpacked) and about
  76 MB (AppImage). The Windows DLL was not built yet; its shaders are the
  same. The library needs only the Vulkan loader, `libvulkan.so.1` or
  `vulkan-1.dll`, which comes with the graphics driver on Windows and with
  Mesa or NVIDIA's driver on Linux desktops, and of which it imports four
  functions; the rest it looks up at run time. (Sizes here are for
  Ubuntu's glslc; see below.)
- **Shader compiler.** Ubuntu 24.04's glslc lacks the GLSL extensions for
  integer dot products (used for quantized models such as Accurate and
  Thorough), NVIDIA's second cooperative matrix extension and bfloat16, so
  ggml leaves those shaders out. With glslc from shaderc v2026.5 (built from
  source) and the same Vulkan headers, ggml used them on both GPUs, with
  these results:

  | glslc | RTX 5060 Ti (A / T) | Integrated GPU (A / T) | First run (A) | Library | In the zip |
  |---|---|---|---|---|---|
  | Ubuntu's 2023.8 | 3.2 / 7.5 s | 65.6 / 137.3 s | 9.2 s | 33.2 MB | 10.4 MB |
  | shaderc v2026.5 | 3.1 / 7.4 s | 58.2 / 104.0 s | 14.6 s | 42.6 MB | 13.2 MB |

  The dedicated card gained nothing; the integrated GPU, which has integer
  dot products but no matrix cores, gained 11 % and 24 % and stayed 2.4
  times slower than the processor. The text changed by a few words on both
  GPUs (Thorough's unrecoverable words 16.3 % instead of 19.4 %, within the
  spread).
- **Not tested:** Windows; laptops, including hybrid ones with two GPUs; a
  driver that crashes, hangs or computes wrong results; running out of
  graphics memory (Thorough on a 2 GB card).

Four ways were considered:

1. **CUDA.** Fast on NVIDIA, but NVIDIA only, and the CUDA runtime and
   cuBLAS libraries are hundreds of megabytes, besides needing NVIDIA's
   toolkit in the build.
2. **Vulkan, bundled.** All vendors, through the driver the user has; the
   costs above.
3. **Vulkan, downloaded on request**, like the models. The packages would
   not grow, but:
   - the library must come from the same ggml build as the rest of the
     package (ggml checks only its API version, not the build), so every
     release would need its own download per platform, uploaded as a
     GitHub release asset by the release job;
   - its SHA-256 is known only after the build, so the package would have
     to carry it in a file written by the build rather than in Tarkka's
     source, and running from source would have nothing to download;
   - Tarkka would download from a second host, GitHub besides Hugging
     Face, and need a second download step, with its progress, failures
     and deletion, in the dialog;
   - the corresponding source would still be the release's media sources
     archive (ADR 0024).
4. **Nothing**: recognition stays on the processor.

## Decision

**whisper.cpp is built with ggml's Vulkan backend for both packages, and
the Recognise speech dialog offers to run on a graphics card. The
processor stays the default; Vulkan is loaded only when the user has
chosen a card, and a run that fails on the card is run again on the
processor.**

Bundling is chosen over a download: about 10 MB in a 66 MB zip and 5 to
7 MB in the AppImage cost less than a second download, its hosting and its
checksums, and the model stays the only thing Tarkka downloads (ADR 0034).

### Build

- `build_media.py` builds whisper.cpp with `GGML_VULKAN=ON` for Linux and
  for Windows. The backend library goes into a folder `ggml-vulkan` next
  to FFmpeg (`out/ggml-vulkan/`, in the packages `_internal/ggml-vulkan/`).
  ggml looks for backends only in the program's folder and the current
  folder, so it never loads this one by itself.
- The Vulkan headers are the Vulkan-Headers already pinned for libplacebo
  (1.4.345, with `vulkan.hpp`, which ggml uses). SPIRV-Headers, whose
  `spirv.hpp` ggml compiles in, is a pinned source entry of its own, with
  its licence in the packages.
- The shaders are compiled by Ubuntu 24.04's glslc (package `glslc`,
  2023.8), installed with apt like nasm and the compilers; it runs on the
  build machine only, for both platforms. A current glslc built from
  shaderc's sources was measured (above): it did not make the dedicated
  card faster, sped up only a GPU that is slower than the processor anyway,
  and made the library 9 MB larger and the first run slower, besides
  needing four more pinned sources in the build. It is worth measuring
  again when ggml or the GPUs that users have give the newer extensions
  more to do, or if Ubuntu's glslc becomes too old for ggml.
- Linux links against the system's `libvulkan.so.1` (Ubuntu's `libvulkan1`
  on the build machine), which is not bundled: it belongs with the
  graphics driver, like the other system libraries of ADR 0031.
- Windows links against `vulkan-1.dll` through an import library that
  `dlltool` makes from the list of functions ggml imports: four, since
  ggml looks up the others at run time. mingw-w64 has no import library
  for it. A ggml that imports more fails to link, so the list cannot
  silently fall behind. `vulkan-1.dll` is installed with every current
  Windows graphics driver and is not bundled.
- The cross build compiles ggml's shader generator, `vulkan-shaders-gen`,
  with the build machine's own compiler, which ggml's CMake does by itself
  when cross-compiling.

### Running

- **The setting.** The Recognise speech dialog gets a check box, *Use the
  graphics card*, off by default, and a list of the cards beside it. Both
  are remembered like the model, the card by its name. The check box is
  there only when the FFmpeg that Tarkka uses has the `ggml-vulkan` folder
  beside it: in the packages, or running from source with the FFmpeg that
  `build_media.py` builds.
- **Finding the cards.** When the box is ticked (or the dialog opens with
  it ticked), a worker runs FFmpeg once with the backend and no model, at
  most once per session, and reads ggml's device lines. Dedicated cards
  (`uma: 0`) come first and are chosen by default; an integrated GPU is
  shown as "integrated, can be slower than the processor". With no device
  found, the box goes off again with a note. A crash or a hang of this run
  (stopped after 15 s) only means that no card is offered. With the box
  off, nothing touches the Vulkan driver.
- **Recognition on the card.** FFmpeg gets `GGML_BACKEND_PATH` pointing at
  the library (every other run has that variable removed), and the filter
  `use_gpu=true` with `gpu_device` set to ggml's number of the card, which
  Tarkka checks in the run's own device lines. On the processor nothing
  changes: `use_gpu=false` and no backend path.
- **The path is relative.** FFmpeg runs in its own folder, and the path
  leads from there (`ggml-vulkan/libggml-vulkan.so`,
  `ggml-vulkan\ggml-vulkan.dll`), so it is plain ASCII wherever Tarkka
  lies. On Windows, ggml reads the variable with `getenv()`, in the ANSI
  code page, and libstdc++ then takes the bytes for UTF-8 when it makes a
  path of them; an absolute path through a folder named with ä would
  probably stop FFmpeg with a conversion error, and a name outside the code
  page could not be passed at all. `LoadLibraryW` looks for a relative
  path in the program's folder first, and so does `dlopen` in the current
  folder.
- **Failure.** whisper.cpp falls back to the processor without a word
  (above), so a run on the card counts as failed when FFmpeg ends with an
  error or a crash, when its start-up lines show no Vulkan backend or not
  the chosen card (same number and name), or when whisper.cpp reports that
  the card could not be initialised (an error FFmpeg prints at its `error`
  level). The start-up lines are complete when FFmpeg first reports
  progress, so a run that is not on the card is stopped then, before it
  recognises anything. Tarkka then drops the run's lines, says in the
  status bar that it starts again on the processor, and does. If the
  processor succeeds, the card was at fault: the check box is turned off
  and a message says why; the card can be ticked again. If the processor
  fails too, the file is at fault, its error is shown as before, and the
  choice of the card stays.
- The user guide and the dialog say that the card is much faster on a
  dedicated graphics card, that the first run after installing Tarkka or
  updating the driver takes a few seconds longer, and that the text can
  differ a little from the processor's.

## Consequences

- With a dedicated graphics card, recognition takes a fraction of the
  recording's length even with Thorough, which on a laptop processor takes
  longer than the recording.
- The Windows zip grows by about 10 MB and the AppImage by 5 to 7 MB; both
  by 33 MB unpacked.
- Both media builds take longer: ggml compiles a few hundred shaders (43 s
  on 32 threads here). The cached media builds are rebuilt once.
- The shaders depend on the glslc of the build machine's Ubuntu release;
  moving the media builds to a newer Ubuntu changes them, and needs the
  measurement above again.
- Driver bugs stay outside Tarkka, since FFmpeg is a separate process,
  and a failed run costs only the time until the failure. A driver that
  hangs instead of failing leaves the run standing until the user stops it.
- On Windows, a GPU that cannot finish or interrupt a piece of work within
  two seconds is reset by Windows (TDR), which ends the run with an error
  and makes the screen flicker. That is most likely on a weak GPU: one more
  reason for the processor as the default and for marking integrated
  GPUs.
- Transcripts made on the card can differ a little from the processor's;
  the cache does not record which made them.
- With the relative path, the folder Tarkka lies in does not matter to the
  card. The Windows check unpacks the zip into a folder named with ä and
  runs on the card from there.
- Nothing on Windows is verified until a release build: the maintainer
  checks the zip on the Windows PCs before the release, on the processor
  and on a card.
- The tests use the fake FFmpeg (`tests/fakes.py`) to print device lines
  and to fail on the card, and check the environment and filter options of
  both modes, the fallback and the dialog. CI has no graphics card; the
  integration test runs on the processor as before.
