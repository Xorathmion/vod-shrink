# Changelog

All notable changes to VOD Shrink, newest first.

**About the version numbers:** the labels v0.1 to v0.9 were added afterwards, only to make this history easier to
read, and they follow the order the features were built. From v0.10 the program writes its version number at the top
of the logs it saves. Exact dates were not recorded.

---

## v0.10: Timestamped logs, frame locator, resizable log

### Added
- **Every ffmpeg message now gets a video time.** During the encode and during Deep verify the program records the
  position in the video (hh:mm:ss, as a player shows it) at which each message appeared, so a problem in a 24-hour
  VOD can be found without scrolling blind. Deep verify now keeps every repeat of a message separately (before, ffmpeg
  collapsed them into "Last message repeated N times") and asks ffmpeg for progress ten times a second when it can,
  which narrows each time to a few seconds.
- **Frame locator.** When the original and the new file have different frame counts, the program reads both files'
  frame times once more, lines the frames up and writes the exact time of every frame that has no partner. Each
  place is labelled `timestamp collision` (the original has two frames at the same instant, nothing visible is lost),
  `removed` (a real frame is missing; the picture holds for the time shown) or `before time zero` (hidden pre-roll).
  Extra frames in the new file are listed too.
- **`name.mp4.verify.log` is now a full report**, written whenever Verify or Deep verify is on: version, source and
  output, settings, frame counts, the result, any notes, a per-hour count of messages, and every message with its video
  time and a tag (`damage?` matches a real-error pattern, `note` is a known harmless note, `other` is unfamiliar),
  plus the frame locator report. Long lists are capped (the cap is stated in the log).
- **Resizable log.** A drag bar between the file list and the log lets the log be made taller with the mouse; the file
  list gives up the space first and the settings and buttons never get hidden.
- **Save log...** button next to Start Queue. It stays greyed out while a queue is running and turns on when it
  finishes. It saves the whole log window as a text file.
- **`compare_frames.py`**: runs the frame locator on any original and its shrunken copy without re-encoding, so files
  converted with an older version can be checked too. It writes `<new file>.compare.txt`.
- **File length appears as soon as a file is added** to the queue (read in the background), not only when the queue starts.

### Changed
- **What ffmpeg says while reading the original is no longer thrown away.** Until now only the messages from Deep
  verify were kept. Messages printed during the encode (for example decode errors in the original file) are now
  recorded with their times. If any look like real decode damage, or are unfamiliar, "Delete original" keeps the
  original, and the status line says so.
- A small frame-count difference (10 frames or fewer, which keeps both files) is now also written into the verify log.

