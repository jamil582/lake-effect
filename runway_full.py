#!/usr/bin/env python3
"""Lake Effect: full Runway asset run, driven by shots.json.

  python3 runway_full.py plan                    # cost of everything, spends nothing
  python3 runway_full.py stills                  # phase 1: 5 reference sheets + 16 stills, x 2 takes (gen4_image)
  python3 runway_full.py clips                   # phase 2: 21 clips x 2 takes (gen4.5, 5 s)
  python3 runway_full.py clips --model gen4_turbo  # cheaper clips
  python3 runway_full.py stills --only c_rowan,s2_lab # just some ids
  options: --takes N  --max-credits N  --dry-run  --redo (with --only: regenerate those ids)

Key: read from RUNWAYML_API_SECRET in your environment, then from a .env file
next to this script, then from macOS Keychain (service "runway-lake-effect").
The key is never printed, logged or written anywhere by this script.

Files: every take goes to media/takes/<id>_t<N>. Take 1 is copied to media/<id>
so the game picks it up. To use a different take, copy it over media/<id>.
Anything replaced is moved to media/old/ first, never deleted.
Re-running skips takes that already exist, so a failed run never pays twice.
"""
import base64, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
MEDIA, TAKES, OLD = (os.path.join(HERE, p) for p in ("media", "media/takes", "media/old"))
API, VERSION = "https://api.dev.runwayml.com/v1", "2024-11-06"
IMAGE_COST = 8                                   # gen4_image at 1080p
VIDEO_RATE = {"gen4.5": 12, "gen4_turbo": 5}     # credits per second
SECONDS = 5
LOCK = threading.Lock()
spent = 0


def args():
    a = sys.argv[1:]
    o = {"cmd": a[0] if a and not a[0].startswith("--") else "plan", "takes": 2, "model": "gen4.5",
         "only": None, "max": None, "dry": "--dry-run" in a, "redo": "--redo" in a}
    for i, x in enumerate(a):
        if x == "--takes": o["takes"] = int(a[i + 1])
        if x == "--model": o["model"] = a[i + 1]
        if x == "--only": o["only"] = set(a[i + 1].split(","))
        if x == "--max-credits": o["max"] = int(a[i + 1])
    if o["model"] not in VIDEO_RATE: sys.exit("--model must be one of " + ", ".join(VIDEO_RATE))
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
            if e.code in (429, 502, 503) and attempt < 4:
                time.sleep(10 * (attempt + 1)); continue
            raise RuntimeError(f"Runway API {e.code} on {path}: {e.read().decode()[:300]}")


def wait(tid, k):
    while True:
        t = call("GET", f"/tasks/{tid}", k)
        if t.get("status") == "SUCCEEDED": return t["output"][0]
        if t.get("status") in ("FAILED", "CANCELLED"): raise RuntimeError(f"task {t.get('status')}: {t.get('failureCode', '')} {t.get('failure', '')}".strip())
        time.sleep(8)


def data_uri(path):
    """Send a JPEG copy when sips (macOS) is available, to keep uploads small."""
    tmp = os.path.join(tempfile.gettempdir(), "le_" + os.path.basename(path) + ".jpg")
    try:
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", path, "--out", tmp],
                       capture_output=True, check=True)
        return "data:image/jpeg;base64," + base64.b64encode(open(tmp, "rb").read()).decode()
    except Exception:
        return "data:image/png;base64," + base64.b64encode(open(path, "rb").read()).decode()


def promote(take, final):
    """Copy take 1 to media/<id>, moving any older file to media/old first."""
    if os.path.exists(final):
        os.makedirs(OLD, exist_ok=True)
        shutil.move(final, os.path.join(OLD, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(final)))
    shutil.copy(take, final)


def jobs(o, shots):
    out = []
    for s in shots:
        if o["only"] and s["id"] not in o["only"]: continue
        if o["cmd"] in ("stills", "plan") and s["k"] in ("ref", "still", "still+clip"):
            for n in range(1, o["takes"] + 1): out.append(("still", s, n, IMAGE_COST))
        if o["cmd"] in ("clips", "plan") and s["k"] in ("clip", "still+clip"):
            for n in range(1, o["takes"] + 1): out.append(("clip", s, n, VIDEO_RATE[o["model"]] * SECONDS))
    return out


