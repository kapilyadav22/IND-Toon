"""Local web studio UI backend for IND-Toon.

Features:
- Multi-character Cast Manager (SPEAKER: dialogue + per-character voice tweaks)
- Real-time preview backend + stereo width control
- 9:16 vertical Reel / Short MP4 export with burned-in Devanagari captions
- Episode / Project Switcher (episodes/<slug>/)
- Browser mic recording cleanup -> 24 kHz mono PCM WAV in refs/
- Auto-Pause & Auto-SFX Director
- One-click A/B Variant batch export
"""
import argparse
import base64
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, unquote, urlparse

import director
import narrate
import reel_export

ROOT = Path(__file__).resolve().parent
UI_DIR = ROOT / 'ui'
BG_DIR = ROOT / 'backgrounds'
SFX_DIR = ROOT / 'sfx'
REFS_DIR = ROOT / 'refs'
OUTPUTS_DIR = ROOT / 'outputs'
TAKES_DIR = ROOT / 'takes'
EPISODES_DIR = ROOT / 'episodes'
REEL_MEDIA_DIR = OUTPUTS_DIR / 'reel_media'
ACTIVE_STATE_FILE = ROOT / '.studio_state.json'

ALLOWED_AUDIO = {'.wav', '.mp3', '.m4a', '.ogg', '.flac'}
ALLOWED_MEDIA = ALLOWED_AUDIO | {'.srt', '.mp4', '.mov', '.webm', '.m4v', '.jpg', '.jpeg', '.png', '.webp'}
ALLOWED_REEL_MEDIA = {'.jpg', '.jpeg', '.png', '.webp', '.mp4', '.mov', '.webm', '.m4v'}

BG_LABELS = {
    'horror': 'Cold wind & dark suspense drone',
    'mystery': 'Noir tension pulse & subtle shimmer',
    'rain': 'Layered rainfall & distant rumble',
    'warm': 'Soft golden harmonic pad',
    'scifi': 'Deep cosmic hum & sweeping air',
    'campfire': 'Gentle breeze, embers & crickets',
    'indian_tanpura': 'Sa-Pa-Sa tanpura-inspired drone',
    'ocean_waves': 'Stereo rolling ocean surf',
    'monsoon_night': 'Monsoon rain, distant thunder & crickets',
    'cartoon_bouncy': 'Playful marimba/pizzicato comedy loop',
}

SFX_LABELS = {
    'thunder': 'Rolling distant thunderclap',
    'heartbeat': 'Tense double-thump heartbeat',
    'car_pass': 'Doppler night vehicle pass-by',
    'door_creak': 'Slow eerie door/barrier creak',
    'wind_gust': 'Cold swirling wind gust',
    'bell_toll': 'Haunting deep bell toll',
    'footsteps': 'Slow gravel/road footsteps',
    'boom_hit': 'Low cinematic twist boom',
    'boing': 'Funny cartoon spring boing',
    'slide_whistle': 'Playful rising slide whistle',
    'pop': 'Snappy cartoon bubble pop',
}

PROGRESS_RE = re.compile(r'^(\d+)\s+(\d+)\s+(.*)$')

JOB_LOCK = threading.Lock()
JOB = {
    'running': False,
    'mode': None,
    'started_at': None,
    'finished_at': None,
    'exit_code': None,
    'output_file': None,
    'output_url': None,
    'srt_url': None,
    'video_url': None,
    'variants': [],
    'progress': {'current': 0, 'total': 0, 'label': ''},
    'logs': [],
    'error': None,
    'proc': None,
}


def safe_filename(name):
    cleaned = Path(name).name.strip()
    if not cleaned or cleaned.startswith('.'):
        raise ValueError('Invalid filename.')
    return cleaned


def slugify(name):
    s = re.sub(r'[^a-z0-9]+', '_', (name or '').lower()).strip('_')
    return s[:40] or 'episode'


def get_active_episode():
    if ACTIVE_STATE_FILE.exists():
        try:
            d = json.loads(ACTIVE_STATE_FILE.read_text(encoding='utf8'))
            ep = d.get('episode') or 'default'
            if ep == 'default' or (EPISODES_DIR / ep).is_dir():
                return ep
        except Exception:
            pass
    return 'default'


def set_active_episode(slug):
    ACTIVE_STATE_FILE.write_text(json.dumps({'episode': slug}), encoding='utf8')


def episode_paths(slug=None):
    slug = slug or get_active_episode()
    if slug == 'default':
        return {
            'slug': 'default',
            'story': ROOT / 'story.txt',
            'cast': ROOT / 'cast.json',
            'settings': ROOT / '.default_settings.json',
            'renders': OUTPUTS_DIR,
            'renders_bucket': 'outputs',
        }
    ep_dir = EPISODES_DIR / slug
    ep_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / 'renders').mkdir(exist_ok=True)
    return {
        'slug': slug,
        'story': ep_dir / 'story.txt',
        'cast': ep_dir / 'cast.json',
        'settings': ep_dir / 'settings.json',
        'renders': ep_dir / 'renders',
        'renders_bucket': f'ep:{slug}',
    }


def list_episodes():
    items = [{'slug': 'default', 'name': 'Main Workspace'}]
    if EPISODES_DIR.exists():
        for p in sorted(EPISODES_DIR.iterdir()):
            if p.is_dir() and not p.name.startswith('.'):
                meta_p = p / 'meta.json'
                title = p.name.replace('_', ' ').title()
                if meta_p.exists():
                    try:
                        title = json.loads(meta_p.read_text(encoding='utf8')).get('name') or title
                    except Exception:
                        pass
                items.append({'slug': p.name, 'name': title})
    return items


