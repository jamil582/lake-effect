#!/usr/bin/env python3
"""Lake Effect: ambience, sound effects and music through the Runway API, driven by audio_cues.json.

  python3 runway_audio.py plan                     # cost of everything, spends nothing
  python3 runway_audio.py sfx                      # beds, spot and signature sounds (eleven_text_to_sound_v2)
  python3 runway_audio.py music                    # title, suspicion stems and ending cues (eleven_music_v2_5)
  python3 runway_audio.py sfx --only amb_spit,sfx_token
  python3 runway_audio.py migrate                  # free: rename files from the first run's keys (done automatically too)
  options: --takes N (default 1)  --max-credits N  --dry-run  --redo (with --only)

Prices (Runway API pricing, December 2026): sound effects 1 credit per second when a duration is
given; music 196 credits per 10 minutes of requested length, rounded up per request. Daily limits
are 50 generations per model on a rolling 24 hours (check with: python3 runway_voice.py limits).

Files: takes go to media/takes/<key>_t<N>.mp3; take 1 is copied to media/<key>.mp3 and added to
manifest.json (loop true for beds and stems). To use another take, copy it over media/<key>.mp3.
Replaced files go to media/old/, never deleted. Re-running skips takes that already exist.

Key: RUNWAYML_API_SECRET in your environment, then .env next to this script, then macOS Keychain
(service "runway-lake-effect"). The key is never printed, logged or written.
"""
import json, math, os, shutil, subprocess, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
MEDIA, TAKES, OLD = (os.path.join(HERE, p) for p in ("media", "media/takes", "media/old"))
API, VERSION = "https://api.dev.runwayml.com/v1", "2024-11-06"
LOOPS = {"bed", "stem"}
LOCK = threading.Lock()
spent = 0


def args():
    a = sys.argv[1:]
    o = {"cmd": a[0] if a and not a[0].startswith("--") else "plan", "takes": 1, "only": None, "max": None,
         "dry": "--dry-run" in a, "redo": "--redo" in a}
    for i, x in enumerate(a):
        if x == "--takes": o["takes"] = int(a[i + 1])
        if x == "--only": o["only"] = set(a[i + 1].split(","))
        if x == "--max-credits": o["max"] = int(a[i + 1])
    if o["cmd"] not in ("plan", "sfx", "music", "migrate"): sys.exit("command must be plan, sfx, music or migrate")
    return o


def key():
    k = os.environ.get("RUNWAYML_API_SECRET", "").strip()
    env = os.path.join(HERE, ".env")
    if not k and os.path.exists(env):
        for line in open(env):
            n, _, v = line.strip().partition("=")
            if n.replace("export ", "").strip() == "RUNWAYML_API_SECRET":
                k = v.strip().strip('"').strip("'")
    if not k:
        try:
            k = subprocess.run(["security", "find-generic-password", "-s", "runway-lake-effect", "-w"],
                               capture_output=True, text=True, check=True).stdout.strip()
        except Exception:
            pass
    if not k: sys.exit("No Runway key found (environment, .env or Keychain). See README.")
    return k


