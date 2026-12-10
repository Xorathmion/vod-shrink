#!/usr/bin/env python3
"""VOD Shrink - GUI for shrinking Twitch VODs (HEVC / AV1 / H.264) and lossless cutting with a frame preview.
Needs ffmpeg.exe + ffprobe.exe next to this program or on PATH. Python 3.8+, no pip packages."""
import array, bisect, codecs, concurrent.futures, json, os, queue, re, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def hide_console():
    """Hide the black console window if this program opened it (double-click launch).
    Leaves your terminal alone if you started the script from one."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        hwnd = k.GetConsoleWindow()
        if not hwnd:
            return
        pids = (ctypes.c_uint * 8)()
        if k.GetConsoleProcessList(pids, 8) <= 2:      # only python (+ py launcher) uses it
            ctypes.windll.user32.ShowWindow(hwnd, 0)   # SW_HIDE
    except Exception:
        pass


hide_console()
VIDEO_EXT = {".mp4", ".mkv", ".flv", ".ts", ".mov", ".m4v", ".avi"}
MP4_AUDIO = {"aac", "mp3", "ac3", "eac3", "alac"}
PRESETS = {  # label -> (encoder key, (max quality, balanced, smaller))
    "x265 (CPU, smallest HEVC files)": ("x265", (20, 23, 26)),
    "SVT-AV1 (CPU, smaller than x265)": ("svtav1", (26, 30, 34)),
    "x264 (CPU, most compatible)": ("x264", (18, 21, 24)),
    "NVENC HEVC (NVIDIA GPU, fast)": ("nvenc", (22, 25, 28)),
    "NVENC AV1 (NVIDIA RTX 40/50, fast)": ("nvenc_av1", (26, 30, 34)),
    "AMD AMF HEVC (Radeon GPU, fast)": ("amf", (21, 24, 27)),
    "AMD AMF AV1 (Radeon RX 7000+, fast)": ("amf_av1", (95, 110, 130)),
    "Intel QSV HEVC (Intel GPU, fast)": ("qsv", (21, 24, 27)),
    "Intel QSV AV1 (Arc / Core Ultra, fast)": ("qsv_av1", (24, 28, 32)),
}
SUFFIXES = tuple("_" + v[0] for v in PRESETS.values()) + ("_CHECK-ME",)   # endings of our own outputs
SPEEDS = ["Fast", "Balanced (recommended)", "Smallest (slowest)"]
SPEED_VALUES = {   # encoder key -> its own preset names for Fast / Balanced / Smallest
    "x265": ("medium", "slow", "slower"), "x264": ("medium", "slow", "veryslow"),
    "svtav1": ("8", "6", "4"),
    "nvenc": ("p4", "p6", "p7"), "nvenc_av1": ("p4", "p6", "p7"),
    "amf": ("speed", "balanced", "quality"), "amf_av1": ("speed", "balanced", "quality"),
    "qsv": ("medium", "slow", "veryslow"), "qsv_av1": ("medium", "slow", "veryslow"),
}
HW_NOTE = " GPU encoders are much faster but make files ~10-30% bigger than CPU encoders at the same quality."
ENC_NOTES = {
    "x265": "HEVC on the CPU: big savings and plays on almost everything from the last ~8 years. "
            "Best all-round choice for a long-term archive.",
    "svtav1": "AV1 on the CPU: usually the smallest files. Plays in VLC/mpv/browsers; Windows' own player needs "
              "the free 'AV1 Video Extension' from the Microsoft Store. Old TVs/phones may not play it.",
    "x264": "H.264 on the CPU: plays absolutely everywhere, but the biggest files here. (10-bit is ignored.)",
    "nvenc": "HEVC on an NVIDIA GPU." + HW_NOTE,
    "nvenc_av1": "AV1 on an RTX 40/50 GPU. Same playback notes as SVT-AV1." + HW_NOTE,
    "amf": "HEVC on an AMD Radeon GPU (RX 400 series and newer)." + HW_NOTE +
           " Test one VOD first; AMD's rate control is less efficient than NVIDIA's.",
    "amf_av1": "AV1 on a Radeon RX 7000 series or newer. Same playback notes as SVT-AV1." + HW_NOTE +
               " Quality numbers are on a 0-255 scale here.",
    "qsv": "HEVC on Intel graphics (QuickSync)." + HW_NOTE,
    "qsv_av1": "AV1 on Intel Arc or Core Ultra graphics. Same playback notes as SVT-AV1." + HW_NOTE,
}
LEVELS = ["Max quality", "Balanced (recommended)", "Smaller files"]
PREVIEW_W, PREVIEW_H, PLAY_FPS = 560, 315, 12


def find_tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    for d in (here, Path(getattr(sys, "_MEIPASS", here))):      # next to the program, or bundled inside it
        if (d / exe).exists():
            return str(d / exe)
    return shutil.which(name)


FFMPEG, FFPROBE = find_tool("ffmpeg"), find_tool("ffprobe")


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format",
                        "-show_streams", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "unreadable file")
    return json.loads(r.stdout)


def dur_of(info):
    return float(info["format"].get("duration") or 0)


def count_video_frames(path):
    """Number of video packets (= frames) in the first video stream, straight from the file's index."""
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                        "stream=nb_read_packets", "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN)
    txt = r.stdout.strip().split()
    if r.returncode or not txt or not txt[0].isdigit():
        raise RuntimeError(r.stderr.strip()[:100] or "couldn't count frames")
    return int(txt[0])


FRAME_SLACK = 10     # a few frames off is kept-and-flagged; more than this is treated as damage


def frame_check(src_n, out_n):
    """-> (problem or None, note or None). Passthrough timing means the counts should match exactly."""
    if src_n == out_n:
        return None, None
    diff = out_n - src_n
    msg = f"frame count differs: source {src_n:,}, output {out_n:,} ({diff:+,})"
    return (None, msg) if abs(diff) <= FRAME_SLACK else (msg, None)


def fmt(s):
    s = max(0, int(s))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def parse_t(t):
    parts = [float(x) for x in t.strip().split(":")] if t.strip() else []
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def gb(n):
    return f"{n / 1e9:.2f} GB"


