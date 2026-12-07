#!/usr/bin/env python3
"""Lake Effect: lip-synced talking heads from the finished voice lines (Runway Characters, gwm1_avatars).

  python3 runway_lipsync.py plan                         # lines, seconds and cost; spends nothing
  python3 runway_lipsync.py avatars                      # make one custom avatar per speaking character
  python3 runway_lipsync.py videos --only vo_ines_a4     # one short test line first
  python3 runway_lipsync.py videos --max-credits 150     # every voiced line that has no lip sync yet
  options: --only key1,key2   --max-credits N   --dry-run   --redo (with --only)

How it works: each character's in-game portrait (media/c_<who>.png) becomes a Runway avatar,
then each finished voice line (media/vo_<who>_<node>.mp3) is sent as the avatar's speech.
The result is saved as media/ls_<voice key>.mp4 and added to manifest.json as ls_<voice key>.
The game plays it over the scene while that line is spoken; anything missing just keeps the
normal scene video, so this can be run a few lines at a time.

Rowan stays unvoiced on screen (narration only), so Rowan gets no avatar.
Price (Runway docs): 2 credits per video plus 2 credits per started 6 seconds of audio.
Avatar ids are kept in media/lipsync_avatars.json. The key is read exactly as runway_full.py reads it
and is never printed or written anywhere.
"""
import json, math, os, shutil, sys, time, urllib.request, base64
from concurrent.futures import ThreadPoolExecutor
import runway_full as rf

HERE = rf.HERE
MEDIA = rf.MEDIA
AV_FILE = os.path.join(MEDIA, "lipsync_avatars.json")
WHO = {  # character -> portrait used for the avatar, and a one-line personality (required by the API)
    "ines": ("c_ines", "Det. Sgt. Ines Ferreira, Toronto homicide. Clipped, practical, dry."),
    "theo": ("c_theo", "Theo Whitlock, junior lab analyst. Bright, eager, slightly too friendly."),
    "gord": ("c_gord", "Gord Lindqvist, coin dealer in Kensington Market. Loud, warm, digressive."),
    "morrow": ("c_morrow", "Dr. Leah Morrow, veterinarian. Soft, precise, grief held under calm."),
}


def opts():
    a = sys.argv[1:]
    o = {"cmd": a[0] if a and not a[0].startswith("--") else "plan", "only": None, "max": None,
         "dry": "--dry-run" in a, "redo": "--redo" in a}
    for i, x in enumerate(a):
        if x == "--only": o["only"] = set(a[i + 1].split(","))
        if x == "--max-credits": o["max"] = int(a[i + 1])
    return o


def lines():
    out = []
    for f in sorted(os.listdir(MEDIA)):
        if f.startswith("vo_") and f.endswith(".mp3"):
            k = f[:-4]; who = k.split("_")[1]
            if who in WHO: out.append((k, who, os.path.getsize(os.path.join(MEDIA, f))))
    return out


def seconds(nbytes):  # voice files are 128 kbps mp3 -> 16,000 bytes a second
    return max(1.0, nbytes / 16000)


def cost(nbytes):
    return 2 + 2 * math.ceil(seconds(nbytes) / 6)


def audio_uri(path):
    return "data:audio/mpeg;base64," + base64.b64encode(open(path, "rb").read()).decode()


def make_avatars(k, dry):
    av = json.load(open(AV_FILE)) if os.path.exists(AV_FILE) else {}
    for who, (img, persona) in WHO.items():
        if av.get(who): print(f"skip  avatar {who} (exists)"); continue
        path = os.path.join(MEDIA, img + ".png")
        if not os.path.exists(path): print(f"FAIL  avatar {who}: {img}.png missing"); continue
        if dry: print(f"would create avatar {who} from {img}.png"); continue
        r = rf.call("POST", "/avatars", k, {"name": f"Lake Effect {who}", "referenceImage": rf.data_uri(path),
                                            "personality": persona, "voice": {"type": "runway-live-preset", "presetId": "morgan"}})
        aid = r["id"]
        for _ in range(60):
            s = rf.call("GET", f"/avatars/{aid}", k)
            if s.get("status") == "READY": break
            if s.get("status") == "FAILED": print(f"FAIL  avatar {who}: {s.get('failureReason')}"); aid = None; break
            time.sleep(5)
        if aid:
            av[who] = aid; json.dump(av, open(AV_FILE, "w"), indent=1); print(f"done  avatar {who}")


def update_manifest():
    mf = os.path.join(HERE, "manifest.json")
    m = json.load(open(mf)) if os.path.exists(mf) else {}
    for f in os.listdir(MEDIA):
        if f.startswith("ls_vo_") and f.endswith(".mp4"): m[f[:-4]] = {"src": "media/" + f, "loop": False}
    json.dump(m, open(mf, "w"), indent=1)


if __name__ == "__main__":
    O = opts()
    todo = [l for l in lines() if (not O["only"] or l[0] in O["only"])]
    if O["redo"]:
        if not O["only"]: sys.exit("--redo needs --only <keys>.")
        os.makedirs(rf.OLD, exist_ok=True)
        for kk, _, _ in todo:
            p = os.path.join(MEDIA, f"ls_{kk}.mp4")
            if os.path.exists(p): shutil.move(p, os.path.join(rf.OLD, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(p)))
    todo = [l for l in todo if not os.path.exists(os.path.join(MEDIA, f"ls_{l[0]}.mp4"))]
    total = sum(cost(b) for _, _, b in todo)
    print(f"{len(todo)} lip-sync videos, about {sum(seconds(b) for *_, b in todo):.0f} s of speech = about {total} credits (${total/100:.2f})")
    if O["cmd"] == "plan" or O["dry"]:
        for kk, who, b in todo: print(f"  {kk:22} {seconds(b):4.1f} s  {cost(b)} credits")
        if O["cmd"] == "avatars": make_avatars(None, True)
        sys.exit(0)
    k = rf.key()
    if O["cmd"] == "avatars": make_avatars(k, False); sys.exit(0)
    if O["cmd"] != "videos": sys.exit("Commands: plan, avatars, videos")
    av = json.load(open(AV_FILE)) if os.path.exists(AV_FILE) else {}
    cap = O["max"] if O["max"] is not None else total
    spent = 0

    ready = []
    for kk, who, b in todo:
        if who not in av: print(f"FAIL  {kk}: no avatar for {who} yet (run: python3 runway_lipsync.py avatars)"); continue
        c = cost(b)
        if spent + c > cap: print(f"stop  {kk} (credit cap reached)"); continue
        spent += c; ready.append((kk, who, b, c))

    def run(r):
        kk, who, b, c = r
        try:
            tid = rf.call("POST", "/avatar_videos", k, {"model": "gwm1_avatars", "avatar": {"type": "custom", "avatarId": av[who]},
                                                        "speech": {"type": "audio", "audio": audio_uri(os.path.join(MEDIA, kk + ".mp3"))}})["id"]
            urllib.request.urlretrieve(rf.wait(tid, k), os.path.join(MEDIA, f"ls_{kk}.mp4"))
            return f"done  {kk} ({c} credits)"
        except Exception as e:
            msg = f"FAIL  {kk}: {e}"
            try:
                with open(os.path.join(rf.TAKES, "fails.log"), "a") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
            except Exception: pass
            return msg

    with ThreadPoolExecutor(max_workers=2) as ex:
        for line in ex.map(run, ready): print(line, flush=True)
    update_manifest()
    print(f"Finished. At most {spent} credits used. manifest.json updated.")
