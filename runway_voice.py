#!/usr/bin/env python3
"""Lake Effect: character voices through the Runway API (ElevenLabs v3), driven by voice_lines.json.

  python3 runway_voice.py plan                     # cost of the test and the full set, spends nothing
  python3 runway_voice.py test                     # design candidate voices and read one or two lines each
  python3 runway_voice.py pick ines=2 theo=1 ...   # choose a candidate per character (free)
  python3 runway_voice.py limits                   # credit balance and daily generation use per model (free)
  python3 runway_voice.py full                     # every line with the chosen voices, 2 takes (Gord 4)
  python3 runway_voice.py full --only vo_ines_a2,vo_theo_f2   # just some lines (or voices: --only ines,theo)
  python3 runway_voice.py test --only rowan --candidates 6     # 3 more Rowan voices (c4 to c6)
  options: --model eleven_v4 (default eleven_v3; separate daily limit, about 1 credit a line)
           --takes N  --max-credits N  --dry-run  --redo (with --only)  --no-respell
           --candidates N (test: designed voices per character, default 2, Rowan 3)

How it works:
  test   For each character, creates N voices from the design prompt in voice_lines.json
         (Voices API, model eleven_ttv_v3; each create gives a different voice), waits until they
         are READY, then reads that character's test lines with each one using eleven_v3.
         Files: media/voice_test/<voice>_c<N>_<line key>.mp3. Voice ids: voices.json.
  pick   Writes the chosen candidate into voices.json. Nothing is spent.
  full   Every line in voice_lines.json, v3_text with audio tags. Takes go to media/takes/<key>_t<N>.mp3,
         take 1 is copied to media/<key>.mp3 and added to manifest.json (loop false).
         To use another take, copy it over media/<key>.mp3. Replaced files go to media/old/, never deleted.
Re-running skips files that already exist, so a failed run never pays twice.

Costs (Runway API pricing, December 2026): eleven_v3 is 1 credit per 50 characters, rounded up per
request. Designing a voice has no published price, so the script reads your credit balance before
and after and prints what the run really cost.

Pronunciation: "Ines" is sent as "Ee-nez" (ee-NEZ). Subtitles come from index.html and are not
changed. Turn this off with --no-respell.

Key: read from RUNWAYML_API_SECRET in your environment, then from a .env file next to this script,
then from macOS Keychain (service "runway-lake-effect"). The key is never printed, logged or written.
"""
import json, math, os, re, shutil, subprocess, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
MEDIA, TAKES, OLD, TEST = (os.path.join(HERE, p) for p in ("media", "media/takes", "media/old", "media/voice_test"))
VOICES = os.path.join(HERE, "voices.json")
API, VERSION = "https://api.dev.runwayml.com/v1", "2024-11-06"
TTS_MODEL, DESIGN_MODEL = "eleven_v3", "eleven_ttv_v3"
STABILITY = {"Creative": 0.0, "Natural": 0.5, "Robust": 1.0}
SPEED = {"rowan": 0.82, "ines": 1.0, "theo": 1.05, "gord": 1.05, "morrow": 0.95}
FULL_TAKES = {"gord": 4}
# Added to the design prompt. The first Rowan test (3 voices) all came out at about 92 Hz, a clearly
# low male range, so the redesign pins the pitch between typical male and female speaking ranges.
# Candidates 4 to 6 used a 150 Hz hint and still came out near 103 Hz, so candidates 7 and up start from the
# other side: a low contralto, which is more often heard as neither clearly male nor female.
DESIGN_HINT = {"rowan": " Speaking pitch around 150 Hz, in the overlap between typical male and female voices; "
                        "listeners should not be able to tell the speaker's gender. Not deep, not bass, not breathy."}
DESIGN_HINT_LATE = {"rowan": (7, " A low contralto register, the kind of voice that could belong to a low-voiced woman "
                                 "or a light-voiced man. Mid-low, smooth, never husky or sultry, never deep or gravelly.")}  # voice_lines.json: Gord benefits from variation
# One or two lines per character for the voice test: range, plus a line that says "Ines".
TEST_LINES = {"rowan": ["vo_rowan_title"], "ines": ["vo_ines_a2", "vo_ines_lock"],
              "theo": ["vo_theo_b2", "vo_theo_t1"], "gord": ["vo_gord_k2"], "morrow": ["vo_morrow_v6"]}
TEST_CANDIDATES = {"rowan": 3}
LOCK = threading.Lock()
spent = 0


def args():
    a = sys.argv[1:]
    o = {"cmd": a[0] if a and not a[0].startswith("--") else "plan", "takes": None, "only": None, "max": None,
         "cand": None, "dry": "--dry-run" in a, "redo": "--redo" in a, "respell": "--no-respell" not in a,
         "model": "eleven_v3", "picks": [x for x in a[1:] if "=" in x and not x.startswith("--")]}
    for i, x in enumerate(a):
        if x == "--takes": o["takes"] = int(a[i + 1])
        if x == "--only": o["only"] = set(a[i + 1].split(","))
        if x == "--max-credits": o["max"] = int(a[i + 1])
        if x == "--candidates": o["cand"] = int(a[i + 1])
        if x == "--model": o["model"] = a[i + 1]
    if o["model"] not in ("eleven_v3", "eleven_v4"): sys.exit("--model must be eleven_v3 or eleven_v4")
    if o["cmd"] not in ("plan", "test", "pick", "full", "limits"): sys.exit("command must be plan, test, pick or full")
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


