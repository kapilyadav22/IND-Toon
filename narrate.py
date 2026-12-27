import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import wave

import numpy as np

try:
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    ffmpeg = 'ffmpeg'

SR = 24000
TAG_RE = re.compile(r'\[(sfx|pause|tone|ref):([^\]]+)\]', re.IGNORECASE)
SPEAKER_RE = re.compile(r'^([A-Za-z][A-Za-z0-9_ ]{0,24}):\s+(.+)$')
DEFAULT_BG_CANDIDATES = ('bg.mp3', 'bg.wav', 'bg.m4a', 'bg.ogg', 'bg.flac')

# Exact language codes supported by mlx-community/chatterbox-multilingual-v3.
SUPPORTED_LANGS = {
    'hi': 'Hindi', 'en': 'English', 'ar': 'Arabic', 'zh': 'Chinese',
    'da': 'Danish', 'nl': 'Dutch', 'fi': 'Finnish', 'fr': 'French',
    'de': 'German', 'el': 'Greek', 'he': 'Hebrew', 'it': 'Italian',
    'ja': 'Japanese', 'ko': 'Korean', 'ms': 'Malay', 'no': 'Norwegian',
    'pl': 'Polish', 'pt': 'Portuguese', 'ru': 'Russian', 'es': 'Spanish',
    'sw': 'Swahili', 'sv': 'Swedish', 'tr': 'Turkish',
}

# Defaults match Chatterbox Model.generate so existing cached takes remain valid.
DEFAULT_EMOTION = 0.1
DEFAULT_CFG = 0.5
DEFAULT_TEMP = 0.8
DEFAULT_LANG = 'hi'

# Post-processing voice tone & cartoon character presets (instant on cached takes via ffmpeg).
TONE_PRESETS = {
    'natural': dict(warmth=0.0, brightness=0.0, pitch=0.0, speed=1.0, reverb=0.0, highpass=None, lowpass=None, compress=False, extra_af=None),
    'warm': dict(warmth=4.0, brightness=-1.5, pitch=-0.3, speed=0.97, reverb=0.08, highpass=70, lowpass=11000, compress=True, extra_af=None),
    'deep': dict(warmth=5.0, brightness=-2.5, pitch=-2.0, speed=0.94, reverb=0.14, highpass=60, lowpass=9500, compress=True, extra_af=None),
    'ghost': dict(warmth=-1.0, brightness=2.0, pitch=-1.5, speed=0.92, reverb=0.38, highpass=160, lowpass=7500, compress=True, extra_af=None),
    'radio': dict(warmth=-4.0, brightness=-3.0, pitch=0.0, speed=1.0, reverb=0.0, highpass=300, lowpass=3400, compress=True, extra_af=None),
    'crisp': dict(warmth=-1.0, brightness=3.5, pitch=0.0, speed=1.06, reverb=0.0, highpass=90, lowpass=None, compress=True, extra_af=None),
    # Cartoon & comedy character presets
    'chipmunk': dict(warmth=-4.0, brightness=4.0, pitch=7.0, speed=1.12, reverb=0.0, highpass=180, lowpass=None, compress=True, extra_af=None),
    'baby': dict(warmth=-4.5, brightness=4.5, pitch=9.0, speed=1.05, reverb=0.04, highpass=220, lowpass=None, compress=True, extra_af=None),
    'kid': dict(warmth=-1.5, brightness=3.0, pitch=3.5, speed=1.07, reverb=0.0, highpass=120, lowpass=None, compress=True, extra_af=None),
    'giant': dict(warmth=7.0, brightness=-3.5, pitch=-5.5, speed=0.88, reverb=0.20, highpass=45, lowpass=7500, compress=True, extra_af=None),
    'goofy': dict(warmth=-1.0, brightness=2.0, pitch=2.2, speed=1.03, reverb=0.06, highpass=110, lowpass=None, compress=True, extra_af='vibrato=f=7.0:d=0.28'),
    'robot': dict(warmth=-2.0, brightness=2.0, pitch=0.0, speed=1.0, reverb=0.04, highpass=280, lowpass=3800, compress=True, extra_af='aphaser=in_gain=0.6:out_gain=0.8:delay=3.0:decay=0.4:speed=1.5,flanger=delay=4:depth=3:speed=1.2'),
    'villain': dict(warmth=5.5, brightness=3.0, pitch=-3.0, speed=0.93, reverb=0.18, highpass=60, lowpass=10000, compress=True, extra_af=None),
    'uncle': dict(warmth=2.0, brightness=-1.0, pitch=-1.2, speed=0.95, reverb=0.05, highpass=90, lowpass=8000, compress=True, extra_af='equalizer=f=1150:t=q:w=1.8:g=6'),
    # Dominant broadcast / Reels host presets
    'announcer_boss': dict(warmth=6.0, brightness=3.5, pitch=-2.4, speed=0.95, reverb=0.10, highpass=55, lowpass=10500, compress=True, extra_af='equalizer=f=105:t=q:w=1.0:g=5.0,equalizer=f=310:t=q:w=1.4:g=-3.0,equalizer=f=3100:t=q:w=1.1:g=3.8,acompressor=threshold=-22dB:ratio=4.0:attack=6:release=130:makeup=3.5'),
    'pro_host': dict(warmth=2.5, brightness=3.2, pitch=0.0, speed=1.03, reverb=0.03, highpass=75, lowpass=12000, compress=True, extra_af='equalizer=f=290:t=q:w=1.4:g=-2.0,equalizer=f=3400:t=q:w=1.1:g=2.8'),
}


