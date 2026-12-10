# VOD Shrink

A personal-use tool for shrinking a big archive of Twitch VODs (and other long videos) into much smaller
MP4 files, and for cutting or splitting them **without re-encoding**.

It is a friendly window (GUI) wrapped around **ffmpeg**. It does the boring, risky parts for you: queueing
hundreds of files, showing progress, checking each result, and never touching your originals unless you say so.

> **Heads up:** this software was written with an AI assistant (Claude) and tested partly in a Linux sandbox
> without a real window or graphics cards. Nothing here has been through a formal QA process. **Test on a few
> files, check the results yourself, and keep your originals until you are happy.**
> See `docs/HOW_IT_WAS_MADE.md` and the "What is not tested" section below.

---

## Contents
[Features](#features-at-a-glance) · [Download](#download-which-file-do-i-want) · [Quick start](#quick-start-how-to-use-it) · [Shrink Queue](#the-shrink-queue-tab) · [Lossless Cut](#the-lossless-cut--split-tab) · [Subtitles](#the-subtitles-tab) · [Tips for long VODs](#tips-for-very-long-vods-12-24-hours) · [Limits](#known-limitations) · [Troubleshooting](#troubleshooting) · [Command line](#command-line-version) · [Changelog](#changelog-summary) · [Real-world results](#real-world-results)

---

## Features at a glance

**Main feature: Shrink Queue**
- Re-encode huge VODs (tested up to 16 hours) into much smaller MP4 files, one file, a whole folder, or a queue.
- Nine encoders: x265, SVT-AV1, x264, NVENC (HEVC/AV1), AMD AMF (HEVC/AV1) and Intel QSV (HEVC/AV1). The app test-encodes each at startup and only shows the ones that work on your PC.
- Built to avoid desync and glitches: frame timestamps passed through, audio copied untouched, first video and audio stream only.
- Keeps chapter markers (such as Twitch game-change markers).
- **Sample Test, live size estimate, and optional Chunked mode** for long VODs.
- Safe-file pipeline: writes `.part`, verifies (length and frame-count check, optional full-decode "Deep verify"), then renames. Finished encodes are never deleted automatically; doubtful ones are kept as `_CHECK-ME` with a log.
- Optional **Delete original**, only after verification passes, with known-harmless ffmpeg notes not blocking it, so long unattended queues free space.
- Skip-existing so queues can be stopped and resumed; shut down the PC when finished; per-file and overall progress with ETA and speed.

**Extra features**
- **Sample Test tab:** encode a few minutes from one or three spots of a VOD with your current settings and see the projected final size and total time before committing to a long run.
- **Live size estimate:** while encoding, the window shows the projected size of the current file and of the whole queue, and warns if the output drive looks too full.
- **Timestamped logs:** every ffmpeg message gets the time in the video where it happened, and frame-count differences are located frame by frame, so you can jump to the spot in a 24-hour VOD (see *Logs and the verify.log*).
- **Resizable log and Save log:** drag the bar above the log to make it taller; save the whole log as a text file when the queue finishes.
- **Chunked mode (optional):** encode a long VOD in pieces, several at a time. It is resumable, a bad piece is redone alone, and the audio is never cut (see below).
- **Lossless Cut / Split:** cut or split with no re-encoding, with a frame-by-frame preview player, keyframe jump and snap, keyboard control.
- **Subtitles:** merge subtitle tracks with no re-encoding (MP4 or MKV), or burn them in as hard subs with style controls and a preview frame. Accepts many formats (SRT, ASS/SSA, WebVTT, MicroDVD, SAMI, SubViewer and more).
- **Dark and light mode**, remembered between runs.
- **Drag and drop** of files and folders (Windows).
- Safe closing: Stop and close both ask first and stop ffmpeg properly.
- A command-line version (`vodshrink.py`) for scripting.

---

## What is in the folder

| File | What it is |
|---|---|
| `vodshrink_gui.py` | The main program (the window). Everything lives in this one file. |
| `VODShrink.pyw` | An identical copy that opens with **no black console window** when double-clicked. |
| `build_exe.bat` | Builds a real `VODShrink.exe` from the program (see "Getting started"). |
| `vodshrink.py` | The older **command-line** version, for scripting or if you prefer a terminal. |
| `README.md` | This file. |
| `LICENSE` | MIT licence. |
| `.github/workflows/build-exe.yml` | Builds the small Windows exe and the release zip on GitHub (used for releases). |
| `docs/RELEASE_NOTES.md` | The text used for release pages. |
| `docs/CHANGELOG.md` | What changed, version by version. |
| `docs/HOW_IT_WAS_MADE.md` | How the software was designed, built and tested. |

---

## Download: which file do I want?
Go to the repository's **Releases** page. Each release has:

| File | What it is |
|---|---|
| `VODShrink-vX.Y-windows-x64.zip` | **Easiest.** Everything in one download: both exes, the Python script, `build_exe.bat`, this README and the licence. |
| `VODShrink-with-ffmpeg.exe` | One large file with ffmpeg inside. Nothing else to download. Starts slower. |
| `VODShrink-no-ffmpeg.exe` | Small and quick to start. Put `ffmpeg.exe` and `ffprobe.exe` in the same folder (see Requirements). |
| `vodshrink_gui.py` | The Python script, for running from source (needs Python 3.8+ and ffmpeg). |
| `build_exe.bat` | Builds your own `VODShrink.exe` (see Option B below). |

Windows may show a "SmartScreen" or antivirus warning for a new, unsigned program. You can build the exe yourself
from the source if you prefer.

## Licence
MIT, see `LICENSE`. ffmpeg and its encoders keep their own licences and are not included.

## Requirements

- **Windows 10 or 11** (the program is aimed at Windows; the core encoding code also works elsewhere, but dark
  title bar, drag and drop, and the shutdown option are Windows-only).
- **Python 3.8 or newer** from python.org, **only if you run the script or build it yourself** (not needed for the exes; tick *Add python.exe to PATH*).
  Nothing else to install: the program uses only Python's built-in libraries.
- **ffmpeg.exe and ffprobe.exe** (not needed with `VODShrink-with-ffmpeg.exe`). Download the Windows build from gyan.dev (the "release essentials" build works),
  open its `bin` folder, and copy those two files next to the program. Or install with
  `winget install "FFmpeg (Essentials Build)"`. Get ffmpeg only from official sources.
  If your build lacks an encoder you want, try the "full" build.

---

## Quick start: how to use it
1. Get the program (see Download) and, if needed, `ffmpeg.exe` and `ffprobe.exe` next to it. Start it.
2. Read the log at the bottom: it lists the encoders that work on your PC.
3. **Shrink:** on the *Shrink Queue* tab, drag in a VOD (or use **+ Add VOD files** / **+ Add folder**). Leave the defaults
   (x265, Balanced, copy audio, keep chapters, verify on) for a safe first run. Choose where to save, then press
   **START QUEUE**. Try one short file first.
4. **Check the result** in VLC or MediaInfo (picture, sound sync, chapters) before you ever tick *Delete original*.
5. **Cut:** on *Lossless Cut / Split*, load a file, set START and END with the preview, press **Start cut**.
6. **Subtitles:** on *Subtitles*, pick the video, add subtitle files, choose *merge* or *burn into the picture*, press **Start**.

---

## Getting started

### Option A: just run it
Put `ffmpeg.exe` and `ffprobe.exe` next to `VODShrink.pyw`, then double-click `VODShrink.pyw`.
No console window appears. (`vodshrink_gui.py` does the same but may show a console; the program hides it
automatically when it was opened by double-click.)

### Option B: build a real .exe
1. Put `vodshrink_gui.py`, `build_exe.bat`, `ffmpeg.exe` and `ffprobe.exe` in one folder.
2. Double-click `build_exe.bat`.
3. It asks whether to keep ffmpeg **side by side** (recommended: small, fast-starting `.exe`) or **bundled**
   (one ~200 MB file that starts slower every time).
4. Your program appears in the `dist` folder as `VODShrink.exe`.
   If you chose side by side, keep `ffmpeg.exe` and `ffprobe.exe` next to it (the script copies them there).

Some antivirus programs distrust freshly built PyInstaller `.exe` files. If yours complains, run the `.pyw`
instead, or add an exception for the file you built yourself.

---

## The Shrink Queue tab

### Adding videos
- **+ Add VOD files**: pick one or many files.
- **+ Add folder**: adds every video inside (tick **Include subfolders** to go deep).
- **Drag and drop**: drag files or folders from Explorer onto the list.
- Supported inputs: `.mp4 .mkv .flv .ts .mov .m4v .avi`.
- Files that look like this program's own output (`_x265`, `_CHECK-ME` and so on) are not added again.

### Settings

**Encoder** (the list only shows encoders your PC can actually run; the app test-encodes each at startup)

| Encoder | In plain words |
|---|---|
| **x265 (CPU, smallest HEVC files)** | Best all-round choice for a long-term archive. Slow but small, and plays on almost everything from the last ~8 years. |
| **SVT-AV1 (CPU, smaller than x265)** | Usually the smallest files. Plays in VLC, mpv and browsers. Windows' own player needs the free *AV1 Video Extension* from the Microsoft Store. Old TVs and phones may not play AV1. |
| **x264 (CPU, most compatible)** | Plays absolutely everywhere, but the biggest files here. |
| **NVENC HEVC / AV1 (NVIDIA GPU)** | Much faster. AV1 needs an RTX 40 or 50 series card. |
| **AMD AMF HEVC / AV1 (Radeon GPU)** | Fast. AV1 needs a Radeon RX 7000 series or newer. Quality numbers for AMF AV1 use a 0-255 scale. |
| **Intel QSV HEVC / AV1 (Intel GPU)** | Fast. AV1 needs Intel Arc or Core Ultra graphics. |

GPU encoders are much faster but make files roughly **10-30% larger** than CPU encoders at the same quality.

**Quality**: *Max quality*, *Balanced (recommended)* or *Smaller files*. The **Fine-tune** number is the
underlying setting (CRF/CQ/QP). **Lower = better quality and bigger files.** Starting values:

| Encoder | Max quality | Balanced | Smaller |
|---|---|---|---|
| x265 | 20 | 23 | 26 |
| SVT-AV1 | 26 | 30 | 34 |
| x264 | 18 | 21 | 24 |
| NVENC HEVC | 22 | 25 | 28 |
| NVENC AV1 | 26 | 30 | 34 |
| AMD AMF HEVC | 21 | 24 | 27 |
| AMD AMF AV1 | 95 | 110 | 130 |
| Intel QSV HEVC | 21 | 24 | 27 |
| Intel QSV AV1 | 24 | 28 | 32 |

These are sensible starting points, **not guarantees**. "No perceivable loss" depends on your eyes and the
footage (fast game motion shows artifacts first). Test a short clip at a couple of values before a big queue.
The AMD AMF and Intel QSV numbers in particular are untested estimates.

**Speed**: *Fast*, *Balanced* or *Smallest (slowest)*. Slower speeds search harder for efficient ways to store the picture and take longer. At the same Fine-tune number, a faster speed can give a slightly **smaller or larger** file, because it also changes how much fine detail is kept. On one real 9-hour VOD, *Fast* was 2.4x quicker and about 8% smaller than *Balanced* with no visible difference, but *Balanced* and slower speeds are the safer choice for grainy or dark footage.

**10-bit color**: reduces banding in dark or gradient scenes and often shrinks files slightly. Ignored by x264.

**Toggles**

| Toggle | Default | Meaning |
|---|---|---|
| Copy audio untouched | On | Keeps the original audio stream. Safest for lip-sync. If the audio format can't go in an MP4 it is converted to AAC 160k automatically. |
| Keep chapters (Twitch game-change markers) | On | Copies the chapter markers (for example a game name at 4:26:48) into the new file so you can still jump between games or segments. Turn it off to leave them out. |
| Verify each result (length and frame count) | On | Compares the new file's length and its number of video frames with the original. Frame timing is passed through, so the counts should match exactly. |
| Deep verify (full decode) | Off | Decodes the whole new file looking for corruption. Thorough but slow (roughly an hour on a 15-hour VOD, estimated from one real run). |
| Skip files that already have an output | On | Lets you stop and resume a queue. |
| Delete original after verified and smaller | Off | Deletes the source only after all checks pass, the new file is smaller, **and** verification found nothing unfamiliar. Known-harmless notes (timestamp or chapter-reference messages) do not block it, so unattended queues free space. Asks you to confirm first. |
| Chunked (faster, resumable) | Off | Encodes long videos in pieces (default 60 minutes each, 2 at a time) and joins them. See "Chunked mode" below. HEVC and H.264 encoders only. |
| Shut down PC when finished | Off | Starts a 60-second countdown. Type `shutdown /a` in a command prompt to cancel. |

**Output location**
- *Save next to original (adds suffix)*: `MyVOD.mp4` becomes `MyVOD_x265.mp4` in the same folder.
- *Save to folder*: files keep their original name (no suffix) in the folder you choose. When you added a
  folder, its subfolder layout is recreated.
- **Comparing encoders on one file?** Use *next to original*. In *Save to folder* mode there is no suffix, so the
  second encoder would see "output exists" and skip.

### Progress display
- While a file encodes, the status line also shows the **projected size** of that file, and the overall line shows the projected size of the whole queue and the free space on the output drive. If the file is likely not to fit, it shows a warning and logs it (the run is not stopped for you).
- The top bar is the **current file** (percent, ETA and speed such as `0.6x`).
- The bottom bar is **overall progress**, weighted by video length.
- Each row shows its own status. The log at the bottom records results and any warnings.
- **The log can be resized:** drag the bar just above it up or down. The file list shrinks first, so the settings and buttons stay visible.
- **Save log...** (next to Start Queue) is greyed out while a queue runs and becomes available when it finishes. It saves the whole log window as a text file, which is handy for sharing a full test result.
- A file's **length** shows in the list as soon as the file is added.
- During Deep verify the top bar switches to **DEEP VERIFY** with its own percent and ETA.

### Chunked mode (optional, off by default)
For long VODs you can tick **Chunked**. The video is split by time into pieces (**piece min**, default 60), several pieces are encoded **at once** (default 2), and the pieces are joined at the end.

- **Faster on powerful PCs:** more of the CPU stays busy. Results vary, so test it with the Sample Test first.
- **Resumable:** finished pieces are kept in a `name.mp4.chunks` folder next to the output. If you stop the queue or the PC shuts down, start the queue again and it continues from the finished pieces. Changing the source, the encoder, the quality or the speed starts the pieces over.
- **A bad piece is redone alone.** Each piece is checked as soon as it finishes: its frame count must match the source exactly, its timestamps must line up, and with Deep verify on it is fully decoded. A failed piece is retried (up to 3 times) while the others carry on.
- **Audio is never cut.** Only the video is split. The original audio, chapters and info tags are taken from the original file in one piece when the pieces are joined, so there are no audio joins to glitch or drift.
- **A final timing audit** compares the time of every frame in the finished file with the original and fails the file (kept as `_CHECK-ME`) if any differs by more than 2 ms, or the frame count differs.
- **Costs:** the pieces take disk space until the join finishes (peak is roughly twice the final size), and every piece starts with a fresh keyframe, so the file can be very slightly larger. Only HEVC and H.264 encoders are supported (not AV1). Videos shorter than one and a half pieces are encoded normally.

### Logs and the verify.log
Whenever **Verify** or **Deep verify** is on, a text report is written next to the output: `name.mp4.verify.log`.

- **Header:** program version, source and output, settings, length, and frame counts of both files.
- **RESULT / NOTES:** what the checks decided, and any notes (for example a small frame-count difference).
- **Messages while encoding:** whatever ffmpeg said while reading the original and writing the new file. Decode errors here usually mean the *original* has damage at that spot.
- **Messages during deep verify:** whatever ffmpeg said while decoding the new file.
- **Video times:** each message is listed with the position in the video where it appeared (`hh:mm:ss`, as a player shows it). A range such as `13:58:30 - 13:58:55` means ffmpeg only reported progress at the two ends of that range. Tags: `damage?` matches a real-error pattern, `note` is a known harmless note, `other` is unfamiliar. A per-hour count helps spot where a long VOD is affected.
- **Frame differences:** if the frame counts differ, the program re-reads both files' frame times and lists every source frame with no partner in the new file, with its time. `timestamp collision` means the original itself had two frames at the same instant (nothing visible is lost); `removed` means a real frame is missing and shows how long the picture holds; `before time zero` is hidden pre-roll that no player shows. Open the original and the new file at the listed time to judge it. This extra step re-reads both files, so on a very long VOD it takes a while (it only runs when the counts differ).
- Lists are capped (3,000 messages, 300 places per list); the log says so when that happens.

**Check a file you already converted (no re-encode):** `compare_frames.py` runs the same frame locator on any original and its shrunken copy. Put it in the same folder as `vodshrink_gui.py` and run `python compare_frames.py "original.mp4" "shrunk.mp4"`. It reads the frame times of both files once (no decoding), prints a summary and saves `shrunk.mp4.compare.txt` next to the new file with the time of every frame that has no partner. Nothing is changed or deleted. It only compares frame times: it does not decode, so it can't see picture damage (Deep verify does that).

### How a file is processed (and why it is safe)
1. The new file is written as `name.mp4.part`. A `.part` file means "still being worked on".
2. When encoding finishes it is checked (length, and full decode if Deep verify is on).
3. Only then is it renamed to its final `.mp4` name.
4. **A finished encode is never deleted automatically.** If anything is wrong, it is kept (see below).

Frame timing is passed through unchanged and audio is copied by default, which is what prevents drift on very
long files.

### What the checks can say
| You see | Meaning | What happens |
|---|---|---|
| `Done: 23 GB → 9 GB (-60%)` | All good. | New file kept. |
| `... ignored harmless warnings` | ffmpeg printed notes that are not about picture or sound (for example a chapter-metadata or timestamp note). | New file kept. Notes saved to `name.mp4.verify.log`. If "Delete original" is on, the original **is** deleted for these known-harmless notes. A warning the program doesn't recognise keeps the original (`original KEPT (unfamiliar warning)`). |
| `... · frame count differs: source N, output M` | A handful of frames (10 or fewer) are missing or extra. | New file kept. The original is kept too, even if "Delete original" is on, so you can look. The verify log lists where. |
| `... · messages while reading the original, see verify.log` | ffmpeg printed decode errors or unfamiliar messages while reading the original. | New file kept. The original is kept even if "Delete original" is on. The verify log has the times. |
| `CHECK FILE: ...` | A real problem was detected (for example corruption signs, a length mismatch, or more than 10 frames different). | New file kept as `name_CHECK-ME.mp4`. Original untouched. Details and the time of each missing frame are in the `.verify.log`. |
| `Kept original (output not smaller)` | The new file was not smaller. | New file removed, original kept. |
| `Failed: ...` | Encoding itself failed. | Partial `.part` file removed. |
| `Stopped` | You pressed Stop or closed the window. | Partial file removed. If it had already finished encoding and was being verified, the finished encode is kept as `_CHECK-ME`. |

### Stop and close
- **Stop** and the window's **X** both ask for confirmation while work is running.
- Stopping discards only the unfinished file. Finished files are always kept, and finished queue items are skipped
  next time, so you can resume.

---

## The Sample Test tab
Before a long run, try your settings on a few minutes of the real VOD.
1. Pick a video (or drop it on the tab).
2. Choose minutes per spot (1-10) and **1 spot (middle)** or **3 spots (near start, middle, near end)**.
3. Press **Run sample test**. It uses the encoder, quality, speed and 10-bit settings from the Shrink Queue tab.
4. You get the bitrate before and after, the percent saved, the projected size of the whole file, and the projected encode time (Deep verify adds roughly 25-30% more).

The result is an estimate: busy parts of a video can shrink less than your samples. **Open sample files** shows a copy of each original spot and its shrunk version so you can compare them in your player. The sample files are temporary and are replaced by the next test. Your video is never changed.

---

## The Lossless Cut / Split tab

**Nothing is re-encoded**, so it is nearly instant and has zero quality loss.

1. **Browse** (or drag a video onto the picture) to load a file. A preview appears.
2. Move around with the slider, the **-10 min / -1 min / -10 s / -1 s / Frame** buttons, the **Go to** box, or
   the **Keyframe** buttons.
3. Click **Set START here** and **Set END here** (the times fill in automatically), or type them.
4. Press **Start cut**. The file is saved next to the original, or in the output folder you chose, as
   `name_cut_START_to_END.mp4`.

**Split** mode cuts the whole file into equal pieces of N minutes: `name_part000.mp4`, `name_part001.mp4`, ...

**Preview player**
- Shows the exact frame at the current position. *Play preview* is silent, low-resolution and about 12 fps, just
  to see what is coming.
- Keyboard (click the picture first): `←` `→` one frame, `Shift` = 1 s, `Ctrl` = 10 s, `Space` play/pause,
  `I` set start, `O` set end.

**About keyframes (important).** Without re-encoding, a cut can only *begin cleanly* on a keyframe. The tab
shows where your cut will really begin (for example "1.30 s before your START"). With the default
**keyframe snapping** on, the cut starts at the keyframe at or just before your START so the first frame is
clean. You can use **Snap START to keyframe** to see the exact point first. Frame-exact cuts would require
re-encoding, which this tab deliberately does not do. END includes the frame you were looking at.

---

## The Subtitles tab
Add subtitles to a video in one of two ways. Your video is never changed; the result is a new file.

1. **Merge as selectable subtitles (no re-encoding).** Video and audio are copied untouched, so it is fast and
   lossless. Output is `name_subs.mp4` or `name_subs.mkv`. Viewers can switch the subtitles on or off.
2. **Burn into the picture (hard subs).** Re-encodes the video with the encoder, quality and speed from the Shrink
   Queue tab. Output is `name_hardsubs.mp4`. Uses the first subtitle in the list. Text size, colour, bold and
   bottom margin are adjustable, with a **Preview frame** button showing the real result.

**Formats:** the program asks ffmpeg what each file is, so any format ffmpeg reads is accepted. Tested here: SRT, ASS,
SSA, WebVTT, MicroDVD, SAMI, SubViewer, RealText, and files saved as Windows-1252 or UTF-16 (re-saved as clean UTF-8
automatically). Other text formats ffmpeg supports are accepted but untested. Picture-based formats (PGS `.sup`,
VobSub `.idx/.sub`) are **experimental and untested**: they can only go into MKV, or be burned in.
- MP4 stores text subtitles as plain "MP4 text", so ASS styling (fonts, colours, positions) is lost. Choose **MKV**
  (or Auto with ASS in an MKV) to keep it exactly. ASS/SSA also ignore the style options when burning in.
- Add several subtitle files to make several tracks; set each one's language code and title, and which is default.
- Existing subtitle tracks inside the video are not carried over.

---

## Light and dark mode
The **Dark mode** checkbox (top right) switches the whole app. It remembers your choice, and the first time it
follows your Windows setting. The choice is saved in `%APPDATA%\VODShrink\settings.json`.

---

## Tips for very long VODs (12-24+ hours)
- **Run one short test first**, with Deep verify on. Cut 10 minutes from a VOD with the Cut tab and shrink that.
- x265 at the Balanced speed ran at roughly 0.6x on one 15-hour VOD, meaning about 25 hours of encoding.
  The ETA in the progress bar settles within a few minutes, so you will know early.
- Make sure the output drive has space (HEVC and AV1 files are often somewhere around 30-50% of the original size, but this varies a lot by footage).
- Do not put the computer to sleep during a run. Consider the *Shut down PC when finished* option for overnight runs.
- Leave Deep verify on for important archives. It costs time but is the only check that decodes everything.
- Keep your originals until you have played the new file at the start, middle and end and listened for sync.

---

## Known limitations
- **Only the first video stream and the first audio stream are kept** when shrinking. If your VODs have several
  audio tracks (for example separate game and microphone tracks), the extra tracks are dropped. The Cut tab
  keeps all audio tracks.
- **Chapters are kept by default** (see the *Keep chapters* toggle). Subtitles and other data tracks are dropped when shrinking.
- After your first shrink with chapters on, open the result in MediaInfo or VLC once and confirm the chapters show up. Tests with real ffmpeg runs kept them, but your own ffmpeg version and source files are the real check.
- Cuts snap to keyframes (see above).
- AV1 files need a player that supports AV1.
- A job is one ffmpeg process from start to finish. If the computer loses power mid-encode, that file starts
  over next time (finished files are kept). Chunked, resumable encoding is not implemented yet.
- The program has no scheduler, no network features, and does not upload or download anything.

---

## What is not tested
This is honest bookkeeping of what was and was not verified when this was written:
- **Tested with real ffmpeg runs:** x265, x264 and SVT-AV1 encodes (including 10-bit and speed settings), lossless
  cut and split, frame and keyframe lookup, verification handling (including simulated real corruption), the
  command-line script, and the app logic using a stand-in for the window.
- **Confirmed on a real PC by the user:** the window, dark mode, drag and drop, encoder detection, and AMD AMF
  appearing as available on one AMD system.
- **Chunked mode and Sample Test:** tested with real ffmpeg on short synthetic clips (x264 and x265, including resume, a piece failing once, a piece failing permanently, chapters kept or dropped). Not yet tested on a real multi-hour VOD, with GPU encoders, or with a non-MP4 source. Try it on one real VOD with the original kept before relying on it.
- **v0.10 logging:** the video timestamps, the frame locator and the verify log were tested with real ffmpeg runs and constructed frame lists (including a damaged file). The drag bar for the log and the Save log button have not been seen in the real window by the author; if the layout looks wrong on your screen, please say so. How well the time ranges narrow down on a real 24-hour VOD is not yet known.
- **Subtitles tab:** merge and burn-in were run with real ffmpeg on short test clips in the formats listed above. The tab's window layout, picture-based subtitles, and use on very long VODs have not been tested.
- **Not verified on real hardware:** NVENC and Intel QSV encodes, the *quality* of AMD AMF output, the frame
  preview player on large screens, and the `build_exe.bat` script in every environment.

---

## Troubleshooting

**"ffmpeg missing" popup at start**: put `ffmpeg.exe` and `ffprobe.exe` in the same folder as the program, or
add ffmpeg to your PATH, then restart.

**An encoder is not in the list**: the startup check could not run it. The log at the bottom of the Shrink tab
says why ("Not available here: ..."). Examples: no NVIDIA card, driver too old, or an ffmpeg build without that encoder.

**A file ended up as `_CHECK-ME`**: nothing was deleted. Open the `.verify.log` beside it to read what ffmpeg
said. Play the file; if it plays fine, you can rename it and keep it.

**Preview shows nothing or a black frame**: some formats are slow to seek. Wait a moment, or try the next keyframe.

**Drag and drop does nothing**: the log says "Drag and drop isn't available on this system" if it could not start.
Use the Add buttons. Drag and drop may not work if the program runs as administrator while Explorer does not
(or the other way round).

**Files look blocky in dark scenes**: lower the Fine-tune number a few points, switch on 10-bit, or use a slower speed.

**Files are too big**: raise the Fine-tune number a few points, use a slower speed, or try SVT-AV1.

**Audio drifts out of sync**: make sure *Copy audio untouched* is on. If the original is already out of sync,
the new file will be too.

---

## Command-line version
`vodshrink.py` does the same jobs from a terminal (needs ffmpeg on PATH):

```
python vodshrink.py shrink D:\VODs --out E:\Shrunk --encoder x265 --dry-run
python vodshrink.py shrink D:\VODs --out E:\Shrunk --encoder x265 --deep-verify
python vodshrink.py shrink D:\VODs --encoder x265 --drop-chapters
python vodshrink.py cut vod.mp4 --start 01:00:00 --end 02:30:00
python vodshrink.py cut vod.mp4 --split 3600
```
Chapter markers are kept by default; add `--drop-chapters` to leave them out. It has the same safety rules (finished encodes are never deleted automatically). It only offers x265,
NVENC HEVC and x264 and does not include the newer encoders or the preview.

---

## Real-world results
These come from the author's own runs on one AMD Strix Halo PC with x265, Balanced (CRF 23), 8-bit, audio copied, chapters kept, Deep verify on. They show what to expect; your footage will differ.

| VOD length | Before | After | Saved |
|---|---|---|---|
| 5 h 07 min | 18.57 GB | 9.00 GB | 52% |
| 6 h 27 min | 23.65 GB | 4.54 GB | 81% |
| 14 h 53 min | 54.96 GB | 21.54 GB | 61% |
| 9 h 02 min (Balanced speed) | 32.99 GB | 18.18 GB | 45% |
| 9 h 02 min (same VOD, Fast speed) | 32.99 GB | 16.64 GB | 50% |
| 50 min (mostly a still image) | 2.98 GB | 0.28 GB | 90% |

Side-by-side screenshots in high motion and busy menus looked identical, audio streams matched, and chapters were kept. Encoding ran at about 0.6x real time on the CPU at Balanced for long VODs, and Deep verify added roughly 30% more time. On the 9-hour VOD, Balanced took 17 h 58 min and Fast 7 h 34 min, both including Deep verify, and both outputs had exactly the same number of video frames as the original. Savings depend heavily on the content: still or chatty streams shrink most.

---

## Changelog summary
Full details are in `docs/CHANGELOG.md`.

- **v0.10:** Every ffmpeg message gets a video time; frame-count differences are located frame by frame; full `.verify.log` report; messages from the encode step are kept (they were discarded before); resizable log with a Save log button; file length shown as soon as a file is added.
- **v0.9:** Live size estimate with a low-disk warning, Sample Test tab, optional Chunked mode (resumable, parallel, per-piece checks, final timing audit).
- **v0.8:** Verify now also compares video frame counts between the original and the new file (a few frames off keeps the original; more flags the file). README clarified: faster speeds are not always larger, and real results for the Fast speed.
- **v0.7:** Subtitles tab (merge with no re-encoding, or burn in; many formats). Delete original no longer blocked by known-harmless warnings.
- **v0.6:** Keep chapters toggle (on by default).
- **v0.5:** Data-loss fix: a harmless warning could discard a finished encode; now only real damage flags a file and finished encodes are never auto-deleted. AMD AMF and Intel QSV encoders, Speed and 10-bit options, dark mode, drag and drop, rewritten `build_exe.bat`.
- **v0.4:** Frame-by-frame preview player for the cut tab, SVT-AV1 and NVENC AV1, startup encoder check.
- **v0.3:** Deep verify progress, quit and stop confirmations, hidden console window.
- **v0.2:** First graphical version with queue, progress bars, toggles and the Cut tab.
- **v0.1:** Command-line tool (shrink and cut).

---

## Credits and licence
Encoding is done by **ffmpeg** (ffmpeg.org) and the encoder libraries inside it (x265, x264, SVT-AV1 and
the GPU vendors' encoders). They keep their own licences. This wrapper was written for personal use and has no
warranty of any kind: use it at your own risk and keep backups.
