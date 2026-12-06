# How VOD Shrink Was Made

This document explains how the software came to exist, how it works inside, how it was tested, and what went
wrong along the way. It is written for the curious owner, and for anyone (including a future helper) who wants to
change it.

---

## 1. The short version

- **Who wrote it:** an AI assistant (Claude, made by Anthropic), in a back-and-forth chat with the owner.
  The owner described what they needed, tried each version on their own PC and reported what happened, and the
  assistant changed the code. No human programmer reviewed the code line by line.
- **What it is built from:** Python, its built-in window toolkit (tkinter), and **ffmpeg** doing all the real
  video work. There are no other libraries to install.
- **Why that mix:** ffmpeg is the industry-standard tool for video, free and extremely well tested. Writing a
  video encoder from scratch would be pointless and risky. The program is a careful *wrapper*: it builds the right
  ffmpeg commands, watches them, checks the results and presents it all in a friendly window.

---

## 2. The brief

The owner had about ten years of Twitch VODs, some spanning 24+ hours, filling physical SSDs. The requirements,
in their words and in order of importance:

1. **Much smaller files with no perceivable quality loss**, as MP4 (H.264 / H.265 / NVENC / HEVC or equivalent).
2. **No desync and no glitches**, even in files many hours long.
3. **Automation** across hours and hours of footage and a large catalogue.
4. **Fast cutting without re-encoding**, like HandBrake-style quick cut-downs.
5. Later: a **friendly GUI** with progress bars, single-file / whole-folder / queue modes, and toggles;
   then a frame-by-frame preview for cutting, AV1, AMD and Intel encoders, dark mode, drag and drop,
   and a build script for a real `.exe`.

---

## 3. How it was built: a timeline

| Stage | What was built |
|---|---|
| 1 | A single-file **command-line tool** (`vodshrink.py`) with `shrink` and `cut` commands. |
| 2 | A **GUI** with queue, progress bars, toggles and a Cut tab, plus `build_exe.bat`. |
| 3 | Real-world fixes after the owner's first long runs: a visible progress display for the verify step, quit/stop confirmations, hiding the console window. |
| 4 | **Preview player** for the Cut tab, **AV1** encoders, startup encoder detection. |
| 5 | Extra encoders (**AMD AMF, Intel QSV**), speed setting, 10-bit option, **dark mode**, **drag and drop**. |
| 6 | The **data-loss fix** after a ~25-hour encode was wrongly thrown away (see section 7). |
| 7 | This documentation. |
| 8 | **Chapters** kept again, **Delete original** made to ignore known-harmless warnings, and the **Subtitles tab**. |

The pattern was always the same: build, test what can be tested, hand it over, listen to what the owner saw on
a real machine, fix.

---

## 4. How it works inside

Everything is in one Python file, `vodshrink_gui.py`, so it is easy to copy and build. Roughly:

### 4.1 Talking to ffmpeg
- The program never *links* to ffmpeg. It starts `ffmpeg.exe` and `ffprobe.exe` as separate processes and reads
  their output. That keeps the video work isolated from the window.
- `ffprobe` is used to read a file's length, frame rate, streams and keyframes.
- Progress comes from ffmpeg's `-progress pipe:1` output (`out_time_us=...`). Percent = encoded time / total
  length. ETA and the overall bar are calculated from that.

### 4.2 Staying responsive
- Encoding runs in a **background thread**. The window never freezes.
- The thread sends small messages ("row 3 is now at 41%") into a **queue**. The window checks that queue ten times
  a second and updates itself. This is the standard safe way to mix threads and a Tk window.

### 4.3 The safe-file pipeline
1. ffmpeg writes `name.mp4.part`.
2. After encoding: length check, then optional full-decode check.
3. Only then rename to `name.mp4`.
4. From the moment encoding succeeds, the output is treated as precious and is never deleted automatically.
5. Problems produce `name_CHECK-ME.mp4` plus a `.verify.log`, and the original is left alone.

### 4.4 Settings that matter for long files
- **`-fps_mode passthrough`**: every frame keeps its original timestamp. This is the main defence against
  drifting audio on very long recordings.
- **Audio copied** where the MP4 container allows it, because re-encoding audio is the usual source of sync problems.
- **`-map 0:v:0 -map 0:a:0?`**: first video and first audio stream only. This avoids odd data, subtitle or extra
  tracks that can break MP4 files. The cost: extra audio tracks are dropped (documented in the README).
