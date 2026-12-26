"""Export 9:16 vertical Reel / Short MP4 videos with animated waveform & burned-in Hindi captions.

Uses imageio-ffmpeg (which includes libass, libfreetype, libx264, aac, showwaves, gradients).
"""
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap

try:
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    ffmpeg = 'ffmpeg'

SRT_BLOCK_RE = re.compile(
    r'(\d+)\s*\n(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})\s*\n([\s\S]*?)(?=\n\s*\n|\Z)'
)
SPEAKER_PREFIX_RE = re.compile(r'^([A-Za-z][A-Za-z0-9_ ]{0,24}):\s*(.+)$', re.DOTALL)

SPEAKER_PALETTE_ASS = [
    '&H000B9EF5&',  # amber
    '&H00F8BD38&',  # sky
    '&H00FA8BA7&',  # violet
    '&H0099D334&',  # emerald
    '&H008571FB&',  # rose
    '&H0024BFFB&',  # gold
]


def _spk_ass_color(name):
    h = 0
    for ch in name:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return SPEAKER_PALETTE_ASS[h % len(SPEAKER_PALETTE_ASS)]


def _srt_to_ass_time(t):
    # 00:00:06,695 -> 0:00:06.70
    hh, mm, rest = t.split(':')
    ss, ms = rest.split(',')
    cs = round(int(ms) / 10)
    sec = int(ss)
    m = int(mm)
    h = int(hh)
    if cs >= 100:
        cs -= 100
        sec += 1
    if sec >= 60:
        sec -= 60
        m += 1
    if m >= 60:
        m -= 60
        h += 1
    return f'{h}:{m:02d}:{sec:02d}.{cs:02d}'


def _escape_ass(text):
    return text.replace('\\', '').replace('{', '').replace('}', '').strip()


def _wrap_hindi(text, width=28):
    lines = textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False)
    return r'\N'.join(lines) if lines else text


