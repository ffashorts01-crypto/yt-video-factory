"""Target video length (minutes) for every channel.

"auto" (or omitted) keeps each channel's current behaviour exactly.
A custom value is approximate: the builder scales the narration word budget
(documentary formats, always 10 items) or the number of quiz rounds (kids_quiz).
"""
import os

# Inclusive ranges in minutes that the pipelines handle reliably.
LENGTH_RANGES = {
    'kids_quiz': (3.0, 14.0),
    'documentary': (5.0, 15.0),
}

# Documentary: net spoken words per minute (excl. per-segment lead/tail padding), calibrated
# from real Torben eleven_v3 episodes (ep05/ep06 ~117 wpm, ep90 ~108 wpm -> 114 wpm for DE).
DOC_OVERHEAD_SECS = 8.4  # 12 segments * (0.25s lead + 0.45s tail) in ffa_tts.py
DOC_WPM = {
    'de': 114, 'en': 128, 'es': 132, 'pt': 126, 'fr': 126,
    'ru': 102, 'uk': 102, 'pl': 108, 'hi': 105,
}
# Reference word count of the default documentary prompt (used only for sentence-count scaling).
DOC_BASE_WORDS = 1350

# Kids quiz (English host at tempo 1.2): measured on 4-round (99.5s) and 8-round (184.5s) tests.
KIDS_OVERHEAD_SECS = 16.0  # intro + outro
KIDS_ROUND_SECS = 21.0     # clue + 5s countdown + reveal + fun fact, per round
KIDS_LANG_FACTOR = {
    'en': 1.0, 'de': 1.06, 'es': 1.04, 'pt': 1.05, 'fr': 1.06,
    'ru': 1.12, 'uk': 1.12, 'pl': 1.08, 'hi': 1.10,
}


def is_kids(channel):
    return (channel or {}).get('format') == 'kids_quiz'


def length_range(channel):
    return LENGTH_RANGES['kids_quiz' if is_kids(channel) else 'documentary']


def parse_length(value, channel):
    """Return None for auto, else a float in minutes. Raises SystemExit when invalid."""
    if value is None:
        return None
    s = str(value).strip().lower().replace(',', '.')
    if s in ('', 'auto'):
        return None
    try:
        m = float(s)
    except ValueError:
        raise SystemExit(f'Invalid length_minutes {value!r}: use "auto" or a number of minutes')
    lo, hi = length_range(channel)
    if not (lo <= m <= hi):
        raise SystemExit(
            f'length_minutes {m:g} out of range for {(channel or {}).get("id", "channel")}: '
            f'allowed {lo:g}-{hi:g} minutes (or auto)'
        )
    return round(m, 2)


def resolve_length(cli_value, channel, previous_cfg=None):
    """CLI flag wins, then VIDEO_LENGTH_MINUTES env, then the value stored in build_config.json."""
    if cli_value is not None:
        return parse_length(cli_value, channel)
    env = os.environ.get('VIDEO_LENGTH_MINUTES')
    if env is not None and env.strip() != '':
        return parse_length(env, channel)
    if previous_cfg and previous_cfg.get('length_minutes') not in (None, '', 'auto'):
        return parse_length(previous_cfg.get('length_minutes'), channel)
    return None


def documentary_budget(minutes, lang):
    """Word budget for a custom-length documentary script, keeping 12 segments / 10 items."""
    wpm = DOC_WPM.get(lang, 114)
    speaking_mins = max(1.0, (minutes * 60.0 - DOC_OVERHEAD_SECS) / 60.0)
    total = int(round(speaking_mins * wpm))
    scale = total / DOC_BASE_WORDS
    intro = max(35, min(140, int(round(total * 0.075))))
    outro = max(30, min(110, int(round(total * 0.060))))
    item = max(35, int(round((total - intro - outro) / 10)))
    return {
        'minutes': minutes, 'wpm': wpm, 'total': total, 'scale': round(scale, 3),
        'intro': intro, 'outro': outro,
        'item_lo': max(32, int(round(item * 0.92))),
        'item_hi': int(round(item * 1.08)),
        'item_sents': max(4, min(16, int(round(10 * scale)))),
    }


def kids_rounds_for_length(minutes, lang, channel=None):
    per = KIDS_ROUND_SECS * KIDS_LANG_FACTOR.get(lang, 1.0)
    n = int(round((minutes * 60.0 - KIDS_OVERHEAD_SECS) / per))
    return max(4, min(40, n))


def kids_estimate_secs(rounds, lang):
    return KIDS_OVERHEAD_SECS + rounds * KIDS_ROUND_SECS * KIDS_LANG_FACTOR.get(lang, 1.0)
