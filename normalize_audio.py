#!/usr/bin/env python3
"""Lake Effect: level-match the game's audio files in media/ (needs ffmpeg). Free, local.

  python3 normalize_audio.py            # amb_ to -24 LUFS, mus_ to -20, sfx_ to -22, vo_ to -16
  python3 normalize_audio.py --dry-run  # only measure

Applies one fixed gain per file (no dynamic compression, so loops stay seamless), lowered when
needed to keep peaks under -1 dBFS. The file before levelling is kept in media/unlevelled/, and
media/levels.json remembers each result, so running it again never stacks gain. If you copy a
different take over media/<key>.mp3, the next run levels that take instead.
"""
import glob, hashlib, json, os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = {"amb_": -24.0, "mus_": -20.0, "sfx_": -22.0, "vo_": -16.0}


def measure(path):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=sample", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", out)
    p = re.findall(r"Peak:\s+(-?[\d.inf]+) dBFS", out)
    return float(i[-1]) if i else None, float(p[-1]) if p and p[-1] != "-inf" else None


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    media = os.path.join(HERE, "media")
    raw_dir, lv = os.path.join(media, "unlevelled"), os.path.join(media, "levels.json")
    levels = json.load(open(lv)) if os.path.exists(lv) else {}
    md5 = lambda f: hashlib.md5(open(f, "rb").read()).hexdigest()
    for final in sorted(glob.glob(os.path.join(media, "*.mp3"))):
        key = os.path.basename(final)[:-4]
        tgt = next((v for k, v in TARGET.items() if key.startswith(k)), None)
        if tgt is None: continue
        src = os.path.join(raw_dir, key + ".mp3")
        if levels.get(key) != md5(final):  # new or replaced since the last run: level this file
            if dry: src = final
            else: os.makedirs(raw_dir, exist_ok=True); shutil.copy(final, src)
        lufs, peak = measure(src)
        if lufs is None or lufs < -70: print(f"skip  {key} (silent or unreadable)"); continue
        gain = tgt - lufs
        if peak is not None and peak + gain > -1.0: gain = -1.0 - peak
        print(f"{key:26} {lufs:6.1f} LUFS -> {lufs + gain:6.1f}  (gain {gain:+.1f} dB)")
        if dry: continue
        tmp = final + ".tmp.mp3"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-af", f"volume={gain:.2f}dB",
                        "-b:a", "128k", tmp], check=True)
        os.replace(tmp, final)
        levels[key] = md5(final)
    if not dry: json.dump(levels, open(lv, "w"), indent=1)
