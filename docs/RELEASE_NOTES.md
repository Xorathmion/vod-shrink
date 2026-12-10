**VOD Shrink**: shrink Twitch VODs and other long videos to much smaller MP4 files, cut them without re-encoding, and add subtitles. Windows.

## Which file do I download?
- **VODShrink-vX.Y-windows-x64.zip**: easiest. Everything in one download: both exes, the Python script, `build_exe.bat`, the README and the licence.
- **VODShrink-with-ffmpeg.exe**: everything in one large file, ffmpeg included. Nothing else to download. Starts slower.
- **VODShrink-no-ffmpeg.exe**: small and quick to start. Put `ffmpeg.exe` and `ffprobe.exe` (from ffmpeg.org) in the same folder.
- **vodshrink_gui.py**: the Python script. Needs Python 3.8+ and ffmpeg. Run it with `python vodshrink_gui.py`, or double-click `VODShrink.pyw` from the Source code zip.
- **build_exe.bat**: builds your own `VODShrink.exe` from the script (needs Python and internet for PyInstaller).

## What it does
- **Shrink Queue:** queue files or whole folders; x265, SVT-AV1, x264, NVENC, AMD AMF and Intel QSV encoders; audio copied untouched; chapters kept; each result checked, and originals only deleted if you ask and the checks pass.
- **Lossless Cut / Split:** cut or split with no re-encoding, with a frame-by-frame preview.
- **Subtitles:** merge many subtitle formats with no re-encoding, or burn them into the picture.
- **Logs you can work with:** every ffmpeg message is stamped with the time in the video where it happened, missing frames are located by time, and the log window can be enlarged and saved as a text file.
- Dark mode and drag and drop.

## Please note
Written with an AI assistant and only partly tested. Try a few files first and keep your originals until you have checked the results. Windows may warn about a new, unsigned program. See the README for full instructions.