def balance(k):
    try: return call("GET", "/organization", k).get("creditBalance")
    except Exception: return None


def wait(tid, k):
    while True:
        t = call("GET", f"/tasks/{tid}", k)
        if t.get("status") == "SUCCEEDED": return t["output"][0]
        if t.get("status") in ("FAILED", "CANCELLED"): raise RuntimeError(f"task {t.get('status')}: {t.get('failure', '')}")
        time.sleep(4)


def cost(text):
    # eleven_v3: 1 credit per 50 characters. eleven_v4: 5 credits per 1,000 characters. Minimum 1.
    return max(1, math.ceil(len(text) / 50) if O["model"] == "eleven_v3" else math.ceil(len(text) * 5 / 1000))


def spoken(line, o):
    t = line.get("v3_text") or line["text"]
    return re.sub(r"\bInes\b", "Ee-nez", t) if o["respell"] else t


def load_voices():
    return json.load(open(VOICES)) if os.path.exists(VOICES) else {}


def save_voices(v):
    json.dump(v, open(VOICES, "w"), indent=1)


def promote(take, final):
    if os.path.exists(final):
        os.makedirs(OLD, exist_ok=True)
        shutil.move(final, os.path.join(OLD, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(final)))
    shutil.copy(take, final)


def tts(text, voice_id, spec, who, k):
    body = {"model": O["model"], "promptText": text, "voice": {"type": "custom", "id": voice_id},
            "languageCode": "en", "stability": STABILITY.get(spec["settings"].get("stability"), 0.5),
            "speed": SPEED.get(who, 1.0)}
    return wait(call("POST", "/text_to_speech", k, body)["id"], k)


def run_tts(path, text, voice_id, spec, who, k, cap, label):
    global spent
    if os.path.exists(path): return f"skip  {label} (exists)"
    c = cost(text)
    with LOCK:
        if spent + c > cap: return f"stop  {label} (credit cap reached)"
        spent += c
    try:
        urllib.request.urlretrieve(tts(text, voice_id, spec, who, k), path)
        return f"done  {label} ({c} credits)"
    except Exception as e:
        return f"FAIL  {label}: {e}"


def design(who, n, spec, k, vs):
    """Create candidate n for a character, or reuse it if voices.json already has it."""
    with LOCK: cand = vs.setdefault(who, {"candidates": {}, "chosen": None})["candidates"]
    if str(n) in cand: return cand[str(n)]
    r = call("POST", "/voices", k, {"name": f"Lake Effect {spec['name']} c{n}",
                                    "from": {"type": "text", "model": DESIGN_MODEL, "prompt": spec["design_prompt"] + (DESIGN_HINT_LATE[who][1] if who in DESIGN_HINT_LATE and n >= DESIGN_HINT_LATE[who][0]
                                                                         else DESIGN_HINT.get(who, ""))}})
    vid = r["id"]
    for _ in range(90):
        s = call("GET", f"/voices/{vid}", k)
        if s.get("status") == "READY": break
        if s.get("status") == "FAILED": raise RuntimeError(f"voice design failed for {who} c{n}: {s.get('failureReason')}")
        time.sleep(4)
    cand[str(n)] = vid
    with LOCK: save_voices(vs)
    return vid


def _safe(fn, pair, d, k, vs):
    try: return fn(pair[0], pair[1], d["voices"][pair[0]], k, vs)
    except Exception as e: return e


def test_jobs(o, d):
    lines = {l["key"]: l for l in d["lines"]}
    out = []
    for who in d["voices"]:
        if o["only"] and who not in o["only"]: continue
        for n in range(1, (o["cand"] or TEST_CANDIDATES.get(who, 2)) + 1):
            for lk in TEST_LINES.get(who, []):
                out.append((who, n, lines[lk], cost(spoken(lines[lk], o))))
    return out


def full_jobs(o, d):
    out = []
    for l in d["lines"]:
        if o["only"] and l["key"] not in o["only"] and l["voice"] not in o["only"]: continue
        for n in range(1, (o["takes"] or FULL_TAKES.get(l["voice"], 2)) + 1):
            out.append((l["voice"], n, l, cost(spoken(l, o))))
    return out


def update_manifest(d):
    mf = os.path.join(HERE, "manifest.json")
    m = json.load(open(mf)) if os.path.exists(mf) else {}
    for l in d["lines"]:
        if os.path.exists(os.path.join(MEDIA, l["key"] + ".mp3")):
            m.setdefault(l["key"], {})
            m[l["key"]].update({"src": f"media/{l['key']}.mp3", "loop": False})
    json.dump(m, open(mf, "w"), indent=1)