- **`-map_chapters 0`** (default, via the *Keep chapters* toggle) copies chapter markers such as Twitch's game-change
  markers; `-map_chapters -1` leaves them out. Chapters were dropped for a while as a precaution and restored after a
  side-by-side MediaInfo check showed they had been lost.
- **Keyframe interval of 240 frames** for AV1 and GPU encoders, so later lossless cuts land close to where you ask.

### 4.5 The encoders
- A table (`PRESETS`) maps each friendly name to an internal key and three quality numbers.
- `video_args()` turns the key, quality, speed and 10-bit choice into the exact ffmpeg arguments.
- At startup `encoder_works()` does a half-second test encode for each encoder and hides the ones that fail.
  That is how a PC without an NVIDIA card never sees NVENC in the list.

### 4.6 Verification
- After the length check, `count_video_frames()` reads each file's packet count with ffprobe and `frame_check()` compares source and output. This came from a real case where MediaInfo showed an odd frame-gap statistic on one re-encode; counting frames by hand showed nothing was lost, and the check was then built in.
- `classify_verify()` sorts ffmpeg's output lines into **real damage** (matching a list of known corruption
  signatures) and **harmless warnings** (everything else). Only real damage flags a file.

### 4.7 Lossless cut and the preview
- A lossless cut is `ffmpeg -ss START -i file -t LENGTH -c copy`. Because nothing is re-encoded, it can only begin
  on a keyframe; `ffprobe` is asked for keyframe positions so the app can show and snap to the real start.
- The preview asks ffmpeg for **one exact frame** as raw pixels, which Tk displays directly. Only the newest
  request is kept while a frame is being decoded, so dragging the slider stays smooth.
- *Play preview* streams low-resolution raw frames at about 12 fps with no audio. A counter that increases on
  every seek, play or pause makes stale frames get ignored.

### 4.8 Appearance and drag and drop
- **Dark mode** restyles the ttk theme and the plain Tk widgets, sets Windows' dark title bar, and saves the
  choice to `%APPDATA%\VODShrink\settings.json`.
- **Drag and drop** uses Windows' own file-drop message through Python's built-in `ctypes`, so there is no extra
  package to install. If it cannot start, the app says so and the Add buttons still work.

### 4.9 Subtitles
- ffprobe identifies each subtitle file's codec, so any format ffmpeg understands is accepted. Text files are copied
  into a temp folder as UTF-8 first, because old files are often Windows-1252 or UTF-16.
- Merging is `-c copy` for video and audio; text subtitles are converted to `mov_text` for MP4, or kept (SRT/ASS/WebVTT)
  or converted to SRT for MKV. Burning uses ffmpeg's `subtitles` filter (libass) and the Shrink tab's encoder.
- The preview shifts timestamps so the chosen moment lines up with the subtitle's own clock.

### 4.10 Chunked mode, estimates and samples
- **Chunked encoding** splits by *time*, not by file position. Pieces are cut with `-copyts` and a `trim` filter so every frame
  keeps its original timestamp (plus one fixed second of padding so the transport stream never sees negative times), are
  stored as MPEG-TS pieces, concatenated byte-for-byte, and the original audio, metadata and chapters are added in the same
  final step. Boundaries sit halfway between two frames so a frame can't land in two pieces.
- A first version that seeked with `-ss` lost one frame at every seam. The per-piece frame count caught it in the first test run.
  Lesson: check the thing you are afraid of, not just the final length.
- Finished pieces and a small `plan.json` live in a `.chunks` folder, which is how resume works; a changed source or setting
  invalidates it.
- The **size estimate** is just bytes written so far divided by progress. The **Sample Test** encodes short slices with the
  current settings and compares the bitrate with a stream-copy of the same slice.

### 4.11 Packaging
- `build_exe.bat` uses **PyInstaller** to turn the Python file into `VODShrink.exe`, with no console window.

---

## 5. Why some choices were made

| Choice | Reason |
|---|---|
| One Python file, standard library only | Easy to copy, nothing to install, easy to build into an `.exe`. |
| Wrapper around ffmpeg | Trusted, fast, and supports every encoder wanted (x265, x264, SVT-AV1, NVENC, AMF, QSV). |
| Default to x265, Balanced | Best mix of small files, compatibility and predictable quality for an archive. |
| `.part` then rename | A half-finished file can never be mistaken for a finished one. |
| Never auto-delete finished encodes | Hours of work should not be destroyed by a checker that might itself be wrong. |
| Delete original is off by default | The original is the only copy until the owner has checked the result. |
| Lossless cuts snap to keyframes | The only way to cut without re-encoding while keeping the start clean. |
| Startup encoder test | Hides options that cannot work on that PC, and records why. |