def load_settings(ep=None):
    p = episode_paths(ep)['settings']
    if p.exists():
        try:
            return json.loads(p.read_text(encoding='utf8'))
        except Exception:
            pass
    return {}


def save_settings(data, ep=None):
    if not isinstance(data, dict):
        return {}
    p = episode_paths(ep)['settings']
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf8')
    return data


def append_log(line):
    with JOB_LOCK:
        JOB['logs'].append(line)
        if len(JOB['logs']) > 400:
            JOB['logs'] = JOB['logs'][-400:]
        m = PROGRESS_RE.match(line)
        if m:
            JOB['progress'] = {
                'current': int(m.group(1)),
                'total': int(m.group(2)),
                'label': m.group(3)[:80],
            }
        elif line.startswith('Mixing background') or line.startswith('Exporting Reel') or line.startswith('Rendering variant'):
            JOB['progress']['label'] = line[:80]


def list_audio_dir(folder, labels, url_prefix):
    items = []
    catalog_by_file = {}
    cat_path = folder / 'catalog.json'
    if cat_path.exists():
        try:
            for entry in json.loads(cat_path.read_text(encoding='utf8')):
                catalog_by_file[entry['file']] = entry
        except Exception:
            pass

    if folder.exists():
        for p in sorted(folder.iterdir()):
            if p.is_file() and p.suffix.lower() in ALLOWED_AUDIO:
                stem = p.stem
                meta = catalog_by_file.get(p.name)
                if meta:
                    title = meta.get('title') or stem.replace('_', ' ').title()
                    category = meta.get('group') or meta.get('category') or 'cc0'
                    desc = meta.get('description') or meta.get('source') or 'CC0 Audio'
                elif stem in labels:
                    title = stem.replace('_', ' ').title()
                    category = 'ambience' if folder == BG_DIR else 'procedural'
                    desc = labels[stem]
                else:
                    title = stem.replace('_', ' ').title()
                    category = 'custom'
                    desc = 'Custom audio'
                items.append({
                    'id': p.name,
                    'name': title,
                    'category': category,
                    'description': desc,
                    'url': f'{url_prefix}/{p.name}',
                    'path': str(p.relative_to(ROOT)),
                    'size': p.stat().st_size,
                })
    items.sort(key=lambda x: (0 if x['category'] in ('ambience', 'procedural') else 1, x['category'], x['name'].lower()))
    return items


