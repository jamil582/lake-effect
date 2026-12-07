#!/usr/bin/env python3
"""Lake Effect: assemble the 60-second trailer with ffmpeg. Spends no credits.

  python3 trailer/build_trailer.py            # from the lake-effect folder: 1080p
  python3 trailer/build_trailer.py --quick    # 960x540 preview, much faster

Pictures: each shot uses the first file it finds in media/, media/takes/, then picks/.
A shot with no file renders as a labelled placeholder card, so the cut always runs 60 s.

Voices: each shot names a line from voice_lines.json and which of its sentences to use.
The script finds the pauses between sentences in media/<key>.mp3 and cuts there, so the
trailer can use part of a line. A voice may run past its shot into the next one; it never
overlaps the next voice. Missing voice files are skipped. Subtitles are always burned in.
Optional: media/mus_trailer.mp3 (or .wav) plays under everything as the music bed.
Needs ffmpeg and ffprobe (on a Mac: brew install ffmpeg).
"""
import json, os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "trailer", "lake_effect_trailer.mp4")
QUICK = "--quick" in sys.argv
W, H = (960, 540) if QUICK else (1920, 1080)
FPS = 24
BONE, INK = "0xE6DFD2", "0x121417"
GAP = 0.25          # seconds between joined sentences
VO_GAP = 0.15       # minimum gap between one voice ending and the next starting

# (seconds, picture candidates, motion, voice key, sentence numbers (0-based) or None for all,
#  subtitle, card text, placeholder label)
SHOTS = [
    (2, None, "none", None, None, "", "", None),
    (4, ["s1_cherry_beach"], "push", "vo_ines_a2", [2], "INES: Third one in five weeks.", "", None),
    (2, ["trailer_r1"], "push", "vo_rowan_title", [0], "ROWAN: My name is Rowan Ashe.", "", "R1  Rowan at the tape line"),
    (4, ["trailer_t1"], "none", "vo_rowan_title", [1], "ROWAN: I read poisons for a living.", "", "T1  The token"),
    (3, ["c_ines", "seed_ines"], "push", "vo_ines_a4", None, "INES: Wallet says Dale Pruitt. That name ring a bell?", "", None),
    (2, None, "none", None, None, "", "ROWAN ASHE IS RELIABLE", None),
    (5, ["trailer_t2"], "push", "vo_rowan_title", [5, 6], "ROWAN: One name on every page. Every one of them walked.", "", "T2  The ledger"),
    (3, ["map_toronto"], "push", "vo_rowan_title", [8], "ROWAN: Writing the name down was enough.", "", None),
    (2, None, "none", "vo_rowan_title", [9], "ROWAN: Until the bodies began to match it.", "", None),
    (2, None, "none", None, None, "", "THREE BODIES. ONE LIST.", None),
    (3, ["c_gord", "c_gord_t2"], "drift", "vo_gord_k2", [2], "GORD: Then last month somebody buys four hundred.", "", None),
    (2, ["c_morrow"], "push", "vo_morrow_v3", [0], "MORROW: Three vials, last month.", "", "Dr. Morrow portrait"),
    (4, ["c_theo"], "none", "vo_theo_b2", [3, 4], "THEO: Also, I made you a coffee. Double-double.", "", "Theo at the Centre"),
    (3, ["gameplay_meter"], "none", "vo_ines_p40", [2], "INES: Where were you?", "", "Gameplay: suspicion meter passing 40"),
    (3, ["c_ines_hard", "seed_ines"], "tight", "vo_ines_p70", [0], "INES: I'm pulling you off the case, Rowan.", "", None),
    (4, ["trailer_t3"], "none", "vo_theo_t3", [2, 3], "THEO: Somebody has to keep the books even. Like a ledger.", "", "T3  Page twelve"),
    (2, ["s5_spit"], "push", None, None, "", "", None),
    (2, ["trailer_r2", "trailer_r2_t2"], "none", None, None, "", "", "R2  Rowan walks into the headlights"),
    (3, ["c_theo_spit", "c_theo_spit_t2"], "push", "vo_theo_f2", [0, 3], "THEO: I knew you'd come. I was keeping your books.", "", None),
    (1, ["trailer_r3", "trailer_r3_t2"], "none", None, None, "", "", "R3  Rowan in the headlights"),
    (1, None, "none", None, None, "", "", None),
    (2, ["title_open", "title_open_t2"], "none", None, None, "", "LAKE EFFECT|Rowan writes the names. Someone else finishes them.", None),
    (1, None, "none", None, None, "", "A winter mystery.|Free to play in your browser.", None),
]
# Shot 4 uses all of narration sentence 2, so its subtitle switches to the full sentence when the voice is found.
FULL_SUB = {3: "ROWAN: I read poisons for a living, at the Centre of Forensic Sciences."}