---

## 6. How it was tested

Testing was limited by what the assistant's environment could do. Be clear-eyed about both sides.

**What was tested for real (a Linux sandbox with real ffmpeg):**
- Test videos were generated with a frame counter burned into the picture, so "frame 137" could be checked by eye.
- Keyframe lookup, exact-frame grabs and stepping, clamping at the end of a file.
- x265, x264 and SVT-AV1 encodes, including speed and 10-bit settings, each decoded back to check for errors.
- Lossless cut (including a start that is not on a keyframe) and equal-length splitting, with durations checked.
- The playback stream's pacing (about real-time at 12 fps).
- Verification behaviour, using real corrupted and truncated files to learn what ffmpeg says, and simulated
  warnings to prove a harmless note no longer destroys a file.
- The app's logic (queue, stop, quit, theme storage, drag-and-drop handling) using a *stand-in* for the window.

**What could not be tested there:**
- The real window on screen, the dark theme's exact appearance, and the Windows-only drag and drop and title bar.
- Any GPU encoder (NVENC, AMD AMF, Intel QSV). The sandbox had no GPUs, and its ffmpeg had no AMF support.
- Building the `.exe` or running the `.bat`.

**What the owner confirmed on a real PC:** the window and dark mode, drag and drop, the encoder list (including
AMD AMF AV1 and HEVC appearing as available on an AMD system), and, painfully, the original verify bug.

---

## 7. What went wrong (and the lessons)

### The verify bug that destroyed a long encode
- **What happened:** during a roughly 25-hour encode of a 15-hour VOD, the final full-decode check printed a
  harmless chapter-metadata note. The code treated *any* output as a failure and deleted the finished file.
- **Why it happened:** two mistakes combined. (1) "Any text means failure" instead of recognising real damage.
  (2) "On failure, delete the output" even though that output was the product of many hours of work.
- **The fix:** classify output by what it says, never delete a finished encode automatically, keep problem files
  as `_CHECK-ME` with full logs, and keep the original whenever there is any doubt. The same flaw was fixed in
  the command-line script.
- **The lesson:** a safety check must not be able to destroy the thing it protects. Handle unknown cases by keeping
  the data and telling the user, not by deleting.

### Smaller lessons from real use
- **A frozen-looking screen is a bug.** The verify step ran silently at "100%", so the owner could not tell it
  from a hang. It now has its own progress.
- **Closing the black console window that opened beside the app killed the program but not ffmpeg**, leaving an orphaned process.
  The console is now hidden, and closing the window asks first and stops ffmpeg properly.
- **Tests can be wrong too.** Several early test scripts had their own mistakes (for example a test clip that
  re-encoded *larger* than its source, which the app correctly treated as "not smaller"). Each time the
  question was whether the app or the test was at fault, and the app was only changed when it truly was.

---

## 8. Honest limits and ideas for later

**Known limits:** first audio track only when shrinking; keyframe-snapped lossless cuts; AMF and QSV quality
numbers are estimates; the `.exe` build and some Windows features are lightly tested.

**Ideas not built yet:**
- **Chunked, resumable encoding** for 12-24 hour files: encode in about one-hour pieces and join them, so a crash
  or power cut only loses the current piece. (This is the most valuable next feature.)
- **Keep all audio tracks** as an option.
- **Objective quality scoring** (for example VMAF) to compare encoders and settings on a sample clip automatically.
- **A "test on a sample" button** that encodes 5 minutes from the middle with the current settings and shows the
  size and result before committing to a full VOD.
- **Estimated final size and time** before starting a queue.

---

## 9. How to change it yourself or with an assistant

- To change what ffmpeg is told to do, look at `video_args()` and the command built in `work()` (shrinking), and
  `cut_work()` (cutting).
- To add an encoder: add a line to `PRESETS`, its speed names to `SPEED_VALUES`, a note to `ENC_NOTES`, and a branch
  in `video_args()`. The startup check will then show or hide it automatically.
- To rebuild: run `build_exe.bat` (see the README).
- If you ask an assistant for changes, tell it what you saw on screen and send the log text. The best bug reports
  in this project were screenshots of the status log.

---

## 10. Credits

Video encoding is done by **ffmpeg** and its encoder libraries (x265, x264, SVT-AV1, and the GPU vendors'
encoders), which keep their own licences. This wrapper was written with the help of an AI assistant for one owner's
personal use. It comes with no warranty, so keep backups.