def list_refs():
    items = []
    meta_by_file = {}
    meta_path = REFS_DIR / 'voices.json'
    if meta_path.exists():
        try:
            for entry in json.loads(meta_path.read_text(encoding='utf8')):
                meta_by_file[entry['file']] = entry
        except Exception:
            pass

    default_ref = ROOT / 'reference.wav'
    if default_ref.exists():
        items.append({
            'id': 'reference.wav',
            'name': 'Default (reference.wav)',
            'state': 'Default',
            'district': '',
            'gender': '',
            'snr_db': None,
            'url': '/media/root/reference.wav',
            'path': 'reference.wav',
        })
    if REFS_DIR.exists():
        for p in sorted(REFS_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in ALLOWED_AUDIO:
                m = meta_by_file.get(p.name)
                if m:
                    label = f"{m['district']} · {m['gender']} ({m['duration']}s, ~{m['snr_db']:.0f} dB)"
                    state = m['state']
                else:
                    label = p.stem.replace('_', ' ').title()
                    state = 'Custom Recordings'
                items.append({
                    'id': f'refs/{p.name}',
                    'name': label,
                    'state': state,
                    'district': m['district'] if m else '',
                    'gender': m['gender'] if m else '',
                    'snr_db': m['snr_db'] if m else None,
                    'url': f'/media/refs/{p.name}',
                    'path': f'refs/{p.name}',
                })
    items.sort(key=lambda x: (
        0 if x['state'] == 'Default' else 1 if x['state'] == 'Custom Recordings' else 2 if x['state'] == 'Cartoon Characters' else 3,
        x['state'],
        x['name'],
    ))
    return items


def list_renders(ep=None):
    paths = episode_paths(ep)
    candidates = []
    if paths['slug'] == 'default':
        for name in ('Preview.mp3', 'IND-Toon.mp3'):
            p = ROOT / name
            if p.exists():
                candidates.append((p, f'/media/root/{name}', 'root', name))
    rdir = paths['renders']
    if rdir.exists():
        bucket = paths['renders_bucket']
        url_prefix = '/media/outputs' if bucket == 'outputs' else f"/media/ep/{paths['slug']}"
        for p in sorted(rdir.glob('*.mp3'), key=lambda x: x.stat().st_mtime, reverse=True):
            candidates.append((p, f'{url_prefix}/{p.name}', bucket, p.name))

    items = []
    for p, url, bucket, label in candidates:
        st = p.stat()
        srt_file = p.with_suffix('.srt')
        reel_file = rdir / f'{p.stem}_reel.mp4'
        if not reel_file.exists():
            alt = p.parent / f'{p.stem}_reel.mp4'
            reel_file = alt if alt.exists() else reel_file
        url_base = url.rsplit('/', 1)[0]
        reel_prefix = '/media/outputs' if paths['renders_bucket'] == 'outputs' else f"/media/ep/{paths['slug']}"
        items.append({
            'name': label,
            'bucket': bucket,
            'url': url,
            'srt_url': f'{url_base}/{srt_file.name}' if srt_file.exists() else None,
            'reel_url': f'{reel_prefix}/{reel_file.name}' if reel_file.exists() else None,
            'size': st.st_size,
            'mtime': st.st_mtime,
            'updated': datetime.fromtimestamp(st.st_mtime).strftime('%H:%M:%S · %b %d'),
        })
    items.sort(key=lambda x: x['mtime'], reverse=True)
    return items


def load_cast(ep=None):
    return narrate.load_cast(episode_paths(ep)['cast'])


def save_cast(raw_cast, ep=None):
    cleaned = {}
    if isinstance(raw_cast, dict):
        for name, cfg in raw_cast.items():
            key = str(name).strip().upper()
            if not key or not isinstance(cfg, dict):
                continue
            entry = {
                'ref': (cfg.get('ref') or '').strip(),
                'tone': (cfg.get('tone') or '').strip().lower(),
            }
            if entry['tone'] and entry['tone'] not in narrate.TONE_PRESETS:
                entry['tone'] = ''
            for k in ('warmth', 'brightness', 'pitch', 'speed', 'reverb', 'volume'):
                v = cfg.get(k)
                if v is not None and v != '':
                    try:
                        entry[k] = round(float(v), 3)
                    except (TypeError, ValueError):
                        pass
            cleaned[key] = entry
    episode_paths(ep)['cast'].write_text(json.dumps(cleaned, indent=2, ensure_ascii=False), encoding='utf8')
    return cleaned


def inspect_lines(story_text, ref_choice='reference.wav', emotion=narrate.DEFAULT_EMOTION, cfg=narrate.DEFAULT_CFG, temperature=narrate.DEFAULT_TEMP, lang=narrate.DEFAULT_LANG, ep=None):
    raw_lines = [s.strip() for s in story_text.splitlines() if s.strip()]
    cast = load_cast(ep)
    default_ref = (ROOT / (ref_choice or 'reference.wav')).resolve()
    ref_bytes_cache = {}
    if default_ref.exists():
        ref_bytes_cache[str(default_ref)] = default_ref.read_bytes()

    items = []
    for i, raw in enumerate(raw_lines, 1):
        try:
            text, sfx, pause, tone, ref_spec, speaker = narrate.parse_line(raw)
        except Exception:
            text, sfx, pause, tone, ref_spec, speaker = raw, [], None, None, None, None

        c_entry = cast.get(speaker, {}) if speaker else {}
        eff_ref = ref_spec or c_entry.get('ref')
        eff_tone = tone or c_entry.get('tone')

        rp = default_ref
        if eff_ref:
            try:
                rp = narrate.resolve_ref(eff_ref)
            except FileNotFoundError:
                rp = default_ref
        if rp.exists() and str(rp) not in ref_bytes_cache:
            ref_bytes_cache[str(rp)] = rp.read_bytes()

        cached_url = None
        cached = False
        if text and str(rp) in ref_bytes_cache:
            folder = narrate.cache_folder_for(i, ref_bytes_cache[str(rp)], text, emotion, cfg, temperature, lang)
            full_folder = ROOT / folder
            if (full_folder / 'done').exists():
                wavs = sorted(full_folder.glob('*.wav'))
                if wavs:
                    cached = True
                    cached_url = f'/media/takes/{full_folder.name}/{wavs[0].name}'

        items.append({
            'index': i,
            'raw': raw,
            'speaker': speaker,
            'text': text,
            'sfx': [{'path': s, 'volume': v} for s, v in sfx],
            'pause': pause,
            'tone': tone,
            'ref': ref_spec,
            'eff_tone': eff_tone,
            'eff_ref': eff_ref,
            'cached': cached,
            'audio_url': cached_url,
        })
    return items


def resolve_render_path(bucket, name):
    fname = safe_filename(name)
    if bucket == 'root':
        base = ROOT
    elif bucket == 'outputs':
        base = OUTPUTS_DIR
    elif bucket.startswith('ep:'):
        slug = slugify(bucket[3:])
        base = EPISODES_DIR / slug / 'renders'
    else:
        raise ValueError('Invalid bucket')
    target = (base / fname).resolve()
    if not str(target).startswith(str(base.resolve())):
        raise ValueError('Forbidden path')
    return target, base


def build_command(payload, custom_out_name=None):
    paths = episode_paths()
    mode = payload.get('mode', 'preview')
    preview = mode == 'preview'

    story_text = payload.get('story')
    if isinstance(story_text, str):
        paths['story'].write_text(story_text.strip() + '\n', encoding='utf8')

    lang = payload.get('lang', narrate.DEFAULT_LANG)
    if lang not in narrate.SUPPORTED_LANGS:
        raise ValueError(f'Unsupported language: {lang}')

    tone = payload.get('tone', 'natural')
    if tone not in narrate.TONE_PRESETS:
        raise ValueError(f'Unknown tone preset: {tone}')

    bg_choice = payload.get('bg') or ''
    bg2_choice = payload.get('bg2') or ''
    stamp = datetime.now().strftime('%H%M%S')

    if mode == 'regen_line':
        line_num = int(payload.get('line_index'))
        cmd = [sys.executable, str(ROOT / 'narrate.py'), '--story', str(paths['story']), '--cast', str(paths['cast']), '--regen-line', str(line_num), '--lang', lang]
        ref_choice = payload.get('ref') or 'reference.wav'
        ref_path = (ROOT / ref_choice).resolve()
        if not str(ref_path).startswith(str(ROOT)) or not ref_path.exists():
            raise ValueError('Reference audio file not found.')
        cmd.extend(['--ref', str(ref_path)])
        for key, flag, default in (
            ('emotion', '--emotion', narrate.DEFAULT_EMOTION),
            ('cfg', '--cfg', narrate.DEFAULT_CFG),
            ('temperature', '--temperature', narrate.DEFAULT_TEMP),
        ):
            val = payload.get(key)
            cmd.extend([flag, str(float(val) if val is not None else default)])
        return cmd, None, None, None

    if preview and not custom_out_name:
        if paths['slug'] == 'default':
            out_path = ROOT / 'Preview.mp3'
            out_rel = 'Preview.mp3'
            out_url = '/media/root/Preview.mp3'
            srt_url = '/media/root/Preview.srt'
        else:
            out_path = paths['renders'] / 'Preview.mp3'
            out_rel = 'Preview.mp3'
            out_url = f"/media/ep/{paths['slug']}/Preview.mp3"
            srt_url = f"/media/ep/{paths['slug']}/Preview.srt"
    else:
        raw_name = custom_out_name or (payload.get('output_name') or '').strip()
        if raw_name:
            fn = safe_filename(raw_name)
            if not fn.lower().endswith('.mp3'):
                fn += '.mp3'
        else:
            bg_tag = Path(bg_choice).stem if bg_choice else 'dry'
            fn = f'story_{tone}_{bg_tag}_{stamp}.mp3'
        out_path = paths['renders'] / fn
        out_rel = fn
        if paths['slug'] == 'default':
            out_url = f'/media/outputs/{fn}'
            srt_url = f"/media/outputs/{Path(fn).with_suffix('.srt').name}"
        else:
            out_url = f"/media/ep/{paths['slug']}/{fn}"
            srt_url = f"/media/ep/{paths['slug']}/{Path(fn).with_suffix('.srt').name}"

    cmd = [sys.executable, str(ROOT / 'narrate.py'), '--story', str(paths['story']), '--cast', str(paths['cast']), '--output', str(out_path), '--lang', lang]
    if preview:
        cmd.append('--preview')

    ref_choice = payload.get('ref') or 'reference.wav'
    ref_path = (ROOT / ref_choice).resolve()
    if not str(ref_path).startswith(str(ROOT)) or not ref_path.exists():
        raise ValueError('Reference audio file not found.')
    cmd.extend(['--ref', str(ref_path)])

    if bg_choice or bg2_choice:
        if bg_choice:
            bg_path = (ROOT / bg_choice).resolve()
            if not str(bg_path).startswith(str(ROOT)) or not bg_path.exists():
                bg_path = narrate.resolve_bg(bg_choice)
            cmd.extend(['--bg', str(bg_path), '--bg-volume', str(float(payload.get('bg_volume', 0.22)))])
        if bg2_choice:
            bg2_path = (ROOT / bg2_choice).resolve()
            if not str(bg2_path).startswith(str(ROOT)) or not bg2_path.exists():
                bg2_path = narrate.resolve_bg(bg2_choice)
            cmd.extend(['--bg2', str(bg2_path), '--bg2-volume', str(float(payload.get('bg2_volume', 0.14)))])
        if not payload.get('duck', True):
            cmd.append('--no-duck')
    else:
        cmd.append('--no-bg')

    cmd.extend(['--pause', str(float(payload.get('pause', 0.23)))])
    cmd.extend(['--tail', str(float(payload.get('tail', 1.5 if (bg_choice or bg2_choice) else 0.0)))])

    cmd.extend(['--tone', tone])
    for key, flag in (
        ('warmth', '--warmth'),
        ('brightness', '--brightness'),
        ('pitch', '--pitch'),
        ('speed', '--speed'),
        ('reverb', '--reverb'),
        ('width', '--width'),
    ):
        val = payload.get(key)
        if val is not None:
            cmd.extend([flag, str(float(val))])

    for key, flag, default in (
        ('emotion', '--emotion', narrate.DEFAULT_EMOTION),
        ('cfg', '--cfg', narrate.DEFAULT_CFG),
        ('temperature', '--temperature', narrate.DEFAULT_TEMP),
    ):
        val = payload.get(key)
        cmd.extend([flag, str(float(val) if val is not None else default)])

    return cmd, out_path, out_url, srt_url


def run_job(cmd, out_path, out_url, srt_url):
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        with JOB_LOCK:
            JOB['proc'] = proc
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.rstrip()
            if line:
                append_log(line)
        code = proc.wait()
        with JOB_LOCK:
            JOB['exit_code'] = code
            JOB['running'] = False
            JOB['finished_at'] = time.time()
            JOB['proc'] = None
            if code == 0:
                stamp = int(time.time() * 1000)
                if out_path:
                    JOB['output_file'] = out_path.name
                    JOB['output_url'] = f'{out_url}?t={stamp}'
                    srt_disk = out_path.with_suffix('.srt')
                    JOB['srt_url'] = f'{srt_url}?t={stamp}' if srt_disk.exists() else None
                JOB['error'] = None
                JOB['progress']['label'] = 'Done'
            else:
                JOB['error'] = f'Process exited with code {code}'
    except Exception as exc:
        append_log(f'Error: {exc}')
        with JOB_LOCK:
            JOB['running'] = False
            JOB['finished_at'] = time.time()
            JOB['exit_code'] = -1
            JOB['proc'] = None
            JOB['error'] = str(exc)


def run_reel_job(audio_path, out_mp4, video_url, title, bg_media):
    try:
        append_log(f'Exporting Reel MP4 -> {out_mp4.name} (1080x1920 + Hindi captions)…')
        reel_export.export_reel(audio_path, out_mp4, title=title, bg_media=bg_media)
        append_log(f'Saved Reel {out_mp4.name}')
        with JOB_LOCK:
            JOB['running'] = False
            JOB['finished_at'] = time.time()
            JOB['exit_code'] = 0
            JOB['output_file'] = out_mp4.name
            JOB['video_url'] = f'{video_url}?t={int(time.time() * 1000)}'
            JOB['progress'] = {'current': 1, 'total': 1, 'label': 'Reel exported!'}
            JOB['error'] = None
    except Exception as exc:
        append_log(f'Reel export error: {exc}')
        with JOB_LOCK:
            JOB['running'] = False
            JOB['finished_at'] = time.time()
            JOB['exit_code'] = -1
            JOB['error'] = str(exc)


def run_batch_variants_job(base_payload, variants):
    done = []
    total = len(variants)
    stamp = datetime.now().strftime('%H%M%S')
    try:
        for idx, var in enumerate(variants, 1):
            label = var.get('label') or f'variant_{idx}'
            append_log(f'Rendering variant {idx}/{total}: {label}')
            with JOB_LOCK:
                JOB['progress'] = {'current': idx - 1, 'total': total, 'label': f'Variant {idx}/{total}: {label}'}
            p = dict(base_payload)
            p['mode'] = 'full'
            for k in ('tone', 'bg', 'bg_volume', 'bg2', 'bg2_volume', 'pause', 'tail'):
                if k in var:
                    p[k] = var[k]
            fn = f'ab_{slugify(label)}_{stamp}.mp3'
            cmd, out_path, out_url, srt_url = build_command(p, custom_out_name=fn)
            proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            with JOB_LOCK:
                JOB['proc'] = proc
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    append_log(line)
            code = proc.wait()
            if code != 0:
                raise RuntimeError(f'Variant {label} exited with code {code}')
            ts = int(time.time() * 1000)
            done.append({
                'label': label,
                'name': out_path.name,
                'url': f'{out_url}?t={ts}',
                'srt_url': f'{srt_url}?t={ts}' if out_path.with_suffix('.srt').exists() else None,
            })
            with JOB_LOCK:
                JOB['variants'] = list(done)
        with JOB_LOCK:
            JOB['running'] = False
            JOB['finished_at'] = time.time()
            JOB['exit_code'] = 0
            JOB['proc'] = None
            JOB['progress'] = {'current': total, 'total': total, 'label': f'Rendered {total} variants!'}
            if done:
                JOB['output_file'] = done[0]['name']
                JOB['output_url'] = done[0]['url']
                JOB['srt_url'] = done[0]['srt_url']
    except Exception as exc:
        append_log(f'Batch variant error: {exc}')
        with JOB_LOCK:
            JOB['running'] = False
            JOB['finished_at'] = time.time()
            JOB['exit_code'] = -1
            JOB['proc'] = None
            JOB['error'] = str(exc)


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def send_json(self, data, status=HTTPStatus.OK):
        body = json.dumps(data, ensure_ascii=False).encode('utf8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get('Content-Length', 0))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode('utf8'))

    def serve_file(self, path, download=False):
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, 'File not found')
            return
        ext = path.suffix.lower()
        ctype = 'text/plain; charset=utf-8' if ext == '.srt' else mimetypes.guess_type(str(path))[0]
        size = path.stat().st_size
        range_hdr = self.headers.get('Range')
        start, end = 0, size - 1
        status = HTTPStatus.OK

        if range_hdr and range_hdr.startswith('bytes='):
            spec = range_hdr[6:].split(',')[0].strip()
            s_part, e_part = spec.split('-', 1)
            if s_part:
                start = int(s_part)
            if e_part:
                end = min(int(e_part), size - 1)
            if start <= end < size:
                status = HTTPStatus.PARTIAL_CONTENT
            else:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return

        length = end - start + 1
        self.send_response(status)
        self.send_header('Content-Type', ctype or 'application/octet-stream')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        if download:
            self.send_header('Content-Disposition', f'attachment; filename="{path.name}"')
        self.end_headers()

        with path.open('rb') as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except BrokenPipeError:
                    break
                remaining -= len(chunk)

    def do_GET(self):
        parsed = urlparse(self.path)
        route = unquote(parsed.path)
        qs = parse_qs(parsed.query)

        if route in ('/', '/index.html'):
            self.serve_file(UI_DIR / 'index.html')
            return

        if route == '/api/state':
            ep = get_active_episode()
            paths = episode_paths(ep)
            story = paths['story'].read_text(encoding='utf8') if paths['story'].exists() else ''
            with JOB_LOCK:
                job_snap = {k: v for k, v in JOB.items() if k != 'proc'}
            self.send_json({
                'active_episode': ep,
                'episodes': list_episodes(),
                'settings': load_settings(ep),
                'story': story,
                'cast': load_cast(ep),
                'lines': inspect_lines(story, ep=ep),
                'tones': narrate.TONE_PRESETS,
                'languages': narrate.SUPPORTED_LANGS,
                'backgrounds': list_audio_dir(BG_DIR, BG_LABELS, '/media/backgrounds'),
                'sfx': list_audio_dir(SFX_DIR, SFX_LABELS, '/media/sfx'),
                'refs': list_refs(),
                'renders': list_renders(ep),
                'defaults': {
                    'lang': narrate.DEFAULT_LANG,
                    'emotion': narrate.DEFAULT_EMOTION,
                    'cfg': narrate.DEFAULT_CFG,
                    'temperature': narrate.DEFAULT_TEMP,
                    'bg_volume': 0.22,
                    'bg2_volume': 0.14,
                    'pause': 0.23,
                    'tail': 1.5,
                    'duck': True,
                    'width': 0.0,
                },
                'job': job_snap,
            })
            return

        if route == '/api/episodes':
            self.send_json({'active_episode': get_active_episode(), 'episodes': list_episodes()})
            return

        if route == '/api/cast':
            self.send_json({'cast': load_cast()})
            return

        if route == '/api/lines':
            paths = episode_paths()
            story = paths['story'].read_text(encoding='utf8') if paths['story'].exists() else ''
            ref = qs.get('ref', ['reference.wav'])[0]
            emotion = float(qs.get('emotion', [narrate.DEFAULT_EMOTION])[0])
            cfg = float(qs.get('cfg', [narrate.DEFAULT_CFG])[0])
            temp = float(qs.get('temperature', [narrate.DEFAULT_TEMP])[0])
            lang = qs.get('lang', [narrate.DEFAULT_LANG])[0]
            self.send_json({'lines': inspect_lines(story, ref, emotion, cfg, temp, lang)})
            return

        if route == '/api/job':
            with JOB_LOCK:
                job_snap = {k: v for k, v in JOB.items() if k != 'proc'}
            self.send_json({'job': job_snap, 'renders': list_renders()})
            return

        if route.startswith('/media/takes/'):
            parts = route[len('/media/takes/'):].split('/', 1)
            if len(parts) != 2:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            try:
                folder = safe_filename(parts[0])
                fname = safe_filename(parts[1])
            except ValueError:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            target = (TAKES_DIR / folder / fname).resolve()
            if not str(target).startswith(str(TAKES_DIR.resolve())) or target.suffix.lower() not in ALLOWED_AUDIO:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self.serve_file(target)
            return

        if route.startswith('/media/ep/'):
            parts = route[len('/media/ep/'):].split('/', 1)
            if len(parts) != 2:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            try:
                ep_slug = slugify(parts[0])
                fname = safe_filename(parts[1])
            except ValueError:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            base = (EPISODES_DIR / ep_slug / 'renders').resolve()
            target = (base / fname).resolve()
            if not str(target).startswith(str(base)) or target.suffix.lower() not in ALLOWED_MEDIA:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self.serve_file(target, download='download=1' in parsed.query)
            return

        if route.startswith('/media/'):
            parts = route[len('/media/'):].split('/', 1)
            if len(parts) != 2:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            bucket, name = parts
            download = 'download=1' in parsed.query
            try:
                fname = safe_filename(name)
            except ValueError:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return

            bucket_map = {
                'root': ROOT,
                'backgrounds': BG_DIR,
                'sfx': SFX_DIR,
                'refs': REFS_DIR,
                'outputs': OUTPUTS_DIR,
            }
            base = bucket_map.get(bucket)
            if not base:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            target = (base / fname).resolve()
            if not str(target).startswith(str(base.resolve())) or target.suffix.lower() not in ALLOWED_MEDIA:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self.serve_file(target, download=download)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        parsed = urlparse(self.path)
        route = unquote(parsed.path)

        try:
            payload = self.read_json()
        except Exception as exc:
            self.send_json({'error': f'Invalid JSON: {exc}'}, status=HTTPStatus.BAD_REQUEST)
            return

        if route == '/api/episode/create':
            name = (payload.get('name') or '').strip()
            if not name:
                self.send_json({'error': 'Episode name required.'}, status=HTTPStatus.BAD_REQUEST)
                return
            slug = slugify(name)
            ep_dir = EPISODES_DIR / slug
            ep_dir.mkdir(parents=True, exist_ok=True)
            (ep_dir / 'renders').mkdir(exist_ok=True)
            (ep_dir / 'meta.json').write_text(json.dumps({'name': name, 'created': datetime.now().isoformat()}, ensure_ascii=False, indent=2), encoding='utf8')
            if payload.get('copy_current'):
                cur = episode_paths()
                if cur['story'].exists():
                    (ep_dir / 'story.txt').write_text(cur['story'].read_text(encoding='utf8'), encoding='utf8')
                if cur['cast'].exists():
                    (ep_dir / 'cast.json').write_text(cur['cast'].read_text(encoding='utf8'), encoding='utf8')
            else:
                (ep_dir / 'story.txt').write_text('', encoding='utf8')
                (ep_dir / 'cast.json').write_text('{}', encoding='utf8')
            if isinstance(payload.get('settings'), dict):
                save_settings(payload['settings'], slug)
            set_active_episode(slug)
            self.send_json({'ok': True, 'active_episode': slug, 'episodes': list_episodes()})
            return

        if route == '/api/episode/switch':
            slug = payload.get('slug') or 'default'
            if slug != 'default' and not (EPISODES_DIR / slug).is_dir():
                self.send_json({'error': 'Episode not found.'}, status=HTTPStatus.NOT_FOUND)
                return
            set_active_episode(slug)
            self.send_json({'ok': True, 'active_episode': slug})
            return

        if route == '/api/episode/save-settings':
            save_settings(payload.get('settings', {}))
            self.send_json({'ok': True})
            return

        if route == '/api/cast':
            saved = save_cast(payload.get('cast', {}))
            paths = episode_paths()
            story = paths['story'].read_text(encoding='utf8') if paths['story'].exists() else ''
            self.send_json({
                'ok': True,
                'cast': saved,
                'lines': inspect_lines(
                    story,
                    payload.get('ref', 'reference.wav'),
                    float(payload.get('emotion', narrate.DEFAULT_EMOTION)),
                    float(payload.get('cfg', narrate.DEFAULT_CFG)),
                    float(payload.get('temperature', narrate.DEFAULT_TEMP)),
                    payload.get('lang', narrate.DEFAULT_LANG),
                ),
            })
            return

        if route == '/api/story':
            text = payload.get('story', '')
            if not isinstance(text, str):
                self.send_json({'error': 'story must be a string'}, status=HTTPStatus.BAD_REQUEST)
                return
            episode_paths()['story'].write_text(text.strip() + '\n', encoding='utf8')
            self.send_json({
                'ok': True,
                'lines': inspect_lines(
                    text,
                    payload.get('ref', 'reference.wav'),
                    float(payload.get('emotion', narrate.DEFAULT_EMOTION)),
                    float(payload.get('cfg', narrate.DEFAULT_CFG)),
                    float(payload.get('temperature', narrate.DEFAULT_TEMP)),
                    payload.get('lang', narrate.DEFAULT_LANG),
                ),
            })
            return

        if route == '/api/auto-direct':
            story_text = payload.get('story', '')
            if not isinstance(story_text, str):
                paths = episode_paths()
                story_text = paths['story'].read_text(encoding='utf8') if paths['story'].exists() else ''
            suggestions = director.suggest_direction(story_text, SFX_DIR)
            self.send_json({'ok': True, 'suggestions': suggestions})
            return

        if route == '/api/mic-save':
            label = (payload.get('name') or 'my_voice').strip()
            data_b64 = payload.get('data', '')
            if not data_b64:
                self.send_json({'error': 'No recording data received.'}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                raw_bytes = base64.b64decode(data_b64.split(',')[-1])
                if len(raw_bytes) < 1000:
                    raise ValueError('Recording too short.')
                if len(raw_bytes) > 30 * 1024 * 1024:
                    raise ValueError('Recording too large (max 30 MB).')
                slug = slugify(label)
                REFS_DIR.mkdir(parents=True, exist_ok=True)
                out_name = f'mic_{slug}.wav'
                n = 2
                while (REFS_DIR / out_name).exists():
                    out_name = f'mic_{slug}_{n}.wav'
                    n += 1
                out_path = REFS_DIR / out_name

                with tempfile.TemporaryDirectory() as d:
                    inp = Path(d) / 'mic_raw.webm'
                    inp.write_bytes(raw_bytes)
                    # Clean noise, cut rumble, trim leading/trailing silence, normalize for Chatterbox!
                    af = (
                        'highpass=f=85,lowpass=f=11000,afftdn=nf=-25,'
                        'silenceremove=start_periods=1:start_threshold=-40dB:start_silence=0.1,'
                        'areverse,silenceremove=start_periods=1:start_threshold=-40dB:start_silence=0.15,areverse,'
                        'loudnorm=I=-18:TP=-2.0:LRA=9'
                    )
                    subprocess.run(
                        [narrate.ffmpeg, '-loglevel', 'error', '-y', '-i', str(inp), '-af', af, '-ac', '1', '-ar', str(narrate.SR), '-c:a', 'pcm_s16le', str(out_path)],
                        check=True,
                    )
                dur = round(len(narrate.decode(out_path)) / narrate.SR, 2)
                meta_path = REFS_DIR / 'voices.json'
                meta = json.loads(meta_path.read_text(encoding='utf8')) if meta_path.exists() else []
                meta.append({
                    'file': out_name,
                    'state': 'Custom Recordings',
                    'district': label,
                    'gender': 'Mic Recording',
                    'duration': dur,
                    'snr_db': 45.0,
                    'active_pct': 85.0,
                    'source': 'Recorded in Voice Studio (cleaned & normalized)',
                })
                meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf8')
                self.send_json({'ok': True, 'saved': f'refs/{out_name}', 'duration': dur, 'refs': list_refs()})
            except Exception as exc:
                self.send_json({'error': f'Mic cleanup failed: {exc}'}, status=HTTPStatus.BAD_REQUEST)
            return

        if route == '/api/upload':
            kind = payload.get('kind')
            raw_name = payload.get('filename', '')
            data_b64 = payload.get('data', '')
            if kind not in ('background', 'sfx', 'ref'):
                self.send_json({'error': 'kind must be background, sfx, or ref'}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                fname = safe_filename(raw_name)
                if Path(fname).suffix.lower() not in ALLOWED_AUDIO:
                    raise ValueError('Supported formats: wav, mp3, m4a, ogg, flac')
                raw_bytes = base64.b64decode(data_b64.split(',')[-1])
                if len(raw_bytes) > 50 * 1024 * 1024:
                    raise ValueError('File too large (max 50 MB).')
            except Exception as exc:
                self.send_json({'error': str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            dest_dir = {'background': BG_DIR, 'sfx': SFX_DIR, 'ref': REFS_DIR}[kind]
            dest_dir.mkdir(parents=True, exist_ok=True)
            (dest_dir / fname).write_bytes(raw_bytes)
            self.send_json({
                'ok': True,
                'backgrounds': list_audio_dir(BG_DIR, BG_LABELS, '/media/backgrounds'),
                'sfx': list_audio_dir(SFX_DIR, SFX_LABELS, '/media/sfx'),
                'refs': list_refs(),
                'saved': f'{dest_dir.name}/{fname}',
            })
            return

        if route == '/api/delete-render':
            bucket = payload.get('bucket', '')
            name = payload.get('name', '')
            try:
                target, _ = resolve_render_path(bucket, name)
            except ValueError as exc:
                self.send_json({'error': str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            if bucket == 'root' and target.name not in ('Preview.mp3', 'IND-Toon.mp3'):
                self.send_json({'error': 'Cannot delete that file'}, status=HTTPStatus.FORBIDDEN)
                return
            if target.suffix.lower() != '.mp3':
                self.send_json({'error': 'Forbidden'}, status=HTTPStatus.FORBIDDEN)
                return
            if target.exists():
                target.unlink()
            for extra in (target.with_suffix('.srt'), target.parent / f'{target.stem}_reel.mp4'):
                if extra.exists():
                    extra.unlink()
            self.send_json({'ok': True, 'renders': list_renders()})
            return

        if route == '/api/export-reel':
            with JOB_LOCK:
                if JOB['running']:
                    self.send_json({'error': 'Another job is already running.'}, status=HTTPStatus.CONFLICT)
                    return
            try:
                bucket = payload.get('bucket', 'outputs')
                name = payload.get('name', '')
                audio_path, _ = resolve_render_path(bucket, name)
                if not audio_path.exists():
                    raise FileNotFoundError(f'Audio render not found: {name}')
                paths = episode_paths()
                out_dir = paths['renders']
                out_dir.mkdir(parents=True, exist_ok=True)
                out_mp4 = out_dir / f'{audio_path.stem}_reel.mp4'
                url_prefix = '/media/outputs' if paths['renders_bucket'] == 'outputs' else f"/media/ep/{paths['slug']}"
                video_url = f'{url_prefix}/{out_mp4.name}'

                bg_media_path = None
                if payload.get('bg_media_data') and payload.get('bg_media_name'):
                    mname = safe_filename(payload['bg_media_name'])
                    if Path(mname).suffix.lower() not in ALLOWED_REEL_MEDIA:
                        raise ValueError('Supported reel media: jpg, png, webp, mp4, mov, webm')
                    REEL_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
                    bg_media_path = REEL_MEDIA_DIR / mname
                    bg_media_path.write_bytes(base64.b64decode(payload['bg_media_data'].split(',')[-1]))

                title = (payload.get('title') or audio_path.stem.replace('_', ' ').title()).strip()
            except Exception as exc:
                self.send_json({'error': str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            with JOB_LOCK:
                JOB.update({
                    'running': True, 'mode': 'reel', 'started_at': time.time(),
                    'finished_at': None, 'exit_code': None, 'output_file': out_mp4.name,
                    'output_url': None, 'srt_url': None, 'video_url': None, 'variants': [],
                    'progress': {'current': 0, 'total': 1, 'label': 'Rendering 9:16 Reel MP4…'},
                    'logs': [f'Starting 9:16 Reel export for {audio_path.name}…'], 'error': None, 'proc': None,
                })
            threading.Thread(target=run_reel_job, args=(audio_path, out_mp4, video_url, title, bg_media_path), daemon=True).start()
            self.send_json({'ok': True, 'output_file': out_mp4.name})
            return

        if route == '/api/batch-variants':
            with JOB_LOCK:
                if JOB['running']:
                    self.send_json({'error': 'Another job is already running.'}, status=HTTPStatus.CONFLICT)
                    return
            variants = payload.get('variants') or []
            if not variants or len(variants) > 6:
                self.send_json({'error': 'Select 1 to 6 variants.'}, status=HTTPStatus.BAD_REQUEST)
                return
            story_text = payload.get('story')
            if isinstance(story_text, str):
                episode_paths()['story'].write_text(story_text.strip() + '\n', encoding='utf8')
            with JOB_LOCK:
                JOB.update({
                    'running': True, 'mode': 'variants', 'started_at': time.time(),
                    'finished_at': None, 'exit_code': None, 'output_file': None,
                    'output_url': None, 'srt_url': None, 'video_url': None, 'variants': [],
                    'progress': {'current': 0, 'total': len(variants), 'label': f'Rendering {len(variants)} variants…'},
                    'logs': [f'Starting A/B batch export ({len(variants)} variants)…'], 'error': None, 'proc': None,
                })
            threading.Thread(target=run_batch_variants_job, args=(payload, variants), daemon=True).start()
            self.send_json({'ok': True})
            return

        if route in ('/api/generate', '/api/regen-line'):
            with JOB_LOCK:
                if JOB['running']:
                    self.send_json({'error': 'A generation job is already running.'}, status=HTTPStatus.CONFLICT)
                    return
            if route == '/api/regen-line':
                payload['mode'] = 'regen_line'
            try:
                cmd, out_path, out_url, srt_url = build_command(payload)
            except Exception as exc:
                self.send_json({'error': str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            mode = payload.get('mode', 'preview')
            with JOB_LOCK:
                JOB.update({
                    'running': True, 'mode': mode, 'started_at': time.time(),
                    'finished_at': None, 'exit_code': None,
                    'output_file': out_path.name if out_path else None,
                    'output_url': None, 'srt_url': None, 'video_url': None, 'variants': [],
                    'progress': {'current': 0, 'total': 0, 'label': f'Starting {mode}…'},
                    'logs': [f'Starting {mode}' + (f' -> {out_path.name}' if out_path else '')],
                    'error': None, 'proc': None,
                })
            threading.Thread(target=run_job, args=(cmd, out_path, out_url, srt_url), daemon=True).start()
            self.send_json({'ok': True, 'output_file': out_path.name if out_path else None})
            return

        if route == '/api/cancel':
            with JOB_LOCK:
                proc = JOB.get('proc')
                if proc and JOB['running']:
                    proc.terminate()
                    JOB['logs'].append('Cancellation requested...')
                    self.send_json({'ok': True})
                    return
            self.send_json({'ok': False, 'message': 'No active job.'})
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def main():
    p = argparse.ArgumentParser(description='Launch IND-Toon Voice Studio UI on localhost.')
    p.add_argument('--port', type=int, default=7860, help='Local port (default: 7860).')
    p.add_argument('--host', default='127.0.0.1', help='Host interface (default: 127.0.0.1).')
    args = p.parse_args()

    for d in (BG_DIR, SFX_DIR, REFS_DIR, OUTPUTS_DIR, EPISODES_DIR):
        d.mkdir(parents=True, exist_ok=True)

    server = ThreadingHTTPServer((args.host, args.port), StudioHandler)
    print(f'IND-Toon Voice Studio running at http://{args.host}:{args.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down.')
        server.server_close()


if __name__ == '__main__':
    main()