def call(method, path, k, body=None):
    for attempt in range(5):
        req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                     headers={"Authorization": "Bearer " + k, "X-Runway-Version": VERSION,
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (502, 503) and attempt < 4:
                time.sleep(10 * (attempt + 1)); continue
            raise RuntimeError(f"Runway API {e.code} on {path}: {e.read().decode()[:300]}")


def wait(tid, k):
    while True:
        t = call("GET", f"/tasks/{tid}", k)
        if t.get("status") == "SUCCEEDED": return t["output"][0]
        if t.get("status") in ("FAILED", "CANCELLED"): raise RuntimeError(f"task {t.get('status')}: {t.get('failure', '')}")
        time.sleep(5)


def is_music(c): return c["kind"] in ("music", "stem")


def cost(c): return max(1, math.ceil(c["dur"] * 196 / 600)) if is_music(c) else max(1, math.ceil(c["dur"]))


def promote(take, final):
    if os.path.exists(final):
        os.makedirs(OLD, exist_ok=True)
        shutil.move(final, os.path.join(OLD, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(final)))
    shutil.copy(take, final)


def jobs(o, cues):
    out = []
    for c in cues:
        if o["only"] and c["key"] not in o["only"]: continue
        if o["cmd"] == "sfx" and is_music(c) or o["cmd"] == "music" and not is_music(c): continue
        for n in range(1, o["takes"] + 1): out.append((c, n, cost(c)))
    return out


def run_job(j, k, cap, style):
    global spent
    c, n, cst = j
    take = os.path.join(TAKES, f"{c['key']}_t{n}.mp3")
    if os.path.exists(take): return f"skip  {c['key']} take {n} (exists)"
    with LOCK:
        if spent + cst > cap: return f"stop  {c['key']} take {n} (credit cap reached)"
        spent += cst
    try:
        if is_music(c):
            body = {"model": "eleven_music_v2_5", "promptText": c["p"] + " " + style, "duration": int(c["dur"]),
                    "instrumental": True}
            tid = call("POST", "/text_to_music", k, body)["id"]
        else:
            body = {"model": "eleven_text_to_sound_v2", "promptText": c["p"], "duration": float(c["dur"])}
            if c["kind"] in LOOPS: body["loop"] = True
            tid = call("POST", "/sound_effect", k, body)["id"]
        urllib.request.urlretrieve(wait(tid, k), take)
        if n == 1: promote(take, os.path.join(MEDIA, c["key"] + ".mp3"))
        return f"done  {c['key']} take {n} ({cst} credits)"
    except Exception as e:
        with LOCK: spent -= cst
        return f"FAIL  {c['key']} take {n}: {e}"


def migrate(cues):
    """Rename takes and media files made under a cue's old key ('was') to its game key. Free, local."""
    n = 0
    for c in cues:
        old = c.get("was")
        if not old or old == c["key"]: continue
        for t in range(1, 10):
            a, b = (os.path.join(TAKES, f"{x}_t{t}.mp3") for x in (old, c["key"]))
            if os.path.exists(a) and not os.path.exists(b): shutil.move(a, b); n += 1
        a, b = (os.path.join(MEDIA, f"{x}.mp3") for x in (old, c["key"]))
        if os.path.exists(a) and not os.path.exists(b): shutil.move(a, b); n += 1
    return n


def copies(cues):
    for c in cues:
        src = os.path.join(MEDIA, c["key"] + ".mp3")
        for extra in c.get("copies", []):
            dst = os.path.join(MEDIA, extra + ".mp3")
            if os.path.exists(src) and not os.path.exists(dst): shutil.copy(src, dst)


def update_manifest(cues):
    mf = os.path.join(HERE, "manifest.json")
    m = json.load(open(mf)) if os.path.exists(mf) else {}
    for c in cues:
        if c.get("was") and c["was"] != c["key"] and c["was"] in m and not os.path.exists(os.path.join(MEDIA, c["was"] + ".mp3")):
            del m[c["was"]]
        for k in [c["key"]] + c.get("copies", []):
            if os.path.exists(os.path.join(MEDIA, k + ".mp3")):
                m.setdefault(k, {})
                m[k].update({"src": f"media/{k}.mp3", "loop": c["kind"] in LOOPS})
    json.dump(m, open(mf, "w"), indent=1)


if __name__ == "__main__":
    O = args()
    D = json.load(open(os.path.join(HERE, "audio_cues.json")))
    cues = D["cues"]
    if os.path.isdir(TAKES): moved = migrate(cues)
    if O["cmd"] == "migrate":
        copies(cues); update_manifest(cues)
        print(f"Renamed {moved if os.path.isdir(TAKES) else 0} files to the game's keys. manifest.json updated."); sys.exit(0)
    if O["cmd"] == "plan":
        for cmd in ("sfx", "music"):
            js = jobs(dict(O, cmd=cmd), cues)
            print(f"{cmd}: {len(js)} generations, {sum(c['dur'] for c, _, _ in js):.0f} seconds = "
                  f"{sum(j[2] for j in js)} credits (${sum(j[2] for j in js)/100:.2f})")
        sys.exit(0)
    js = jobs(O, cues)
    total = sum(j[2] for j in js)
    print(f"{O['cmd']}: {len(js)} generations = {total} credits (${total/100:.2f})")
    if O["dry"]:
        for c, n, cst in js: print(f"  {c['key']:28} take {n}  {c['dur']:>3}s  {cst} credits")
        sys.exit(0)
    cap = O["max"] or total
    k = key()
    os.makedirs(TAKES, exist_ok=True)
    if O["redo"]:
        if not O["only"]: sys.exit("--redo needs --only <keys>.")
        os.makedirs(OLD, exist_ok=True)
        for c, n, _ in js:
            t = os.path.join(TAKES, f"{c['key']}_t{n}.mp3")
            if os.path.exists(t): shutil.move(t, os.path.join(OLD, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(t)))
    with ThreadPoolExecutor(max_workers=3) as ex:
        for line in ex.map(lambda j: run_job(j, k, cap, D["style"]), js):
            print(line, flush=True)
    copies(cues)
    update_manifest(cues)
    print(f"Finished. About {spent} credits used this run. manifest.json updated.")