FONTS = ["/System/Library/Fonts/Supplemental/Georgia.ttf", "/Library/Fonts/Georgia.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"]
FONT = next((f for f in FONTS if os.path.exists(f)), None)


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def find(names, exts=("mp4", "png", "jpg")):
    for n in names or []:
        for d in ("media", "media/takes", "picks"):
            for ext in exts:
                p = os.path.join(HERE, d, f"{n}.{ext}")
                if os.path.exists(p): return p
    return None


def duration(p):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]).stdout)


def sentences(text):
    return [s for s in re.split(r"(?<=[.?!])\s+", text.strip()) if s]


def split_points(path, n, texts):
    """Return n (start, end) spans, one per sentence. Each boundary is placed where the text length
    predicts it, then moved to the nearest real pause within 0.8 s (pauses found at loose settings)."""
    total = duration(path)
    err = subprocess.run(["ffmpeg", "-v", "info", "-i", path, "-af", "silencedetect=noise=-32dB:d=0.06", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    sil = list(zip(starts, ends + [total] * (len(starts) - len(ends))))
    lead = sil[0][1] if sil and sil[0][0] < 0.05 else 0.0
    tail = sil[-1][0] if sil and sil[-1][1] >= total - 0.05 else total
    inner = [s for s in sil if s[0] > lead + 0.05 and s[1] < tail - 0.05]
    weights = [len(t) for t in texts]
    edges, used, acc = [lead], set(), 0
    for i in range(n - 1):
        acc += weights[i]
        guess = lead + (tail - lead) * acc / sum(weights)
        best = min((k for k in range(len(inner)) if k not in used and inner[k][0] > edges[-1]),
                   key=lambda k: abs((inner[k][0] + inner[k][1]) / 2 - guess), default=None)
        if best is not None and abs((inner[best][0] + inner[best][1]) / 2 - guess) <= 0.8:
            used.add(best)
            edges += [inner[best][0], inner[best][1]]
        else:
            edges += [guess, guess]
    edges.append(tail)
    return [(edges[2 * i], edges[2 * i + 1]) for i in range(n)]


def build_voice(key, picks, lines, tmp):
    path = find([key], ("mp3", "wav"))
    if not path: return None, "missing"
    if picks is None:
        return path, "whole line"
    sents = sentences(lines[key]["text"])
    spans = split_points(path, len(sents), sents)
    parts = []
    for j, i in enumerate(picks):
        a, b = spans[i]
        seg = os.path.join(tmp, f"{key}_{i}.wav")
        a = max(0.0, a - 0.03)
        run(["ffmpeg", "-y", "-v", "error", "-i", path, "-ss", f"{a:.3f}", "-t", f"{b + 0.08 - a:.3f}",
             "-ar", "48000", "-ac", "2", seg])
        parts.append(seg)
        if j < len(picks) - 1:
            gap = os.path.join(tmp, f"gap_{key}_{j}.wav")
            run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", str(GAP), gap])
            parts.append(gap)
    out = os.path.join(tmp, f"cue_{key}_{'_'.join(map(str, picks))}.wav")
    lst = os.path.join(tmp, out + ".txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in parts))
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, out])
    return out, "sentences " + ", ".join(str(i + 1) for i in picks)


def esc(t):
    return t.replace("\\", "\\\\").replace(":", "\\:").replace("'", "’").replace("%", "\\%").replace(",", "\\,")


def text(t, y, size, color=BONE, box=False):
    f = f"fontfile={FONT}:" if FONT else ""
    b = ":box=1:boxcolor=black@0.45:boxborderw=12" if box else ""
    return f"drawtext={f}text='{esc(t)}':fontsize={size}:fontcolor={color}:x=(w-text_w)/2:y={y}{b}"


def render(i, shot, sub, tmp):
    secs, cands, motion, _, _, _, card, label = shot
    n = secs * FPS
    src = find(cands)
    chain = []
    if src and src.endswith(".mp4"):
        inputs = ["-stream_loop", "-1", "-i", src]
        chain.append(f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}")
    elif src:
        inputs = ["-loop", "1", "-i", src]
        z0, z1 = {"push": (1.0, 1.08), "tight": (1.18, 1.26), "drift": (1.06, 1.06), "none": (1.0, 1.0)}[motion]
        x = "(iw-iw/zoom)*on/%d" % n if motion == "drift" else "iw/2-(iw/zoom/2)"
        chain.append(f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
                     f"zoompan=z='{z0}+{z1-z0}*on/{n}':x='{x}':y='ih/2-(ih/zoom/2)':d={n}:s={W}x{H}:fps={FPS}")
    else:
        inputs = ["-f", "lavfi", "-i", f"color=c={INK}:s={W}x{H}:r={FPS}"]
        if label:
            chain.append(text("PLACEHOLDER", f"h/2-{H//9}", H // 30, "0x8E2A2A"))
            chain.append(text(label, "h/2-th/2", H // 22))
    if card:
        lines = card.split("|")
        if src: chain.append(f"drawbox=c={INK}@0.35:t=fill")
        chain.append(text(lines[0], "h/2-th" if len(lines) > 1 else "(h-th)/2", H // 11 if len(lines) > 1 else H // 18))
        if len(lines) > 1: chain.append(text(lines[1], f"h/2+{H//24}", H // 28))
    if sub: chain.append(text(sub, f"h-{H//7}", H // 30, box=True))
    chain.append(f"noise=alls=7:allf=t,format=yuv420p,trim=end_frame={n},setpts=PTS-STARTPTS")
    if secs >= 2: chain.append(f"fade=in:0:4,fade=out:{n-4}:4")
    out = os.path.join(tmp, f"s{i:02d}.mp4")
    run(["ffmpeg", "-y", "-v", "error", *inputs, "-vf", ",".join(chain), "-an", "-t", str(secs), "-r", str(FPS),
         "-c:v", "libx264", "-preset", "veryfast" if QUICK else "medium", "-crf", "18", out])
    return out, (os.path.relpath(src, HERE) if src else ("PLACEHOLDER" if label else "card"))


if __name__ == "__main__":
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool): sys.exit(f"{tool} not found. On a Mac: brew install ffmpeg")
    lines = {l["key"]: l for l in json.load(open(os.path.join(HERE, "voice_lines.json")))["lines"]}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="le_trailer_")
    parts, voices, t, free_at, report = [], [], 0.0, 0.0, []
    for i, s in enumerate(SHOTS):
        sub, vo_note = s[5], ""
        if s[3]:
            vpath, how = build_voice(s[3], s[4], lines, tmp)
            if vpath:
                if i in FULL_SUB and how.startswith("sentences"): sub = FULL_SUB[i]
                start = max(t, free_at)
                d = duration(vpath)
                voices.append((vpath, start))
                free_at = start + d + VO_GAP
                late = start - t
                vo_note = f"  voice {s[3]} ({how}, {d:.1f}s" + (f", starts {late:.1f}s late" if late > 0.05 else "") + ")"
            else:
                vo_note = f"  no voice file for {s[3]}"
        p, what = render(i + 1, s, sub, tmp)
        parts.append(p)
        print(f"{i+1:2}  {int(t)//60}:{int(t)%60:02d}  {s[0]}s  {what}{vo_note}", flush=True)
        t += s[0]
    if free_at - VO_GAP > t + 0.05:
        print(f"Warning: voices run {free_at - VO_GAP - t:.1f}s past the end; shorten a line or lengthen a shot.")
    lst = os.path.join(tmp, "list.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in parts))
    video = os.path.join(tmp, "video.mp4")
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", video])
    # Audio: every voice placed at its start time, an optional music bed, then loudness to -14 LUFS.
    ins, fl = ["-i", video, "-f", "lavfi", "-t", str(t), "-i", "anullsrc=r=48000:cl=stereo"], []
    mix = ["[1:a]"]
    for k, (vp, st) in enumerate(voices):
        ins += ["-i", vp]
        ms = int(st * 1000)
        fl.append(f"[{k+2}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[v{k}]")
        mix.append(f"[v{k}]")
    music = find(["mus_trailer"], ("mp3", "wav"))
    if music:
        ins += ["-stream_loop", "-1", "-i", music]
        fl.append(f"[{len(voices)+2}:a]aresample=48000,aformat=channel_layouts=stereo,volume=4dB,atrim=0:{t},"
                  f"afade=t=out:st={t-2}:d=2[mus]")
        mix.append("[mus]")
    fl.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,atrim=0:{t},"
              f"loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]")
    run(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex", ";".join(fl), "-map", "0:v", "-map", "[a]",
         "-c:v", "libx264", "-crf", "22", "-maxrate", "6M", "-bufsize", "12M", "-preset", "medium",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", str(t), OUT])
    shutil.rmtree(tmp)
    print(f"Done: {os.path.relpath(OUT, HERE)} ({t:.0f} s, {len(voices)} voice cues{', music bed' if music else ''})")