if __name__ == "__main__":
    O = args()
    D = json.load(open(os.path.join(HERE, "voice_lines.json")))
    vs = load_voices()

    if O["cmd"] == "limits":
        org = call("GET", "/organization", key())
        print(f"Credit balance: {org.get('creditBalance')}")
        print("Daily limits use a rolling 24 hours: each generation stops counting 24 hours after it ran.")
        tier, use = org.get("tier", {}).get("models", {}), org.get("usage", {}).get("models", {})
        for mdl in sorted(set(tier) | set(use)):
            used, cap = use.get(mdl, {}).get("dailyGenerations", 0), tier.get(mdl, {}).get("maxDailyGenerations")
            if used or mdl.startswith("eleven"):
                print(f"  {mdl:28} {used:4} used in the last 24 h of {cap if cap is not None else 'no limit'}")
        sys.exit(0)

    if O["cmd"] == "pick":
        for p in O["picks"]:
            who, _, n = p.partition("=")
            if who not in vs or n not in vs[who]["candidates"]: sys.exit(f"no candidate {n} for {who}; run test first")
            vs[who]["chosen"] = n
        save_voices(vs)
        print("Chosen:", ", ".join(f"{w} = candidate {v['chosen']}" for w, v in vs.items()))
        sys.exit(0)

    tj, fj = test_jobs(O, D), full_jobs(O, D)
    new_voices = 0 if O["cmd"] == "full" else len({(w, n) for w, n, _, _ in tj if str(n) not in vs.get(w, {}).get("candidates", {})})
    if O["cmd"] in ("plan", "test"):
        print(f"test: {new_voices} designed voices (no published price, measured from your balance) + "
              f"{len(tj)} test reads = {sum(j[3] for j in tj)} credits for speech")
    if O["cmd"] in ("plan", "full"):
        print(f"full: {len(fj)} takes of {len({j[2]['key'] for j in fj})} lines = {sum(j[3] for j in fj)} credits "
              f"(${sum(j[3] for j in fj)/100:.2f})")
    if O["cmd"] == "plan" or O["dry"]:
        for who, n, l, c in (tj if O["cmd"] == "test" else fj if O["cmd"] == "full" else []):
            print(f"  {l['key']:22} {'candidate' if O['cmd'] == 'test' else 'take'} {n}  {c} credits")
        sys.exit(0)

    k = key()
    before = balance(k)
    jobs = tj if O["cmd"] == "test" else fj
    cap = O["max"] or sum(j[3] for j in jobs)

    if O["cmd"] == "test":
        os.makedirs(TEST, exist_ok=True)
        pairs = sorted({(w, n) for w, n, _, _ in tj})
        ids = {}
        with ThreadPoolExecutor(max_workers=3) as ex:
            for (w, n), vid in zip(pairs, ex.map(lambda p: _safe(design, p, D, k, vs), pairs)):
                if isinstance(vid, Exception): print(f"FAIL  design {w} c{n}: {vid}")
                else: ids[(w, n)] = vid; print(f"voice {w} c{n} ready")
        work = [(os.path.join(TEST, f"{w}_c{n}_{l['key']}.mp3"), spoken(l, O), ids[(w, n)], D["voices"][w], w, f"{w} c{n} {l['key']}")
                for w, n, l, _ in tj if (w, n) in ids]
    else:
        os.makedirs(TAKES, exist_ok=True)
        missing = sorted({w for w, _, _, _ in fj if not vs.get(w, {}).get("chosen")})
        if missing: sys.exit("Pick a voice first for: " + ", ".join(missing) + "  (python3 runway_voice.py pick ines=1 ...)")
        if O["redo"]:
            if not O["only"]: sys.exit("--redo needs --only <keys>.")
            os.makedirs(OLD, exist_ok=True)
            for w, n, l, _ in fj:
                t = os.path.join(TAKES, f"{l['key']}_t{n}.mp3")
                if os.path.exists(t): shutil.move(t, os.path.join(OLD, time.strftime("%Y%m%d-%H%M%S-") + os.path.basename(t)))
        work = [(os.path.join(TAKES, f"{l['key']}_t{n}.mp3"), spoken(l, O), vs[w]["candidates"][vs[w]["chosen"]],
                 D["voices"][w], w, f"{l['key']} take {n}") for w, n, l, _ in fj]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for line in ex.map(lambda x: run_tts(*x[:5], k, cap, x[5]), work):
            print(line, flush=True)

    if O["cmd"] == "full":
        for w, n, l, _ in fj:
            t = os.path.join(TAKES, f"{l['key']}_t{n}.mp3")
            if n == 1 and os.path.exists(t) and not os.path.exists(os.path.join(MEDIA, l["key"] + ".mp3")):
                promote(t, os.path.join(MEDIA, l["key"] + ".mp3"))
        update_manifest(D)
    after = balance(k)
    real = f"{before - after} credits by your balance" if before is not None and after is not None else "balance unavailable"
    print(f"Finished. Speech about {spent} credits; whole run {real}.")
