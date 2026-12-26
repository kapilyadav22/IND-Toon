IND Toon Hindi & Multilingual Voice Studio (Apple Silicon)
Keep reference.wav private and clean (no background noise). Use only voices you have permission to reproduce.

Quick start:
  bash launch_ui.sh         # Open local Voice Studio UI at http://127.0.0.1:7860
  bash run.sh --preview     # Two-line CLI test -> Preview.mp3 (+ Preview.srt)
  bash run.sh               # Full story CLI    -> IND-Toon.mp3 (+ IND-Toon.srt)

Ambience & SFX generators (offline, procedural, copyright-free):
  uv run --no-project --python 3.11 --with numpy --with scipy python make_ambience.py --all
    -> backgrounds/{horror,mystery,rain,warm,scifi,campfire}.wav
  uv run --no-project --python 3.11 --with numpy --with scipy python make_sfx.py
    -> sfx/{thunder,heartbeat,car_pass,door_creak,wind_gust,bell_toll,footsteps,boom_hit}.wav

Dual-layer background mixing:
  bash run.sh --bg horror --bg-volume 0.24 --bg2 rain --bg2-volume 0.12
  bash run.sh --bg path/to/music.mp3
  bash run.sh --no-bg

Voice tone presets (instant! reuses cached takes):
  natural | warm | deep | ghost | radio | crisp
  Fine-tuning overrides:
    --warmth +4         Low-mid warmth (dB)
    --brightness -2     Treble brightness (dB)
    --pitch -2          Pitch shift (semitones)
    --speed 0.94        Tempo via ffmpeg atempo
    --reverb 0.18       Room/echo wet amount (0.0-0.6)

Per-line inline tags in story.txt (stripped before TTS, so caching stays intact):
  [tone:deep]           Override voice tone for that single line
  [ref:driver.wav]      Use an alternate reference voice clip from refs/
  [sfx:thunder.wav:0.4] Play sfx/thunder.wav synced to that line's start
  [pause:1.2]           Custom pause in seconds after that line

Captions & multilingual options:
  --srt path.srt        Custom SRT output (auto-generated beside MP3 unless --no-srt)
  --lang hi             Language code (23 supported by Chatterbox v3; default: hi)
  --regen-line 5        Force regenerate line 5 only
  --emotion 0.4         Chatterbox exaggeration 0.0-1.0 (default: 0.1)
  --cfg 0.5             Reference voice adherence (default: 0.5)
  --temperature 0.8     Expressive variation (default: 0.8)
