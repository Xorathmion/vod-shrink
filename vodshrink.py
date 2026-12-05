#!/usr/bin/env python3
"""
vodshrink - batch-shrink and losslessly cut long VODs with ffmpeg.

  python vodshrink.py shrink D:\\VODs --out E:\\Shrunk --encoder x265
  python vodshrink.py shrink D:\\VODs --encoder nvenc --dry-run
  python vodshrink.py cut vod.mp4 --start 01:00:00 --end 02:30:00
  python vodshrink.py cut vod.mp4 --split 3600        # 1-hour pieces, no re-encode

Requires ffmpeg + ffprobe on PATH. Python 3.8+. No other dependencies.
"""
import argparse, json, subprocess, sys, time
from pathlib import Path

VIDEO_EXT = {".mp4", ".mkv", ".flv", ".ts", ".mov", ".m4v", ".avi"}
MP4_AUDIO_OK = {"aac", "mp3", "ac3", "eac3", "alac"}
DEFAULT_Q = {"x265": 23, "nvenc": 25, "x264": 21}


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json",
                        "-show_format", "-show_streams", str(path)],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "ffprobe failed")
    return json.loads(r.stdout)


def count_frames(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                        "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    txt = r.stdout.strip().split()
    if r.returncode or not txt or not txt[0].isdigit():
        raise RuntimeError("couldn't count frames")
    return int(txt[0])


FRAME_SLACK = 10     # a few frames off: keep the file and the original; more than this: treat as damage


def duration(info):
    return float(info["format"].get("duration") or 0)


def video_args(enc, q):
    q = str(q)
    if enc == "x265":    # best size/quality, slowest (CPU)
        return ["-c:v", "libx265", "-preset", "slow", "-crf", q, "-pix_fmt", "yuv420p",
                "-tag:v", "hvc1", "-x265-params", "log-level=error"]
    if enc == "nvenc":   # fast (GPU), a bit larger than x265 at same quality
        return ["-c:v", "hevc_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr",
                "-cq", q, "-b:v", "0", "-multipass", "fullres", "-spatial-aq", "1",
                "-pix_fmt", "yuv420p", "-tag:v", "hvc1"]
    return ["-c:v", "libx264", "-preset", "slow", "-crf", q, "-pix_fmt", "yuv420p"]


def audio_args(info, reencode):
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if a is None:
        return ["-an"]
    if not reencode and a["codec_name"] in MP4_AUDIO_OK:
        return ["-c:a", "copy"]          # copying is the safest way to keep A/V sync
    return ["-c:a", "aac", "-b:a", "160k"]


FATAL_PATTERNS = ("invalid data found", "invalid nal", "error splitting", "error while decoding",
                  "error submitting packet", "corrupt", "missing reference picture", "non-existing pps",
                  "decode_slice_header", "moov atom not found", "error opening input", "concealing",
                  "truncated", "invalid frame", "no frame!", "mmco", "illegal")


def classify_verify(lines):
    """(real_damage, harmless_warnings). Metadata notes like 'Referenced QT chapter track not found'
    are warnings and never cause a finished encode to be thrown away."""
    bad, warn = [], []
    for ln in lines:
        (bad if any(p in ln.lower() for p in FATAL_PATTERNS) else warn).append(ln)
    return bad, warn


HARMLESS_PATTERNS = ("non monotonically increasing dts", "non-monotonic", "referenced qt chapter track",
                     "last message repeated")


def unknown_warnings(warns):
    """Warnings seen on real Twitch VODs that say nothing about damage do not block --delete-original."""
    return [w for w in warns if not any(p in w.lower() for p in HARMLESS_PATTERNS)]


def fmt(sec):
    return f"{int(sec // 3600):02d}:{int(sec % 3600 // 60):02d}:{int(sec % 60):02d}"


def run_ffmpeg(cmd, total, label):
    """Run ffmpeg, print a one-line progress readout."""
    p = subprocess.Popen(cmd + ["-progress", "pipe:1", "-nostats"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    start = time.time()
    try:
        for line in p.stdout:
            if line.startswith("out_time_us=") and total:
                try:
                    done = int(line.split("=")[1]) / 1e6
                except ValueError:
                    continue
                pct = min(100, done / total * 100)
                el = time.time() - start
                eta = el / pct * (100 - pct) if pct > 0.5 else 0
                print(f"\r  {label}: {pct:5.1f}%  {fmt(done)}/{fmt(total)}  ETA {fmt(eta)}   ",
                      end="", flush=True)
        err = p.stderr.read()
        p.wait()
    except KeyboardInterrupt:
        p.kill()
        raise
    print()
    if p.returncode:
        raise RuntimeError(err.strip()[-800:])


def shrink_one(src, dst, args):
    info = probe(src)
    if not any(s["codec_type"] == "video" for s in info["streams"]):
        raise RuntimeError("no video stream")
    total = duration(info)
    part = dst.with_name(dst.name + ".part")
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = (["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", str(src),
            "-map", "0:v:0", "-map", "0:a:0?", "-dn", "-sn",
            "-map_chapters", "-1" if getattr(args, "drop_chapters", False) else "0",
            "-fps_mode", "passthrough"]       # keep original frame timing -> no drift
           + video_args(args.encoder, args.quality or DEFAULT_Q[args.encoder])
           + audio_args(info, args.reencode_audio)
           + ["-f", "mp4", str(part)])
    try:
        run_ffmpeg(cmd, total, "encoding")
    except BaseException:
        part.unlink(missing_ok=True)      # incomplete encode: nothing worth keeping
        raise
    # From here the finished encode is NEVER deleted automatically.
    problems, warn, fc_note = [], [], []
    try:
        out = probe(part)
        if abs(duration(out) - total) > max(2.0, total * 0.0005):
            problems.append(f"duration mismatch: {total:.1f}s vs {duration(out):.1f}s")
        try:
            sn, on = count_frames(src), count_frames(part)
            if sn != on:
                msg = f"frame count differs: source {sn:,}, output {on:,} ({on - sn:+,})"
                if abs(on - sn) <= FRAME_SLACK:
                    fc_note.append(msg)
                    print("  note: " + msg)
                else:
                    problems.append(msg)
        except Exception as e:
            print(f"  frame count check skipped: {e}")
        if args.deep_verify:
            print("  deep-verifying (full decode)...")
            r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(part), "-map", "0:v:0",
                                "-map", "0:a:0?", "-f", "null", "-"], capture_output=True, text=True)
            lines = [ln for ln in r.stderr.splitlines() if ln.strip()]
            bad, warn = classify_verify(lines)
            if lines:
                dst.with_name(dst.name + ".verify.log").write_text("\n".join(lines), encoding="utf-8")
            if warn:
                print(f"  {len(warn)} harmless warning(s) ignored, e.g. {warn[0][:90]}")
            if bad:
                problems.append(f"{len(bad)} decode error(s), first: {bad[0][:90]}")
    except BaseException as e:
        problems.append(f"verification could not finish: {e}")
    if problems:
        keep = dst.with_name(dst.stem + "_CHECK-ME" + dst.suffix)
        part.replace(keep)
        print(f"  CHECK FILE: {'; '.join(problems)}\n  Kept as {keep.name}. Original untouched.")
        return src.stat().st_size, src.stat().st_size
    old, new = src.stat().st_size, part.stat().st_size
    if new >= old:
        part.unlink()
        print(f"  output not smaller ({new/1e9:.2f} GB >= {old/1e9:.2f} GB); keeping original")
        return old, old
    part.replace(dst)
    print(f"  {old/1e9:.2f} GB -> {new/1e9:.2f} GB  (saved {100 - new/old*100:.0f}%)")
    if args.delete_original and (unknown_warnings(warn) or fc_note):
        print("  original KEPT (unfamiliar verification warning; delete it yourself once you've checked the output)")
    elif args.delete_original:
        src.unlink()
        print("  original deleted")
    return old, new


def cmd_shrink(args):
    root = Path(args.input)
    files = [root] if root.is_file() else sorted(
        p for p in root.rglob("*") if p.suffix.lower() in VIDEO_EXT and ".part" not in p.name)
    base = root.parent if root.is_file() else root
    out_root = Path(args.out) if args.out else None
    tot_old = tot_new = 0
    failed = []
    for i, src in enumerate(files, 1):
        if out_root:
            dst = out_root / src.relative_to(base).with_suffix(".mp4")
        else:
            dst = src.with_name(src.stem + f"_{args.encoder}.mp4")
        if src.resolve() == dst.resolve() or dst.exists() or src.stem.endswith(f"_{args.encoder}"):
            print(f"[{i}/{len(files)}] skip (already done): {src.name}")
            continue
        print(f"[{i}/{len(files)}] {src}")
        if args.dry_run:
            print(f"  would write {dst}")
            continue
        try:
            o, n = shrink_one(src, dst, args)
            tot_old += o
            tot_new += n
        except KeyboardInterrupt:
            print("\nInterrupted; partial file removed. Re-run to resume (finished files are skipped).")
            break
        except Exception as e:
            print(f"  FAILED: {e}")
            failed.append(src)
    if tot_old:
        print(f"\nTotal: {tot_old/1e9:.1f} GB -> {tot_new/1e9:.1f} GB "
              f"(saved {(tot_old-tot_new)/1e9:.1f} GB)")
    for f in failed:
        print("failed:", f)


def cmd_cut(args):
    src = Path(args.input)
    total = duration(probe(src))
    base = ["ffmpeg", "-hide_banner", "-nostdin", "-y"]
    if args.split:
        pattern = str(src.with_name(src.stem + "_part%03d.mp4"))
        run_ffmpeg(base + ["-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                           "-f", "segment", "-segment_time", str(args.split),
                           "-reset_timestamps", "1", pattern], total, "splitting")
        print("Wrote", pattern)
        return
    dst = Path(args.out) if args.out else src.with_name(
        f"{src.stem}_cut_{(args.start or '0').replace(':', '-')}.mp4")
    cmd = base[:]
    if args.start:
        cmd += ["-ss", args.start]            # before -i = fast seek
    cmd += ["-i", str(src)]
    if args.end:
        cmd += ["-to", args.end]
    cmd += ["-map", "0:v:0", "-map", "0:a?", "-c", "copy",
            "-avoid_negative_ts", "make_zero", str(dst)]
    run_ffmpeg(cmd, total, "cutting")
    print("Wrote", dst)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("shrink", help="re-encode a file or whole folder tree smaller")
    s.add_argument("input")
    s.add_argument("--out", help="output root (mirrors folder structure); default: beside source")
    s.add_argument("--encoder", choices=["x265", "nvenc", "x264"], default="x265")
    s.add_argument("--quality", type=int, help="CRF/CQ; lower = better/larger "
                   "(defaults: x265 23, nvenc 25, x264 21)")
    s.add_argument("--reencode-audio", action="store_true", help="AAC 160k instead of copying audio")
    s.add_argument("--deep-verify", action="store_true", help="full-decode check of each output (slow)")
    s.add_argument("--delete-original", action="store_true",
                   help="delete source ONLY after output verified and smaller")
    s.add_argument("--drop-chapters", action="store_true",
                   help="do not copy chapter markers (they are kept by default)")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_shrink)

    c = sub.add_parser("cut", help="lossless cut/split (no re-encode)")
    c.add_argument("input")
    c.add_argument("--start", help="HH:MM:SS")
    c.add_argument("--end", help="HH:MM:SS")
    c.add_argument("--split", type=int, help="split into pieces of N seconds")
    c.add_argument("--out")
    c.set_defaults(fn=cmd_cut)

    args = ap.parse_args()
    for t in ("ffmpeg", "ffprobe"):
        if subprocess.run([t, "-version"], capture_output=True).returncode:
            sys.exit(f"{t} not found on PATH")
    args.fn(args)


if __name__ == "__main__":
    main()