def decode(path):
    raw = subprocess.check_output(
        [ffmpeg, '-v', 'error', '-i', str(path), '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-']
    )
    return np.frombuffer(raw, dtype='<f4').copy()


def parse_sfx_spec(spec):
    spec = spec.strip()
    volume = 0.45
    if ':' in spec:
        maybe_path, maybe_vol = spec.rsplit(':', 1)
        try:
            volume = float(maybe_vol.strip())
            spec = maybe_path.strip()
        except ValueError:
            pass
    return spec, volume


def parse_line(raw):
    sfx = []
    pause = None
    tone = None
    ref = None
    for match in TAG_RE.finditer(raw):
        kind = match.group(1).lower()
        value = match.group(2).strip()
        if kind == 'sfx':
            sfx.append(parse_sfx_spec(value))
        elif kind == 'pause':
            pause = max(0.0, float(value))
        elif kind == 'tone':
            tname = value.lower()
            if tname not in TONE_PRESETS:
                raise ValueError(f'Unknown inline [tone:{value}]. Options: {", ".join(sorted(TONE_PRESETS))}')
            tone = tname
        elif kind == 'ref':
            ref = value
    text = ' '.join(TAG_RE.sub('', raw).split())
    speaker = None
    sm = SPEAKER_RE.match(text)
    if sm:
        speaker = sm.group(1).strip().upper()
        text = sm.group(2).strip()
    return text, sfx, pause, tone, ref, speaker


def load_cast(path):
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding='utf8'))
    except Exception:
        return {}
    cast = {}
    if isinstance(raw, dict):
        for name, cfg in raw.items():
            if not isinstance(cfg, dict):
                continue
            entry = {
                'ref': (cfg.get('ref') or '').strip() or None,
                'tone': (cfg.get('tone') or '').strip().lower() or None,
            }
            for k in ('warmth', 'brightness', 'pitch', 'speed', 'reverb', 'volume'):
                v = cfg.get(k)
                if v is not None and v != '':
                    try:
                        entry[k] = float(v)
                    except (TypeError, ValueError):
                        pass
            cast[name.strip().upper()] = entry
    return cast


def resolve_sfx(spec):
    p = Path(spec)
    if p.exists():
        return p.resolve()
    alt = Path('sfx') / spec
    if alt.exists():
        return alt.resolve()
    raise FileNotFoundError(f'SFX file not found: {spec} (also checked {alt})')


