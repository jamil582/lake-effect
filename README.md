# Lake Effect

**A Toronto true-crime mystery you play in the browser.** You are Rowan Ashe, a forensic toxicologist who keeps a private ledger of people the courts let walk. Now a killer is working through the names, and every choice you make can turn the investigation toward you.

**[▶ Play the game](https://jamil582.github.io/lake-effect/)** · **[Watch the 60-second trailer](https://jamil582.github.io/lake-effect/trailer/lake_effect_trailer.mp4)**

[![Lake Effect trailer](docs/screenshots/trailer.jpg)](https://jamil582.github.io/lake-effect/trailer/lake_effect_trailer.mp4)

## What it is

- **A branching mystery, about 10 to 15 minutes a playthrough.** Five Toronto locations, four suspects, 11 pieces of evidence and three endings.
- **A suspicion system that pushes back.** Lying, withholding lab results and showing up uninvited raise suspicion from 0 to 100. Above 40 the detective starts asking pointed questions, above 70 you're pulled off the case, and at 100 she finds the ledger.
- **Fully voiced and scored.** 36 voice lines with lip-synced video for the four speaking characters, subtitles, and an adaptive music mixer that brings in darker layers as suspicion rises.
- **No install and no framework.** One HTML file with plain JavaScript and the Web Audio API. Progress saves in the browser.

| The title screen | A crime scene at Cherry Beach | Suspicion passing 40 |
|---|---|---|
| ![Title screen](docs/screenshots/title.jpg) | ![Cherry Beach scene](docs/screenshots/cherry_beach.jpg) | ![Suspicion meter at 45 with the detective questioning Rowan](docs/screenshots/suspicion.jpg) |

## How it was made

Every picture, clip, voice, sound effect and piece of music was generated with the [Runway API](https://docs.dev.runwayml.com/), driven by the Python scripts in this repo. The code and prompts were written with Claude as a coding partner.

- **Visuals:** 5 character reference sheets keep faces consistent across 28 five-second clips and the stills they start from (`gen4_image`, `gen4.5`, `gen4_turbo`). Every prompt lives in [`shots.json`](shots.json).
- **Voices:** 5 designed voices and 36 lines (`eleven_v3`), with 27 lip-sync clips. The script, with delivery directions and pronunciation notes, is in [`voice_lines.json`](voice_lines.json).
- **Sound:** 69 ambience, effects and music cues in [`audio_cues.json`](audio_cues.json), loudness-matched with ffmpeg by [`normalize_audio.py`](normalize_audio.py).
- **Trailer:** cut by [`trailer/build_trailer.py`](trailer/build_trailer.py), which splits voice lines at sentence pauses and burns in subtitles. It includes a gameplay shot recorded from the game itself.
- **Budget:** about 5,700 Runway credits (about $57) for everything. Every paid run was a dry-run-checked, credit-capped command.

Cast profiles and the full scene and choice breakdown are in [`characters.md`](characters.md). All people and crimes are fictional; real Toronto places are used as settings only.

## Run it locally

```
python3 -m http.server 8000
```

Then open http://localhost:8000. Opening `index.html` straight from the file system also works for pictures and video, but browsers block audio from `file://` pages.

## Regenerating assets

You need a Runway API key in `RUNWAYML_API_SECRET` (or a `.env` file next to the scripts, which git ignores). Every script supports `--dry-run` and `--max-credits`.

```
python3 runway_full.py plan                            # cost of all stills and clips, spends nothing
python3 runway_full.py clips --only end_court --redo   # regenerate one shot
python3 trailer/build_trailer.py                       # rebuild the trailer (needs ffmpeg with drawtext)
```

Replaced files are moved to `media/old/` rather than deleted.