### Tested
- Locator on constructed frame-time lists (removed runs, timestamp collisions, extra frames, a constant start offset,
  hidden pre-roll, missing tail, hopeless drift, variable frame rate), and in full queue runs with real ffmpeg: a
  damaged source (the encode step lost 3 of 100 frames and ffmpeg's decode messages are now in the log with times),
  a simulated frame loss located at the right time, and a clean run.
- Not tested: how the drag bar and the new button look and feel in the real window (the test setup has no screen).
  Chunked mode is unchanged from v0.9 and still not tested on a real multi-hour VOD.

## v0.9: Size estimate, Sample Test, Chunked mode

### Added
- **Live size estimate.** While encoding, the status line shows the projected size of the file (bytes written so far
  divided by progress) and the overall line shows the projected output of the whole queue and the free space on the
  output drive. A warning is shown and logged if the file looks too big for the free space. Checked on a finished run:
  projected size matched the final size to the displayed precision.
- **Sample Test tab.** Encodes 1 or 3 spots (1-10 minutes each) of a VOD with the current Shrink settings, then shows the
  bitrate before and after, projected final size and projected encode time. Sample files are kept in a temporary folder
  for visual comparison.
- **Chunked mode (optional, off by default).** Splits the video by time into pieces, encodes several at once, keeps
  finished pieces so a stopped run resumes, checks every piece (exact frame count, timestamps, optional full decode),
  retries a bad piece up to 3 times while the others continue, joins the pieces, takes the audio, tags and chapters from
  the original in one piece, and audits the time of every frame against the source. HEVC and H.264 encoders only.

### Changed
- The verify toggle's label now says "length + frame count" to match what it does (since v0.8).

### Tested
- Real ffmpeg runs on short synthetic clips: chunked encode with Deep verify (frame count, audio packet count and tags
  identical to the source, largest frame-time difference 0.00 ms), stop and resume, a piece failing once, a piece failing
  permanently, x264 and x265 with chapters on and off, sample test with 1 and 3 spots, size estimate including the low-disk
  warning. All earlier tests re-run.
- **Not yet tested:** a real multi-hour VOD, GPU encoders, sources that are not MP4, or the window layout of the new controls.

### Found while testing
- A first chunking method seeked into each piece and silently lost one frame at every seam. The new per-piece frame-count
  check caught it immediately, and the method was replaced by one that keeps original timestamps and trims by time. This
  is exactly the kind of fault the check exists for.

---

## v0.8: Frame-count check

### Added
- **Frame-count verification.** After encoding, the number of video frames in the new file is compared with the
  source (read from the file index with ffprobe, so it is quick). Because frame timing is passed through, they should
  match exactly.
  - Exact match: nothing to report.
  - Off by 10 frames or fewer: the new file is kept, noted in the status line and log, and the original is **kept**
    even if "Delete original" is ticked, so you can check.
  - Off by more than 10: treated as damage; the file is kept as `_CHECK-ME` and the original is untouched.
  - If the frames can't be counted, the check is skipped with a log line (it is not treated as damage).
  - Also added to the command-line script.

### Changed
- README: the Speed setting no longer claims slower always means smaller. A real 9-hour VOD gave a smaller file at the
  Fast speed (16.64 GB) than at Balanced (18.18 GB) at the same quality number, because faster speeds also reduce how much
  fine detail is kept. Added real results for both.

### Tested
- Real ffmpeg runs with simulated mismatches (exact, 2 frames off, 50 frames off, counter failure) through the app's
  queue; the command-line script; all earlier tests re-run. On the user's PC, a Fast and a Balanced re-encode of a 9-hour
  VOD had the same frame count as the original (1,950,951).

---

## v0.7: Subtitles tab, smarter Delete original

### Added
- **Subtitles tab (third tab).**
  - **Merge with no re-encoding:** video and audio are copied; subtitles become selectable tracks in MP4 (as MP4 text)
    or MKV (SRT, ASS and WebVTT kept as they are). Several subtitle files at once, language and title per track,
    default-track option, drag and drop.
  - **Hard subs:** burn the first subtitle into the picture using the Shrink tab's encoder settings, with text size,
    colour, bold and margin controls and a preview frame.
  - **Many formats:** format is identified by ffmpeg, not by file extension. Old Windows-1252 and UTF-16 files are
    converted to UTF-8 automatically. Picture-based subtitles (PGS, VobSub) are offered but experimental.
  - Same safety pattern as shrinking: writes `.part`, checks length and track count, renames; problems are kept as
    `_CHECK-ME`.

### Changed
- **Delete original no longer blocked by harmless notes.** Known-harmless messages (non-monotonic timestamps,
  dangling chapter reference) no longer keep the original, so a long unattended queue frees space as intended.
  Unfamiliar warnings still keep the original; real damage still gives `_CHECK-ME`. Same change in `vodshrink.py`.

### Tested
- Merge into MP4 and MKV and burn-in with real ffmpeg, across SRT, ASS, SSA, WebVTT, MicroDVD, SAMI, SubViewer,
  RealText, cp1252 and UTF-16 files; preview frame alignment. All earlier tests re-run. The window itself could not be
  rendered in the test environment.

---

## v0.6: Keep chapters

### Added
- **Keep chapters toggle (on by default)** in the Shrink Queue settings. Chapter markers such as Twitch's game-change
  markers are now copied into the shrunk file. A real VOD showed the problem: its original had markers for
  three game-change markers, and the v0.5 output had none.
- `--drop-chapters` option in the command-line script (chapters are kept there by default too).

### Changed
- Reverses the v0.5 choice to always drop chapters (`-map_chapters -1`). That was a precaution against a dangling
  chapter reference warning whose cause was never confirmed. If that harmless warning appears with chapters on, the file
  is still kept (and, from v0.7, it no longer blocks Delete original).

### Tested
- Chaptered source through the real app flow with the toggle on (3 of 3 chapters kept, clean verify) and off (none),
  a source without chapters, and the command-line script both ways. Not yet confirmed on a real VOD with the user's own
  ffmpeg version.

---

## v0.5: Data-loss fix, more encoders, dark mode, drag and drop

### Fixed (important)
- **A finished encode could be thrown away by a harmless warning.** Deep verify treated *any* line of ffmpeg
  output as a fatal decode error, and any failure then deleted the finished `.part` file. This destroyed a
  roughly 25-hour encode of a 15-hour VOD when ffmpeg printed *"Referenced QT chapter track not found"*, a
  chapter-metadata note that has nothing to do with the picture or sound.
  - Output is now sorted into **real damage** (recognised signs such as "Invalid NAL unit", "Invalid data found",
    "moov atom not found") and **harmless warnings**.
  - Warnings never discard a file. They are logged to `name.mp4.verify.log`.
  - Real problems keep the file as `name_CHECK-ME.mp4` and leave the original untouched.
  - After encoding has finished, **nothing is deleted automatically** (apart from the case where the new file is
    simply not smaller than the original).
  - Stopping or closing the window during verification now keeps the finished encode.
  - "Delete original" is skipped when verification had warnings.
  - Skip logic and folder scans recognise `_CHECK-ME` files so a flagged encode is not redone or re-queued.
  - Error text is no longer cut to the first line.
  - The same fix was applied to the command-line script `vodshrink.py`.
- Output files no longer copy chapter tracks from the source (`-map_chapters -1`), a precaution against the dangling
  chapter reference. (Reversed in v0.6: chapters are kept by default again.)

### Added
- **More encoders**, each with a plain-English description in the list:
  - AMD AMF HEVC and AMD AMF AV1 (Radeon GPUs)
  - Intel QSV HEVC and Intel QSV AV1 (Intel GPUs)
  - (SVT-AV1 and NVENC AV1 arrived in v0.4.)
- **Speed dropdown** (Fast / Balanced / Smallest) that maps to each encoder's own presets.
- **10-bit colour toggle** (not applied to x264).
- **Dark / light mode** toggle, remembered between runs, defaults to your Windows setting, dark title bar on Windows.
- **Drag and drop** of video files and folders onto the queue (and onto the Cut tab's preview). Windows only.
- **`build_exe.bat` rewritten:** runs from its own folder, finds Python (`python` or `py`), checks the source file
  exists, and lets you choose between *side by side* ffmpeg (small, fast) or *bundled* ffmpeg (one large file).
  Uses Windows line endings so its labels work reliably.
- Quality number range widened (1-255) so the AMD AMF AV1 scale fits.

### Changed
- The program finds ffmpeg next to the `.exe` first, then inside the bundled `.exe`, then on PATH.

---

## v0.4: AV1 and the preview player

### Added
- **Frame-by-frame preview player** in the Lossless Cut / Split tab:
  - exact-frame picture, slider, -10 min / -1 min / -10 s / -1 s / one-frame buttons, "Go to" time box
  - jump to previous or next keyframe
  - silent low-resolution *Play preview* (about 12 fps)
  - keyboard control: arrows, Shift, Ctrl, Space, I and O
  - **Set START / Set END here** buttons, and a note showing the real keyframe where a lossless cut will begin
  - **Snap START to keyframe**, and keyframe snapping on by default
  - cut files are named with their start and end times
- **SVT-AV1 (CPU)** and **NVENC AV1 (RTX 40/50)** encoders.
- **Startup encoder check:** each encoder is test-encoded for half a second, and unusable ones are hidden with the
  reason in the log.
- Encoder notes under the settings (what each is good for, AV1 playback caveats).

### Fixed
- Cleaner failure messages in the encoder check (no more "Nothing was written" noise).
- Progress parser no longer mistakes SVT-AV1's information lines for errors.

---

## v0.3: Quality-of-life fixes after first real use

### Added
- **Deep verify now shows its own progress:** a bar, percent, ETA and speed, the status "Deep verify NN%", and
  log lines when encoding finishes and when the check passes. (Previously the bars sat at 100% with only a text
  status, which looked frozen.)
- **Quit and Stop confirmations:** closing the window or pressing Stop while working asks first, and tells you
  what will be discarded. Closing now also stops ffmpeg so nothing is left running in the background.
- **Hidden console window.** The program hides its own black console window when opened by double-click, and a
  `.pyw` launcher (`VODShrink.pyw`) opens with no console at all.

### Why
Closing the console window had killed the program while ffmpeg kept running in the background, with nothing left to
finish or rename the file.

---

## v0.2: Graphical version

### Added
- **Windows GUI** (`vodshrink_gui.py`):
  - queue of files or whole folders, with Add files, Add folder, Remove selected, Clear all, Include subfolders
  - per-file status, a bar for the current file and an overall bar, ETA and encode speed, and a log
  - encoder (x265, NVENC HEVC, x264), quality level, fine-tune number
  - toggles: copy audio, verify, deep verify, skip existing, delete original, shut down when finished
  - output next to the original (with suffix) or into a chosen folder (structure mirrored)
  - Stop button that cleanly discards the partial file
  - Lossless Cut / Split tab (typed start and end times, or split into N-minute pieces)
- `build_exe.bat` to build a single `VODShrink.exe`.

---

## v0.1: First version (command line)

### Added
- `vodshrink.py`: command-line tool wrapping ffmpeg.
  - `shrink` re-encodes a file or folder tree to HEVC (x265, NVENC HEVC or x264) MP4.
  - `cut` makes lossless cuts or equal-length splits without re-encoding.
- Frame timing passed through unchanged and audio copied by default, to avoid desync on very long files.
- Safety features from the start: output written to `.part`, checked (length, optional full decode) and only then
  renamed; original deleted only if requested, verified and smaller; files that already have an output are
  skipped so a queue can be resumed.