def resolve_bg(spec):
    p = Path(spec)
    if p.exists():
        return p.resolve()
    for candidate in (Path('backgrounds') / spec, Path('backgrounds') / f'{spec}.wav', Path('backgrounds') / f'{spec}.mp3'):
        if candidate.exists():
            return candidate.resolve()
    raise FileNotFoundError(f'Background audio not found: {spec} (also checked backgrounds/{spec}.wav)')


def resolve_ref(spec):
    p = Path(spec)
    if p.exists():
        return p.resolve()
    alt = Path('refs') / spec
    if alt.exists():
        return alt.resolve()
    raise FileNotFoundError(f'Reference voice not found: {spec} (also checked {alt})')


def find_default_bg():
    for name in DEFAULT_BG_CANDIDATES:
        p = Path(name)
        if p.exists():
            return p.resolve()
    return None


def write_wav(path, audio):
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as file:
        file.setparams((1, 2, SR, 0, 'NONE', 'NONE'))
        file.writeframes(pcm.tobytes())


def trim_clip(a):
    if not np.isfinite(a).all() or max(abs(a), default=0) < 0.001:
        return None
    nz = np.flatnonzero(abs(a) > 0.005 * max(abs(a)))
    a = a[max(0, nz[0] - 1800):nz[-1] + 3000]
    k = min(160, len(a) // 2)
    if k > 0:
        a[:k] *= np.linspace(0, 1, k)
        a[-k:] *= np.linspace(1, 0, k)
    return a


def build_atempo_chain(speed):
    filters = []
    remaining = float(speed)
    while remaining < 0.5:
        filters.append('atempo=0.5')
        remaining /= 0.5
    while remaining > 2.0:
        filters.append('atempo=2.0')
        remaining /= 2.0
    if abs(remaining - 1.0) > 0.001:
        filters.append(f'atempo={remaining:.4f}')
    return filters


def build_voice_filter(tone_cfg, pad_reverb=False):
    """Build an ffmpeg filter chain for voice tone, warmth, pitch, speed, and reverb."""
    filters = []
    if tone_cfg['highpass']:
        filters.append(f"highpass=f={int(tone_cfg['highpass'])}")
    if tone_cfg['lowpass']:
        filters.append(f"lowpass=f={int(tone_cfg['lowpass'])}")

    pitch = float(tone_cfg['pitch'])
    speed = float(tone_cfg['speed'])
    if abs(pitch) > 0.01:
        factor = 2.0 ** (pitch / 12.0)
        filters.append(f'asetrate={SR * factor:.2f}')
        filters.append(f'aresample={SR}')
        speed = speed / factor

    filters.extend(build_atempo_chain(speed))

    warmth = float(tone_cfg['warmth'])
    if abs(warmth) > 0.05:
        filters.append(f'bass=g={warmth:.2f}:f=145:w=0.6')

    brightness = float(tone_cfg['brightness'])
    if abs(brightness) > 0.05:
        filters.append(f'treble=g={brightness:.2f}:f=3600:w=0.6')

    if tone_cfg['compress']:
        filters.append('acompressor=threshold=-20dB:ratio=2.5:attack=15:release=180:makeup=2')

    if tone_cfg.get('extra_af'):
        filters.append(tone_cfg['extra_af'])

    reverb = max(0.0, min(0.6, float(tone_cfg['reverb'])))
    if reverb > 0.01:
        if pad_reverb:
            filters.append('apad=pad_dur=0.45')
        d1 = round(reverb * 0.70, 3)
        d2 = round(reverb * 0.45, 3)
        filters.append(f'aecho=0.85:0.82:55|135:{d1}|{d2}')

    return ','.join(filters) if filters else None


def resolve_tone_config(args):
    cfg = dict(TONE_PRESETS[args.tone])
    if args.warmth is not None:
        cfg['warmth'] = args.warmth
    if args.brightness is not None:
        cfg['brightness'] = args.brightness
    if args.pitch is not None:
        cfg['pitch'] = args.pitch
    if args.speed is not None:
        cfg['speed'] = args.speed
    if args.reverb is not None:
        cfg['reverb'] = args.reverb
    cfg['width'] = max(0.0, min(2.0, float(args.width if args.width is not None else 0.0)))
    return cfg


def apply_voice_filter(audio, vf):
    if not vf:
        return audio
    with tempfile.TemporaryDirectory() as d:
        inp = Path(d) / 'in.wav'
        out = Path(d) / 'out.wav'
        write_wav(inp, audio)
        subprocess.run(
            [ffmpeg, '-loglevel', 'error', '-y', '-i', str(inp), '-af', vf, '-ac', '1', '-ar', str(SR), str(out)],
            check=True,
        )
        return decode(out)


def cache_key(ref_bytes, line, emotion=DEFAULT_EMOTION, cfg=DEFAULT_CFG, temperature=DEFAULT_TEMP, lang=DEFAULT_LANG):
    payload = ref_bytes + line.encode()
    extras = []
    if abs(emotion - DEFAULT_EMOTION) > 1e-6 or abs(cfg - DEFAULT_CFG) > 1e-6 or abs(temperature - DEFAULT_TEMP) > 1e-6:
        extras.append(f'e={emotion:.3f}|c={cfg:.3f}|t={temperature:.3f}')
    if lang != DEFAULT_LANG:
        extras.append(f'l={lang}')
    if extras:
        payload += ('|' + '|'.join(extras)).encode()
    return hashlib.sha256(payload).hexdigest()[:14]


def cache_folder_for(index, ref_bytes, line, emotion=DEFAULT_EMOTION, cfg=DEFAULT_CFG, temperature=DEFAULT_TEMP, lang=DEFAULT_LANG):
    key = cache_key(ref_bytes, line, emotion, cfg, temperature, lang)
    return Path('takes') / f'{index:02}-{key}'


def format_srt_time(seconds):
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f'{h:02}:{m:02}:{s:02},{ms:03}'


def write_srt(path, captions):
    blocks = []
    for idx, (start, end, text) in enumerate(captions, 1):
        if not text:
            continue
        blocks.append(f'{idx}\n{format_srt_time(start)} --> {format_srt_time(max(end, start + 0.1))}\n{text}\n')
    Path(path).write_text('\n'.join(blocks), encoding='utf8')


def combine(
    segments,
    target,
    bg=None,
    bg_volume=0.22,
    bg2=None,
    bg2_volume=0.14,
    duck=True,
    default_pause=0.23,
    tail=0.0,
    base_tone_cfg=None,
    srt_path=None,
):
    """Assemble segments per-line (supports per-line tones, synced SFX, dual bg, SRT)."""
    if base_tone_cfg is None:
        base_tone_cfg = dict(TONE_PRESETS['natural'])
    default_vf = build_voice_filter(base_tone_cfg, pad_reverb=False)
    reverb_pad_cache = {}

    line_placements = []  # (start_sample, audio_array) — allows reverb tails to overlap pauses cleanly
    sfx_events = []
    captions = []
    cursor = 0
    intra_gap = np.zeros(5500, dtype=np.float32)

    for seg in segments:
        start = cursor
        seg_chunks = []
        for idx, part in enumerate(seg['parts']):
            a = trim_clip(decode(part))
            if a is None:
                raise ValueError(f'Check audio in {part}')
            seg_chunks.append(a)
            if idx < len(seg['parts']) - 1:
                seg_chunks.append(intra_gap)

        if seg_chunks:
            dry_line = np.concatenate(seg_chunks)
            # Determine tone filter: inline [tone:...] or per-character cast overrides win over global preset.
            inline_tone = seg.get('tone')
            char_tweaks = seg.get('char_tweaks') or {}
            char_vol = float(char_tweaks.get('volume', 1.0) or 1.0)
            has_tweaks = any(k in char_tweaks for k in ('warmth', 'brightness', 'pitch', 'speed', 'reverb'))
            if inline_tone or has_tweaks:
                base_for_line = TONE_PRESETS[inline_tone] if inline_tone else base_tone_cfg
                cfg = dict(base_for_line)
                for k in ('warmth', 'brightness', 'pitch', 'speed', 'reverb'):
                    if k in char_tweaks:
                        cfg[k] = float(char_tweaks[k])
                has_reverb = cfg['reverb'] > 0.01
                vf = build_voice_filter(cfg, pad_reverb=has_reverb)
            else:
                has_reverb = base_tone_cfg['reverb'] > 0.01
                if has_reverb:
                    if 'default_pad' not in reverb_pad_cache:
                        reverb_pad_cache['default_pad'] = build_voice_filter(base_tone_cfg, pad_reverb=True)
                    vf = reverb_pad_cache['default_pad']
                else:
                    vf = default_vf

            # Measure unpadded length so reverb tail doesn't inflate pause / SRT end time.
            proc_line = apply_voice_filter(dry_line, vf) if vf else dry_line
            if abs(char_vol - 1.0) > 0.01:
                proc_line = np.clip(proc_line * char_vol, -1.0, 1.0)
            speech_len = len(proc_line)
            if has_reverb:
                # 0.45s tail was padded before aecho so the echo rings out smoothly.
                speech_len = max(1, speech_len - int(0.45 * SR))
            line_placements.append((start, proc_line))
            cursor += speech_len

            text = (seg.get('text') or '').strip()
            speaker = seg.get('speaker')
            if text:
                cap_text = f'{speaker}: {text}' if speaker else text
                captions.append((start / SR, cursor / SR, cap_text))

        for spec, vol in seg['sfx']:
            sfx_events.append((start, resolve_sfx(spec), vol))

        pause_sec = default_pause if seg['pause'] is None else seg['pause']
        if pause_sec > 0:
            cursor += int(pause_sec * SR)

    tail_samples = int(tail * SR) if tail > 0 else 0
    total_len = max(cursor + tail_samples, 1)

    for start, clip in line_placements:
        total_len = max(total_len, start + len(clip))

    decoded_sfx = []
    for start, sfx_path, vol in sfx_events:
        clip = decode(sfx_path) * vol
        total_len = max(total_len, start + len(clip))
        decoded_sfx.append((start, clip))

    voice = np.zeros(total_len, dtype=np.float32)
    for start, clip in line_placements:
        voice[start:start + len(clip)] += clip
    voice = np.clip(voice, -1.0, 1.0)

    has_sfx = bool(decoded_sfx)
    if has_sfx:
        sfx_track = np.zeros(total_len, dtype=np.float32)
        for start, clip in decoded_sfx:
            sfx_track[start:start + len(clip)] += clip
        mixed = np.clip(voice + sfx_track, -1.0, 1.0)
    else:
        mixed = voice

    dur = total_len / SR
    voice_width = max(0.0, min(2.0, float(base_tone_cfg.get('width', 0.0))))
    if voice_width > 0.05:
        d_ms = round(voice_width * 9.0, 2)
        vox_stereo = (
            f'aformat=sample_rates=44100:channel_layouts=stereo,'
            f'adelay=0|{d_ms},extrastereo=m={1.0 + voice_width * 0.45:.2f}'
        )
    else:
        vox_stereo = 'aformat=sample_rates=44100:channel_layouts=stereo'

    with tempfile.TemporaryDirectory() as d:
        dpath = Path(d)
        mix_wav = dpath / 'story.wav'
        write_wav(mix_wav, mixed)

        bg_inputs = []
        if bg is not None:
            bg_inputs.append((bg, bg_volume))
        if bg2 is not None:
            bg_inputs.append((bg2, bg2_volume))

        if bg_inputs:
            fade_in = min(1.5, dur * 0.25)
            fade_out = min(2.0, dur * 0.30)
            fade_out_start = max(0.0, dur - fade_out)

            cmd = [ffmpeg, '-loglevel', 'error', '-y', '-i', str(mix_wav)]
            fc_parts = []
            bg_labels = []
            for idx, (bg_path, vol) in enumerate(bg_inputs, start=1):
                cmd.extend(['-stream_loop', '-1', '-i', str(bg_path)])
                lbl = f'bg{idx}'
                fc_parts.append(
                    f'[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,'
                    f'volume={vol:.4f},'
                    f'afade=t=in:st=0:d={fade_in:.3f},'
                    f'afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f}[{lbl}]'
                )
                bg_labels.append(f'[{lbl}]')

            if len(bg_labels) == 2:
                fc_parts.append(f'{"".join(bg_labels)}amix=inputs=2:duration=longest:normalize=0[bg_raw]')
            else:
                fc_parts.append(f'{bg_labels[0]}anull[bg_raw]')

            if duck:
                if has_sfx:
                    voice_wav = dpath / 'voice_key.wav'
                    write_wav(voice_wav, voice)
                    key_idx = len(bg_inputs) + 1
                    cmd.extend(['-i', str(voice_wav)])
                    fc_parts.append(f'[0:a]{vox_stereo}[vox_mix]')
                    fc_parts.append(f'[{key_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo[vox_sc]')
                else:
                    fc_parts.append(f'[0:a]{vox_stereo},asplit=2[vox_sc][vox_mix]')
                fc_parts.append('[bg_raw][vox_sc]sidechaincompress=threshold=0.02:ratio=5:attack=40:release=450[bg_duck]')
                fc_parts.append('[vox_mix][bg_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=9')
            else:
                fc_parts.append(f'[0:a]{vox_stereo}[vox_mix]')
                fc_parts.append('[vox_mix][bg_raw]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=9')

            cmd.extend(['-filter_complex', ';'.join(fc_parts), '-ac', '2', '-ar', '44100', '-b:a', '160k', str(target)])
        else:
            cmd = [
                ffmpeg, '-loglevel', 'error', '-y',
                '-i', str(mix_wav),
                '-af', f'{vox_stereo},loudnorm=I=-16:TP=-1.5:LRA=9',
                '-ac', '2', '-ar', '44100', '-b:a', '160k', str(target),
            ]
        subprocess.run(cmd, check=True)

    if srt_path and captions:
        write_srt(srt_path, captions)


def parse_args():
    p = argparse.ArgumentParser(description='Generate Hindi/multilingual narration with voice tones, dual ambience, SFX & SRT.')
    p.add_argument('--preview', action='store_true', help='Only generate the first 2 lines to Preview.mp3.')
    p.add_argument('--story', default='story.txt', help='Path to story text file (default: story.txt).')
    p.add_argument('--cast', default='cast.json', help='Optional JSON mapping CHARACTER -> {ref, tone} (default: cast.json).')
    p.add_argument('--ref', default='reference.wav', help='Path to clean reference voice wav (default: reference.wav).')
    p.add_argument('--output', default=None, help='Output MP3 path (default: Preview.mp3 or IND-Toon.mp3).')
    p.add_argument('--lang', choices=sorted(SUPPORTED_LANGS), default=DEFAULT_LANG, help='Language code (default: hi).')

    # Background layers & pacing
    p.add_argument('--bg', default=None, help='Primary background path or preset name in backgrounds/.')
    p.add_argument('--bg-volume', type=float, default=0.22, help='Primary background volume (default: 0.22).')
    p.add_argument('--bg2', default=None, help='Optional secondary background layer (e.g. rain layered over horror).')
    p.add_argument('--bg2-volume', type=float, default=0.14, help='Secondary background volume (default: 0.14).')
    p.add_argument('--no-bg', action='store_true', help='Disable background audio even if bg.mp3/bg.wav exists.')
    p.add_argument('--no-duck', action='store_true', help='Disable automatic ducking of background under voice.')
    p.add_argument('--pause', type=float, default=0.23, help='Default pause between lines in seconds (default: 0.23).')
    p.add_argument('--tail', type=float, default=None, help='Seconds of trailing ambience after final line.')

    # Subtitles
    p.add_argument('--srt', default=None, help='Custom SRT caption output path (default: alongside MP3).')
    p.add_argument('--no-srt', action='store_true', help='Skip writing an SRT caption file.')

    # Voice tone / post-processing (instant, reuses cached takes)
    p.add_argument('--tone', choices=sorted(TONE_PRESETS), default='natural', help='Global voice tone preset (default: natural).')
    p.add_argument('--warmth', type=float, default=None, help='Low-mid warmth boost/cut in dB.')
    p.add_argument('--brightness', type=float, default=None, help='Treble brightness boost/cut in dB.')
    p.add_argument('--pitch', type=float, default=None, help='Pitch shift in semitones.')
    p.add_argument('--speed', type=float, default=None, help='Speaking speed multiplier via atempo.')
    p.add_argument('--reverb', type=float, default=None, help='Subtle room/echo amount 0.0 to 0.6.')
    p.add_argument('--width', type=float, default=None, help='Stereo width 0.0 (centered mono) to 2.0 (wide stereo).')

    # Chatterbox TTS generation controls
    p.add_argument('--emotion', type=float, default=DEFAULT_EMOTION, help='Emotion exaggeration 0.0-1.0 (default: 0.1).')
    p.add_argument('--cfg', type=float, default=DEFAULT_CFG, help='Reference voice adherence / cfg_weight (default: 0.5).')
    p.add_argument('--temperature', type=float, default=DEFAULT_TEMP, help='Expressive variation (default: 0.8).')

    # Single-line regeneration helper
    p.add_argument('--regen-line', type=int, default=None, help='Force regenerate a single 1-indexed line only (and skip combining).')
    return p.parse_args()


def generate_take(model_holder, ref_path, ref_bytes, line, index, emotion, cfg, temperature, lang, force=False):
    folder = cache_folder_for(index, ref_bytes, line, emotion, cfg, temperature, lang)
    folder.mkdir(parents=True, exist_ok=True)
    if force and (folder / 'done').exists():
        for old in folder.glob('*.wav'):
            old.unlink()
        (folder / 'done').unlink()
    if not (folder / 'done').exists():
        from mlx_audio.tts.generate import generate_audio
        from mlx_audio.tts.utils import load_model
        if model_holder[0] is None:
            model_holder[0] = load_model('mlx-community/chatterbox-multilingual-v3')
        with tempfile.TemporaryDirectory(dir=folder.resolve()) as tmp:
            generate_audio(
                model=model_holder[0],
                text=line,
                ref_audio=str(ref_path),
                lang_code=lang,
                exaggeration=emotion,
                cfg_weight=cfg,
                temperature=temperature,
                file_prefix=str(Path(tmp) / 'voice'),
                audio_format='wav',
            )
            files = sorted(Path(tmp).glob('*.wav'))
            if not files:
                raise RuntimeError('No audio generated. Check the model download and log above.')
            for j, f in enumerate(files):
                if len(decode(f)) < 7200:
                    raise RuntimeError('Empty take')
                f.replace(folder / f'{j:03}.wav')
        (folder / 'done').touch()
    return sorted(folder.glob('*.wav'))


def main():
    args = parse_args()
    default_ref = resolve_ref(args.ref)
    default_ref_bytes = default_ref.read_bytes()
    raw_lines = [s.strip() for s in Path(args.story).read_text(encoding='utf8').splitlines() if s.strip()]
    if args.preview and not args.regen_line:
        raw_lines = raw_lines[:2]

    if args.no_bg:
        bg = None
        bg2 = None
    else:
        bg = resolve_bg(args.bg) if args.bg else find_default_bg()
        bg2 = resolve_bg(args.bg2) if args.bg2 else None

    tail = args.tail if args.tail is not None else (1.5 if (bg is not None or bg2 is not None) else 0.0)
    base_tone_cfg = resolve_tone_config(args)

    # Parse and validate all tags + character cast mappings upfront.
    cast = load_cast(args.cast)
    parsed = []
    ref_cache = {str(default_ref): (default_ref, default_ref_bytes)}
    for raw in raw_lines:
        text, sfx, pause, inline_tone, inline_ref, speaker = parse_line(raw)
        for spec, _ in sfx:
            resolve_sfx(spec)
        c_entry = cast.get(speaker, {}) if speaker else {}
        eff_ref = inline_ref or c_entry.get('ref')
        eff_tone = inline_tone or c_entry.get('tone')
        if eff_tone and eff_tone not in TONE_PRESETS:
            eff_tone = None
        if eff_ref:
            rp = resolve_ref(eff_ref)
            if str(rp) not in ref_cache:
                ref_cache[str(rp)] = (rp, rp.read_bytes())
            line_ref = ref_cache[str(rp)]
        else:
            line_ref = (default_ref, default_ref_bytes)
        char_tweaks = {k: c_entry[k] for k in ('warmth', 'brightness', 'pitch', 'speed', 'reverb', 'volume') if k in c_entry}
        parsed.append((text, sfx, pause, eff_tone, line_ref, speaker, char_tweaks))

    model_holder = [None]

    if args.regen_line is not None:
        idx = args.regen_line
        if idx < 1 or idx > len(parsed):
            raise ValueError(f'--regen-line must be between 1 and {len(parsed)}')
        line, _, _, _, (rp, rb), speaker, _ = parsed[idx - 1]
        if not line:
            raise ValueError(f'Line {idx} has no spoken text.')
        print(f"Regenerating line {idx}{' (' + speaker + ')' if speaker else ''}: {line}", flush=True)
        generate_take(model_holder, rp, rb, line, idx, args.emotion, args.cfg, args.temperature, args.lang, force=True)
        print(f'Regenerated line {idx} OK', flush=True)
        return

    segments = []
    for i, (line, sfx, pause, tone, (rp, rb), speaker, char_tweaks) in enumerate(parsed, 1):
        parts = []
        if line:
            label = f'{speaker}: {line}' if speaker else line
            print(i, len(parsed), label, flush=True)
            parts = generate_take(model_holder, rp, rb, line, i, args.emotion, args.cfg, args.temperature, args.lang)
        else:
            print(i, len(parsed), '[sfx/pause only]', flush=True)

        segments.append({'parts': parts, 'sfx': sfx, 'pause': pause, 'tone': tone, 'text': line, 'speaker': speaker, 'char_tweaks': char_tweaks})

    target = Path(args.output) if args.output else Path('Preview.mp3' if args.preview else 'IND-Toon.mp3')
    target.parent.mkdir(parents=True, exist_ok=True)
    srt_path = None if args.no_srt else (Path(args.srt) if args.srt else target.with_suffix('.srt'))

    if args.tone != 'natural' or build_voice_filter(base_tone_cfg):
        print(
            f"Voice tone: {args.tone} (warmth={base_tone_cfg['warmth']:+.1f}dB, "
            f"brightness={base_tone_cfg['brightness']:+.1f}dB, pitch={base_tone_cfg['pitch']:+.1f}st, "
            f"speed={base_tone_cfg['speed']:.2f}x, reverb={base_tone_cfg['reverb']:.2f})",
            flush=True,
        )
    if bg is not None:
        print(f'Mixing background 1: {bg.name} (volume={args.bg_volume}, duck={not args.no_duck})', flush=True)
    if bg2 is not None:
        print(f'Mixing background 2: {bg2.name} (volume={args.bg2_volume})', flush=True)

    combine(
        segments,
        target,
        bg=bg,
        bg_volume=args.bg_volume,
        bg2=bg2,
        bg2_volume=args.bg2_volume,
        duck=not args.no_duck,
        default_pause=args.pause,
        tail=tail,
        base_tone_cfg=base_tone_cfg,
        srt_path=srt_path,
    )
    print('Saved', target.resolve())
    if srt_path and srt_path.exists():
        print('Saved captions', srt_path.resolve())


if __name__ == '__main__':
    main()