def fmt_ms(s):
    ms = int(round(max(0.0, s) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


# ---------- verification: what counts as real damage ----------
# Anything not matching these is only a warning (e.g. "Referenced QT chapter track not found" is a metadata
# note about chapters, not about the picture or sound). Warnings are logged but never discard a file.
FATAL_PATTERNS = ("invalid data found", "invalid nal", "error splitting", "error while decoding",
                  "error submitting packet", "corrupt", "missing reference picture", "non-existing pps",
                  "decode_slice_header", "moov atom not found", "error opening input", "concealing",
                  "truncated", "invalid frame", "no frame!", "mmco", "illegal")
CHECK_SUFFIX = "_CHECK-ME"


def classify_verify(lines):
    """Split ffmpeg's decode output into (real_damage, harmless_warnings)."""
    bad, warn = [], []
    for ln in lines:
        low = ln.lower()
        (bad if any(p in low for p in FATAL_PATTERNS) else warn).append(ln)
    return bad, warn


# Notes seen on real Twitch VODs that say nothing about picture or sound damage. They do not block deleting the
# original. Any OTHER warning still keeps the original (and a real-damage match keeps the new file as CHECK-ME).
HARMLESS_PATTERNS = ("non monotonically increasing dts", "non-monotonic", "referenced qt chapter track",
                     "last message repeated")


def unknown_warnings(warns):
    return [w for w in warns if not any(p in w.lower() for p in HARMLESS_PATTERNS)]


def check_name(dst):
    return dst.with_name(dst.stem + CHECK_SUFFIX + dst.suffix)


# ---------- timestamped logs ----------
APP_VERSION = "0.10"
_STATS = {}


def supports_stats_period():
    """True when this ffmpeg can report progress more often than every half second (finer error timestamps)."""
    if "v" not in _STATS:
        try:
            r = subprocess.run([FFMPEG, "-hide_banner", "-h", "full"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", creationflags=NOWIN, timeout=30)
            _STATS["v"] = "-stats_period" in r.stdout
        except Exception:
            _STATS["v"] = False
    return _STATS["v"]


def tstr(t):
    return ("-" if t < 0 else "") + fmt_ms(abs(t))[:-4]


def tstr_ms(t):
    return ("-" if t < 0 else "") + fmt_ms(abs(t))


def msg_kind(line):
    low = line.lower()
    if any(p in low for p in FATAL_PATTERNS):
        return "damage?"
    if any(p in low for p in HARMLESS_PATTERNS):
        return "note"
    return "other"


def _match(S, O, off, tol, cap):
    i = j = 0
    nS, nO = len(S), len(O)
    miss, extra = [], []
    while i < nS and j < nO:
        d = O[j] - (S[i] + off)
        if d > tol:
            miss.append(i)
            i += 1
        elif d < -tol:
            extra.append(j)
            j += 1
        else:
            i += 1
            j += 1
        if len(miss) + len(extra) > cap:
            return miss, extra, True
    miss.extend(range(i, nS))
    extra.extend(range(j, nO))
    return miss, extra, len(miss) + len(extra) > cap


def _runs(idx):
    runs = []
    for k in idx:
        if runs and k == runs[-1][1] + 1:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    return runs


def locate_frame_differences(S, O, limit=300):
    """Line up the source's frame times (S) with the output's (O). -> (one-line summary, report lines).
    Every source frame with no partner in the output is reported with its time in the video."""
    nS, nO = len(S), len(O)
    if not nS or not nO:
        return "couldn't compare the frame times", []
    gaps = sorted(S[k + 1] - S[k] for k in range(0, nS - 1, max(1, nS // 20000)) if S[k + 1] > S[k])
    med = gaps[len(gaps) // 2] if gaps else 1 / 60
    tol = min(0.004, med * 0.25)
    cap = max(2000, nS // 100)
    best = None
    cands = [O[0] - S[0], O[0] - S[1] if nS > 1 else None, O[1] - S[0] if nO > 1 else None]
    if S[0] < 0 and cands[1] is not None:            # frames before time zero are hidden pre-roll: line up without them
        cands[0], cands[1] = cands[1], cands[0]
    for off in dict.fromkeys(cands):
        if off is None:
            continue
        miss, extra, aborted = _match(S, O, off, tol, cap)
        if best is None or len(miss) + len(extra) < len(best[0]) + len(best[1]):
            best = (miss, extra, off)
        if not aborted:
            break
    miss, extra, off = best
    if len(miss) + len(extra) > cap:
        return (f"couldn't line the two files up frame by frame (source {nS:,} frames, output {nO:,}); "
                f"the timing differs too much to list"), []
    if not miss and not extra:
        return "every source frame has a partner in the output", []
    med_ms = med * 1000
    rep = ["", "== Frame differences (source vs output) ==",
           f"Source {nS:,} frames, output {nO:,} frames ({nO - nS:+,}). Typical frame spacing {med_ms:.1f} ms.",
           "'timestamp collision' = the original itself has two frames at the same instant, so one is not shown; "
           "nothing visible is lost.",
           "'removed' = a real frame is missing: the picture holds for the time shown instead of the typical spacing.",
           "Open the original and the new file at the same position to judge it.", ""]
    n_coll = n_rem = n_pre = 0
    worst, worst_t = 0.0, 0.0
    rows, hours = [], {}
    for a, b in _runs(miss):
        n = b - a + 1
        t = S[a]
        coll = all((k > 0 and S[k] - S[k - 1] < 0.002) or (k + 1 < nS and S[k + 1] - S[k] < 0.002)
                   for k in range(a, b + 1))
        if t < 0:
            n_pre += n
            kind = "before time zero (hidden pre-roll, never shown)"
        elif coll:
            n_coll += n
            kind = "timestamp collision"
        else:
            n_rem += n
            hold = ((S[b + 1] if b + 1 < nS else S[b]) - (S[a - 1] if a > 0 else S[a])) * 1000
            kind = f"removed, picture holds {hold:.0f} ms"
            hours[int(t // 3600)] = hours.get(int(t // 3600), 0) + 1
            if hold > worst:
                worst, worst_t = hold, t
        rows.append(f"{tstr_ms(t)}  {n} frame(s) missing: {kind}")
    if rows:
        rep.append(f"Source frames with no partner in the output ({len(rows):,} place(s)):")
        rep += ["  " + r for r in rows[:limit]]
        if len(rows) > limit:
            rep.append(f"  ... and {len(rows) - limit:,} more place(s)")
    if hours:
        rep.append("'removed' places per hour of video: " + ", ".join(f"hour {h}: {n}" for h, n in sorted(hours.items())))
    erows = [f"{tstr_ms(O[a] - off)}  {b - a + 1} extra frame(s) in the output" for a, b in _runs(extra)]
    if erows:
        rep += ["", f"Output frames with no partner in the source ({len(erows):,} place(s)):"] + \
               ["  " + r for r in erows[:limit]]
        if len(erows) > limit:
            rep.append(f"  ... and {len(erows) - limit:,} more place(s)")
    parts = [f"{len(miss):,} source frame(s) missing in {len(_runs(miss)):,} place(s)"] if miss else []
    if miss:
        detail = []
        if n_coll:
            detail.append(f"{n_coll:,} timestamp collision(s), no visible loss")
        if n_rem:
            detail.append(f"{n_rem:,} removed (longest hold {worst:.0f} ms at {tstr(worst_t)})")
        if n_pre:
            detail.append(f"{n_pre:,} before time zero")
        parts[0] += " (" + "; ".join(detail) + ")"
        parts[0] += f", first at {tstr(S[miss[0]])}"
    if extra:
        parts.append(f"{len(extra):,} extra frame(s) in the output")
    return "; ".join(parts), rep


def write_verify_log(path, head, enc, vfy, frame_lines, problems, notes=()):
    """enc / vfy: (events, overflow) or None. Events are [t_before, t_after, text] with video seconds."""
    L = [f"VOD Shrink {APP_VERSION} verify log, written {time.strftime('%Y-%m-%d %H:%M:%S')}",
         "Times are positions in the video, the same as a player shows them.", ""]
    L += [f"{k}: {v}" for k, v in head]
    L += ["", "RESULT: " + ("; ".join(problems) if problems else "no problems found")]
    if notes:
        L += ["NOTES: " + n for n in notes]
    L.append("")
    n_total = 0
    for title, data, none_text in (
            ("Messages while encoding (read the original, wrote the new file)", enc,
             "Not recorded (chunked mode encodes in separate pieces)."),
            ("Messages during deep verify (full decode of the new file)", vfy, "Deep verify was off.")):
        L.append("== " + title + " ==")
        if data is None:
            L += [none_text, ""]
            continue
        ev, over = data
        total = len(ev) + over
        n_total += total
        if not total:
            L += ["No messages.", ""]
            continue
        kinds = {}
        for e in ev:
            k = msg_kind(e[2])
            kinds[k] = kinds.get(k, 0) + 1
        L.append(f"{total:,} message(s): " + ", ".join(f"{n:,} {k}" for k, n in sorted(kinds.items())) +
                 ("  (damage? = matches a real-error pattern; note = known harmless timing/chapter note; "
                  "other = unfamiliar)"))
        if len(ev) > 20:
            hours = {}
            for e in ev:
                hours[int(max(0, e[0]) // 3600)] = hours.get(int(max(0, e[0]) // 3600), 0) + 1
            L.append("per hour of video: " + ", ".join(f"hour {h}: {n}" for h, n in sorted(hours.items())))
        for e in ev[:3000]:
            span = tstr(e[0]) if e[1] is None or e[1] - e[0] < 2 else f"{tstr(e[0])} - {tstr(e[1])}"
            L.append(f"{span:<19} [{msg_kind(e[2])}] {e[2]}")
        rest = total - min(len(ev), 3000)
        if rest > 0:
            L.append(f"... {rest:,} more message(s) not listed")
        L.append("")
    if frame_lines:
        L += frame_lines
    Path(path).write_text("\n".join(L) + "\n", encoding="utf-8")
    return n_total


# ---------- subtitles ----------
# ffmpeg itself decides what a file is: we ask it, then accept what it reports. Text-based formats can be merged
# into MP4 (converted to mov_text) or MKV; picture-based formats (PGS, VobSub) can only go into MKV, as-is.
SUB_TEXT = {"subrip", "ass", "ssa", "webvtt", "mov_text", "text", "microdvd", "subviewer", "subviewer1", "mpl2",
            "jacosub", "realtext", "sami", "stl", "pjs", "vplayer", "aqtitle", "ttml"}
SUB_PICTURE = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}
SUB_NAMES = {"subrip": "SRT", "ass": "ASS", "ssa": "SSA", "webvtt": "WebVTT", "mov_text": "MP4 text",
             "text": "Text", "microdvd": "MicroDVD", "subviewer": "SubViewer", "subviewer1": "SubViewer 1",
             "mpl2": "MPL2", "jacosub": "JACOsub", "realtext": "RealText", "sami": "SAMI", "stl": "Spruce STL",
             "pjs": "PJS", "vplayer": "VPlayer", "aqtitle": "AQTitle", "ttml": "TTML",
             "hdmv_pgs_subtitle": "PGS (picture)", "dvd_subtitle": "VobSub (picture)",
             "dvb_subtitle": "DVB (picture)", "xsub": "XSUB (picture)"}
SUB_DIALOG = ("Subtitles", "*.srt *.ass *.ssa *.vtt *.sub *.idx *.sup *.smi *.sami *.lrc *.stl *.jss *.js *.rt "
              "*.pjs *.aqt *.ttml *.dfxp *.mks")
LANGS = {"eng": "English", "spa": "Spanish", "fra": "French", "deu": "German", "ita": "Italian", "por": "Portuguese",
         "rus": "Russian", "jpn": "Japanese", "kor": "Korean", "zho": "Chinese", "nld": "Dutch", "pol": "Polish",
         "tur": "Turkish", "ara": "Arabic", "hin": "Hindi", "swe": "Swedish", "und": ""}
LANG_ALIASES = {"en": "eng", "english": "eng", "es": "spa", "spanish": "spa", "fr": "fra", "french": "fra",
                "de": "deu", "german": "deu", "it": "ita", "italian": "ita", "pt": "por", "portuguese": "por",
                "ru": "rus", "russian": "rus", "ja": "jpn", "jp": "jpn", "japanese": "jpn", "ko": "kor",
                "korean": "kor", "zh": "zho", "chinese": "zho", "nl": "nld", "dutch": "nld", "pl": "pol",
                "polish": "pol", "tr": "tur", "turkish": "tur", "ar": "ara", "arabic": "ara", "hi": "hin",
                "hindi": "hin", "sv": "swe", "swedish": "swe"}
SUB_PW, SUB_PH = 384, 216
SUB_COLORS = {"White": "&H00FFFFFF&", "Yellow": "&H0000FFFF&", "Light gray": "&H00D0D0D0&"}


def guess_lang(path):
    toks = re.split(r"[\s._\-\[\]()]+", Path(path).stem.lower())
    for t in reversed(toks):
        if t in LANG_ALIASES:
            return LANG_ALIASES[t]
        if t in LANGS and t != "und":
            return t
    return "und"


def probe_subtitle(path):
    """Ask ffmpeg what this file is. Returns (codec, 'text'|'picture'); raises ValueError with a plain message."""
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "s", "-show_entries", "stream=codec_name",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NOWIN, timeout=60)
    names = [ln.strip().strip(",") for ln in r.stdout.splitlines() if ln.strip()]
    if not names:
        raise ValueError("ffmpeg doesn't recognise this as a subtitle file")
    codec = names[0]
    if codec in SUB_TEXT:
        return codec, "text"
    if codec in SUB_PICTURE:
        return codec, "picture"
    raise ValueError(f"ffmpeg reads this as '{codec}', which this tab can't convert yet")


def normalize_text_sub(src, dst):
    """Copy a text subtitle file as clean UTF-8 (many old files are Windows-1252 or UTF-16). Returns the encoding."""
    raw = Path(src).read_bytes()
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        enc, text = "utf-16", raw.decode("utf-16")
    else:
        try:
            enc, text = "utf-8", raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                enc, text = "cp1252", raw.decode("cp1252")
            except UnicodeDecodeError:
                enc, text = "latin-1", raw.decode("latin-1")
    Path(dst).write_bytes(text.encode("utf-8"))
    return enc


def resolve_container(choice, video_path, subs):
    """-> 'mp4' or 'mkv'. Raises ValueError when the choice can't work."""
    picture = any(x["kind"] == "picture" for x in subs)
    if choice == "MP4":
        if picture:
            raise ValueError("Picture-based subtitles (PGS / VobSub) can't go into an MP4. Choose MKV or Auto.")
        return "mp4"
    if choice == "MKV" or picture:
        return "mkv"
    return "mp4" if Path(video_path).suffix.lower() in (".mp4", ".m4v", ".mov") else "mkv"


def sub_codec_for(container, x):
    if container == "mp4":
        return "mov_text"
    if x["kind"] == "picture" or x["codec"] in ("subrip", "ass", "ssa", "webvtt"):
        return "copy"
    return "srt"                          # other text formats: converted so MKV can hold them


def build_soft_cmd(video, subs, container, make_default, part):
    """Stream-copy merge: video and audio are never re-encoded. 'subs' items need path/tmp/kind/codec/lang/title."""
    cmd = ["-hide_banner", "-nostdin", "-y", "-i", str(video)]
    for x in subs:
        cmd += ["-i", str(x["tmp"])]
    cmd += ["-map", "0:v", "-map", "0:a?"]
    for i in range(len(subs)):
        cmd += ["-map", f"{i + 1}:s:0"]
    cmd += ["-map_chapters", "0", "-dn", "-c", "copy"]
    for i, x in enumerate(subs):
        cmd += [f"-c:s:{i}", sub_codec_for(container, x), f"-metadata:s:s:{i}", f"language={x['lang']}"]
        if x["title"]:
            cmd += [f"-metadata:s:s:{i}", f"title={x['title']}"]
        cmd += [f"-disposition:s:{i}", "default" if (make_default and i == 0) else "0"]
    return cmd + ["-f", "mp4" if container == "mp4" else "matroska", str(part)]


def sub_style_filter(name, x, size_pct, margin_pct, color, bold):
    """Burn-in filter for a text subtitle. Sizes are percentages of picture height (ASS script units are 288 tall)."""
    if x["codec"] in ("ass", "ssa"):
        return f"subtitles={name}"                      # the file brings its own styling
    style = (f"FontSize={size_pct * 2.88:.1f},PrimaryColour={SUB_COLORS.get(color, SUB_COLORS['White'])},"
             f"OutlineColour=&H00000000&,BorderStyle=1,Outline=1.2,Shadow=0,Bold={1 if bold else 0},"
             f"MarginV={margin_pct * 2.88:.1f},Alignment=2")
    return f"subtitles={name}:force_style='{style}'"


def audio_opts(info, copy):
    a = next((x for x in info["streams"] if x["codec_type"] == "audio"), None)
    if a is None:
        return ["-an"]
    if copy and a["codec_name"] in MP4_AUDIO:
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", "160k"]


def build_burn_cmd(video, x, info, cfg, part, size_pct, margin_pct, color, bold):
    """Hard subs: re-encodes the video with the same encoder settings as the Shrink tab."""
    head = ["-hide_banner", "-nostdin", "-y", "-i", str(video)]
    tail = (["-map", "0:a:0?", "-dn", "-sn", "-map_chapters", "0" if cfg.get("chapters", True) else "-1",
             "-fps_mode", "passthrough"] + video_args(cfg) + audio_opts(info, cfg.get("copy", True))
            + ["-f", "mp4", str(part)])
    if x["kind"] == "picture":      # PGS / VobSub: overlay the pictures (experimental, not tested here)
        return head + ["-i", str(x["tmp"]), "-filter_complex", "[0:v:0][1:s:0]overlay=eof_action=pass[v]",
                       "-map", "[v]"] + tail
    return head + ["-map", "0:v:0", "-vf", sub_style_filter(Path(x["tmp"]).name, x, size_pct, margin_pct, color, bold)] + tail


def grab_sub_frame(video, tmpdir, x, t, w, h, size_pct, margin_pct, color, bold):
    """One frame at time t WITH the first subtitle burned in, as PPM bytes (what the final video will look like)."""
    if x["kind"] == "picture":
        return None
    vf = (f"setpts=PTS+{t:.3f}/TB," + sub_style_filter(Path(x["tmp"]).name, x, size_pct, margin_pct, color, bold)
          + f",scale={w}:{h}")
    r = subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(Path(video).resolve()), "-frames:v", "1",
                        "-an", "-sn", "-vf", vf, "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                       capture_output=True, creationflags=NOWIN, timeout=180, cwd=str(tmpdir))
    if len(r.stdout) != w * h * 3:
        return None
    return b"P6 %d %d 255\n" % (w, h) + r.stdout


# ---------- settings / themes / drag & drop ----------
SETTINGS_FILE = Path(os.environ.get("APPDATA") or Path.home()) / "VODShrink" / "settings.json"
THEMES = {
    "light": dict(hint="#555555", info="#1a5fb4", log_bg="white", log_fg="black", border="#888888"),
    "dark": dict(bg="#1e1f22", panel="#26282c", fg="#e6e6e6", field="#2b2d31", btn="#3a3d42", hover="#4a4e55",
                 border="#4a4d52", accent="#3b82f6", sel="#2f5fa7", off="#777b80", hint="#9aa0a6", info="#6cb2ff",
                 bar="#22c55e", trough="#2b2d31", log_bg="#2b2d31", log_fg="#e6e6e6"),
}


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(**kw):
    try:
        d = load_settings()
        d.update(kw)
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        pass


def system_prefers_dark():
    if os.name != "nt":
        return False
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def enable_file_drop(widget, callback):
    """Let files/folders be dragged from Explorer onto a Tk widget (Windows only, no extra packages).
    callback(list_of_paths) runs on the Tk thread. Returns True if the hook was installed."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32, shell32 = ctypes.windll.user32, ctypes.windll.shell32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        setlong = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW     # 32-bit Python fallback
        setlong.restype = ctypes.c_void_p
        setlong.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.CallWindowProcW.restype = LRESULT
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM]
        user32.ChangeWindowMessageFilterEx.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.DWORD, ctypes.c_void_p]
        shell32.DragQueryFileW.restype = wintypes.UINT
        shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        shell32.DragFinish.argtypes = [ctypes.c_void_p]
        shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        WM_DROPFILES, WM_COPYGLOBALDATA, GWL_WNDPROC = 0x0233, 0x0049, -4
        hwnd = widget.winfo_id()
        old = None

        def proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                try:
                    files = []
                    for i in range(shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)):
                        n = shell32.DragQueryFileW(wp, i, None, 0)
                        buf = ctypes.create_unicode_buffer(n + 1)
                        shell32.DragQueryFileW(wp, i, buf, n + 1)
                        files.append(buf.value)
                    shell32.DragFinish(wp)
                    widget.after(10, lambda: callback(files))
                except Exception:
                    pass
                return 0
            return user32.CallWindowProcW(old, h, msg, wp, lp)

        cb = WNDPROC(proc)
        old = setlong(hwnd, GWL_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
        if not old:
            return False
        widget._drop_keep = (cb, proc)            # keep references alive or the hook crashes
        for m in (WM_DROPFILES, WM_COPYGLOBALDATA):   # also allow drops when run as administrator
            try:
                user32.ChangeWindowMessageFilterEx(hwnd, m, 1, None)
            except Exception:
                pass
        shell32.DragAcceptFiles(hwnd, True)
        return True
    except Exception:
        return False


# ---------- encoders ----------
def video_args(cfg):
    e, q = cfg["enc"], str(cfg["q"])
    sp = SPEED_VALUES[e][cfg.get("speed", 1)]
    ten = bool(cfg.get("ten")) and e != "x264"           # 10-bit: less banding in dark/gradient scenes
    cpu_pix = "yuv420p10le" if ten else "yuv420p"
    hw_pix = "p010le" if ten else "nv12"
    if e == "x265":
        return ["-c:v", "libx265", "-preset", sp, "-crf", q, "-pix_fmt", cpu_pix,
                "-tag:v", "hvc1", "-x265-params", "log-level=error"]
    if e == "svtav1":     # -g 240 keeps keyframes frequent so lossless cuts land close to where you ask
        return ["-c:v", "libsvtav1", "-preset", sp, "-crf", q, "-g", "240", "-pix_fmt", cpu_pix]
    if e in ("nvenc", "nvenc_av1"):
        a = ["-c:v", "hevc_nvenc" if e == "nvenc" else "av1_nvenc", "-preset", sp, "-tune", "hq", "-rc", "vbr",
             "-cq", q, "-b:v", "0", "-multipass", "fullres", "-spatial-aq", "1", "-g", "240",
             "-pix_fmt", "p010le" if ten else "yuv420p"]
        return a + (["-tag:v", "hvc1"] if e == "nvenc" else [])
    if e in ("amf", "amf_av1"):
        a = ["-c:v", "hevc_amf" if e == "amf" else "av1_amf", "-quality", sp, "-rc", "cqp",
             "-qp_i", q, "-qp_p", q, "-g", "240", "-pix_fmt", hw_pix]
        return a + (["-tag:v", "hvc1"] if e == "amf" else [])
    if e in ("qsv", "qsv_av1"):
        a = ["-c:v", "hevc_qsv" if e == "qsv" else "av1_qsv", "-preset", sp, "-global_quality", q,
             "-g", "240", "-pix_fmt", hw_pix]
        return a + (["-tag:v", "hvc1"] if e == "qsv" else [])
    return ["-c:v", "libx264", "-preset", sp, "-crf", q, "-pix_fmt", "yuv420p"]


def encoder_works(key, q):
    """Try a half-second test encode. Returns (ok, reason)."""
    cmd = [FFMPEG, "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=0.4"] \
        + video_args({"enc": key, "q": q}) + ["-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NOWIN, timeout=90)
    except Exception as e:
        return False, str(e)
    if r.returncode:
        noise = ("Nothing was written", "Error while filtering", "Error while opening encoder",
                 "Conversion failed", "Svt[")
        lines = [re.sub(r"^\[[^\]]*\]\s*", "", ln.strip()) for ln in r.stderr.splitlines() if ln.strip()]
        useful = [ln for ln in lines if not any(n in ln for n in noise)]
        return False, (useful or lines or ["encoder failed"])[0][:120]
    return True, ""


# ---------- preview / keyframes ----------
def video_stream(info):
    return next((s for s in info["streams"] if s["codec_type"] == "video"), None)


def fps_of(vs):
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            n, d = vs.get(key, "0/0").split("/")
            v = float(n) / float(d)
            if v > 0:
                return v
        except Exception:
            pass
    return 30.0


def fit_size(w, h, bw=PREVIEW_W, bh=PREVIEW_H):
    sc = min(bw / w, bh / h)
    return max(2, int(w * sc) // 2 * 2), max(2, int(h * sc) // 2 * 2)


def grab_frame(path, t, w, h):
    """Exact frame at time t as PPM bytes (Tk reads PPM natively), or None."""
    r = subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                        "-an", "-sn", "-vf", f"scale={w}:{h}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                       capture_output=True, creationflags=NOWIN, timeout=90)
    if len(r.stdout) != w * h * 3:
        return None
    return b"P6 %d %d 255\n" % (w, h) + r.stdout


def keyframes_near(path, t, back, fwd, off=0.0):
    """Keyframe times (seconds, same clock as -ss) between t-back and t+fwd."""
    a = max(0.0, t + off - back)
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-read_intervals",
                        f"{a:.3f}%{t + off + fwd:.3f}", "-show_entries", "packet=pts_time,flags",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN, timeout=120)
    out = set()
    for line in r.stdout.splitlines():
        parts = line.strip().split(",")
        if len(parts) >= 2 and "K" in parts[1]:
            try:
                out.add(round(float(parts[0]) - off, 4))
            except ValueError:
                pass
    return sorted(out)


def keyframe_before(path, t, off=0.0):
    """Last keyframe at or before t: where a stream-copy cut really begins."""
    for back in (60, 300, 1800):
        ks = [k for k in keyframes_near(path, t, back, 1, off) if k <= t + 0.001]
        if ks:
            return ks[-1]
    return 0.0


def keyframe_prev(path, t, off=0.0):
    for back in (60, 300, 1800):
        ks = [k for k in keyframes_near(path, t, back, 1, off) if k < t - 0.001]
        if ks:
            return ks[-1]
    return None


def keyframe_next(path, t, off=0.0):
    for fwd in (60, 300, 1800):
        ks = [k for k in keyframes_near(path, t, 1, fwd, off) if k > t + 0.001]
        if ks:
            return ks[0]
    return None


PROGRESS_KEYS = {"frame", "fps", "bitrate", "total_size", "out_time_us", "out_time_ms", "out_time",
                 "dup_frames", "drop_frames", "speed", "progress", "stream_0_0_q", "stream_0_1_q"}


class Engine:
    """Runs ffmpeg with progress callbacks; supports cancel."""
    ERR_CAP, EVENT_CAP = 200000, 20000

    def __init__(self):
        self.cancel = False
        self.proc = None
        self.errs = []
        self.events, self.ev_over = [], 0        # [video time before, video time after, message]

    def run(self, cmd, total, on_prog, cwd=None, loglevel="error", fine=False):
        """loglevel 'repeat+error' keeps every repeat of a message (so each gets its own time); fine=True asks
        ffmpeg for progress several times a second, which narrows down when each message happened."""
        tail = ["-progress", "pipe:1", "-nostats", "-v", loglevel]
        if fine and supports_stats_period():
            tail += ["-stats_period", "0.1"]
        self.proc = subprocess.Popen(
            [FFMPEG] + cmd + tail,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", creationflags=NOWIN, cwd=cwd)
        start, speed, errs = time.time(), "", []
        self.events, self.ev_over = [], 0
        cur, pend = 0.0, []
        for line in self.proc.stdout:
            line = line.strip()
            if line.startswith("out_time_us="):
                try:
                    sec = int(line.split("=")[1]) / 1e6
                except ValueError:
                    continue
                cur = sec
                for ev in pend:
                    ev[1] = sec
                pend = []
                frac = min(1.0, sec / total) if total else 0
                el = time.time() - start
                on_prog(frac, el / frac * (1 - frac) if frac > 0.002 else 0, speed)
            elif line.startswith("speed="):
                speed = line.split("=")[1]
            elif line and not line.startswith(("Svt[info]", "Svt[warn]")) \
                    and line.split("=")[0] not in PROGRESS_KEYS:
                if len(errs) < self.ERR_CAP:
                    errs.append(line)
                if len(self.events) < self.EVENT_CAP:
                    ev = [cur, None, line]
                    self.events.append(ev)
                    pend.append(ev)
                else:
                    self.ev_over += 1
        self.proc.wait()
        self.errs = errs
        if self.cancel:
            raise InterruptedError
        if self.proc.returncode:
            raise RuntimeError(" | ".join(errs[-4:]) or "ffmpeg failed")

    def stop(self):
        self.cancel = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


# ---------- chunked encoding (optional) ----------
# The video is split by TIME into pieces. Each piece is encoded on its own (several at once), checked, and kept on
# disk as it finishes, so a stopped run resumes where it left off and a bad piece is redone alone. The pieces keep
# the ORIGINAL timestamps (shifted by one fixed pad), are joined byte-for-byte, and the audio is taken from the
# original file in one piece, so audio is never cut and can't glitch at a join.
CHUNK_ENCODERS = {"x265", "x264", "nvenc", "amf", "qsv"}      # H.264 / HEVC only (MPEG-TS can't hold AV1 well)
CHUNK_PAD = 1.0                                               # seconds added to every piece, removed when joined
CHUNK_EXT = ".vchunk"                                         # not a video extension, so folder scans ignore it
CHUNK_TOL_MS = 2.0                                            # allowed difference between source and output frame times


def video_pts(path, cancel=lambda: False):
    """Sorted presentation times (seconds) of every video frame, read from the file's packet index."""
    p = subprocess.Popen([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                          "-of", "csv=p=0", str(path)], stdout=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", creationflags=NOWIN)
    a = array.array("d")
    for line in p.stdout:
        line = line.strip().strip(",")
        if line and line != "N/A":
            try:
                a.append(float(line))
            except ValueError:
                pass
        if cancel():
            p.kill()
            raise InterruptedError
    p.wait()
    if p.returncode or not a:
        raise RuntimeError("couldn't read the video's frame times")
    return array.array("d", sorted(a))


def plan_chunks(S, L):
    """Split frame times S into pieces of about L seconds. Boundaries sit halfway between two frames so a frame
    can never land in two pieces. -> list of dicts: i, bs/be (keep frames with bs <= time < be), lo, hi, first."""
    S0, span = S[0], S[-1] - S[0]
    n = max(1, int(span // L) + (1 if span % L > L * 0.25 else 0))
    los = [0]
    for i in range(1, n):
        lo = bisect.bisect_left(S, S0 + i * L)
        while 0 < lo < len(S) and S[lo] <= S[lo - 1]:
            lo += 1
        if lo >= len(S) or lo <= los[-1]:
            break
        los.append(lo)
    his = los[1:] + [len(S)]
    out = []
    for i, (lo, hi) in enumerate(zip(los, his)):
        bs = S[0] - 0.01 if lo == 0 else (S[lo - 1] + S[lo]) / 2
        be = S[-1] + 1.0 if hi == len(S) else (S[hi - 1] + S[hi]) / 2
        out.append(dict(i=i, bs=bs, be=be, lo=lo, hi=hi,
                        first=S[lo], frames=hi - lo, dur=(S[hi - 1] - S[lo]) + (S[hi - 1] - S[max(lo, hi - 2)] or 0.0167)))
    return out


def chunk_signature(src, cfg, L):
    st = Path(src).stat()
    return [Path(src).name, st.st_size, int(st.st_mtime), cfg["enc"], cfg["q"], cfg["speed"], bool(cfg["ten"]), L]


def audit_timestamps(S, out_path, cancel=lambda: False):
    """Compare every output frame time with the source's. -> (problem text or None, max deviation in ms)."""
    O = video_pts(out_path, cancel)
    if len(O) != len(S):
        return f"frame count differs after joining: source {len(S):,}, output {len(O):,}", 0.0
    worst, at = 0.0, 0
    for k in range(len(S)):
        d = abs(S[k] - O[k])
        if d > worst:
            worst, at = d, k
    ms = worst * 1000
    if ms > CHUNK_TOL_MS:
        return f"frame times drift by up to {ms:.1f} ms (around {fmt(S[at])}) after joining", ms
    return None, ms


def encode_chunked(src, info, cfg, part, work_dir, eng, log, prog):
    """Encode `src` into `part` (an MP4) in pieces. Returns a list of problems (empty = clean).
    Raises InterruptedError when stopped (finished pieces are kept) and RuntimeError when a piece keeps failing."""
    src, part, work_dir = Path(src).resolve(), Path(part), Path(work_dir)
    L = float(cfg.get("chunk_sec") or cfg.get("chunk_min", 60) * 60)
    par = max(1, int(cfg.get("chunk_par", 2)))
    dur = dur_of(info)
    cancel = lambda: eng.cancel
    log(f"Chunked mode: reading frame times of {src.name} ...")
    S = video_pts(src, cancel)
    plan = plan_chunks(S, L)
    n = len(plan)
    sig = chunk_signature(src, cfg, L)
    work_dir.mkdir(parents=True, exist_ok=True)
    man_path = work_dir / "plan.json"
    done = {}
    try:
        man = json.loads(man_path.read_text(encoding="utf-8"))
        if man.get("sig") == sig and man.get("n") == n:
            done = {int(k): v for k, v in man.get("done", {}).items()}
        else:
            log("Chunked mode: settings or source changed since the last run, starting the pieces over.")
            for f in work_dir.glob("*" + CHUNK_EXT + "*"):
                f.unlink(missing_ok=True)
    except Exception:
        pass
    done = {i: sz for i, sz in done.items() if (work_dir / f"c{i:03d}{CHUNK_EXT}").exists()
            and (work_dir / f"c{i:03d}{CHUNK_EXT}").stat().st_size == sz}
    lock = threading.Lock()

    def save_manifest():
        tmp = man_path.with_name("plan.json.tmp")
        tmp.write_text(json.dumps(dict(sig=sig, n=n, done={str(k): v for k, v in done.items()})), encoding="utf-8")
        tmp.replace(man_path)
    save_manifest()
    total_d = sum(c["dur"] for c in plan) or 1.0
    frac = {c["i"]: (1.0 if c["i"] in done else 0.0) for c in plan}
    f0 = sum(frac[c["i"]] * c["dur"] for c in plan) / total_d
    t_start = time.time()
    engs, state = [], dict(failed=None, running=True)
    if done:
        log(f"Chunked mode: resuming, {len(done)} of {n} pieces already finished.")
    log(f"Chunked mode: {n} piece(s) of about {fmt(L)}, {par} at a time.")

    def report(extra_bytes=0):
        with lock:
            f = sum(frac[c["i"]] * c["dur"] for c in plan) / total_d
            el = max(0.001, time.time() - t_start)
            fs = f - f0
            eta = el * (1 - f) / fs if fs > 0.002 else 0
            sp = f"{fs * dur / el:.2f}x" if fs > 0 else ""
            cur = sum(p.stat().st_size for p in work_dir.glob("*" + CHUNK_EXT + "*") if p.exists())
        prog(min(0.95, f * 0.95), eta, sp, cur)

    def watcher():
        while state["running"]:
            if eng.cancel:
                for e in list(engs):
                    e.stop()
            time.sleep(0.25)
    threading.Thread(target=watcher, daemon=True).start()

    def do_chunk(c):
        i = c["i"]
        if i in done:
            return
        out, tmp = work_dir / f"c{i:03d}{CHUNK_EXT}", work_dir / f"c{i:03d}{CHUNK_EXT}.part"
        adj, last = 0.0, ""
        for attempt in range(1, 4):
            if eng.cancel or state["failed"]:
                return
            e = Engine()
            engs.append(e)
            try:
                # -copyts keeps the original frame times; -ss only jumps near the piece and trim keeps the exact frames
                cmd = ["-hide_banner", "-nostdin", "-y", "-copyts"] \
                      + (["-ss", f"{max(0.0, c['bs'] - 0.5):.6f}"] if c["lo"] > 0 else []) \
                      + ["-i", str(src), "-map", "0:v:0", "-an", "-sn", "-dn", "-map_chapters", "-1",
                         "-vf", f"trim=start={c['bs']:.6f}:end={c['be']:.6f}", "-fps_mode", "passthrough"]
                va = video_args(cfg)
                while "-tag:v" in va:
                    k = va.index("-tag:v")
                    del va[k:k + 2]
                cmd += va + ["-output_ts_offset", f"{CHUNK_PAD + adj:.6f}", "-f", "mpegts",
                             "-mpegts_copyts", "1", "-muxdelay", "0", "-muxpreload", "0", str(tmp)]

                def cb(fr, et, sp, i=i):
                    frac[i] = fr * 0.97
                    report()
                e.run(cmd, c["dur"], cb)
                got = video_pts(tmp)
                if len(got) != c["frames"]:
                    raise ValueError(f"piece {i + 1} has {len(got):,} frames, expected {c['frames']:,}")
                delta = (c["first"] + CHUNK_PAD) - got[0]
                if abs(delta) > 0.0005:
                    adj += delta
                    raise ValueError(f"piece {i + 1} timestamps were off by {delta * 1000:.1f} ms (corrected, retrying)")
                if cfg.get("deep"):
                    e2 = Engine()
                    engs.append(e2)
                    e2.run(["-hide_banner", "-nostdin", "-f", "mpegts", "-i", str(tmp), "-map", "0:v:0", "-f", "null", "-"],
                           c["dur"], lambda *a: None)
                    bad, _ = classify_verify(e2.errs)
                    if bad:
                        raise ValueError(f"piece {i + 1} has decode errors: {bad[0][:80]}")
                tmp.replace(out)
                with lock:
                    done[i] = out.stat().st_size
                    frac[i] = 1.0
                    save_manifest()
                log(f"Chunked mode: piece {i + 1} of {n} finished and checked ({len(done)} of {n} done).")
                report()
                return
            except InterruptedError:
                tmp.unlink(missing_ok=True)
                return
            except Exception as ex:
                last = str(ex)[:160]
                tmp.unlink(missing_ok=True)
                frac[i] = 0.0
                log(f"Chunked mode: piece {i + 1} failed attempt {attempt} of 3: {last}")
        state["failed"] = f"piece {i + 1} of {n} failed 3 times: {last}"

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=par) as ex:
            list(ex.map(do_chunk, plan))
    finally:
        state["running"] = False
    if eng.cancel:
        raise InterruptedError("stopped")
    if state["failed"]:
        raise RuntimeError(state["failed"])
    # ---- join: pieces are concatenated byte-for-byte; audio, metadata and chapters come from the original ----
    log("Chunked mode: joining the pieces and adding the original audio ...")
    names = [f"c{c['i']:03d}{CHUNK_EXT}" for c in plan]
    va = video_args(cfg)
    tag = ["-tag:v", "hvc1"] if "hvc1" in va else []
    cmd = ["-hide_banner", "-nostdin", "-y", "-copyts", "-itsoffset", f"{-CHUNK_PAD:.3f}", "-f", "mpegts",
           "-i", "concat:" + "|".join(names), "-copyts", "-i", str(src), "-map", "0:v:0", "-map", "1:a:0?",
           "-map_metadata", "1", "-map_chapters", "1" if cfg.get("chapters", True) else "-1", "-dn", "-sn",
           "-c:v", "copy"] + tag + audio_opts(info, cfg.get("copy", True)) + ["-f", "mp4", str(part)]
    eng.run(cmd, dur, lambda f, e, sp: prog(0.95 + f * 0.04, 0, sp, None), cwd=str(work_dir))
    problems = []
    log("Chunked mode: checking that every frame sits at its original time ...")
    prob, ms = audit_timestamps(S, part, cancel)
    if prob:
        problems.append(prob)
    else:
        log(f"Chunked mode: timing check passed (largest difference {ms:.2f} ms over {len(S):,} frames).")
    if not problems:
        shutil.rmtree(work_dir, ignore_errors=True)
    else:
        log(f"Chunked mode: pieces kept for inspection in {work_dir}")
    return problems


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("VOD Shrink")
        self.geometry("1000x900")
        self.minsize(900, 700)
        self.q = queue.Queue()
        self.jobs = {}          # tree iid -> dict(src, base)
        self.len_pool = None    # background workers that read each file's length when it is added
        self.eng = None
        self.busy = False
        # preview player state
        self.pv = None                     # loaded video: path, dur, fps, off, w, h, t
        self.view_gen = 0                  # bumps on every seek/play/stop so stale frames are dropped
        self.fq = queue.Queue(maxsize=4)   # decoded preview frames: (gen, time, ppm bytes)
        self.play_proc = None
        self.pending = None
        self.pend_lock = threading.Lock()
        self.pend_busy = False
        self._scale_lock = False
        self._img = None
        self.est_text, self.est_all = "", ""     # live size-estimate text for the progress labels
        self.sub_rows = {}                 # Subtitles tab: tree iid -> dict(path, codec, kind, lang, title)
        self.sub_order = []                # iids in the order they will become tracks
        self.sty = ttk.Style()
        self.base_theme = self.sty.theme_use()
        self.base_bg = self.cget("bg")
        saved = load_settings()
        self.dark = tk.BooleanVar(value=saved["dark"] if "dark" in saved else system_prefers_dark())
        self.build()
        self.apply_theme(save=False)
        self.worker = None
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.poll)
        self.after(40, self.pump_frames)
        self.after(300, self.setup_drop)
        if not (FFMPEG and FFPROBE):
            messagebox.showerror("ffmpeg missing", "Put ffmpeg.exe and ffprobe.exe in the same folder "
                                 "as this program (or add them to PATH), then restart.")
        else:
            threading.Thread(target=self.detect_encoders, daemon=True).start()

    def detect_encoders(self):
        good, bad = [], []
        for label, (key, qs) in PRESETS.items():
            ok, why = encoder_works(key, qs[1])
            (good if ok else bad).append((label, why))
        self.q.put(("encs", [g[0] for g in good], bad))

    def on_close(self):
        self.stop_play()
        if self.busy:
            if not messagebox.askyesno(
                    "Quit while working?",
                    "A job is still running.\n\nQuitting will STOP it and discard the file in progress "
                    "(originals are untouched; finished files are kept).\n\nQuit anyway?"):
                return
            if self.eng:
                self.eng.stop()
            if self.worker:
                self.worker.join(timeout=8)      # let it remove the partial file
        self.destroy()

    # ---------- look & feel ----------
    def apply_theme(self, save=True):
        dark = bool(self.dark.get())
        c, st = THEMES["dark" if dark else "light"], self.sty
        if dark:
            st.theme_use("clam")
            st.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["field"],
                         bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["trough"],
                         focuscolor=c["accent"], insertcolor=c["fg"], selectbackground=c["sel"],
                         selectforeground=c["fg"])
            st.configure("TButton", background=c["btn"], foreground=c["fg"], bordercolor=c["border"], padding=3)
            st.map("TButton", background=[("active", c["hover"]), ("disabled", c["bg"])],
                   foreground=[("disabled", c["off"])])
            for w in ("TCheckbutton", "TRadiobutton"):
                st.configure(w, background=c["bg"], foreground=c["fg"], indicatorcolor=c["field"])
                st.map(w, background=[("active", c["bg"])], foreground=[("disabled", c["off"])],
                       indicatorcolor=[("selected", c["accent"]), ("pressed", c["accent"])])
            st.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"], insertcolor=c["fg"])
            st.configure("TSpinbox", fieldbackground=c["field"], foreground=c["fg"], background=c["btn"],
                         arrowcolor=c["fg"], insertcolor=c["fg"])
            st.configure("TCombobox", fieldbackground=c["field"], background=c["btn"], foreground=c["fg"],
                         arrowcolor=c["fg"], selectbackground=c["field"], selectforeground=c["fg"])
            st.map("TCombobox", fieldbackground=[("readonly", c["field"])], foreground=[("readonly", c["fg"])],
                   selectbackground=[("readonly", c["field"])], selectforeground=[("readonly", c["fg"])])
            st.configure("TNotebook", background=c["bg"], bordercolor=c["border"])
            st.configure("TNotebook.Tab", background=c["btn"], foreground=c["fg"], padding=(10, 4))
            st.map("TNotebook.Tab", background=[("selected", c["panel"])], foreground=[("selected", c["fg"])])
            st.configure("Treeview", background=c["field"], fieldbackground=c["field"], foreground=c["fg"])
            st.map("Treeview", background=[("selected", c["sel"])], foreground=[("selected", c["fg"])])
            st.configure("Treeview.Heading", background=c["btn"], foreground=c["fg"], relief="flat")
            st.map("Treeview.Heading", background=[("active", c["hover"])])
            st.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
            st.configure("TLabelframe.Label", background=c["bg"], foreground=c["fg"])
            st.configure("Vertical.TScrollbar", background=c["btn"], troughcolor=c["trough"],
                         bordercolor=c["border"], arrowcolor=c["fg"])
            st.configure("TProgressbar", background=c["bar"], troughcolor=c["trough"], bordercolor=c["border"],
                         lightcolor=c["bar"], darkcolor=c["bar"])
            st.configure("TScale", background=c["btn"], troughcolor=c["trough"])
        else:
            st.theme_use(self.base_theme)
        st.configure("Hint.TLabel", foreground=c["hint"])
        st.configure("Info.TLabel", foreground=c["info"])
        # plain-Tk widgets and popups don't follow ttk styles
        self.configure(bg=c["bg"] if dark else self.base_bg)
        self.log.config(bg=c["log_bg"], fg=c["log_fg"], insertbackground=c["log_fg"])
        self.pane.config(bg=c["border"] if dark else self.base_bg)
        self.canvas.config(highlightbackground=c["border"])
        lb_bg, lb_fg, lb_sel = (c["field"], c["fg"], c["sel"]) if dark else ("white", "black", "#0078d7")
        for opt, val in (("background", lb_bg), ("foreground", lb_fg), ("selectBackground", lb_sel),
                         ("selectForeground", "white" if not dark else lb_fg)):
            self.option_add(f"*TCombobox*Listbox.{opt}", val)
        for cb in (self.enc_box, self.lvl_box, self.speed_box):      # popups that already exist
            try:
                pop = f"{cb}.popdown.f.l"
                if self.tk.call("winfo", "exists", pop):
                    self.tk.call(pop, "configure", "-background", lb_bg, "-foreground", lb_fg,
                                 "-selectbackground", lb_sel, "-selectforeground", "white" if not dark else lb_fg)
            except Exception:
                pass
        self.dark_titlebar(dark)
        if save:
            save_settings(dark=dark)

    def dark_titlebar(self, dark):
        if os.name != "nt":
            return
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            val = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):                 # 20 = Windows 10 20H1+/11, 19 = older builds
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    # ---------- drag & drop ----------
    def setup_drop(self):
        ok = enable_file_drop(self.tree, self.add_dropped)
        enable_file_drop(self.t1, self.add_dropped)
        enable_file_drop(self.canvas, self.drop_cut)
        enable_file_drop(self.t2, self.drop_cut)
        enable_file_drop(self.t3, self.drop_subs)
        enable_file_drop(self.t4, self.drop_sample)
        enable_file_drop(self.tree_s, self.drop_subs)
        if os.name == "nt" and not ok:
            self.say("Drag & drop isn't available on this system. Use the Add buttons instead.")

    def add_dropped(self, paths):
        added = skipped = 0
        for raw in paths:
            p = Path(raw)
            if p.is_dir():
                added += self.add_dir(p)
            elif p.is_file() and p.suffix.lower() in VIDEO_EXT:
                added += 1 if self.add_path(p, p.parent) else 0
            else:
                skipped += 1
        self.say(f"Dropped: added {added} video file(s) to the queue" +
                 (f", ignored {skipped} that aren't videos" if skipped else ""))

    def drop_cut(self, paths):
        vids = [Path(p) for p in paths if Path(p).is_file() and Path(p).suffix.lower() in VIDEO_EXT]
        if not vids:
            return messagebox.showinfo("Preview", "Drop a video file (mp4, mkv, ts, flv, mov...) here.")
        self.c_in.set(str(vids[0]))
        self.load_cut_file(str(vids[0]))

    # ---------- UI ----------
    def build(self):
        top = ttk.Frame(self)
        top.pack(fill="x", padx=10, pady=(6, 0))
        ttk.Checkbutton(top, text="☾ Dark mode", variable=self.dark, command=self.apply_theme).pack(side="right")
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.t1, self.t2, self.t3, self.t4 = ttk.Frame(nb), ttk.Frame(nb), ttk.Frame(nb), ttk.Frame(nb)
        nb.add(self.t1, text="  Shrink Queue  ")
        nb.add(self.t4, text="  Sample Test  ")
        nb.add(self.t2, text="  Lossless Cut / Split  ")
        nb.add(self.t3, text="  Subtitles  ")
        self.build_shrink(self.t1)
        self.build_cut(self.t2)
        self.build_subs(self.t3)
        self.build_sample(self.t4)
        ttk.Label(self, text="Tip: originals are never touched unless 'Delete original' is ticked, "
                  "and only after the new file is verified.").pack(pady=(0, 6))

    def build_shrink(self, host):
        # everything above the log sits in the top pane; the bar between the panes can be dragged with the mouse
        self.pane = tk.PanedWindow(host, orient="vertical", sashwidth=9, sashrelief="raised", bd=0,
                                   opaqueresize=True)
        self.pane.pack(fill="both", expand=True)
        p = ttk.Frame(self.pane)
        self.pane.add(p, stretch="always", minsize=430)
        bar = ttk.Frame(p)
        bar.pack(side="top", fill="x", pady=6)
        self.sub = tk.BooleanVar(value=True)
        for txt, cmd in (("+ Add VOD files", self.add_files), ("+ Add folder", self.add_folder),
                         ("Remove selected", self.remove_sel), ("Clear all", self.clear)):
            ttk.Button(bar, text=txt, command=cmd).pack(side="left", padx=3)
        ttk.Checkbutton(bar, text="Include subfolders", variable=self.sub).pack(side="left", padx=10)
        ttk.Label(bar, text="or drag & drop video files / folders onto the list", style="Hint.TLabel").pack(
            side="right", padx=6)

        cols = ("size", "dur", "status")
        self.tree = ttk.Treeview(p, columns=cols, height=9, selectmode="extended")
        self.tree.heading("#0", text="File")
        for c, t, w in (("size", "Size", 90), ("dur", "Length", 90), ("status", "Status", 260)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="center")
        self.tree.column("#0", width=480)

        opt = ttk.LabelFrame(p, text=" Settings ")
        self.enc = tk.StringVar(value=list(PRESETS)[0])
        self.lvl = tk.StringVar(value=LEVELS[1])
        self.q_val = tk.IntVar(value=23)
        ttk.Label(opt, text="Encoder:").grid(row=0, column=0, sticky="e", padx=4, pady=3)
        c1 = ttk.Combobox(opt, textvariable=self.enc, values=list(PRESETS), state="readonly", width=32)
        c1.grid(row=0, column=1, sticky="w")
        self.enc_box = c1
        ttk.Label(opt, text="Quality:").grid(row=0, column=2, sticky="e", padx=4)
        c2 = ttk.Combobox(opt, textvariable=self.lvl, values=LEVELS, state="readonly", width=24)
        c2.grid(row=0, column=3, sticky="w")
        ttk.Label(opt, text="Fine-tune (lower = better):").grid(row=0, column=4, sticky="e", padx=4)
        ttk.Spinbox(opt, from_=1, to=255, textvariable=self.q_val, width=4).grid(row=0, column=5)
        c1.bind("<<ComboboxSelected>>", self.apply_preset)
        c2.bind("<<ComboboxSelected>>", self.apply_preset)
        self.lvl_box = c2
        self.speed = tk.StringVar(value=SPEEDS[1])
        self.ten = tk.BooleanVar(value=False)
        ttk.Label(opt, text="Speed:").grid(row=1, column=0, sticky="e", padx=4, pady=3)
        self.speed_box = ttk.Combobox(opt, textvariable=self.speed, values=SPEEDS, state="readonly", width=32)
        self.speed_box.grid(row=1, column=1, sticky="w")
        ttk.Checkbutton(opt, text="10-bit color (less banding in dark scenes, plays on nearly all HEVC/AV1 devices)",
                        variable=self.ten).grid(row=1, column=2, columnspan=4, sticky="w", padx=4)

        self.copy_audio = tk.BooleanVar(value=True)
        self.chapters = tk.BooleanVar(value=True)
        self.verify = tk.BooleanVar(value=True)
        self.deep = tk.BooleanVar(value=False)
        self.skip = tk.BooleanVar(value=True)
        self.delete = tk.BooleanVar(value=False)
        self.shutdown = tk.BooleanVar(value=False)
        toggles = [("Copy audio untouched (safest for sync)", self.copy_audio),
                   ("Keep chapters (Twitch game-change markers)", self.chapters),
                   ("Verify each result (length + frame count)", self.verify),
                   ("Deep verify: full decode (slow, finds glitches)", self.deep),
                   ("Skip files that already have an output", self.skip),
                   ("Delete original after verified & smaller", self.delete),
                   ("Shut down PC when finished", self.shutdown)]
        for i, (t, v) in enumerate(toggles):
            ttk.Checkbutton(opt, text=t, variable=v).grid(row=2 + i // 2, column=(i % 2) * 3,
                                                         columnspan=3, sticky="w", padx=8, pady=1)

        self.chunked = tk.BooleanVar(value=False)
        self.chunk_min = tk.IntVar(value=60)
        self.chunk_par = tk.IntVar(value=2)
        ch = ttk.Frame(opt)
        ch.grid(row=5, column=3, columnspan=3, sticky="w", padx=8)
        ttk.Checkbutton(ch, text="Chunked (faster, resumable)", variable=self.chunked).pack(side="left")
        ttk.Label(ch, text="piece min:").pack(side="left", padx=(6, 0))
        ttk.Spinbox(ch, from_=10, to=240, textvariable=self.chunk_min, width=4).pack(side="left", padx=2)
        ttk.Label(ch, text="at once:").pack(side="left", padx=(6, 0))
        ttk.Spinbox(ch, from_=1, to=6, textvariable=self.chunk_par, width=3).pack(side="left", padx=2)

        self.outmode = tk.StringVar(value="beside")
        self.outdir = tk.StringVar()
        o = ttk.Frame(opt)
        o.grid(row=6, column=0, columnspan=6, sticky="we", padx=6, pady=4)
        ttk.Radiobutton(o, text="Save next to original (adds suffix)", variable=self.outmode,
                        value="beside").pack(side="left")
        ttk.Radiobutton(o, text="Save to folder:", variable=self.outmode,
                        value="folder").pack(side="left", padx=(12, 2))
        ttk.Entry(o, textvariable=self.outdir, width=34).pack(side="left")
        ttk.Button(o, text="Browse", command=lambda: self.pick_dir(self.outdir)).pack(side="left", padx=3)
        self.enc_note = ttk.Label(opt, text="", style="Hint.TLabel", wraplength=900, justify="left")
        self.enc_note.grid(row=7, column=0, columnspan=6, sticky="w", padx=8, pady=(0, 4))

        self.cur_lbl = ttk.Label(p, text="Idle")
        self.cur_bar = ttk.Progressbar(p, maximum=100)
        self.all_lbl = ttk.Label(p, text="Overall: 0%")
        self.all_bar = ttk.Progressbar(p, maximum=100)
        b = ttk.Frame(p)
        self.go = ttk.Button(b, text="▶ START QUEUE", command=self.start_queue)
        self.go.pack(side="left", padx=3)
        self.stop = ttk.Button(b, text="■ Stop", command=self.stop_all, state="disabled")
        self.stop.pack(side="left", padx=3)
        self.save_log_btn = ttk.Button(b, text="Save log…", command=self.save_log, state="disabled")
        self.save_log_btn.pack(side="left", padx=(18, 3))
        ttk.Label(b, text="(available when the queue finishes; drag the bar above the log to make it taller)",
                  style="Hint.TLabel").pack(side="left", padx=6)
        # pack the bottom parts first (from the bottom up) so that when the top pane gets smaller it is the
        # file list that shrinks, never the settings or the buttons
        b.pack(side="bottom", fill="x", pady=6)
        self.all_bar.pack(side="bottom", fill="x", pady=2)
        self.all_lbl.pack(side="bottom", anchor="w")
        self.cur_bar.pack(side="bottom", fill="x", pady=2)
        self.cur_lbl.pack(side="bottom", anchor="w")
        opt.pack(side="bottom", fill="x", pady=6)
        self.tree.pack(side="top", fill="both", expand=True, pady=4)

        logf = ttk.Frame(self.pane)
        self.pane.add(logf, stretch="never", minsize=60, height=130)
        sb = ttk.Scrollbar(logf, orient="vertical")
        self.log = tk.Text(logf, height=6, state="disabled", wrap="word", yscrollcommand=sb.set)
        sb.config(command=self.log.yview)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

    def save_log(self):
        fn = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[("Text file", "*.txt"), ("All", "*.*")],
            initialfile=time.strftime("VODShrink-log-%Y%m%d-%H%M%S.txt"), title="Save the full log")
        if not fn:
            return
        try:
            body = self.log.get("1.0", "end").rstrip() + "\n"
            Path(fn).write_text(f"VOD Shrink {APP_VERSION} log, saved {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
                                + body, encoding="utf-8")
            self.say(f"Log saved to {fn}")
        except Exception as e:
            messagebox.showerror("Save log", f"Couldn't save the log: {e}")

    def build_cut(self, p):
        self.c_in, self.c_out = tk.StringVar(), tk.StringVar()
        self.c_mode = tk.StringVar(value="cut")
        self.c_start, self.c_end = tk.StringVar(value="00:00:00.000"), tk.StringVar()
        self.c_min = tk.IntVar(value=60)
        self.c_snap = tk.BooleanVar(value=True)
        self.goto = tk.StringVar()
        f = ttk.Frame(p)
        f.pack(fill="both", expand=True, padx=10, pady=6)

        r = ttk.Frame(f)
        r.pack(fill="x")
        ttk.Label(r, text="Video file:").pack(side="left")
        e = ttk.Entry(r, textvariable=self.c_in)
        e.pack(side="left", fill="x", expand=True, padx=4)
        e.bind("<Return>", lambda _: self.load_cut_file(self.c_in.get()))
        ttk.Button(r, text="Browse", command=self.browse_cut).pack(side="left")
        ttk.Button(r, text="Load", command=lambda: self.load_cut_file(self.c_in.get())).pack(side="left", padx=3)
        r = ttk.Frame(f)
        r.pack(fill="x", pady=3)
        ttk.Label(r, text="Output folder:").pack(side="left")
        ttk.Entry(r, textvariable=self.c_out).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(r, text="Browse", command=lambda: self.pick_dir(self.c_out)).pack(side="left")
        ttk.Label(r, text="(blank = next to original)").pack(side="left", padx=4)

        # --- picture ---
        self.canvas = tk.Canvas(f, width=PREVIEW_W, height=PREVIEW_H, bg="black", highlightthickness=1,
                                highlightbackground="#888888", takefocus=1)
        self.canvas.pack(pady=4)
        self.canvas_txt = self.canvas.create_text(PREVIEW_W // 2, PREVIEW_H // 2, fill="#aaaaaa",
                                                  text="Load a video to preview it here")
        self.canvas_img = None
        self.canvas.bind("<Button-1>", lambda _: self.canvas.focus_set())
        for key, d in (("<Left>", "f-"), ("<Right>", "f+"), ("<Shift-Left>", -1), ("<Shift-Right>", 1),
                       ("<Control-Left>", -10), ("<Control-Right>", 10)):
            self.canvas.bind(key, lambda _, d=d: self.step(d))
        self.canvas.bind("<space>", lambda _: self.toggle_play())
        self.canvas.bind("i", lambda _: self.set_start())
        self.canvas.bind("o", lambda _: self.set_end())

        self.scale = ttk.Scale(f, from_=0, to=1, command=self.on_scrub)
        self.scale.pack(fill="x")
        r = ttk.Frame(f)
        r.pack(fill="x", pady=2)
        self.time_lbl = ttk.Label(r, text="--:--:--.---", font=("Consolas", 10))
        self.time_lbl.pack(side="left")
        ttk.Label(r, text="     Go to:").pack(side="left")
        g = ttk.Entry(r, textvariable=self.goto, width=13)
        g.pack(side="left", padx=3)
        g.bind("<Return>", lambda _: self.go_to(self.goto))
        ttk.Button(r, text="Go", width=4, command=lambda: self.go_to(self.goto)).pack(side="left")
        self.play_btn = ttk.Button(r, text="▶ Play preview", command=self.toggle_play)
        self.play_btn.pack(side="right")

        nav = ttk.Frame(f)
        nav.pack(pady=2)
        for txt, d in (("-10 min", -600), ("-1 min", -60), ("-10 s", -10), ("-1 s", -1), ("◀ Frame", "f-"),
                       ("Frame ▶", "f+"), ("+1 s", 1), ("+10 s", 10), ("+1 min", 60), ("+10 min", 600)):
            ttk.Button(nav, text=txt, width=8, command=lambda d=d: self.step(d)).pack(side="left", padx=1)
        ttk.Button(nav, text="◀ Keyframe", command=lambda: self.jump_kf(-1)).pack(side="left", padx=(10, 1))
        ttk.Button(nav, text="Keyframe ▶", command=lambda: self.jump_kf(1)).pack(side="left", padx=1)
        ttk.Label(f, text="Click the picture, then: ← → step one frame · Shift = 1 s · Ctrl = 10 s · "
                  "Space = play/pause · I / O = set start / end   (preview is silent and low-res)",
                  style="Hint.TLabel").pack()

        # --- cut points ---
        m = ttk.LabelFrame(f, text=" What to cut ")
        m.pack(fill="x", pady=5)
        ttk.Radiobutton(m, text="Cut one section", variable=self.c_mode, value="cut").grid(
            row=0, column=0, sticky="w", padx=6)
        ttk.Button(m, text="[ Set START here", command=self.set_start).grid(row=0, column=1, padx=4, pady=2)
        ttk.Entry(m, textvariable=self.c_start, width=13).grid(row=0, column=2)
        ttk.Button(m, text="View", width=5, command=lambda: self.go_to(self.c_start)).grid(row=0, column=3, padx=2)
        ttk.Button(m, text="Set END here ]", command=self.set_end).grid(row=0, column=4, padx=(14, 4))
        ttk.Entry(m, textvariable=self.c_end, width=13).grid(row=0, column=5)
        ttk.Button(m, text="View", width=5, command=lambda: self.go_to(self.c_end)).grid(row=0, column=6, padx=2)
        ttk.Label(m, text="Blank END = to the end of the file. END includes the frame you were looking at.",
                  style="Hint.TLabel").grid(row=1, column=1, columnspan=6, sticky="w")
        ttk.Checkbutton(m, text="Begin at the keyframe at/just before START (cleanest cut, recommended)",
                        variable=self.c_snap).grid(row=2, column=1, columnspan=5, sticky="w")
        ttk.Button(m, text="Snap START to keyframe", command=self.snap_start).grid(row=2, column=6, padx=2)
        self.kf_lbl = ttk.Label(m, text="", style="Info.TLabel", wraplength=760, justify="left")
        self.kf_lbl.grid(row=3, column=1, columnspan=6, sticky="w")
        ttk.Radiobutton(m, text="Split into equal pieces of", variable=self.c_mode, value="split").grid(
            row=4, column=0, sticky="w", padx=6, pady=(4, 4))
        sp = ttk.Frame(m)
        sp.grid(row=4, column=1, columnspan=6, sticky="w")
        ttk.Spinbox(sp, from_=1, to=1440, textvariable=self.c_min, width=6).pack(side="left")
        ttk.Label(sp, text=" minutes").pack(side="left")

        b = ttk.Frame(f)
        b.pack(fill="x", pady=2)
        self.c_btn = ttk.Button(b, text="▶ Start cut", command=self.start_cut)
        self.c_btn.pack(side="left")
        ttk.Label(b, text="  No re-encoding: instant, zero quality loss.", style="Hint.TLabel").pack(side="left")
        self.c_bar = ttk.Progressbar(f, maximum=100)
        self.c_bar.pack(fill="x", pady=4)
        self.c_lbl = ttk.Label(f, text="", wraplength=900, justify="left")
        self.c_lbl.pack(anchor="w")

    # ---------- helpers ----------
    def apply_preset(self, _=None):
        key, vals = PRESETS[self.enc.get()]
        self.q_val.set(vals[LEVELS.index(self.lvl.get())])
        self.enc_note.config(text=ENC_NOTES.get(key, ""))

    def pick_dir(self, var):
        d = filedialog.askdirectory()
        if d:
            var.set(d)

    def say(self, msg):
        self.log.config(state="normal")
        self.log.insert("end", time.strftime("[%H:%M:%S] ") + msg + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def add_path(self, path, base):
        for j in self.jobs.values():
            if j["src"] == path:
                return False
        iid = self.tree.insert("", "end", text=path.name,
                               values=(gb(path.stat().st_size), "...", "Queued"))
        self.jobs[iid] = {"src": path, "base": base}
        if self.len_pool is None:
            self.len_pool = concurrent.futures.ThreadPoolExecutor(max_workers=3)
        self.len_pool.submit(self.read_length, iid, path)
        return True

    def read_length(self, iid, path):
        """Runs in the background so the Length column fills in as soon as a file is added."""
        try:
            r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               creationflags=NOWIN, timeout=120)
            text = fmt(float(r.stdout.strip().split()[0]))
        except Exception:
            text = "?"
        self.q.put(("len", iid, text))

    def add_files(self):
        for f in filedialog.askopenfilenames(filetypes=[("Video", "*.mp4 *.mkv *.flv *.ts *.mov *.m4v *.avi"),
                                                        ("All", "*.*")]):
            self.add_path(Path(f), Path(f).parent)

    def add_dir(self, d):
        d, n = Path(d), 0
        for p in sorted(d.rglob("*") if self.sub.get() else d.glob("*")):
            if p.is_file() and p.suffix.lower() in VIDEO_EXT and ".part" not in p.name \
                    and not p.stem.endswith(SUFFIXES):
                n += 1 if self.add_path(p, d) else 0
        return n

    def add_folder(self):
        d = filedialog.askdirectory()
        if d:
            self.add_dir(d)

    def remove_sel(self):
        if self.busy:
            return
        for i in self.tree.selection():
            self.jobs.pop(i, None)
            self.tree.delete(i)

    def clear(self):
        if not self.busy:
            self.tree.delete(*self.tree.get_children())
            self.jobs.clear()

    # ---------- shrink queue ----------
    def start_queue(self):
        if self.busy or not self.jobs:
            return
        if self.outmode.get() == "folder" and not self.outdir.get():
            return messagebox.showwarning("Output folder", "Choose an output folder first.")
        if self.delete.get() and not messagebox.askyesno(
                "Delete originals?", "Originals will be PERMANENTLY deleted after each verified, "
                "smaller output. Continue?"):
            return
        cfg = dict(enc=PRESETS[self.enc.get()][0], q=self.q_val.get(), copy=self.copy_audio.get(),
                   speed=SPEEDS.index(self.speed.get()), ten=self.ten.get(), chapters=self.chapters.get(),
                   verify=self.verify.get(), deep=self.deep.get(), skip=self.skip.get(),
                   chunked=self.chunked.get(), chunk_min=self.chunk_min.get(), chunk_par=self.chunk_par.get(),
                   delete=self.delete.get(), shut=self.shutdown.get(),
                   out=self.outdir.get() if self.outmode.get() == "folder" else "")
        todo = [(i, j) for i, j in self.jobs.items()
                if self.tree.set(i, "status") in ("Queued", "Stopped") or
                self.tree.set(i, "status").startswith("Failed")]
        self.eng, self.busy = Engine(), True
        self.save_log_btn.config(state="disabled")
        self.go.config(state="disabled")
        self.stop.config(state="normal")
        self.worker = threading.Thread(target=self.work, args=(todo, cfg), daemon=True)
        self.worker.start()

    def stop_all(self):
        if self.eng and not messagebox.askyesno(
                "Stop?", "Stop the queue now?\n\nThe file being processed is discarded (originals are "
                "untouched) and will start over next time. Finished files are kept."):
            return
        if self.eng:
            self.eng.stop()
            self.say("Stopping... (partial file will be removed)")

    def work(self, todo, cfg):
        P = self.q.put
        eng, saved, ok, flagged, t0 = self.eng, 0, 0, 0, time.time()
        out_total = 0
        order = [iid for iid, _ in todo]
        sizes = {}
        for iid, j in todo:
            try:
                sizes[iid] = j["src"].stat().st_size
            except OSError:
                sizes[iid] = 0
        infos, total = {}, 0
        for iid, j in todo:
            try:
                infos[iid] = probe(j["src"])
                d = dur_of(infos[iid])
                P(("row", iid, "dur", fmt(d)))
                total += d
            except Exception as e:
                P(("row", iid, "status", f"Failed: {e}"[:80]))
        done = 0.0
        for iid, j in todo:
            if iid not in infos:
                continue
            if eng.cancel:
                break
            src, info = j["src"], infos[iid]
            d = dur_of(info)
            suffix = "_" + cfg["enc"]
            dst = (Path(cfg["out"]) / src.relative_to(j["base"]).with_suffix(".mp4")) if cfg["out"] \
                else src.with_name(src.stem + suffix + ".mp4")
            if cfg["skip"] and (dst.exists() or check_name(dst).exists()):
                P(("row", iid, "status", "Skipped (output exists)"))
                done += d
                continue
            part = dst.with_name(dst.name + ".part")
            encoded = False
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                P(("row", iid, "status", "Encoding..."))
                P(("log", f"Start: {src.name}"))
                a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
                if a is None:
                    aud = ["-an"]
                elif cfg["copy"] and a["codec_name"] in MP4_AUDIO:
                    aud = ["-c:a", "copy"]
                else:
                    aud = ["-c:a", "aac", "-b:a", "160k"]
                cmd = ["-hide_banner", "-nostdin", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
                       "-dn", "-sn", "-map_chapters", "0" if cfg.get("chapters", True) else "-1",
                       "-fps_mode", "passthrough"] + video_args(cfg) + aud + \
                      ["-f", "mp4", str(part)]

                est = {"t": 0.0, "warned": False}

                def prog(frac, eta, speed, cur=None, iid=iid, d=d, name=src.name, part=part, src=src):
                    P(("prog", name, frac, eta, speed, (done + d * frac) / total if total else 0, iid))
                    now = time.time()
                    if frac >= 0.02 and now - est["t"] >= 3:      # live size estimate: bytes written so far / progress
                        est["t"] = now
                        try:
                            cur = part.stat().st_size if cur is None else cur
                            proj = cur / frac
                            free = shutil.disk_usage(part.parent).free
                            ratio = proj / max(1, sizes.get(iid, 0)) if sizes.get(iid) else 0
                            later = sum(sizes[i] for i in order[order.index(iid) + 1:] if i in infos)
                            queue_out = out_total + proj + later * ratio
                            low = (proj - cur) > free * 0.97
                            P(("est", proj, free, queue_out, low))
                            if low and not est["warned"]:
                                est["warned"] = True
                                P(("log", f"WARNING: low disk space. {name} needs about {gb(proj - cur)} more but only "
                                          f"{gb(free)} is free on the output drive. Free some space or stop."))
                        except Exception:
                            pass
                chunk_problems = []
                use_chunks = False
                if cfg.get("chunked"):
                    why = None
                    if cfg["enc"] not in CHUNK_ENCODERS:
                        why = "chunked mode supports HEVC and H.264 encoders only"
                    elif d < 1.5 * float(cfg.get("chunk_sec") or cfg.get("chunk_min", 60) * 60):
                        why = "the video is shorter than one and a half pieces"
                    use_chunks = why is None
                    if why:
                        P(("log", f"{src.name}: chunked mode not used ({why}); encoding in one go."))
                if use_chunks:
                    chunk_problems = encode_chunked(src, info, cfg, part, dst.with_name(dst.name + ".chunks"), eng,
                                                    lambda m: P(("log", m)), prog)
                else:
                    eng.run(cmd, d, prog)
                encoded = True            # from here on the output is precious: it is NEVER auto-deleted
                enc_ev = None if use_chunks else (list(eng.events), eng.ev_over)
                enc_bad, enc_warn = ([], []) if use_chunks else classify_verify(eng.errs)
                src_notes = []            # what ffmpeg said while reading the ORIGINAL: its damage, not the new file's
                if enc_bad:
                    src_notes.append(f"{len(enc_bad)} decode message(s) while reading the original, "
                                     f"first: {enc_bad[0][:70]}")
                if unknown_warnings(enc_warn):
                    src_notes.append(f"unfamiliar message(s) while encoding: {unknown_warnings(enc_warn)[0][:70]}")
                vfy_ev, frame_lines, n_src, n_out = None, None, None, None
                problems, warns, fc_notes = list(chunk_problems), [], []
                if cfg["verify"]:
                    P(("row", iid, "status", "Verifying..."))
                    try:
                        got = dur_of(probe(part))
                        if abs(got - d) > max(2.0, d * 0.0005):
                            problems.append(f"length differs: source {fmt(d)}, output {fmt(got)}")
                    except Exception as e:
                        problems.append(f"couldn't read the new file's length: {e}")
                    P(("row", iid, "status", "Verifying (frame count)..."))
                    try:
                        n_src, n_out = count_video_frames(src), count_video_frames(part)
                        bad_fc, note_fc = frame_check(n_src, n_out)
                        if bad_fc:
                            problems.append(bad_fc)
                        if note_fc:
                            fc_notes.append(note_fc)
                    except Exception as e:      # can't count: not evidence of damage, so just say so
                        P(("log", f"Frame count check skipped: {str(e)[:100]}"))
                    if n_src is not None and n_src != n_out:
                        # the counts differ: find out WHERE, so the person can look at those moments
                        P(("row", iid, "status", "Locating the differing frames..."))
                        P(("log", f"Frame count differs ({n_out - n_src:+,}); locating the frames "
                                  f"(reads both files once more, this can take a while on a long VOD)..."))
                        try:
                            summary, rep = locate_frame_differences(video_pts(src, lambda: eng.cancel),
                                                                    video_pts(part, lambda: eng.cancel))
                            frame_lines = [f"== Frame count ==", f"Source {n_src:,} frames, output {n_out:,} "
                                           f"({n_out - n_src:+,}).", "Result: " + summary] + rep + [""]
                            P(("log", "Frame locator: " + summary))
                        except InterruptedError:
                            raise
                        except Exception as e:
                            frame_lines = [f"Frame locator couldn't run: {str(e)[:120]}", ""]
                            P(("log", f"Frame locator couldn't run: {str(e)[:100]}"))
                if cfg["deep"]:
                    P(("row", iid, "status", "Deep verify 0%"))
                    P(("log", f"Encoding finished. Deep verify started (full decode): {src.name}"))
                    try:
                        vd = dur_of(probe(part)) or d

                        def vprog(frac, eta, speed, iid=iid, name=src.name):
                            P(("vprog", name, frac, eta, speed, iid))
                        eng.run(["-hide_banner", "-nostdin", "-i", str(part), "-map", "0:v:0", "-map", "0:a:0?",
                                 "-f", "null", "-"], vd, vprog, loglevel="repeat+error", fine=True)
                        vfy_ev = (list(eng.events), eng.ev_over)
                        bad, warns = classify_verify(eng.errs)
                        if bad:
                            problems.append(f"{len(bad)} decode error(s), first: {bad[0][:90]}")
                    except InterruptedError:
                        raise
                    except Exception as e:
                        bad = []
                        problems.append(f"verification couldn't finish: {str(e)[:100]}")
                    if warns:
                        P(("log", "Harmless warning(s), file kept: " + " | ".join(w[:90] for w in warns[:3])))
                    if not problems:
                        P(("log", "Deep verify passed."))
                if src_notes:
                    P(("log", "While reading the original: " + " | ".join(src_notes)))
                if cfg["verify"] or cfg["deep"]:
                    try:
                        vlog = dst.with_name(dst.name + ".verify.log")
                        head = [("Source", str(src)), ("Output", dst.name),
                                ("Settings", f"{cfg['enc']} · quality {cfg['q']} · speed {SPEEDS[cfg['speed']]} · "
                                             f"10-bit {'on' if cfg['ten'] else 'off'} · "
                                             f"{'chunked' if use_chunks else 'single pass'}"),
                                ("Length", fmt(d))]
                        if n_src is not None:
                            head.append(("Video frames", f"source {n_src:,}, output {n_out:,} ({n_out - n_src:+,})"))
                        n_msg = write_verify_log(vlog, head, enc_ev, vfy_ev, frame_lines, problems, list(src_notes) + list(fc_notes))
                        P(("log", f"Verify log saved to {vlog.name}" +
                           (f" ({n_msg:,} message(s) with video times)" if n_msg else "")))
                    except Exception as e:
                        P(("log", f"Couldn't write the verify log: {str(e)[:100]}"))
                old, new = src.stat().st_size, part.stat().st_size
                if problems:
                    final = check_name(dst)
                    part.replace(final)
                    flagged += 1
                    out_total += new
                    msg = "CHECK FILE: " + problems[0]
                    P(("row", iid, "size", gb(new)))
                    P(("row", iid, "status", msg[:110]))
                    P(("log", f"{src.name}: kept as {final.name} (original NOT touched). " + " | ".join(problems)))
                elif new >= old:
                    part.unlink()
                    P(("row", iid, "status", "Kept original (output not smaller)"))
                else:
                    part.replace(dst)
                    saved += old - new
                    out_total += new
                    ok += 1
                    msg = f"Done: {gb(old)} → {gb(new)} (-{100 - new / old * 100:.0f}%)"
                    if warns:
                        msg += " · ignored harmless warnings"
                    odd = unknown_warnings(warns) + fc_notes + src_notes
                    if src_notes:
                        msg += " · messages while reading the original, see verify.log"
                    if fc_notes:
                        msg += " · " + fc_notes[0]
                        P(("log", "Note: " + fc_notes[0]))
                    if cfg["delete"] and not odd:
                        src.unlink()
                        msg += " · original deleted"
                    elif cfg["delete"]:
                        msg += " · original KEPT (unfamiliar warning, see log)"
                        P(("log", "Original kept because of an unfamiliar warning: " + odd[0][:110]))
                    P(("row", iid, "size", gb(new)))
                    P(("row", iid, "status", msg))
                    P(("log", f"{src.name}: {msg}"))
            except InterruptedError:
                if encoded and part.exists():          # stopped during verification: the encode is complete
                    keep = check_name(dst)
                    part.replace(keep)
                    P(("row", iid, "status", f"Stopped - encode kept as {keep.name} (unverified)"[:110]))
                    P(("log", f"Stopped during verification. The finished encode was kept: {keep}"))
                else:
                    part.unlink(missing_ok=True)
                    P(("row", iid, "status", "Stopped"))
                    if dst.with_name(dst.name + ".chunks").exists():
                        P(("log", "Stopped. The finished pieces were kept; start the queue again to continue from them."))
                break
            except Exception as e:
                if encoded and part.exists():          # something odd AFTER encoding: never throw it away
                    keep = check_name(dst)
                    part.replace(keep)
                    flagged += 1
                    P(("row", iid, "status", f"CHECK FILE: {e}"[:110]))
                    P(("log", f"{src.name}: problem after encoding ({e}). Output kept as {keep.name}."))
                else:
                    part.unlink(missing_ok=True)
                    P(("row", iid, "status", f"Failed: {e}"[:110]))
                    P(("log", f"FAILED {src.name}: {e}"))
            done += d
        P(("finish", f"Finished {ok} file(s) in {fmt(time.time() - t0)} · saved {gb(saved)}" +
           (f" · {flagged} file(s) flagged CHECK-ME (kept, see log)" if flagged else ""),
           cfg["shut"] and not eng.cancel))

    # ---------- preview player ----------
    def browse_cut(self):
        fn = filedialog.askopenfilename(filetypes=[("Video", "*.mp4 *.mkv *.flv *.ts *.mov *.m4v *.avi"),
                                                   ("All", "*.*")])
        if fn:
            self.c_in.set(fn)
            self.load_cut_file(fn)

    def load_cut_file(self, fn):
        path = Path(fn.strip().strip('"'))
        if not path.is_file():
            return messagebox.showwarning("Preview", "That file wasn't found.")
        try:
            info = probe(path)
            vs = video_stream(info)
            if not vs:
                raise RuntimeError("no video stream in this file")
            w, h = fit_size(int(vs["width"]), int(vs["height"]))
        except Exception as e:
            return messagebox.showerror("Can't open file", str(e)[:300])
        self.stop_play()
        dur = dur_of(info)
        self.pv = dict(path=path, dur=dur, fps=fps_of(vs), w=w, h=h, t=0.0,
                       off=float(info["format"].get("start_time") or 0))
        self.scale.config(to=max(dur, 0.1))
        self.c_in.set(str(path))
        self.c_start.set("00:00:00.000")
        self.c_end.set("")
        self.kf_lbl.config(text="")
        self.c_lbl.config(text=f"Loaded: {path.name}  ·  {fmt(dur)}  ·  {self.pv['fps']:.2f} fps")
        self.seek(0.0)

    def show_time(self, t):
        pv = self.pv
        self.time_lbl.config(text=f"{fmt_ms(t)} / {fmt(pv['dur'])}   frame {int(round(t * pv['fps']))}")

    def seek(self, t, update_scale=True):
        pv = self.pv
        if not pv:
            return
        t = min(max(0.0, t), max(0.0, pv["dur"] - 1.0 / pv["fps"]))
        pv["t"] = t
        self.view_gen += 1
        self.show_time(t)
        if update_scale:
            self._scale_lock = True
            self.scale.set(t)
            self._scale_lock = False
        self.request_frame(t)

    def on_scrub(self, v):
        if self._scale_lock or not self.pv:
            return
        t = float(v)
        if abs(t - self.pv["t"]) < 1e-3:
            return
        self.stop_play()
        self.seek(t, update_scale=False)

    def step(self, d):
        if not self.pv:
            return
        self.stop_play()
        fps, t = self.pv["fps"], self.pv["t"]
        if d in ("f-", "f+"):
            t = (round(t * fps) + (1 if d == "f+" else -1)) / fps     # land exactly on frame boundaries
        else:
            t += d
        self.seek(t)

    def go_to(self, var):
        if not self.pv:
            return
        try:
            t = parse_t(var.get())
        except ValueError:
            return messagebox.showwarning("Go to", "Type a time like 01:23:45 or 1:23:45.5")
        self.stop_play()
        self.seek(t)

    def request_frame(self, t):
        """Ask for one exact frame; only the newest request is kept while one is being decoded."""
        with self.pend_lock:
            self.pending = (t, self.view_gen)
            if self.pend_busy:
                return
            self.pend_busy = True
        threading.Thread(target=self.frame_worker, daemon=True).start()

    def frame_worker(self):
        while True:
            with self.pend_lock:
                job, self.pending = self.pending, None
                if job is None:
                    self.pend_busy = False
                    return
            t, gen = job
            pv = self.pv
            try:
                data = grab_frame(pv["path"], max(0.0, t - 0.3 / pv["fps"]), pv["w"], pv["h"]) if pv else None
            except Exception:
                data = None
            if data and gen == self.view_gen:
                self.put_frame((gen, t, data))

    def put_frame(self, item):
        while item[0] == self.view_gen:
            try:
                self.fq.put(item, timeout=0.2)
                return
            except queue.Full:
                pass

    def pump_frames(self):
        latest = None
        try:
            while True:
                item = self.fq.get_nowait()
                if item[0] == self.view_gen:
                    latest = item
        except queue.Empty:
            pass
        if latest:
            _, t, data = latest
            if data is None:                      # playback reached the end of the file
                self.stop_play()
            else:
                self.show_frame(t, data)
        self.after(40, self.pump_frames)

    def show_frame(self, t, data):
        pv = self.pv
        try:
            img = tk.PhotoImage(width=pv["w"], height=pv["h"], data=data, format="PPM")
        except Exception as e:                    # report instead of failing silently
            self.c_lbl.config(text=f"Preview couldn't draw a frame: {e}")
            return
        self._img = img                           # keep a reference or Tk drops the picture
        if self.canvas_img is None:
            self.canvas.delete(self.canvas_txt)
            self.canvas_img = self.canvas.create_image(PREVIEW_W // 2, PREVIEW_H // 2, image=img)
        else:
            self.canvas.itemconfigure(self.canvas_img, image=img)
        if self.play_proc:                        # during playback the clock follows the frames
            pv["t"] = t
            self.show_time(t)
            self._scale_lock = True
            self.scale.set(t)
            self._scale_lock = False

    def toggle_play(self):
        if self.play_proc:
            self.stop_play()
        else:
            self.start_play()

    def start_play(self):
        pv = self.pv
        if not pv:
            return
        self.view_gen += 1
        gen, t0 = self.view_gen, pv["t"]
        cmd = [FFMPEG, "-v", "error", "-nostdin", "-re", "-ss", f"{t0:.3f}", "-i", str(pv["path"]), "-an", "-sn",
               "-vf", f"fps={PLAY_FPS},scale={pv['w']}:{pv['h']}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN)
        self.play_proc = proc
        self.play_btn.config(text="■ Pause")
        threading.Thread(target=self.play_reader, args=(proc, pv["w"], pv["h"], t0, gen), daemon=True).start()

    def play_reader(self, proc, w, h, t0, gen):
        size, hdr, n = w * h * 3, b"P6 %d %d 255\n" % (w, h), 0
        try:
            while gen == self.view_gen:
                buf = proc.stdout.read(size)
                if len(buf) < size:
                    break
                self.put_frame((gen, t0 + n / PLAY_FPS, hdr + buf))
                n += 1
            self.put_frame((gen, None, None))     # only delivered if playback ended on its own
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass

    def stop_play(self):
        proc, self.play_proc = self.play_proc, None
        if proc:
            self.view_gen += 1
            try:
                proc.kill()
            except Exception:
                pass
            self.play_btn.config(text="▶ Play preview")

    # --- marks and keyframes ---
    def set_start(self):
        if not self.pv:
            return
        self.c_mode.set("cut")
        self.c_start.set(fmt_ms(self.pv["t"]))
        self.check_kf(self.pv["t"])

    def set_end(self):
        if not self.pv:
            return
        self.c_mode.set("cut")
        self.c_end.set(fmt_ms(self.pv["t"] + 0.5 / self.pv["fps"]))

    def check_kf(self, t):
        pv = self.pv

        def work():
            try:
                self.q.put(("kfinfo", t, keyframe_before(pv["path"], t, pv["off"])))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def snap_start(self):
        if not self.pv:
            return
        try:
            t = parse_t(self.c_start.get())
        except ValueError:
            return messagebox.showwarning("Start", "START must look like HH:MM:SS")
        pv = self.pv

        def work():
            try:
                self.q.put(("kfsnap", keyframe_before(pv["path"], t, pv["off"])))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def jump_kf(self, direction):
        if not self.pv:
            return
        self.stop_play()
        pv, t = self.pv, self.pv["t"]

        def work():
            try:
                fn = keyframe_next if direction > 0 else keyframe_prev
                self.q.put(("kfjump", fn(pv["path"], t, pv["off"])))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    # ---------- lossless cut ----------
    def start_cut(self):
        src = Path(self.c_in.get().strip().strip('"'))
        if self.busy or not src.is_file():
            return messagebox.showwarning("Cut", "Pick a video file first.")
        if self.c_mode.get() == "cut":
            try:
                s, e = parse_t(self.c_start.get()), parse_t(self.c_end.get())
            except ValueError:
                return messagebox.showwarning("Cut", "Times must look like HH:MM:SS (decimals allowed, "
                                              "e.g. 01:02:03.5).")
            if e and e <= s:
                return messagebox.showwarning("Cut", "END must be after START.")
        self.stop_play()
        self.eng, self.busy = Engine(), True
        self.c_btn.config(state="disabled")
        self.c_bar["value"] = 0
        self.c_lbl.config(text="Cutting...")
        self.worker = threading.Thread(target=self.cut_work, args=(src, self.c_snap.get()), daemon=True)
        self.worker.start()

    def cut_work(self, src, snap):
        P = self.q.put
        try:
            info = probe(src)
            total = dur_of(info)
            off = float(info["format"].get("start_time") or 0)
            od = Path(self.c_out.get()) if self.c_out.get() else src.parent
            od.mkdir(parents=True, exist_ok=True)
            base = ["-hide_banner", "-nostdin", "-y"]
            note = ""
            if self.c_mode.get() == "split":
                out = od / (src.stem + "_part%03d.mp4")
                cmd = base + ["-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-f", "segment",
                              "-segment_time", str(self.c_min.get() * 60), "-reset_timestamps", "1", str(out)]
                span = total
            else:
                s, e = parse_t(self.c_start.get()), parse_t(self.c_end.get()) or total
                if snap:
                    kf = keyframe_before(src, s, off)
                    if s - kf > 0.002:
                        note = f"  (began at keyframe {fmt_ms(kf)}, {s - kf:.2f} s before your START)"
                    s = kf
                out = od / f"{src.stem}_cut_{fmt(s).replace(':', '-')}_to_{fmt(e).replace(':', '-')}.mp4"
                cmd = base + ["-ss", f"{s:.4f}", "-i", str(src), "-t", f"{e - s:.4f}", "-map", "0:v:0",
                              "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero", str(out)]
                span = e - s
            self.eng.run(cmd, span, lambda f, eta, sp: P(("cprog", f, eta, sp)))
            P(("cdone", f"Done → {out}{note}"))
        except Exception as e:
            P(("cdone", f"Failed: {e}"))

    # ---------- sample test tab ----------
    def build_sample(self, p):
        self.t_file = tk.StringVar()
        self.t_min = tk.IntVar(value=3)
        self.t_spots = tk.StringVar(value="3 spots (near start, middle, near end)")
        self.t_folder = None
        f = ttk.Frame(p)
        f.pack(fill="both", expand=True, padx=10, pady=8)
        ttk.Label(f, text="Try your current settings on a few minutes of a VOD before committing to a long run. "
                  "It uses the encoder, quality, speed and 10-bit choices from the Shrink Queue tab, and shows how "
                  "big the whole file would be and about how long it would take.", wraplength=900, justify="left").pack(
            anchor="w", pady=(0, 8))
        r = ttk.Frame(f)
        r.pack(fill="x")
        ttk.Label(r, text="Video file:").pack(side="left")
        ttk.Entry(r, textvariable=self.t_file).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(r, text="Browse", command=self.browse_sample).pack(side="left")
        o = ttk.Frame(f)
        o.pack(fill="x", pady=6)
        ttk.Label(o, text="Minutes per spot:").pack(side="left")
        ttk.Spinbox(o, from_=1, to=10, textvariable=self.t_min, width=4).pack(side="left", padx=4)
        ttk.Label(o, text="Where:").pack(side="left", padx=(12, 0))
        ttk.Combobox(o, textvariable=self.t_spots, state="readonly", width=38,
                     values=["1 spot (middle)", "3 spots (near start, middle, near end)"]).pack(side="left", padx=4)
        b = ttk.Frame(f)
        b.pack(fill="x", pady=4)
        self.t_btn = ttk.Button(b, text="▶ Run sample test", command=self.start_sample)
        self.t_btn.pack(side="left")
        self.t_stop = ttk.Button(b, text="■ Stop", command=self.stop_sample, state="disabled")
        self.t_stop.pack(side="left", padx=4)
        self.t_open = ttk.Button(b, text="Open sample files", command=self.open_sample_folder, state="disabled")
        self.t_open.pack(side="left", padx=4)
        ttk.Label(b, text="Your video is never changed. Sample files are temporary.", style="Hint.TLabel").pack(
            side="left", padx=8)
        self.t_bar = ttk.Progressbar(f, maximum=100)
        self.t_bar.pack(fill="x", pady=4)
        self.t_lbl = ttk.Label(f, text="")
        self.t_lbl.pack(anchor="w")
        self.t_res = ttk.Label(f, text="", wraplength=900, justify="left", font=("Segoe UI", 10))
        self.t_res.pack(anchor="w", pady=8)

    def browse_sample(self):
        fn = filedialog.askopenfilename(filetypes=[("Video", "*.mp4 *.mkv *.flv *.ts *.mov *.m4v *.avi"),
                                                   ("All", "*.*")])
        if fn:
            self.t_file.set(fn)

    def drop_sample(self, paths):
        vids = [Path(x) for x in paths if Path(x).is_file() and Path(x).suffix.lower() in VIDEO_EXT]
        if vids:
            self.t_file.set(str(vids[0]))
        else:
            messagebox.showinfo("Sample Test", "Drop a video file here.")

    def open_sample_folder(self):
        try:
            if self.t_folder and hasattr(os, "startfile"):
                os.startfile(str(self.t_folder))
            elif self.t_folder:
                messagebox.showinfo("Sample files", str(self.t_folder))
        except Exception as ex:
            messagebox.showwarning("Sample files", str(ex))

    def start_sample(self):
        if self.busy:
            return messagebox.showinfo("Busy", "Another job is running. Wait for it to finish or stop it.")
        video = Path(self.t_file.get().strip().strip('"'))
        if not video.is_file():
            return messagebox.showwarning("Sample Test", "Pick a video file first.")
        try:
            minutes = max(1, min(10, int(self.t_min.get())))
            cfg = self.sub_job_cfg()
        except Exception:
            return messagebox.showwarning("Sample Test", "Minutes per spot must be a whole number.")
        job = dict(video=video, minutes=minutes, spots=1 if self.t_spots.get().startswith("1") else 3, cfg=cfg)
        self.eng, self.busy = Engine(), True
        self.t_btn.config(state="disabled")
        self.t_stop.config(state="normal")
        self.t_open.config(state="disabled")
        self.t_bar["value"] = 0
        self.t_res.config(text="")
        self.t_lbl.config(text="Starting...")
        self.worker = threading.Thread(target=self.sample_work, args=(job,), daemon=True)
        self.worker.start()

    def stop_sample(self):
        if self.eng:
            self.eng.stop()

    def sample_work(self, job):
        P, eng, video, cfg = self.q.put, self.eng, job["video"], job["cfg"]
        folder = Path(tempfile.gettempdir()) / "VODShrink_samples"
        try:
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
            info = probe(video)
            d = dur_of(info)
            n = job["spots"]
            L = float(min(job["minutes"] * 60, d / (n + 1)))
            if d < 60:
                raise RuntimeError("This video is shorter than a minute; just shrink it.")
            starts = [max(0.0, d / 2 - L / 2)] if n == 1 else [d * 0.08, max(0.0, d / 2 - L / 2), d * 0.92 - L]
            starts = [min(max(0.0, t), max(0.0, d - L)) for t in starts]
            aud = audio_opts(info, cfg.get("copy", True))
            steps, step = len(starts) * 2, 0
            o_bytes = o_dur = e_bytes = e_dur = e_time = 0.0
            for i, t0 in enumerate(starts):
                ref, enc = folder / f"spot{i + 1}_original_copy.mp4", folder / f"spot{i + 1}_shrunk.mp4"
                P(("tprog", step / steps, f"Spot {i + 1} of {len(starts)} at {fmt(t0)}: copying the original..."))
                eng.run(["-hide_banner", "-nostdin", "-y", "-ss", f"{t0:.3f}", "-t", f"{L:.3f}", "-i", str(video),
                         "-map", "0:v:0", "-map", "0:a:0?", "-dn", "-sn", "-c", "copy", "-f", "mp4", str(ref)], L,
                        lambda f, e, sp, step=step: P(("tprog", (step + f) / steps, "Copying the original part...")))
                step += 1
                P(("tprog", step / steps, f"Spot {i + 1} of {len(starts)}: encoding with your settings..."))
                t1 = time.time()
                eng.run(["-hide_banner", "-nostdin", "-y", "-ss", f"{t0:.3f}", "-t", f"{L:.3f}", "-i", str(video),
                         "-map", "0:v:0", "-map", "0:a:0?", "-dn", "-sn", "-map_chapters", "-1",
                         "-fps_mode", "passthrough"] + video_args(cfg) + aud + ["-f", "mp4", str(enc)], L,
                        lambda f, e, sp, step=step, i=i: P(("tprog", (step + f) / steps,
                                                            f"Spot {i + 1} of {len(starts)}: encoding {f * 100:.0f}%  ·  speed {sp}")))
                e_time += time.time() - t1
                step += 1
                ro, re_ = probe(ref), probe(enc)
                o_bytes += ref.stat().st_size
                o_dur += dur_of(ro)
                e_bytes += enc.stat().st_size
                e_dur += dur_of(re_)
            if not (o_bytes and o_dur and e_dur):
                raise RuntimeError("couldn't measure the samples")
            ratio = (e_bytes / e_dur) / (o_bytes / o_dur)
            src_size = video.stat().st_size
            proj_size = src_size * ratio
            proj_time = e_time / e_dur * d
            speedx = e_dur / e_time if e_time else 0
            txt = (f"Sample result: {len(starts)} spot(s), {fmt(e_dur)} of video encoded in {fmt(e_time)} ({speedx:.1f}x speed).\n"
                   f"Bitrate: {o_bytes * 8 / o_dur / 1000:,.0f} kb/s → {e_bytes * 8 / e_dur / 1000:,.0f} kb/s "
                   f"(about {100 - ratio * 100:.0f}% smaller).\n"
                   f"Whole file: {gb(src_size)} → about {gb(proj_size)}. Encoding would take about {fmt(proj_time)} "
                   f"(Deep verify adds roughly 25-30% more).\n"
                   f"This is an estimate: busy or fast-moving parts of the video can shrink less than your samples. "
                   f"Use 'Open sample files' to compare the original copy and the shrunk version of each spot in your player.")
            P(("tdone", txt, True, str(folder)))
        except InterruptedError:
            P(("tdone", "Stopped.", False, str(folder) if folder.exists() else None))
        except Exception as ex:
            P(("tdone", f"Sample test failed: {str(ex)[:250]}", False, None))

    # ---------- subtitles tab ----------
    def build_subs(self, p):
        self.s_video, self.s_out = tk.StringVar(), tk.StringVar()
        self.s_mode, self.s_cont = tk.StringVar(value="soft"), tk.StringVar(value="Auto")
        self.s_default = tk.BooleanVar(value=True)
        self.s_lang, self.s_title = tk.StringVar(value="und"), tk.StringVar()
        self.s_size, self.s_margin = tk.IntVar(value=5), tk.IntVar(value=4)
        self.s_color, self.s_bold = tk.StringVar(value="White"), tk.BooleanVar(value=True)
        self.s_prev_t = tk.StringVar(value="00:00:10")
        f = ttk.Frame(p)
        f.pack(fill="both", expand=True, padx=10, pady=6)

        r = ttk.Frame(f)
        r.pack(fill="x")
        ttk.Label(r, text="Video file:").pack(side="left")
        ttk.Entry(r, textvariable=self.s_video).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(r, text="Browse", command=self.browse_sub_video).pack(side="left")
        r = ttk.Frame(f)
        r.pack(fill="x", pady=3)
        ttk.Label(r, text="Output folder:").pack(side="left")
        ttk.Entry(r, textvariable=self.s_out).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(r, text="Browse", command=lambda: self.pick_dir(self.s_out)).pack(side="left")
        ttk.Label(r, text="(blank = next to the video)", style="Hint.TLabel").pack(side="left", padx=4)

        b = ttk.Frame(f)
        b.pack(fill="x", pady=(6, 2))
        ttk.Button(b, text="+ Add subtitle files", command=self.add_sub_files).pack(side="left")
        ttk.Button(b, text="Remove selected", command=self.remove_subs).pack(side="left", padx=4)
        ttk.Label(b, text="or drag & drop a video and subtitle files onto this tab", style="Hint.TLabel").pack(
            side="right")
        self.tree_s = ttk.Treeview(f, columns=("fmt", "lang", "title"), height=4, selectmode="extended")
        self.tree_s.heading("#0", text="Subtitle file (becomes track 1, 2, 3... in this order)")
        for c, t, w in (("fmt", "Format", 130), ("lang", "Language", 80), ("title", "Title", 200)):
            self.tree_s.heading(c, text=t)
            self.tree_s.column(c, width=w, anchor="center")
        self.tree_s.column("#0", width=420)
        self.tree_s.pack(fill="x")
        self.tree_s.bind("<<TreeviewSelect>>", self.on_sub_select)
        e = ttk.Frame(f)
        e.pack(fill="x", pady=3)
        ttk.Label(e, text="Selected track  ·  Language code:").pack(side="left")
        ttk.Combobox(e, textvariable=self.s_lang, values=sorted(LANGS), width=6).pack(side="left", padx=3)
        ttk.Label(e, text="Title:").pack(side="left", padx=(8, 0))
        ttk.Entry(e, textvariable=self.s_title, width=22).pack(side="left", padx=3)
        ttk.Button(e, text="Apply", command=self.apply_sub_edit).pack(side="left", padx=3)
        ttk.Checkbutton(e, text="Make the first track the default", variable=self.s_default).pack(
            side="left", padx=12)

        m = ttk.LabelFrame(f, text=" How to add them ")
        m.pack(fill="x", pady=4)
        self.s_canvas = tk.Canvas(m, width=SUB_PW, height=SUB_PH, bg="black", highlightthickness=1)
        self.s_canvas.pack(side="right", padx=6, pady=4)
        self.s_canvas_txt = self.s_canvas.create_text(SUB_PW // 2, SUB_PH // 2, fill="#aaaaaa", width=SUB_PW - 30,
                                                      text="Burn-in preview appears here")
        self.s_canvas_img = None
        left = ttk.Frame(m)
        left.pack(side="left", fill="both", expand=True, padx=4, pady=2)
        ttk.Radiobutton(left, text="Merge as selectable subtitles: NO re-encoding (fast, no quality loss)",
                        variable=self.s_mode, value="soft").pack(anchor="w")
        ttk.Label(left, text="Viewers can switch them on or off. Existing subtitle tracks in the video are not kept.",
                  style="Hint.TLabel", wraplength=520, justify="left").pack(anchor="w", padx=22)
        c = ttk.Frame(left)
        c.pack(anchor="w", padx=22, pady=2)
        ttk.Label(c, text="Output format:").pack(side="left")
        ttk.Combobox(c, textvariable=self.s_cont, values=["Auto", "MP4", "MKV"], state="readonly",
                     width=7).pack(side="left", padx=4)
        ttk.Label(c, text="Auto = MP4 when possible. MKV keeps styled (ASS) subtitles exactly.",
                  style="Hint.TLabel").pack(side="left")
        ttk.Radiobutton(left, text="Burn into the picture: re-encodes the video (hard subs, always visible)",
                        variable=self.s_mode, value="burn").pack(anchor="w", pady=(8, 0))
        ttk.Label(left, text="Uses the first subtitle in the list, plus the encoder, quality and speed chosen "
                  "on the Shrink Queue tab.", style="Hint.TLabel", wraplength=520, justify="left").pack(
            anchor="w", padx=22)
        st = ttk.Frame(left)
        st.pack(anchor="w", padx=22, pady=2)
        ttk.Label(st, text="Text size %:").pack(side="left")
        ttk.Spinbox(st, from_=2, to=15, textvariable=self.s_size, width=4).pack(side="left", padx=3)
        ttk.Label(st, text="Bottom margin %:").pack(side="left", padx=(8, 0))
        ttk.Spinbox(st, from_=0, to=30, textvariable=self.s_margin, width=4).pack(side="left", padx=3)
        ttk.Label(st, text="Colour:").pack(side="left", padx=(8, 0))
        ttk.Combobox(st, textvariable=self.s_color, values=list(SUB_COLORS), state="readonly", width=10).pack(
            side="left", padx=3)
        ttk.Checkbutton(st, text="Bold", variable=self.s_bold).pack(side="left", padx=8)
        ttk.Label(left, text="(Style options don't apply to ASS/SSA files; they keep their own styling.)",
                  style="Hint.TLabel").pack(anchor="w", padx=22)
        pv = ttk.Frame(left)
        pv.pack(anchor="w", padx=22, pady=2)
        ttk.Label(pv, text="Preview at:").pack(side="left")
        ttk.Entry(pv, textvariable=self.s_prev_t, width=10).pack(side="left", padx=3)
        ttk.Button(pv, text="Preview frame", command=self.sub_preview).pack(side="left", padx=3)

        b = ttk.Frame(f)
        b.pack(fill="x", pady=4)
        self.s_btn = ttk.Button(b, text="▶ Start", command=self.start_subs)
        self.s_btn.pack(side="left")
        self.s_stop = ttk.Button(b, text="■ Stop", command=self.stop_subs, state="disabled")
        self.s_stop.pack(side="left", padx=4)
        ttk.Label(b, text="Your video is never changed. The result is a new file.", style="Hint.TLabel").pack(
            side="left", padx=8)
        self.s_bar = ttk.Progressbar(f, maximum=100)
        self.s_bar.pack(fill="x", pady=3)
        self.s_lbl = ttk.Label(f, text="", wraplength=900, justify="left")
        self.s_lbl.pack(anchor="w")

    def browse_sub_video(self):
        fn = filedialog.askopenfilename(filetypes=[("Video", "*.mp4 *.mkv *.flv *.ts *.mov *.m4v *.avi"),
                                                   ("All", "*.*")])
        if fn:
            self.s_video.set(fn)

    def add_sub_files(self):
        fns = filedialog.askopenfilenames(filetypes=[SUB_DIALOG, ("All files", "*.*")])
        if fns:
            self.add_sub_paths([Path(f) for f in fns])

    def add_sub_paths(self, paths):
        bad = []
        for pth in paths:
            pth = Path(pth)
            if any(r["path"] == pth for r in self.sub_rows.values()):
                continue
            try:
                codec, kind = probe_subtitle(pth)
            except Exception as ex:
                bad.append(f"{pth.name}: {ex}")
                continue
            lang = guess_lang(pth)
            iid = self.tree_s.insert("", "end", text=pth.name,
                                     values=(SUB_NAMES.get(codec, codec), lang, LANGS.get(lang, "")))
            self.sub_rows[iid] = dict(path=pth, codec=codec, kind=kind, lang=lang, title=LANGS.get(lang, ""))
            self.sub_order.append(iid)
        if bad:
            messagebox.showwarning("Subtitles", "Couldn't add:\n\n" + "\n".join(bad))

    def remove_subs(self):
        if self.busy:
            return
        for iid in self.tree_s.selection():
            self.sub_rows.pop(iid, None)
            if iid in self.sub_order:
                self.sub_order.remove(iid)
            self.tree_s.delete(iid)

    def on_sub_select(self, _=None):
        sel = [i for i in self.tree_s.selection() if i in self.sub_rows]
        if len(sel) == 1:
            self.s_lang.set(self.sub_rows[sel[0]]["lang"])
            self.s_title.set(self.sub_rows[sel[0]]["title"])

    def apply_sub_edit(self):
        lang = self.s_lang.get().strip().lower()
        if not re.fullmatch(r"[a-z]{3}", lang):
            return messagebox.showwarning("Language", "Use a 3-letter language code such as eng, spa, fra, jpn "
                                          "(or und if unknown).")
        for iid in self.tree_s.selection():
            if iid in self.sub_rows:
                self.sub_rows[iid].update(lang=lang, title=self.s_title.get().strip())
                self.tree_s.set(iid, "lang", lang)
                self.tree_s.set(iid, "title", self.s_title.get().strip())

    def drop_subs(self, paths):
        vids = [Path(p) for p in paths if Path(p).is_file() and Path(p).suffix.lower() in VIDEO_EXT]
        subs = [Path(p) for p in paths if Path(p).is_file() and Path(p).suffix.lower() not in VIDEO_EXT]
        if vids:
            self.s_video.set(str(vids[0]))
        if subs:
            self.add_sub_paths(subs)
        if not vids and not subs:
            messagebox.showinfo("Subtitles", "Drop a video and/or subtitle files here.")

    def sub_job_cfg(self):
        return dict(enc=PRESETS[self.enc.get()][0], q=self.q_val.get(), speed=SPEEDS.index(self.speed.get()),
                    ten=self.ten.get(), chapters=self.chapters.get(), copy=self.copy_audio.get())

    def sub_ready(self):
        """-> (video Path, [rows in order]) or None after telling the user what is missing."""
        video = Path(self.s_video.get().strip().strip('"'))
        if not video.is_file():
            messagebox.showwarning("Subtitles", "Pick a video file first.")
            return None
        rows = [dict(self.sub_rows[i]) for i in self.sub_order if i in self.sub_rows]
        if not rows:
            messagebox.showwarning("Subtitles", "Add at least one subtitle file.")
            return None
        return video, rows

    def sub_style(self):
        try:
            return int(self.s_size.get()), int(self.s_margin.get()), self.s_color.get(), bool(self.s_bold.get())
        except Exception:
            messagebox.showwarning("Style", "Text size and margin must be whole numbers.")
            return None

    def sub_preview(self):
        got, style = self.sub_ready(), self.sub_style()
        if not got or not style:
            return
        video, rows = got
        try:
            t = parse_t(self.s_prev_t.get())
        except ValueError:
            return messagebox.showwarning("Preview", "Type a time like 00:01:30")
        if rows[0]["kind"] == "picture":
            return messagebox.showinfo("Preview", "Preview isn't available for picture-based subtitles.")

        def work():
            tmp = Path(tempfile.mkdtemp(prefix="vodsubs_"))
            try:
                x = dict(rows[0])
                x["tmp"] = tmp / ("p0" + (x["path"].suffix.lower() or ".srt"))
                normalize_text_sub(x["path"], x["tmp"])
                vs = video_stream(probe(video))
                w, h = fit_size(int(vs["width"]), int(vs["height"]), SUB_PW, SUB_PH)
                data = grab_sub_frame(video, tmp, x, t, w, h, *style)
                self.q.put(("sprev", data, w, h))
            except Exception as ex:
                self.q.put(("sprev", None, str(ex)[:120], 0))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        self.s_lbl.config(text="Rendering preview...")
        threading.Thread(target=work, daemon=True).start()

    def start_subs(self):
        got, style = self.sub_ready(), self.sub_style()
        if self.busy:
            return messagebox.showinfo("Busy", "Another job is running. Wait for it to finish or stop it.")
        if not got or not style:
            return
        video, rows = got
        try:
            container = resolve_container(self.s_cont.get(), video, rows) if self.s_mode.get() == "soft" else "mp4"
            cfg = self.sub_job_cfg()
        except Exception as ex:
            return messagebox.showwarning("Subtitles", str(ex))
        for x in rows:
            if not re.fullmatch(r"[a-z]{3}", x["lang"]):
                return messagebox.showwarning("Language", f"'{x['lang']}' is not a 3-letter code (use eng, spa...).")
        job = dict(video=video, rows=rows, mode=self.s_mode.get(), container=container, cfg=cfg, style=style,
                   default=self.s_default.get(), out=self.s_out.get().strip())
        self.eng, self.busy = Engine(), True
        self.s_btn.config(state="disabled")
        self.s_stop.config(state="normal")
        self.s_bar["value"] = 0
        self.s_lbl.config(text="Working...")
        self.worker = threading.Thread(target=self.subs_work, args=(job,), daemon=True)
        self.worker.start()

    def stop_subs(self):
        if self.eng and messagebox.askyesno("Stop?", "Stop now? The unfinished file is discarded. "
                                            "Your video is not changed."):
            self.eng.stop()

    def subs_work(self, job):
        P, eng = self.q.put, self.eng
        video, rows, tmp = Path(job["video"]).resolve(), job["rows"], Path(tempfile.mkdtemp(prefix="vodsubs_"))
        part, encoded = None, False
        try:
            info = probe(video)
            total = dur_of(info)
            prepared = []
            for i, x in enumerate(rows):
                x = dict(x)
                if x["kind"] == "text":
                    x["tmp"] = tmp / f"s{i}{x['path'].suffix.lower() or '.srt'}"
                    normalize_text_sub(x["path"], x["tmp"])
                else:
                    x["tmp"] = x["path"]          # picture subtitles are used in place (.idx needs its .sub)
                prepared.append(x)
            od = Path(job["out"]).resolve() if job["out"] else video.parent
            od.mkdir(parents=True, exist_ok=True)
            if job["mode"] == "soft":
                ext, tag, cont = (".mp4", "_subs", "mp4") if job["container"] == "mp4" else (".mkv", "_subs", "mkv")
            else:
                ext, tag, cont = ".mp4", "_hardsubs", "mp4"
            out, n = od / f"{video.stem}{tag}{ext}", 2
            while out.exists() or check_name(out).exists():
                out, n = od / f"{video.stem}{tag} ({n}){ext}", n + 1
            part = out.with_name(out.name + ".part")
            if job["mode"] == "soft":
                cmd = build_soft_cmd(video, prepared, cont, job["default"], part)
                cwd = None
                P(("log", f"Subtitles: merging {len(prepared)} track(s) into {out.name} without re-encoding"))
            else:
                cmd = build_burn_cmd(video, prepared[0], info, job["cfg"], part, *job["style"])
                cwd = str(tmp)
                P(("log", f"Subtitles: burning '{prepared[0]['path'].name}' into {out.name} (re-encoding)"))
            eng.run(cmd, total, lambda f, e, sp: P(("sprog", f, e, sp)), cwd=cwd)
            encoded = True                      # from here the output is never auto-deleted
            problems = []
            oi = probe(part)
            if abs(dur_of(oi) - total) > max(2.0, total * 0.0005):
                problems.append(f"length differs: {fmt(total)} vs {fmt(dur_of(oi))}")
            if job["mode"] == "soft":
                got = sum(1 for sx in oi["streams"] if sx["codec_type"] == "subtitle")
                if got != len(prepared):
                    problems.append(f"expected {len(prepared)} subtitle track(s), found {got}")
                vin = sum(1 for sx in info["streams"] if sx["codec_type"] == "video")
                vout = sum(1 for sx in oi["streams"] if sx["codec_type"] == "video")
                if vout != vin:
                    problems.append(f"video tracks changed ({vin} -> {vout})")
            if problems:
                keep = check_name(out)
                part.replace(keep)
                P(("sdone", "CHECK FILE: " + "; ".join(problems) + f". Kept as {keep.name}.", False))
            else:
                part.replace(out)
                P(("sdone", f"Done → {out}", True))
        except InterruptedError:
            if encoded and part and part.exists():
                keep = check_name(out)
                part.replace(keep)
                P(("sdone", f"Stopped after the file was complete. Kept as {keep.name}.", False))
            else:
                if part:
                    part.unlink(missing_ok=True)
                P(("sdone", "Stopped. The unfinished file was removed.", False))
        except Exception as ex:
            if encoded and part and part.exists():
                keep = check_name(out)
                part.replace(keep)
                P(("sdone", f"CHECK FILE: {ex}. Kept as {keep.name}.", False))
            else:
                if part:
                    part.unlink(missing_ok=True)
                P(("sdone", f"Failed: {str(ex)[:300]}", False))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ---------- event pump ----------
    def poll(self):
        try:
            while True:
                ev = self.q.get_nowait()
                k = ev[0]
                if k == "row":
                    self.tree.set(ev[1], ev[2], ev[3])
                elif k == "len":
                    if ev[1] in self.jobs:                    # the row may have been removed meanwhile
                        self.tree.set(ev[1], "dur", ev[2])
                elif k == "log":
                    self.say(ev[1])
                elif k == "prog":
                    _, name, f, eta, sp, ov, iid = ev
                    self.cur_bar["value"] = f * 100
                    self.cur_lbl.config(text=f"{name}  ·  {f * 100:.1f}%  ·  ETA {fmt(eta)}  ·  speed {sp}"
                                             + self.est_text)
                    self.all_bar["value"] = ov * 100
                    self.all_lbl.config(text=f"Overall: {ov * 100:.1f}%" + self.est_all)
                    self.tree.set(iid, "status", f"Encoding {f * 100:.0f}%")
                elif k == "est":
                    _, proj, free, queue_out, low = ev
                    self.est_text = f"  ·  projected size ~{gb(proj)}" + ("  ·  ⚠ LOW DISK SPACE" if low else "")
                    self.est_all = f"  ·  queue output ~{gb(queue_out)}  ·  {gb(free)} free"
                elif k == "tprog":
                    self.t_bar["value"] = ev[1] * 100
                    self.t_lbl.config(text=ev[2])
                elif k == "tdone":
                    self.busy = False
                    self.t_btn.config(state="normal")
                    self.t_stop.config(state="disabled")
                    self.t_folder = ev[3]
                    self.t_open.config(state="normal" if ev[3] else "disabled")
                    self.t_lbl.config(text="Finished" if ev[2] else "Stopped")
                    self.t_res.config(text=ev[1])
                    self.say("Sample test: " + ev[1].splitlines()[0][:150])
                elif k == "vprog":
                    _, name, f, eta, sp, iid = ev
                    self.cur_bar["value"] = f * 100
                    self.cur_lbl.config(text=f"DEEP VERIFY (checking for glitches, then the file is finalized)  ·  "
                                             f"{f * 100:.1f}%  ·  ETA {fmt(eta)}  ·  speed {sp}")
                    self.tree.set(iid, "status", f"Deep verify {f * 100:.0f}%")
                elif k == "finish":
                    self.est_text = self.est_all = ""
                    self.busy = False
                    self.go.config(state="normal")
                    self.stop.config(state="disabled")
                    self.save_log_btn.config(state="normal")
                    self.cur_lbl.config(text="Idle")
                    self.say(ev[1])
                    messagebox.showinfo("Queue finished", ev[1])
                    if ev[2]:
                        self.say("Shutting down in 60 s (run 'shutdown /a' to abort)")
                        subprocess.Popen(["shutdown", "/s", "/t", "60"], creationflags=NOWIN)
                elif k == "encs":
                    good, bad = ev[1], ev[2]
                    if good:
                        self.enc_box.config(values=good)
                        if self.enc.get() not in good:
                            self.enc.set(good[0])
                            self.apply_preset()
                    self.say("Encoders ready: " + ", ".join(g.split(" (")[0] for g in good))
                    for label, why in bad:
                        self.say(f"Not available here: {label.split(' (')[0]} ({why})")
                elif k == "kfinfo":
                    t, kf = ev[1], ev[2]
                    gap = t - kf
                    if gap < 0.002:
                        txt = "START is exactly on a keyframe: the cut begins right there."
                    elif self.c_snap.get():
                        txt = (f"Cut will begin at the keyframe {fmt_ms(kf)} ({gap:.2f} s before your START) "
                               f"so the first frame is clean.")
                    else:
                        txt = (f"Nearest keyframe is {fmt_ms(kf)}, {gap:.2f} s earlier. Starting between keyframes "
                               f"can leave a frozen/garbled start in some players.")
                    self.kf_lbl.config(text=txt)
                elif k == "kfsnap":
                    self.c_start.set(fmt_ms(ev[1]))
                    self.stop_play()
                    self.seek(ev[1])
                    self.kf_lbl.config(text="START snapped to the keyframe shown.")
                elif k == "kfjump":
                    if ev[1] is None:
                        self.kf_lbl.config(text="No keyframe found in that direction.")
                    else:
                        self.stop_play()
                        self.seek(ev[1])
                elif k == "cprog":
                    self.c_bar["value"] = ev[1] * 100
                    self.c_lbl.config(text=f"{ev[1] * 100:.0f}%  ·  speed {ev[3]}")
                elif k == "sprog":
                    self.s_bar["value"] = ev[1] * 100
                    self.s_lbl.config(text=f"{ev[1] * 100:.0f}%  ·  ETA {fmt(ev[2])}  ·  speed {ev[3]}")
                elif k == "sdone":
                    self.busy = False
                    self.s_btn.config(state="normal")
                    self.s_stop.config(state="disabled")
                    ok = bool(ev[2])
                    if ok:
                        self.s_bar["value"] = 100
                    self.s_lbl.config(text=ev[1])
                    self.say(ev[1])
                    if not ok:
                        messagebox.showwarning("Subtitles", ev[1])
                elif k == "sprev":
                    if ev[1] is None:
                        self.s_lbl.config(text="Preview failed: " + (str(ev[2]) if isinstance(ev[2], str) else
                                                                      "couldn't render that frame"))
                    else:
                        try:
                            img = tk.PhotoImage(width=ev[2], height=ev[3], data=ev[1], format="PPM")
                            self._simg = img
                            if self.s_canvas_img is None:
                                self.s_canvas.delete(self.s_canvas_txt)
                                self.s_canvas_img = self.s_canvas.create_image(SUB_PW // 2, SUB_PH // 2, image=img)
                            else:
                                self.s_canvas.itemconfigure(self.s_canvas_img, image=img)
                            self.s_lbl.config(text="Preview ready. This is how the burned-in result will look.")
                        except Exception as ex:
                            self.s_lbl.config(text=f"Preview couldn't draw: {ex}")
                elif k == "cdone":
                    self.busy = False
                    self.c_btn.config(state="normal")
                    self.c_bar["value"] = 100 if ev[1].startswith("Done") else self.c_bar["value"]
                    self.c_lbl.config(text=ev[1])
        except queue.Empty:
            pass
        self.after(100, self.poll)


if __name__ == "__main__":
    app = App()
    app.apply_preset()
    app.mainloop()