def run_job(j, k, cap):
    global spent
    kind, s, n, cost = j
    ext = "png" if kind == "still" else "mp4"
    take = os.path.join(TAKES, f"{s['id']}_t{n}.{ext}")
    if os.path.exists(take): return f"skip  {s['id']} take {n} (exists)"
    with LOCK:
        if spent + cost > cap: return f"stop  {s['id']} take {n} (credit cap reached)"
        spent += cost
    try:
        if kind == "still":
            body = {"model": "gen4_image", "promptText": s["p"], "ratio": "1080:1440" if s["k"] == "ref" else "1920:1080"}
            refs = [r for r in s.get("refs", []) if os.path.exists(os.path.join(MEDIA, r + ".png"))]
            if refs:
                body["referenceImages"] = [{"uri": data_uri(os.path.join(MEDIA, r + ".png")), "tag": r.split("_", 1)[1]} for r in refs]
            tid = call("POST", "/text_to_image", k, body)["id"]
        else:
            base = os.path.join(MEDIA, s.get("fr", s["id"]) + ".png")
            if not os.path.exists(base):
                with LOCK: spent -= cost
                return f"wait  {s['id']}: needs still {os.path.basename(base)} first"
            tid = call("POST", "/image_to_video", k, {"model": O["model"], "promptImage": data_uri(base),
                                                      "promptText": s["c"], "ratio": "1280:720", "duration": SECONDS})["id"]
        urllib.request.urlretrieve(wait(tid, k), take)
        if n == 1: promote(take, os.path.join(MEDIA, f"{s['id']}.{ext}"))
        return f"done  {s['id']} take {n} ({cost} credits)"
    except Exception as e:
        msg = f"FAIL  {s['id']} take {n}: {e}"
        if hasattr(e, "read"):
            try: msg += " " + e.read().decode()[:300]
            except Exception: pass
        try:
            with open(os.path.join(TAKES, "fails.log"), "a") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except Exception: pass
        return msg


def update_manifest(shots):
    mf = os.path.join(HERE, "manifest.json")
    m = json.load(open(mf)) if os.path.exists(mf) else {}
    for s in shots:
        e = m.setdefault(s["id"], {"src": "", "loop": True})
        for ext in ("mp4", "png"):
            if os.path.exists(os.path.join(MEDIA, f"{s['id']}.{ext}")):
                e["src"] = f"media/{s['id']}.{ext}"; break
    json.dump(m, open(mf, "w"), indent=1)


if __name__ == "__main__":
    O = args()
    shots = json.load(open(os.path.join(HERE, "shots.json")))
    js = jobs(O, shots)
    total = sum(j[3] for j in js)
    stills = [j for j in js if j[0] == "still"]
    clips = [j for j in js if j[0] == "clip"]
    print(f"{O['cmd']}: {len(stills)} still takes ({sum(j[3] for j in stills)} credits) + "
          f"{len(clips)} clip takes with {O['model']} ({sum(j[3] for j in clips)} credits) = {total} credits (${total/100:.2f})")
    if O["cmd"] == "plan" or O["dry"]:
        for j in js: print(f"  {j[0]:5} {j[1]['id']:16} take {j[2]}  {j[3]} credits")
        sys.exit(0)
    cap = O["max"] or total
    k = key()
    os.makedirs(TAKES, exist_ok=True)
    if O["redo"]:
        # Move existing takes for the selected ids aside so they are generated again.
        if not O["only"]: sys.exit("--redo needs --only <ids>.")
        os.makedirs(OLD, exist_ok=True)
        for kind, s, n, _ in js:
            t = os.path.join(TAKES, f"{s['id']}_t{n}." + ("png" if kind == "still" else "mp4"))
            if os.path.exists(t): shutil.move(t, os.path.join(OLD, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(t)))
    # Reference sheets first (stage 1), then everything that uses them. 3 at a time.
    for group in ([j for j in js if j[1].get("stage", 2) <= 1], [j for j in js if j[1].get("stage", 2) > 1]):
        with ThreadPoolExecutor(max_workers=3) as ex:
            for line in ex.map(lambda j: run_job(j, k, cap), group):
                print(line, flush=True)
    update_manifest(shots)
    print(f"Finished. About {spent} credits used this run. manifest.json updated.")
