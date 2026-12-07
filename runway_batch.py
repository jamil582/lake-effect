#!/usr/bin/env python3
"""Lake Effect: first Runway batch (about 90 credits).

Makes 5 character portraits (gen4_image, 1080p, 8 credits each = 40),
then animates Ines and Theo into 5-second clips (gen4_turbo, 25 credits each = 50).

The API key is read from the macOS Keychain (service "runway-lake-effect"),
or from the RUNWAYML_API_SECRET environment variable. It is never printed or saved.

Usage:
  python3 runway_batch.py --dry-run   # shows the plan and cost, spends nothing
  python3 runway_batch.py             # runs the batch, saves files to ./media
"""
import base64, json, os, subprocess, sys, time, urllib.request, urllib.error

API = "https://api.dev.runwayml.com/v1"
VERSION = "2024-11-06"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media")
BUDGET = 90  # credits; the script stops before going past this

STYLE = ", cinematic 35mm film still, shallow depth of field, muted teal and sodium orange, film grain"
PORTRAITS = {
    "c_rowan": "Medium close-up portrait of a woman in her late thirties, forensic toxicologist, dark hair cut short, grey wool coat over navy lab scrubs, calm unreadable face, small scar through her left eyebrow, faint smile that does not reach her eyes, dim apartment lit by one desk lamp",
    "c_ines": "Medium close-up portrait of a detective sergeant in her late forties, black parka with the hood down, silver-streaked hair pulled back, sharp tired eyes, holding a paper coffee cup, grey dawn beach with police tape behind her in soft focus",
    "c_theo": "Medium close-up portrait of a young man about 23, lab placement student, curly copper hair, wire glasses, white lab coat with a lanyard, eager smile slightly too wide, fluorescent-lit forensic lab behind him",
    "c_gord": "Medium close-up portrait of a man in his seventies, cardigan over a plaid shirt, jeweller loupe hanging on a cord, bushy white eyebrows, cluttered basement shop of coins and transit tokens behind him, warm tungsten light",
    "c_morrow": "Medium close-up portrait of a veterinarian in her early forties, teal scrubs, reading glasses pushed into dark curly hair, exhausted eyes, small veterinary exam room behind her, soft window light",
}
CLIPS = {
    "c_ines": "She talks to someone just off camera, skeptical, wind moving her hair, then studies them in silence. Subtle handheld camera.",
    "c_theo": "He talks warmly and offers a paper coffee cup toward the camera, his smile holds a beat too long. Fluorescent light flickers slightly.",
}
COST = {"image": 8, "clip": 25}


def key():
    k = os.environ.get("RUNWAYML_API_SECRET")
    if k:
        return k.strip()
    try:
        return subprocess.run(["security", "find-generic-password", "-s", "runway-lake-effect", "-w"],
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        sys.exit("No key found. Add it to Keychain first (see README), or set RUNWAYML_API_SECRET.")


def call(method, path, body=None, k=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": "Bearer " + k, "X-Runway-Version": VERSION,
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"Runway API error {e.code} on {path}: {e.read().decode()[:400]}")


def wait(task_id, k):
    while True:
        t = call("GET", f"/tasks/{task_id}", k=k)
        s = t.get("status")
        if s == "SUCCEEDED":
            return t["output"][0]
        if s in ("FAILED", "CANCELLED"):
            sys.exit(f"Task {task_id} {s}: {t.get('failure', '')}")
        print(f"   ...{s.lower()}", flush=True)
        time.sleep(6)


def save(url, path):
    urllib.request.urlretrieve(url, path)
    print("   saved", os.path.relpath(path))


def main():
    dry = "--dry-run" in sys.argv
    plan = [("image", i) for i in PORTRAITS] + [("clip", i) for i in CLIPS]
    total = sum(COST[t] for t, _ in plan)
    print(f"Plan: {len(PORTRAITS)} portraits + {len(CLIPS)} clips = about {total} credits (${total/100:.2f})")
    for t, i in plan:
        print(f"  {t:5}  {i}  ({COST[t]} credits)")
    if total > BUDGET:
        sys.exit("Plan is over budget, stopping.")
    if dry:
        return print("Dry run only, nothing spent.")
    k = key()
    os.makedirs(OUT, exist_ok=True)
    spent = 0
    urls = {}
    for i, p in PORTRAITS.items():
        dest = os.path.join(OUT, i + ".png")
        if os.path.exists(dest):
            print(f"Skip {i}: already made"); continue
        print(f"Portrait {i}")
        task = call("POST", "/text_to_image", {"model": "gen4_image", "promptText": p + STYLE, "ratio": "1920:1080"}, k)
        urls[i] = wait(task["id"], k)
        save(urls[i], dest); spent += COST["image"]
    for i, p in CLIPS.items():
        dest = os.path.join(OUT, i + ".mp4")
        if os.path.exists(dest):
            print(f"Skip clip {i}: already made"); continue
        # Prefer Runway's own URL for the portrait made this run; else send the saved file.
        uri = urls.get(i) or "data:image/png;base64," + base64.b64encode(open(os.path.join(OUT, i + ".png"), "rb").read()).decode()
        print(f"Clip {i}")
        task = call("POST", "/image_to_video", {"model": "gen4_turbo", "promptImage": uri, "promptText": p,
                                                "ratio": "1280:720", "duration": 5}, k)
        save(wait(task["id"], k), dest); spent += COST["clip"]
    print(f"Done. About {spent} credits used this run. Files are in {OUT}")


if __name__ == "__main__":
    main()