def srt_to_ass(srt_path, ass_path, title='', width=1080, height=1920):
    font_name = 'Kohinoor Devanagari'
    header = f"""[Script Info]
Title: {title or 'IND-Toon Reel'}
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},62,&H00FFFFFF,&H000B9EF5,&H00000000,&H90080A0F,-1,0,0,0,100,100,0,0,3,14,0,2,80,80,430,1
Style: Title,{font_name},52,&H000B9EF5,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4,2,8,70,70,180,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    if srt_path and Path(srt_path).exists():
        raw = Path(srt_path).read_text(encoding='utf8', errors='replace')
        # Measure final end time for title overlay
        last_end = '0:05:00.00'
        for m in SRT_BLOCK_RE.finditer(raw):
            start_ass = _srt_to_ass_time(m.group(2))
            end_ass = _srt_to_ass_time(m.group(3))
            last_end = end_ass
            body = ' '.join(m.group(4).strip().splitlines())
            sm = SPEAKER_PREFIX_RE.match(body)
            if sm:
                spk = _escape_ass(sm.group(1).strip().upper())
                dlg = _escape_ass(sm.group(2).strip())
                col = _spk_ass_color(spk)
                text = f'{{\\c{col}\\fs46}}{spk}{{\\rCaption}}\\N{_wrap_hindi(dlg, 28)}'
            else:
                text = _wrap_hindi(_escape_ass(body), 28)
            events.append(f'Dialogue: 1,{start_ass},{end_ass},Caption,,0,0,0,,{text}')
        if title:
            safe_title = _escape_ass(title)
            events.insert(0, f'Dialogue: 0,0:00:00.00,{last_end},Title,,0,0,0,,{safe_title}')
    elif title:
        events.append(f'Dialogue: 0,0:00:00.00,0:10:00.00,Title,,0,0,0,,{_escape_ass(title)}')

    Path(ass_path).write_text(header + '\n'.join(events) + '\n', encoding='utf8')


def probe_duration(audio_path):
    # Parse Duration from ffmpeg -i stderr (imageio_ffmpeg doesn't bundle ffprobe).
    proc = subprocess.run([ffmpeg, '-i', str(audio_path)], capture_output=True, text=True)
    m = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', proc.stderr)
    if not m:
        return 10.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def export_reel(audio_path, output_mp4, srt_path=None, bg_media=None, title='IND-Toon Studio', width=1080, height=1920, fps=30):
    audio_path = Path(audio_path).resolve()
    output_mp4 = Path(output_mp4).resolve()
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    if not audio_path.exists():
        raise FileNotFoundError(f'Audio not found: {audio_path}')

    dur = probe_duration(audio_path)
    if srt_path is None:
        guess = audio_path.with_suffix('.srt')
        srt_path = guess if guess.exists() else None
    elif srt_path:
        srt_path = Path(srt_path).resolve()

    bg_path = Path(bg_media).resolve() if bg_media else None
    if bg_path and not bg_path.exists():
        raise FileNotFoundError(f'Background media not found: {bg_path}')

    image_exts = {'.jpg', '.jpeg', '.png', '.webp'}
    video_exts = {'.mp4', '.mov', '.webm', '.mkv', '.m4v'}

    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        ass_file = tmp / 'captions.ass'
        has_ass = bool(srt_path and srt_path.exists()) or bool(title)
        if has_ass:
            srt_to_ass(srt_path, ass_file, title=title, width=width, height=height)

        cmd = [ffmpeg, '-loglevel', 'error', '-y']
        if bg_path and bg_path.suffix.lower() in image_exts:
            cmd.extend(['-loop', '1', '-t', f'{dur:.3f}', '-i', str(bg_path), '-i', str(audio_path)])
            bg_chain = (
                f'[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,'
                f'crop={width}:{height},vignette=PI/4,drawbox=x=0:y=0:w=iw:h=ih:color=black@0.32:t=fill,'
                f'format=yuv420p[bgv]'
            )
            wave_src = '1:a'
        elif bg_path and bg_path.suffix.lower() in video_exts:
            cmd.extend(['-stream_loop', '-1', '-t', f'{dur:.3f}', '-i', str(bg_path), '-i', str(audio_path)])
            bg_chain = (
                f'[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,'
                f'crop={width}:{height},fps={fps},drawbox=x=0:y=0:w=iw:h=ih:color=black@0.35:t=fill,'
                f'format=yuv420p[bgv]'
            )
            wave_src = '1:a'
        else:
            # Animated dark studio gradient backdrop (no upload needed!)
            cmd.extend(['-i', str(audio_path)])
            bg_chain = (
                f'gradients=s={width}x{height}:r={fps}:d={dur:.3f}:c0=#0b0e17:c1=#1e1633:c2=#0a1a24:speed=0.04,'
                f'vignette=PI/5,format=yuv420p[bgv]'
            )
            wave_src = '0:a'

        wave_y = int(height * 0.56)
        ass_filter = ',ass=captions.ass' if has_ass else ''
        fc = (
            f'{bg_chain};'
            f'[{wave_src}]showwaves=s={width - 140}x220:mode=cline:rate={fps}:colors=#f59e0b@0.90|#38bdf8@0.55[wv];'
            f'[bgv][wv]overlay=(W-w)/2:{wave_y}{ass_filter}[vout]'
        )
        audio_map = '1:a' if bg_path else '0:a'
        cmd.extend([
            '-filter_complex', fc,
            '-map', '[vout]',
            '-map', audio_map,
            '-t', f'{dur:.3f}',
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '22', '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', '-b:a', '192k', '-ar', '44100',
            '-movflags', '+faststart',
            str(output_mp4),
        ])
        # Run with cwd=tmp so relative `ass=captions.ass` avoids escaping issues!
        subprocess.run(cmd, cwd=str(tmp), check=True)
    return output_mp4
