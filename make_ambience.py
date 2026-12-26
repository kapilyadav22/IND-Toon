"""Generate seamless procedural background ambience WAVs for multiple genres.

Purely procedural (numpy + scipy only) with zero copyright restrictions.
Usage:
  python make_ambience.py --all
  python make_ambience.py --preset rain --output bg_rain.wav --duration 30
"""
import argparse
from pathlib import Path
import wave

import numpy as np
from scipy.signal import butter, sosfiltfilt

SR = 44100


def band_noise(rng, n, low_hz, high_hz, order=3):
    noise = rng.standard_normal(n)
    sos = butter(order, [low_hz, high_hz], btype='bandpass', fs=SR, output='sos')
    out = sosfiltfilt(sos, noise)
    return out / (np.max(np.abs(out)) or 1.0)


def low_noise(rng, n, cutoff_hz, order=3):
    noise = rng.standard_normal(n)
    sos = butter(order, cutoff_hz, btype='lowpass', fs=SR, output='sos')
    out = sosfiltfilt(sos, noise)
    return out / (np.max(np.abs(out)) or 1.0)


def cyc(freq, duration):
    return np.round(freq * duration) / duration


def loop_crossfade(stereo, fade_sec=1.5):
    fade = min(int(SR * fade_sec), len(stereo) // 4)
    if fade > 0:
        w = np.linspace(0.0, 1.0, fade)[:, None]
        stereo[:fade] = stereo[:fade] * w + stereo[-fade:] * (1.0 - w)
        stereo = stereo[:-fade]
    peak = np.max(np.abs(stereo)) or 1.0
    return (stereo / peak) * 0.80


def preset_horror(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    gust_l = 0.50 + 0.35 * np.sin(2 * np.pi * cyc(2 / duration, duration) * t) + 0.15 * np.sin(2 * np.pi * cyc(5 / duration, duration) * t + 0.7)
    gust_r = 0.50 + 0.35 * np.sin(2 * np.pi * cyc(2 / duration, duration) * t + 0.9) + 0.15 * np.sin(2 * np.pi * cyc(3 / duration, duration) * t + 2.1)

    wind_l = band_noise(rng, n, 120, 420) * gust_l + band_noise(rng, n, 600, 1800) * (gust_l ** 2) * 0.25
    wind_r = band_noise(rng, n, 120, 420) * gust_r + band_noise(rng, n, 600, 1800) * (gust_r ** 2) * 0.25

    lfo = 0.78 + 0.22 * np.sin(2 * np.pi * (1 / duration) * t)
    f1, f2, f3 = cyc(55.0, duration), cyc(82.41, duration), cyc(55.25, duration)
    drone_l = (0.55 * np.sin(2 * np.pi * f1 * t) + 0.28 * np.sin(2 * np.pi * f2 * t + 0.4) + 0.20 * np.sin(2 * np.pi * f3 * t)) * lfo
    drone_r = (0.55 * np.sin(2 * np.pi * f1 * t + 0.15) + 0.28 * np.sin(2 * np.pi * f2 * t) + 0.20 * np.sin(2 * np.pi * f3 * t + 0.8)) * lfo
    return np.stack([0.48 * wind_l + 0.34 * drone_l, 0.48 * wind_r + 0.34 * drone_r], axis=1)


def preset_mystery(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    # Soft noir air bed + subtle slow heartbeat-like low pulse + high glass shimmer
    air_l = band_noise(rng, n, 250, 2400) * 0.22
    air_r = band_noise(rng, n, 250, 2400) * 0.22
    pulse_env = (0.5 + 0.5 * np.sin(2 * np.pi * cyc(0.55, duration) * t)) ** 6
    f_low = cyc(65.41, duration)  # C2
    f_min = cyc(77.78, duration)  # Eb2 minor tension
    f_hi = cyc(392.0, duration)   # G4
    shimmer = 0.5 + 0.5 * np.sin(2 * np.pi * cyc(0.15, duration) * t + 1.1)
    pad_l = 0.45 * np.sin(2 * np.pi * f_low * t) * (0.45 + 0.55 * pulse_env) + 0.20 * np.sin(2 * np.pi * f_min * t) + 0.10 * np.sin(2 * np.pi * f_hi * t) * shimmer
    pad_r = 0.45 * np.sin(2 * np.pi * f_low * t + 0.1) * (0.45 + 0.55 * pulse_env) + 0.20 * np.sin(2 * np.pi * f_min * t + 0.5) + 0.10 * np.sin(2 * np.pi * f_hi * t + 0.8) * shimmer
    return np.stack([air_l + 0.65 * pad_l, air_r + 0.65 * pad_r], axis=1)


def preset_rain(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    # Layered stereo rain (fine patter + mid body + distant low rumble)
    fine_l = band_noise(rng, n, 1800, 7500) * 0.34
    fine_r = band_noise(rng, n, 1800, 7500) * 0.34
    body_l = band_noise(rng, n, 350, 1800) * 0.48
    body_r = band_noise(rng, n, 350, 1800) * 0.48
    swell = 0.72 + 0.28 * np.sin(2 * np.pi * cyc(0.1, duration) * t)
    rumble_l = low_noise(rng, n, 130) * 0.35 * swell
    rumble_r = low_noise(rng, n, 130) * 0.35 * swell
    return np.stack([fine_l + body_l + rumble_l, fine_r + body_r + rumble_r], axis=1)


def preset_warm(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    # Soft emotional major-9th harmonic wash (C3, G3, D4, E4) with gentle breathing
    freqs = [cyc(130.81, duration), cyc(196.0, duration), cyc(293.66, duration), cyc(329.63, duration)]
    gains = [0.38, 0.28, 0.16, 0.14]
    left = np.zeros(n)
    right = np.zeros(n)
    for i, (f, g) in enumerate(zip(freqs, gains)):
        lfo = 0.70 + 0.30 * np.sin(2 * np.pi * cyc((i + 1) / duration, duration) * t + i * 1.1)
        left += g * np.sin(2 * np.pi * f * t) * lfo
        right += g * np.sin(2 * np.pi * f * t + 0.25 * (i + 1)) * (0.70 + 0.30 * np.sin(2 * np.pi * cyc((i + 1) / duration, duration) * t + i * 1.1 + 0.8))
    air_l = low_noise(rng, n, 400) * 0.05
    air_r = low_noise(rng, n, 400) * 0.05
    return np.stack([left + air_l, right + air_r], axis=1)


def preset_scifi(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    f1, f2, f3 = cyc(48.0, duration), cyc(96.0, duration), cyc(144.3, duration)
    sweep = 0.5 + 0.5 * np.sin(2 * np.pi * cyc(0.12, duration) * t)
    hum_l = 0.45 * np.sin(2 * np.pi * f1 * t) + 0.24 * np.sin(2 * np.pi * f2 * t) * (0.5 + 0.5 * sweep) + 0.18 * np.sin(2 * np.pi * f3 * t)
    hum_r = 0.45 * np.sin(2 * np.pi * f1 * t + 0.2) + 0.24 * np.sin(2 * np.pi * f2 * t + 0.9) * (0.5 + 0.5 * (1 - sweep)) + 0.18 * np.sin(2 * np.pi * f3 * t + 0.6)
    hiss_l = band_noise(rng, n, 400, 3200) * (0.10 + 0.12 * sweep)
    hiss_r = band_noise(rng, n, 400, 3200) * (0.10 + 0.12 * (1 - sweep))
    return np.stack([hum_l + hiss_l, hum_r + hiss_r], axis=1)


def preset_campfire(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    breeze_l = band_noise(rng, n, 180, 900) * 0.22
    breeze_r = band_noise(rng, n, 180, 900) * 0.22
    # Gentle soft fire crackle impulses filtered warmly
    crackle_l = np.zeros(n)
    crackle_r = np.zeros(n)
    num_pops = int(duration * 14)
    for _ in range(num_pops):
        pos = int(rng.integers(0, n - 400))
        pop_len = int(rng.integers(80, 320))
        amp = float(rng.uniform(0.08, 0.45))
        env = np.exp(-np.linspace(0, 6, pop_len))
        burst = rng.standard_normal(pop_len) * env * amp
        pan = float(rng.uniform(0.2, 0.8))
        crackle_l[pos:pos + pop_len] += burst * pan
        crackle_r[pos:pos + pop_len] += burst * (1 - pan)
    sos = butter(2, [500, 5000], btype='bandpass', fs=SR, output='sos')
    crackle_l = sosfiltfilt(sos, crackle_l)
    crackle_r = sosfiltfilt(sos, crackle_r)
    # Soft night cricket shimmer around 4.1 kHz
    chirp_env = np.maximum(0.0, np.sin(2 * np.pi * cyc(2.4, duration) * t)) ** 12
    cricket = 0.03 * np.sin(2 * np.pi * cyc(4100.0, duration) * t) * chirp_env
    return np.stack([breeze_l + crackle_l + cricket, breeze_r + crackle_r + cricket * 0.7], axis=1)


def preset_indian_tanpura(duration, rng):
    """Warm Sa-Pa-Sa tanpura-inspired shimmering drone for Indian stories & folklore."""
    n = int(SR * duration)
    t = np.arange(n) / SR
    sa = cyc(146.83, duration)      # D3
    pa = cyc(220.0, duration)       # A3
    sa_hi = cyc(293.66, duration)   # D4
    sa_lo = cyc(73.42, duration)    # D2
    left = np.zeros(n)
    right = np.zeros(n)
    # Four gentle plucked-string harmonic cycles
    notes = [(pa, 0.0), (sa_hi, 0.25), (sa_hi, 0.5), (sa_lo, 0.75)]
    period = duration / 6.0  # 6 full four-string cycles over loop duration
    for idx, (freq, phase_off) in enumerate(notes):
        cy = ((t / period) - phase_off) % 1.0
        env = np.exp(-cy * 3.2) * np.minimum(cy / 0.02, 1.0)
        sig = (0.55 * np.sin(2 * np.pi * freq * t) + 0.26 * np.sin(2 * np.pi * 2 * freq * t)
               + 0.14 * np.sin(2 * np.pi * 3 * freq * t) + 0.08 * np.sin(2 * np.pi * 5 * freq * t)) * env
        pan = 0.35 if idx % 2 == 0 else 0.65
        left += sig * pan
        right += sig * (1.0 - pan)
    bed = 0.12 * np.sin(2 * np.pi * sa * t)
    return np.stack([left * 0.55 + bed, right * 0.55 + bed], axis=1)


def preset_ocean_waves(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    swell_l = (0.5 + 0.5 * np.sin(2 * np.pi * cyc(3 / duration, duration) * t)) ** 2.2
    swell_r = (0.5 + 0.5 * np.sin(2 * np.pi * cyc(3 / duration, duration) * t + 0.45)) ** 2.2
    surf_l = low_noise(rng, n, 480) * (0.28 + 0.72 * swell_l) + band_noise(rng, n, 900, 3800) * swell_l * 0.28
    surf_r = low_noise(rng, n, 480) * (0.28 + 0.72 * swell_r) + band_noise(rng, n, 900, 3800) * swell_r * 0.28
    return np.stack([surf_l, surf_r], axis=1)


def preset_monsoon_night(duration, rng):
    n = int(SR * duration)
    t = np.arange(n) / SR
    rain_l = band_noise(rng, n, 400, 5200) * 0.45 + low_noise(rng, n, 180) * 0.28
    rain_r = band_noise(rng, n, 400, 5200) * 0.45 + low_noise(rng, n, 180) * 0.28
    # Occasional distant low thunder swells
    th_env = (np.maximum(0.0, np.sin(2 * np.pi * cyc(2 / duration, duration) * t + 0.7)) ** 10)
    th_l = low_noise(rng, n, 110) * th_env * 0.7
    th_r = low_noise(rng, n, 110) * th_env * 0.7
    # Soft night frog/cricket hum
    cr = 0.03 * np.sin(2 * np.pi * cyc(3800.0, duration) * t) * (np.maximum(0.0, np.sin(2 * np.pi * cyc(3.0, duration) * t)) ** 8)
    return np.stack([rain_l + th_l + cr, rain_r + th_r + cr * 0.7], axis=1)


def preset_cartoon_bouncy(duration, rng):
    """Light playful pizzicato/marimba-style loop for kids & comedy reels."""
    n = int(SR * duration)
    t = np.arange(n) / SR
    scale = [261.63, 293.66, 329.63, 392.00, 440.00, 523.25]  # C major pentatonic
    pattern = [0, 3, 4, 2, 0, 5, 4, 3, 1, 3, 2, 0, 4, 2, 3, 1]
    beat = duration / (len(pattern) * 2.0)  # 2 repeats over loop
    left = np.zeros(n)
    right = np.zeros(n)
    for k in range(len(pattern) * 2):
        start = int(k * beat * SR)
        plen = min(int(0.32 * SR), n - start)
        if plen <= 0:
            break
        lt = np.arange(plen) / SR
        f = cyc(scale[pattern[k % len(pattern)]], duration)
        env = np.exp(-lt * 10.5) * np.minimum(lt / 0.008, 1.0)
        note = (np.sin(2 * np.pi * f * lt) + 0.30 * np.sin(2 * np.pi * 2 * f * lt)) * env * 0.55
        pan = 0.38 if k % 2 == 0 else 0.62
        left[start:start + plen] += note * pan
        right[start:start + plen] += note * (1.0 - pan)
    return np.stack([left, right], axis=1)


PRESETS = {
    'horror': preset_horror,
    'mystery': preset_mystery,
    'rain': preset_rain,
    'warm': preset_warm,
    'scifi': preset_scifi,
    'campfire': preset_campfire,
    'indian_tanpura': preset_indian_tanpura,
    'ocean_waves': preset_ocean_waves,
    'monsoon_night': preset_monsoon_night,
    'cartoon_bouncy': preset_cartoon_bouncy,
}


def save_stereo_wav(path, audio):
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as wf:
        wf.setparams((2, 2, SR, 0, 'NONE', 'NONE'))
        wf.writeframes(pcm.tobytes())


def main():
    p = argparse.ArgumentParser(description='Generate procedural background ambience WAVs for multiple genres.')
    p.add_argument('--preset', choices=sorted(PRESETS), default='horror', help='Genre ambience preset (default: horror).')
    p.add_argument('--all', action='store_true', help='Generate all presets into backgrounds/<preset>.wav.')
    p.add_argument('--output', default='bg.wav', help='Output WAV path when using --preset (default: bg.wav).')
    p.add_argument('--out-dir', default='backgrounds', help='Output directory when using --all (default: backgrounds).')
    p.add_argument('--duration', type=float, default=30.0, help='Loop duration in seconds (default: 30).')
    p.add_argument('--seed', type=int, default=42, help='Random seed.')
    args = p.parse_args()

    targets = sorted(PRESETS) if args.all else [args.preset]
    for idx, name in enumerate(targets):
        rng = np.random.default_rng(args.seed + idx)
        stereo = loop_crossfade(PRESETS[name](args.duration, rng))
        out = Path(args.out_dir) / f'{name}.wav' if args.all else Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        save_stereo_wav(out, stereo)
        print(f'Saved {out.resolve()} [{name}] ({len(stereo) / SR:.1f}s stereo @ {SR}Hz)')


if __name__ == '__main__':
    main()
