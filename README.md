# Lake Effect

- `index.html` is the game. Open it from this folder with a local server so it can read manifest.json:
  `python3 -m http.server 8000`, then visit http://localhost:8000
- `characters.md` has the cast profiles and the scene breakdown.
- `shots.json` is the shot list: every still and clip prompt. The game and the scripts both read it.
- `manifest.json` maps each asset id to its file in `media/`. Empty means placeholder.

## Credit plan

See credit_plan.md: about 3,900 to 6,900 of your 9,000 credits for all visuals and audio.

## Generating assets (runway_full.py)

Your key is read from RUNWAYML_API_SECRET in your Terminal, then from `.env` next to the script, then
from Keychain. The script never prints or saves it. Never share `.env` or commit it anywhere.

    python3 runway_full.py plan                 # full cost, spends nothing
    python3 runway_full.py stills               # phase 1: 5 reference sheets + 16 stills, x 2 takes = 336 credits
    # look through media/takes, copy any take you prefer over media/<id>.png
    python3 runway_full.py clips                # phase 2: 21 clips x 2 takes, gen4_turbo = 1,050 credits
    python3 runway_full.py clips --model gen4.5   # higher quality: 2,520 credits

Useful options: `--only c_rowan,s2_lab`, `--takes 1`, `--max-credits 500`, `--dry-run`.
Re-running skips any take that already exists. Replaced files go to media/old, never deleted.
Revoke the project key in the Runway developer portal when you're done.
