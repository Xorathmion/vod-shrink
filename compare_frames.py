#!/usr/bin/env python3
"""Compare an original video with its shrunken copy, frame by frame, WITHOUT re-encoding anything.

    python compare_frames.py "original.mp4" "shrunk.mp4"

It reads the frame times of both files (ffprobe, no decoding), lines the frames up and writes a report with the
time in the video of every frame that has no partner. The report is saved next to the new file as
"<new file>.compare.txt" and a summary is printed. Nothing is modified or deleted.
It uses the same code as VOD Shrink's verify log, so it needs vodshrink_gui.py in the same folder.
"""
import sys
import time
from pathlib import Path

import vodshrink_gui as vg


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    src, out = Path(argv[1]), Path(argv[2])
    for f in (src, out):
        if not f.is_file():
            print(f"Can't find: {f}")
            return 2
    t0 = time.time()
    print(f"Reading frame times of the original ({src.stat().st_size / 1e9:.1f} GB) ... this reads the whole file once")
    S = vg.video_pts(src)
    print(f"  {len(S):,} frames in {time.time() - t0:.0f} s")
    t1 = time.time()
    print(f"Reading frame times of the new file ({out.stat().st_size / 1e9:.1f} GB) ...")
    O = vg.video_pts(out)
    print(f"  {len(O):,} frames in {time.time() - t1:.0f} s")
    summary, rep = vg.locate_frame_differences(S, O)
    report = out.with_name(out.name + ".compare.txt")
    lines = [f"VOD Shrink {vg.APP_VERSION} frame comparison, written {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"Original: {src}", f"New file: {out}",
             f"Frames: original {len(S):,}, new {len(O):,} ({len(O) - len(S):+,})", "", "Result: " + summary] + rep
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\nResult: " + summary)
    print(f"Full report: {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
