"""Generate procedural storytelling sound effects into sfx/ (numpy + scipy only).

Zero copyright restrictions. Replace or add custom WAV/MP3 files in sfx/ anytime.
"""
import argparse
from pathlib import Path
import wave

import numpy as np
from scipy.signal import butter, sosfiltfilt

SR = 44100


def filt(sig, kind, cutoff, order=3):
    sos = butter(order, cutoff, btype=kind, fs=SR, output='sos')
    return sosfiltfilt(sos, sig)


def norm(sig, peak=0.85):
    m = np.max(np.abs(sig)) or 1.0
    return (sig / m) * peak


def save_wav(path, sig):
    pcm = (np.clip(sig, -1.0, 1.0) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as wf:
        wf.setparams((1, 2, SR, 0, 'NONE', 'NONE'))
        wf.writeframes(pcm.tobytes())


def sfx_thunder(rng):
    dur = 4.2
    n = int(SR * dur)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    # Initial sharp crack + slow rolling low rumble
    crack = filt(noise, 'bandpass', [220, 2600]) * np.exp(-((t - 0.12) / 0.08) ** 2) * 0.9
    roll_env = np.where(t < 0.15, t / 0.15, np.exp(-(t - 0.15) / 1.45))
    mod = 0.65 + 0.35 * np.sin(2 * np.pi * 2.1 * t) * np.exp(-t / 2.2)
    rumble = filt(noise, 'lowpass', 180) * roll_env * mod * 1.6
    return norm(crack + rumble)


def sfx_heartbeat(rng):
    dur = 2.6
    n = int(SR * dur)
    t = np.arange(n) / SR
    sig = np.zeros(n)
    for beat_t in (0.15, 0.38, 1.05, 1.28, 1.95, 2.18):
        dt = t - beat_t
        mask = dt >= 0
        env = np.zeros(n)
        env[mask] = np.exp(-dt[mask] * 18.0) * np.sin(np.minimum(dt[mask] * 80.0, np.pi))
        tone = np.sin(2 * np.pi * (56.0 - 18.0 * np.clip(dt, 0, 0.25)) * np.maximum(dt, 0))
        gain = 1.0 if int(round((beat_t - 0.15) * 10)) % 9 == 0 else 0.72
        sig += gain * env * tone
    return norm(filt(sig, 'lowpass', 160))


def sfx_car_pass(rng):
    dur = 3.2
    n = int(SR * dur)
    t = np.arange(n) / SR
    center = 1.5
    # Doppler pitch shift from approaching to receding
    doppler = 1.0 - 0.22 * np.tanh((t - center) * 2.3)
    phase = 2 * np.pi * np.cumsum(92.0 * doppler) / SR
    engine = (0.55 * np.sin(phase) + 0.30 * np.sin(2 * phase) + 0.15 * np.sin(3 * phase))
    tire = filt(rng.standard_normal(n), 'bandpass', [350, 2200])
    whoosh_env = np.exp(-((t - center) / 0.62) ** 2)
    return norm((0.45 * engine + 0.85 * tire) * whoosh_env)


def sfx_door_creak(rng):
    dur = 2.0
    n = int(SR * dur)
    t = np.arange(n) / SR
    # Slow metallic/wooden stick-slip pitch glide
    f = 240 + 180 * np.sin(2 * np.pi * 0.45 * t) + 60 * np.sin(2 * np.pi * 11.0 * t)
    phase = 2 * np.pi * np.cumsum(f) / SR
    pulse = np.sign(np.sin(phase)) * (0.4 + 0.6 * np.maximum(0, np.sin(2 * np.pi * 17.0 * t)))
    env = np.sin(np.pi * t / dur) ** 0.8
    body = filt(pulse + 0.15 * rng.standard_normal(n), 'bandpass', [280, 1800]) * env
    return norm(body, 0.78)


def sfx_wind_gust(rng):
    dur = 3.6
    n = int(SR * dur)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    env = np.sin(np.pi * t / dur) ** 1.7
    low = filt(noise, 'bandpass', [160, 520]) * env
    whistle = filt(noise, 'bandpass', [680, 1250]) * (env ** 2) * 0.5
    return norm(low + whistle)


def sfx_bell_toll(rng):
    dur = 4.5
    n = int(SR * dur)
    t = np.arange(n) / SR
    # Deep haunting metallic temple/tower bell inharmonic partials
    partials = [(196.0, 1.0, 0.9), (392.0, 0.55, 1.2), (466.0, 0.35, 1.6), (587.3, 0.40, 1.9), (784.0, 0.20, 2.5)]
    sig = np.zeros(n)
    for freq, amp, decay in partials:
        sig += amp * np.sin(2 * np.pi * freq * t) * np.exp(-t * decay)
    attack = np.minimum(t / 0.012, 1.0)
    return norm(sig * attack)


def sfx_footsteps(rng):
    dur = 3.2
    n = int(SR * dur)
    sig = np.zeros(n)
    for step_t in (0.15, 0.82, 1.50, 2.18, 2.82):
        start = int(step_t * SR)
        length = int(0.18 * SR)
        if start + length >= n:
            break
        lt = np.arange(length) / SR
        grit = filt(rng.standard_normal(length), 'bandpass', [450, 3200]) * np.exp(-lt * 22.0)
        thump = np.sin(2 * np.pi * 88.0 * lt) * np.exp(-lt * 32.0) * 0.7
        sig[start:start + length] += (grit * 0.8 + thump) * float(rng.uniform(0.75, 1.0))
    return norm(sig)


def sfx_boom_hit(rng):
    dur = 2.8
    n = int(SR * dur)
    t = np.arange(n) / SR
    # Dramatic cinematic sub drop + metallic impact burst
    sub_f = 95.0 * np.exp(-t * 1.4) + 34.0
    sub_phase = 2 * np.pi * np.cumsum(sub_f) / SR
    sub = np.sin(sub_phase) * np.exp(-t * 1.55)
    hit = filt(rng.standard_normal(n), 'lowpass', 950) * np.exp(-t * 7.5) * 0.8
    tail = filt(rng.standard_normal(n), 'bandpass', [90, 360]) * np.exp(-t * 2.2) * 0.35
    return norm((sub + hit + tail) * np.minimum(t / 0.008, 1.0))


def sfx_boing(rng):
    dur = 1.1
    n = int(SR * dur)
    t = np.arange(n) / SR
    f = 190.0 + 170.0 * np.exp(-t * 2.2) + 85.0 * np.sin(2 * np.pi * 11.5 * t) * np.exp(-t * 2.0)
    phase = 2 * np.pi * np.cumsum(f) / SR
    sig = (np.sin(phase) + 0.25 * np.sin(2 * phase)) * np.exp(-t * 2.8) * np.minimum(t / 0.01, 1.0)
    return norm(sig)


def sfx_slide_whistle(rng):
    dur = 0.9
    n = int(SR * dur)
    t = np.arange(n) / SR
    f = 480.0 + 1450.0 * (t / dur) ** 1.3
    phase = 2 * np.pi * np.cumsum(f) / SR
    env = np.sin(np.pi * t / dur) ** 0.45
    return norm(np.sin(phase) * env, 0.72)


def sfx_pop(rng):
    dur = 0.22
    n = int(SR * dur)
    t = np.arange(n) / SR
    f = 320.0 + 900.0 * np.exp(-t * 45.0)
    phase = 2 * np.pi * np.cumsum(f) / SR
    return norm(np.sin(phase) * np.exp(-t * 32.0))


SFX_BUILDERS = {
    'thunder': ('Rolling distant thunderclap', sfx_thunder),
    'heartbeat': ('Tense double-thump heartbeat', sfx_heartbeat),
    'car_pass': ('Doppler night vehicle pass-by', sfx_car_pass),
    'door_creak': ('Slow eerie door/barrier creak', sfx_door_creak),
    'wind_gust': ('Cold swirling wind gust', sfx_wind_gust),
    'bell_toll': ('Haunting deep bell toll', sfx_bell_toll),
    'footsteps': ('Slow gravel/road footsteps', sfx_footsteps),
    'boom_hit': ('Low cinematic twist boom', sfx_boom_hit),
    'boing': ('Funny cartoon spring boing', sfx_boing),
    'slide_whistle': ('Playful rising slide whistle', sfx_slide_whistle),
    'pop': ('Snappy cartoon bubble pop', sfx_pop),
}


def main():
    p = argparse.ArgumentParser(description='Generate procedural storytelling SFX into sfx/.')
    p.add_argument('--out-dir', default='sfx', help='Output directory (default: sfx).')
    p.add_argument('--seed', type=int, default=108, help='Random seed.')
    args = p.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for idx, (name, (_, fn)) in enumerate(SFX_BUILDERS.items()):
        rng = np.random.default_rng(args.seed + idx)
        audio = fn(rng)
        out = out_dir / f'{name}.wav'
        save_wav(out, audio)
        print(f'Saved {out.resolve()} ({len(audio) / SR:.1f}s)')


if __name__ == '__main__':
    main()
