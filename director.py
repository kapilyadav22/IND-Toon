"""Auto-Pause & Auto-SFX Director for Hindi and English storytelling scripts.

Scans punctuation and keyword cues, returning non-destructive suggestions matched
against sound effects that actually exist in sfx/.
"""
from pathlib import Path
import re

import narrate

# (keywords, preferred sfx candidates in priority order, volume, reason)
SFX_RULES = [
    (['बिजली', 'तूफ़ान', 'बादल', 'thunder', 'storm', 'lightning'], ['thunder.wav'], 0.40, 'Storm / thunder cue'),
    (['गाड़ी', 'एंबेसडर', 'कार', 'सड़क', 'हाईवे', 'car', 'highway', 'truck'], ['car_pass.wav'], 0.35, 'Vehicle cue'),
    (['दरवाजा', 'दरवाज़ा', 'बैरियर', 'खिड़की', 'गेट', 'door', 'gate', 'window'], ['door_creak.wav'], 0.38, 'Door / barrier cue'),
    (['दिल', 'काँप', 'कांप', 'डर', 'ख़ौफ़', 'खौफ', 'heart', 'fear', 'scared'], ['heartbeat.wav'], 0.42, 'Tension / heartbeat cue'),
    (['क़दम', 'कदम', 'आहट', 'footstep', 'walking'], ['footsteps.wav'], 0.36, 'Footsteps cue'),
    (['घंटी', 'मंदिर', 'रात बारह', 'bell', 'temple', 'midnight'], ['bell_toll.wav'], 0.38, 'Bell toll cue'),
    (['ठंड', 'हवा', 'धुंध', 'बर्फ', 'कोहरा', 'wind', 'fog', 'cold'], ['wind_gust.wav'], 0.32, 'Cold wind / fog cue'),
    (['फ़ैशन', 'फैशन', 'ट्रेंड', 'उछल', 'कूद', 'funny', 'joke', 'boing'], ['boing.wav'], 0.34, 'Comedy bounce cue'),
    (['मम्मी', 'अरे', 'वाह', 'पापा', 'ओए', 'gulab', 'गुलाब जामुन', 'फ्रिज', 'pop'], ['pop.wav'], 0.32, 'Snappy comedy accent'),
    (['सच', 'खाई', 'लाश', 'खून', 'मौत', 'स्याही', 'अचानक', 'truth', 'reveal', 'twist'], ['boom_hit.wav'], 0.40, 'Dramatic twist / reveal'),
    (['भाग', 'दौड़', 'whoosh', 'slide'], ['slide_whistle.wav'], 0.28, 'Playful motion cue'),
    (['कागज़', 'कागज', 'रजिस्टर', 'रिकॉर्ड', 'लिख', 'पढ़', 'paper', 'write', 'diary'], ['fx_writing-and-drawing'], 0.34, 'Paper / writing cue'),
]


def _pick_existing_sfx(sfx_dir, candidates):
    if not sfx_dir.exists():
        return None
    files = sorted(p.name for p in sfx_dir.iterdir() if p.is_file())
    for cand in candidates:
        if cand in files:
            return cand
        for fn in files:
            if fn.startswith(cand) or cand.lower() in fn.lower():
                return fn
    return None


def suggest_direction(story_text, sfx_dir=Path('sfx')):
    raw_lines = [s.strip() for s in story_text.splitlines() if s.strip()]
    suggestions = []
    used_sfx_recently = {}

    for idx, raw in enumerate(raw_lines, 1):
        text, existing_sfx, existing_pause, _, _, speaker = narrate.parse_line(raw)
        low = text.lower()

        suggested_pause = None
        reasons = []

        # Punctuation & pacing rules
        if '...' in text or '…' in text:
            suggested_pause = 0.65
            reasons.append('Suspense ellipsis')
        elif text.endswith('?'):
            suggested_pause = 0.48
            reasons.append('Question beat')
        elif text.endswith('!'):
            suggested_pause = 0.35
            reasons.append('Exclamation punch')
        elif any(w in low for w in ('अचानक', 'तभी', 'लेकिन', 'मगर', 'अगली सुबह', 'उसी रात', 'आखिर')):
            suggested_pause = 0.55
            reasons.append('Story transition')
        elif idx == len(raw_lines):
            suggested_pause = 0.8
            reasons.append('Ending hold')

        # Don't override an already-set pause
        if existing_pause is not None:
            suggested_pause = None

        suggested_sfx = None
        suggested_vol = 0.35
        if not existing_sfx:
            for keywords, candidates, vol, why in SFX_RULES:
                if any(kw in low for kw in keywords):
                    picked = _pick_existing_sfx(sfx_dir, candidates)
                    if picked and (idx - used_sfx_recently.get(picked, -99)) >= 3:
                        suggested_sfx = picked
                        suggested_vol = vol
                        used_sfx_recently[picked] = idx
                        reasons.append(why)
                        break

        # Final line twist punch fallback
        if idx == len(raw_lines) and not suggested_sfx and not existing_sfx:
            if any(w in low for w in ('स्याही', 'खून', 'साया', 'भूत', 'खाई', 'अंधेरा', 'ज़िंदा')):
                picked = _pick_existing_sfx(sfx_dir, ['boom_hit.wav'])
                if picked:
                    suggested_sfx = picked
                    suggested_vol = 0.42
                    reasons.append('Closing sting')

        if suggested_pause is not None or suggested_sfx is not None:
            suggestions.append({
                'line_index': idx,
                'speaker': speaker,
                'text': text[:70],
                'pause': suggested_pause,
                'sfx': suggested_sfx,
                'volume': suggested_vol,
                'reason': ' · '.join(reasons),
            })

    return suggestions
