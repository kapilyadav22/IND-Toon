# IND-Toon Voice Studio

Local **Apple Silicon (MLX)** Hindi & multilingual storytelling studio powered by `mlx-community/chatterbox-multilingual-v3` and `ffmpeg`.

Generate multi-character dialogue stories with regional Indian & cartoon voices, real-time Web Audio previewing, dual-layer background music/ambience with auto-ducking, synced SFX, timed `.srt` captions, and **9:16 Instagram Reel / YouTube Short MP4 export**.

## Features

- **Local Web Studio UI (`bash launch_ui.sh` → `http://127.0.0.1:7860`)**
  - Balanced 3-row workspace: Script Studio + Voice Tone & Live Preview, Generate/Waveform Master/Recent Renders, and searchable Background Music & SFX Libraries side by side at the bottom
- **Character Cast Manager (`SPEAKER: dialogue`)**
  - Auto-detects speakers in scripts (`SUNITA: ...`, `HARSH: ...`, `RAGHAV: ...`) and maps each character once in `cast.json` with voice, tone preset, and per-character **volume / pitch / warmth** tweaks
  - Inline `[tone:...]`, `[ref:...]`, `[sfx:file.wav:vol]`, and `[pause:1.0]` tags supported on any line (stripped before TTS so caching stays intact)
- **Real-Time Web Audio Live Preview**
  - Audition voice tones, warmth, brightness, pitch, speed, reverb, **stereo width**, and dual-layer music **live with zero render wait**
  - One-click **Min / Mid / Max** buttons on sliders and **Live Character Audition** through each character's assigned tone
- **Included Open-Licensed Audio Libraries**
  - **`refs/` (148 voices):** 140 clean Hindi/regional speakers across 17 Indian states & UTs + 8 dry-processed Cartoon Characters (`chipmunk`, `baby`, `kid`, `giant`, `goofy`, `robot`, `villain`, `uncle`)
  - **`backgrounds/` (70 tracks):** 48 CC0 music tracks, 12 Dark Piano horror/classical loops, and 10 seamless procedural ambience beds (including `indian_tanpura`, `monsoon_night`, `ocean_waves`, `cartoon_bouncy`)
  - **`sfx/` (307 effects):** 296 CC0 studio/nature/foley/magic/creature/vocal SFX + 11 procedural horror & cartoon SFX (`thunder`, `heartbeat`, `boing`, `slide_whistle`, `pop`, etc.)
- **Production Tools**
  - **9:16 Reel MP4 Export (`reel_export.py`):** 1080×1920 H.264/AAC MP4 with animated waveform, optional image/video backdrop, title overlay, and burned-in color-coded Devanagari captions (`Kohinoor Devanagari`)
  - **Episode / Project Switcher:** Isolated workspaces under `episodes/<slug>/`
  - **Browser Mic Recording & Cleanup:** Record custom voices directly in the browser (`highpass` + `lowpass` + `afftdn` denoise + silence trim + `−18 LUFS` normalization)
  - **Auto-Pause & Auto-SFX Director (`director.py`):** Punctuation and Hindi/English cue suggestions
  - **A/B Variant Batch Export:** Render multiple moods side by side reusing cached TTS takes

## Quick Start

> Requirements: macOS (Apple Silicon recommended), `uv` (installed automatically via Homebrew if missing). Provide your own clean `reference.wav` or pick any voice from `refs/` in the UI.

```bash
# Launch the local Voice Studio UI
bash launch_ui.sh

# Or run from the CLI
bash run.sh --preview                                   # First 2 lines -> Preview.mp3 + Preview.srt
bash run.sh --ref refs/mp_bhopal_male.wav --bg horror   # Full story with regional voice & ambience
bash run.sh --bg horror --bg2 rain --tone deep          # Dual ambience layers + voice tone preset
```

Regenerate procedural libraries anytime:

```bash
uv run --no-project --python 3.11 --with numpy --with scipy python make_ambience.py --all
uv run --no-project --python 3.11 --with numpy --with scipy python make_sfx.py
```

## CLI Options (`narrate.py` / `run.sh`)

| Flag | Description |
|---|---|
| `--preview` | Generate first 2 lines only |
| `--story PATH` | Script file (default: `story.txt`) |
| `--cast PATH` | Character cast JSON (default: `cast.json`) |
| `--ref PATH` | Clean reference voice WAV (default: `reference.wav`) |
| `--lang CODE` | Language code (23 languages supported by Chatterbox v3; default: `hi`) |
| `--tone PRESET` | `natural`, `warm`, `deep`, `ghost`, `radio`, `crisp`, `chipmunk`, `baby`, `kid`, `giant`, `goofy`, `robot`, `villain`, `uncle` |
| `--warmth`, `--brightness`, `--pitch`, `--speed`, `--reverb`, `--width` | Fine-grained voice shaping overrides |
| `--bg`, `--bg-volume`, `--bg2`, `--bg2-volume`, `--no-bg`, `--no-duck` | Dual-layer background music/ambience mixing |
| `--pause`, `--tail` | Default gap between lines & trailing ambience |
| `--emotion`, `--cfg`, `--temperature` | Chatterbox AI delivery parameters |
| `--srt`, `--no-srt` | Custom SRT path or disable captions |
| `--regen-line N` | Force regenerate a single 1-indexed line |

## Attribution & Licenses

Keep personal `reference.wav` recordings private and use only voices you have permission to reproduce. Bundled open-licensed audio assets:

- **Regional Indian voices & cartoon base clips (`refs/`):** [Project Vaani](https://huggingface.co/datasets/ARTPARK-IISc/VAANI) (`Aditya02/Vaani-Hindi-raw`), **CC BY 4.0** — Indian Institute of Science (IISc) Bangalore, ARTPARK, Google, and Bhashini. See [refs/ATTRIBUTION.txt](refs/ATTRIBUTION.txt).
- **Background music (`backgrounds/music_*.mp3`):** [SoundSafari/CC0-1.0-Music](https://github.com/SoundSafari/CC0-1.0-Music) (`freepd.com`), **CC0 1.0**.
- **Dark Piano loops (`backgrounds/piano_*.wav`):** [GareBear99/Free-Dark-Piano-Sound-Kit](https://github.com/GareBear99/Free-Dark-Piano-Sound-Kit), **MIT License**.
- **Sound effects (`sfx/`):** [wyzowl/sfx-kit](https://github.com/wyzowl/sfx-kit) & [Robj1925/free-sfx-library](https://github.com/Robj1925/free-sfx-library), **CC0 1.0**. See [sfx/ATTRIBUTION.txt](sfx/ATTRIBUTION.txt).
- **Procedural ambience & SFX:** Generated locally via `make_ambience.py` and `make_sfx.py`.
