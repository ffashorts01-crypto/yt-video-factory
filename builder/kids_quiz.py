#!/usr/bin/env python3
"""kids_quiz – automated "Guess it in 5 seconds" kids/family quiz format for yt-video-factory.

Ported from the approved 1-minute sample (/workspace/kids-demo): Pixar/storybook illustrations on
reusable storybook backgrounds, black silhouettes that pop into colour, 5-second countdown,
karaoke captions, cheerful Lunean eleven_v3 host, procedural marimba music + SFX.

Stages (called from qwen_ep_builder.py when the channel format is kids_quiz):
  research  Qwen writes N rounds (default 24, env KIDS_QUIZ_ROUNDS) in the target language -> research.json
  images    wan2.6-t2i backgrounds + isolated items, alpha cut-out -> public/assets/*.png
  tts       Lunean eleven_v3 kids host, silence trim + gentle tempo -> tts/*.wav
  build     timeline.json from measured voice durations + pre-mixed master audio (voice+SFX+ducked music, -14 LUFS)
  preflight hard checks (assets, timeline, audio, thumbnail_config.json, metadata_text.json)
  bundle    remotion bundle
  render    chunked render of the KidsQuiz composition (CHUNK_START..CHUNK_END)
  master    concat chunks + mux pre-mixed master audio -> epNN_full_1440p.mp4
  thumb     bright kids thumbnail -> thumb.jpg + thumbnail_epNN.png
  meta      youtube_metadata.json with round chapters
  qa        ffprobe / decode / loudness / contact sheet
"""
import os, sys, io, json, re, time, math, shutil, hashlib, subprocess, wave, datetime
from pathlib import Path
import numpy as np

BUILDER = Path(__file__).resolve().parent
sys.path.insert(0, str(BUILDER))
from languages import SUPPORTED_LANGUAGES, get_language

FPS = 30
SR = 48000
DASHSCOPE_IMG = 'https://dashscope-intl.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation'
DASHSCOPE_CHAT = 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions'

UI_LABELS = {
    'en': dict(round='ROUND', bonus='BONUS', bonus_round='BONUS ROUND!', fun_fact='FUN FACT', awesome='AWESOME JOB!', score='MY SCORE:', in_seconds='IN 5 SECONDS!', kids_quiz='KIDS QUIZ', chapter_intro='Intro', chapter_outro='Final score'),
    'de': dict(round='RUNDE', bonus='BONUS', bonus_round='BONUSRUNDE!', fun_fact='SCHON GEWUSST?', awesome='SUPER GEMACHT!', score='MEIN ERGEBNIS:', in_seconds='IN 5 SEKUNDEN!', kids_quiz='KINDER-QUIZ', chapter_intro='Intro', chapter_outro='Endergebnis'),
    'es': dict(round='RONDA', bonus='BONUS', bonus_round='¡RONDA BONUS!', fun_fact='¿SABÍAS QUE...?', awesome='¡GENIAL!', score='MI PUNTUACIÓN:', in_seconds='¡EN 5 SEGUNDOS!', kids_quiz='QUIZ INFANTIL', chapter_intro='Introducción', chapter_outro='Resultado final'),
    'ru': dict(round='РАУНД', bonus='БОНУС', bonus_round='БОНУСНЫЙ РАУНД!', fun_fact='А ТЫ ЗНАЛ?', awesome='ОТЛИЧНАЯ РАБОТА!', score='МОЙ СЧЁТ:', in_seconds='ЗА 5 СЕКУНД!', kids_quiz='ДЕТСКАЯ ВИКТОРИНА', chapter_intro='Вступление', chapter_outro='Итоговый счёт'),
    'pt': dict(round='RODADA', bonus='BÔNUS', bonus_round='RODADA BÔNUS!', fun_fact='VOCÊ SABIA?', awesome='MANDOU BEM!', score='MINHA PONTUAÇÃO:', in_seconds='EM 5 SEGUNDOS!', kids_quiz='QUIZ INFANTIL', chapter_intro='Introdução', chapter_outro='Resultado final'),
    'uk': dict(round='РАУНД', bonus='БОНУС', bonus_round='БОНУСНИЙ РАУНД!', fun_fact='А ТИ ЗНАВ?', awesome='ЧУДОВА РОБОТА!', score='МІЙ РАХУНОК:', in_seconds='ЗА 5 СЕКУНД!', kids_quiz='ДИТЯЧА ВІКТОРИНА', chapter_intro='Вступ', chapter_outro='Підсумковий рахунок'),
    'fr': dict(round='MANCHE', bonus='BONUS', bonus_round='MANCHE BONUS !', fun_fact='LE SAVAIS-TU ?', awesome='BRAVO !', score='MON SCORE :', in_seconds='EN 5 SECONDES !', kids_quiz='QUIZ ENFANTS', chapter_intro='Introduction', chapter_outro='Score final'),
    'pl': dict(round='RUNDA', bonus='BONUS', bonus_round='RUNDA BONUSOWA!', fun_fact='CZY WIESZ, ŻE...?', awesome='ŚWIETNA ROBOTA!', score='MÓJ WYNIK:', in_seconds='W 5 SEKUND!', kids_quiz='QUIZ DLA DZIECI', chapter_intro='Wstęp', chapter_outro='Wynik końcowy'),
    'hi': dict(round='राउंड', bonus='बोनस', bonus_round='बोनस राउंड!', fun_fact='क्या आप जानते हैं?', awesome='बहुत बढ़िया!', score='मेरा स्कोर:', in_seconds='5 सेकंड में!', kids_quiz='किड्स क्विज़', chapter_intro='शुरुआत', chapter_outro='अंतिम स्कोर'),
}

ACCENTS = ['#FF8A00', '#8E44FF', '#00A3FF', '#2ECC40', '#FF4D6D', '#FFB300', '#00B8A9', '#FF6B00']

TAG_EXTRAS = {
    'en': ['kids quiz', 'guess the animal', 'guessing game for kids', 'quiz for kids', 'kids learning video', 'family quiz', 'silhouette quiz', 'guess in 5 seconds', 'fun facts for kids', 'educational video for kids', 'trivia for kids', 'kids quiz challenge'],
    'de': ['Kinder Quiz', 'Quiz für Kinder', 'Ratespiel für Kinder', 'Silhouetten Quiz', 'Tierrätsel für Kinder', 'Lernvideo für Kinder', 'Familienquiz', 'Wissensquiz Kinder', 'Schattenrätsel', 'Kinderquiz mit Bildern'],
    'ru': ['викторина для детей', 'угадай животное', 'детская викторина', 'загадки для детей', 'викторина по силуэту', 'развивающее видео для детей', 'семейная викторина', 'интересные факты для детей', 'угадай за 5 секунд', 'квиз для детей'],
    'uk': ['вікторина для дітей', 'вгадай тварину', 'дитяча вікторина', 'загадки для дітей', 'розвивальне відео для дітей', 'сімейна вікторина', 'цікаві факти для дітей', 'вікторина за силуетом', 'квіз для дітей', 'вгадай за 5 секунд'],
    'es': ['quiz para niños', 'adivina el animal', 'juego de adivinanzas', 'quiz infantil', 'adivinanzas por silueta', 'video educativo para niños', 'quiz familiar', 'datos curiosos para niños', 'trivia para niños', 'adivina en 5 segundos'],
    'pt': ['quiz para crianças', 'adivinhe o animal', 'quiz infantil', 'jogo de adivinhação', 'quiz de silhueta', 'vídeo educativo para crianças', 'quiz em família', 'curiosidades para crianças', 'trivia para crianças', 'adivinhe em 5 segundos'],
    'fr': ['quiz pour enfants', 'devine l\'animal', 'quiz enfants', 'jeu de devinettes', 'quiz silhouette', 'vidéo éducative enfants', 'quiz en famille', 'anecdotes pour enfants', 'culture générale enfants', 'devine en 5 secondes'],
    'pl': ['quiz dla dzieci', 'zgadnij zwierzę', 'zagadki dla dzieci', 'quiz obrazkowy', 'quiz z cieni', 'film edukacyjny dla dzieci', 'quiz rodzinny', 'ciekawostki dla dzieci', 'zgadnij w 5 sekund', 'łamigłówki dla dzieci'],
    'hi': ['बच्चों के लिए क्विज़', 'जानवर पहचानो', 'बच्चों की पहेली', 'क्विज़', 'बच्चों के लिए वीडियो', 'रोचक तथ्य', 'पारिवारिक क्विज़', 'छाया पहचानो', '5 सेकंड में पहचानो', 'शैक्षिक वीडियो'],
}


def jload(p, default=None):
    p = Path(p)
    if not p.exists():
        return default
    return json.loads(p.read_text())


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1))


def key():
    k = os.environ.get('RADAR_QWEN_API_KEY', '').strip()
    if not k:
        raise SystemExit('RADAR_QWEN_API_KEY not set')
    return k


def ffprobe_dur(p):
    return float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(p)],
                                capture_output=True, text=True).stdout.strip())


def rounds_count(channel, cfg=None):
    env = os.environ.get('KIDS_QUIZ_ROUNDS', '').strip()
    if env:
        n = int(env)
    elif cfg and cfg.get('length_minutes') not in (None, '', 'auto'):
        import length_plan
        n = length_plan.kids_rounds_for_length(float(cfg['length_minutes']), cfg.get('language') or channel.get('language', 'en'), channel)
        print(f"length target {float(cfg['length_minutes']):g} min -> {n} rounds", flush=True)
    else:
        n = int(channel.get('rounds_per_episode', 24))
    return max(2, min(40, n))


def ui_for(lang):
    return UI_LABELS.get(lang, UI_LABELS['en'])


# ------------------------------------------------------------------ Qwen text
QWEN_RATES = {'qwen-max': (1.60, 6.40), 'qwen-plus': (0.40, 1.20), 'qwen-flash': (0.022, 0.216)}


def _record_usage(ep, model, usage):
    if not isinstance(usage, dict):
        return
    p = ep / 'work/qwen_usage.json'
    prev = jload(p, {}) or {}
    models = prev.get('models', {})
    m = models.setdefault(model, {'calls': 0, 'prompt_tokens': 0, 'completion_tokens': 0})
    m['calls'] += 1
    m['prompt_tokens'] += int(usage.get('prompt_tokens') or 0)
    m['completion_tokens'] += int(usage.get('completion_tokens') or 0)
    total = 0.0
    for name, d in models.items():
        rin, rout = QWEN_RATES.get(name, (0.4, 1.2))
        d['cost_usd'] = round((d['prompt_tokens'] * rin + d['completion_tokens'] * rout) / 1e6, 5)
        total += d['cost_usd']
    jdump(p, {'models': models, 'total_cost_usd': round(total, 5)})


def _parse_json_loose(txt):
    txt = (txt or '').strip()
    fence = chr(96) * 3
    if txt.startswith(fence):
        txt = re.sub(r'^' + fence + r'(json)?', '', txt).strip()
        txt = re.sub(fence + r'$', '', txt).strip()
    try:
        return json.loads(txt)
    except Exception:
        a, b = txt.find('{'), txt.rfind('}')
        if a >= 0 and b > a:
            return json.loads(txt[a:b + 1])
        raise


def qwen(ep, messages, model='qwen-plus', temperature=0.7, retries=5, max_tokens=None):
    import httpx
    body = {'model': model, 'messages': messages, 'response_format': {'type': 'json_object'}, 'temperature': temperature}
    if max_tokens:
        body['max_tokens'] = max_tokens
    last = None
    for a in range(retries):
        try:
            r = httpx.post(DASHSCOPE_CHAT, headers={'Authorization': 'Bearer ' + key()}, json=body, timeout=600)
            if r.status_code == 200:
                js = r.json()
                _record_usage(ep, model, js.get('usage'))
                return _parse_json_loose(js['choices'][0]['message']['content'])
            last = f'HTTP {r.status_code}: {r.text[:300]}'
            if r.status_code == 400 and 'response_format' in r.text:
                body.pop('response_format', None)
            if r.status_code in (400, 401, 403) and 'response_format' not in str(last):
                break
        except Exception as e:
            last = f'{type(e).__name__}: {e}'
        time.sleep(min(60, 4 * (2 ** a)))
    raise SystemExit(f'Qwen call failed: {last}')


def _script_ok(text, lang):
    """Rough script check for the target language."""
    t = str(text or '')
    if lang in ('ru', 'uk'):
        return len(re.findall(r'[А-Яа-яЁёІіЇїЄєҐґ]', t)) >= max(3, len(re.findall(r'[A-Za-z]', t)))
    if lang == 'hi':
        return len(re.findall(r'[\u0900-\u097F]', t)) >= 3
    if lang != 'de':
        # latin languages: reject Cyrillic/Devanagari leakage
        return not re.search(r'[А-Яа-яЁё\u0900-\u097F]', t)
    return True


def _has_digits(text):
    return bool(re.search(r'\d', str(text or '')))


# ------------------------------------------------------------------ 1 research
def _research_prompt(topic, n, lang, prev_answers):
    li = SUPPORTED_LANGUAGES[lang]
    L = li['name_en']
    sysmsg = (
        'You are a senior writer and art director for a bright, cheerful kids & family YouTube guessing quiz '
        '("Guess it in 5 seconds!" silhouette quiz, Pixar/storybook 3D look). You output valid JSON only. '
        f'MANDATORY LANGUAGE RULE: every viewer-facing or spoken field (title, intro_title, intro_subtitle, intro, outro, '
        f'answer, display_name, clue_text, reveal_text, fun_fact, description_intro, description_outro, tags, thumb_title, thumb_badge) '
        f'MUST be written strictly in natural {L} ({li["name"]}), even if the topic is given in another language. '
        'Only image prompts (backgrounds[].prompt, image_prompt) are written in English.'
    )
    user = (
        f'Episode topic: "{topic}"\n'
        f'Target language: {L} ({li["name"]}, code={lang}).\n'
        f'Create exactly {n} quiz rounds. Each round shows a black silhouette of ONE thing while the host reads a playful clue, '
        'then a 5-second countdown, then the reveal with a short fun fact.\n'
        'Rules:\n'
        f'1) All {n} answers must be different, clearly recognizable from their silhouette, visually distinct from each other, '
        'age-appropriate (family-friendly, ages six to fourteen), and fit the episode topic. Order from easy to harder, '
        'and make the LAST round a special bonus round with a surprising answer.\n'
        '2) clue_text: spoken by the host, 2-3 short sentences, first person as the mystery thing or playful hints, '
        'ends with a question like "Who am I?" / "What am I?" in the target language. Must NOT contain the answer word.\n'
        '3) reveal_text: spoken, starts by naming the answer ("It\'s a lion!") and adds the fun fact in one short sentence.\n'
        '4) fun_fact: ON-SCREEN short fact, max 60 characters, without any "Fun fact:" prefix.\n'
        '5) SPOKEN TEXT RULE: in intro, outro, clue_text and reveal_text write ALL numbers as words (e.g. "five", "twenty"), '
        'never digits, and no abbreviations. Start clue_text with an emotion tag like [playful] and reveal_text with [excited].\n'
        f'6) Round announcements: clue_text may start with the round number in words in {L} (e.g. "Round one!"), the last one as the bonus round.\n'
        '7) display_name: the answer in UPPERCASE for the big reveal title, max 18 characters.\n'
        '8) backgrounds: 5 or 6 reusable 16:9 storybook background scenes that fit the topic, one of them with key "bg_intro" '
        '(magical bright sky, rainbow, balloons, stars). Each: {"key": "bg_xxx", "biome": one of sparkle|ocean|arctic|jungle|space|savanna, '
        '"prompt": English image prompt}. Backgrounds must contain NO characters, NO animals, NO text, and keep the center area calm.\n'
        '9) bg_key of each round must be one of the background keys (not bg_intro).\n'
        '10) image_prompt: English prompt describing the single answer as an adorable Pixar-style 3D animated storybook character/object, '
        'full body, centered, entire object visible. Do not mention text.\n'
        '11) intro: spoken cheerful host intro (2 sentences). outro: spoken, asks how many they got, to comment the score and subscribe.\n'
        '12) intro_title: big on-screen title in UPPERCASE, max 22 characters (e.g. "GUESS THE ANIMAL!"). '
        'intro_subtitle: short on-screen banner, max 30 characters.\n'
        '13) title: catchy YouTube title for the episode, max 90 characters, with the number of rounds written as digits is allowed in the title.\n'
        '14) thumb_title: thumbnail headline in UPPERCASE, max 20 characters; thumb_badge: short badge, max 14 characters.\n'
        '15) tags: 15-20 YouTube tags in the target language.\n'
        + (f'Avoid repeating these answers from earlier episodes if the topic allows: {json.dumps(prev_answers[:60], ensure_ascii=False)}\n' if prev_answers else '')
        + 'Return JSON exactly like:\n'
        '{"title": "...", "intro_title": "...", "intro_subtitle": "...", "intro": "[excited] ...", "outro": "[cheerful] ...", '
        '"description_intro": "2-3 sentences", "description_outro": "1-2 sentences asking viewers to comment their score", '
        '"thumb_title": "...", "thumb_badge": "...", "tags": ["..."], '
        '"backgrounds": [{"key": "bg_intro", "biome": "sparkle", "prompt": "..."}], '
        '"rounds": [{"answer": "...", "display_name": "...", "clue_text": "[playful] ...", "reveal_text": "[excited] ...", '
        '"fun_fact": "...", "bg_key": "bg_xxx", "image_prompt": "..."}]}'
    )
    return sysmsg, user


def _validate_research(R, n, lang):
    errs = []
    rounds = R.get('rounds') if isinstance(R, dict) else None
    if not isinstance(rounds, list) or len(rounds) != n:
        return [f'need exactly {n} rounds, got {len(rounds) if isinstance(rounds, list) else rounds}']
    bgs = R.get('backgrounds') or []
    keys = {b.get('key') for b in bgs if isinstance(b, dict) and b.get('key')}
    if 'bg_intro' not in keys or len(keys) < 4:
        errs.append('need bg_intro plus 3-5 more backgrounds')
    seen = set()
    for i, r in enumerate(rounds, 1):
        for f in ('answer', 'clue_text', 'reveal_text', 'fun_fact', 'image_prompt'):
            if not str(r.get(f) or '').strip():
                errs.append(f'round {i}: missing {f}')
        a = str(r.get('answer') or '').strip().lower()
        if a in seen:
            errs.append(f'round {i}: duplicate answer {a}')
        seen.add(a)
        if r.get('bg_key') not in keys or r.get('bg_key') == 'bg_intro':
            r['bg_key'] = sorted(k for k in keys if k != 'bg_intro')[i % max(1, len(keys) - 1)] if len(keys) > 1 else 'bg_intro'
        for f in ('clue_text', 'reveal_text'):
            if _has_digits(r.get(f)):
                errs.append(f'round {i}: digits in spoken {f}')
            if not _script_ok(r.get(f), lang):
                errs.append(f'round {i}: {f} not in target language')
    for f in ('intro', 'outro'):
        if not str(R.get(f) or '').strip():
            errs.append(f'missing {f}')
        elif _has_digits(R.get(f)):
            errs.append(f'digits in spoken {f}')
        elif not _script_ok(R.get(f), lang):
            errs.append(f'{f} not in target language')
    if not _script_ok(R.get('title'), lang):
        errs.append('title not in target language')
    return errs


def _prev_answers(ep):
    out = []
    root = ep.parent
    for p in sorted(root.glob('ep*/research.json')):
        if p.parent == ep:
            continue
        try:
            out += [r.get('answer') for r in json.loads(p.read_text()).get('rounds', []) if r.get('answer')]
        except Exception:
            pass
    return out


def stage_research(ep, cfg, channel):
    out = ep / 'research.json'
    n = rounds_count(channel, cfg)
    lang = cfg['language']
    if out.exists():
        R = jload(out)
        if R.get('language') == lang and len(R.get('rounds', [])) == n and not _validate_research(R, n, lang):
            print('research cached', n, 'rounds', flush=True)
            return
    topic = cfg.get('topic') or channel.get('niche') or 'Guess the animal quiz'
    sysmsg, user = _research_prompt(topic, n, lang, _prev_answers(ep))
    msgs = [{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': user}]
    R = None
    errs = ['not generated']
    for attempt in range(4):
        cand = qwen(ep, msgs, model='qwen-plus' if attempt < 2 else 'qwen-max', temperature=0.8 if attempt == 0 else 0.5, max_tokens=16000)
        errs = _validate_research(cand, n, lang)
        R = cand
        if not errs:
            break
        print(f'research attempt {attempt + 1} problems: {errs[:8]}', flush=True)
        msgs = msgs[:2] + [
            {'role': 'assistant', 'content': json.dumps(cand, ensure_ascii=False)},
            {'role': 'user', 'content': 'Fix these problems and return the full corrected JSON with exactly '
             f'{n} rounds, all viewer-facing text strictly in {SUPPORTED_LANGUAGES[lang]["name_en"]}, numbers in spoken text written as words: '
             + '; '.join(errs[:20])},
        ]
    if errs:
        # last resort: strip digits-only issues are fatal only if structural
        structural = [e for e in errs if 'digits' not in e]
        if structural:
            raise SystemExit('RESEARCH FAILED: ' + '; '.join(errs[:12]))
        print('research warning (digits remain in spoken text):', errs[:6], flush=True)
    def _no_emoji(t):
        return re.sub(r'\s+', ' ', re.sub(r'[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]', '', str(t or ''))).strip()
    for f in ('title', 'intro_title', 'intro_subtitle', 'thumb_title', 'thumb_badge'):
        if R.get(f):
            R[f] = _no_emoji(R[f])
    R['format'] = 'kids_quiz'
    R['language'] = lang
    R['topic'] = topic
    R['rounds_count'] = n
    for i, r in enumerate(R['rounds'], 1):
        r['index'] = i
        r['bonus'] = (i == n and n >= 4)
        if not r.get('display_name'):
            r['display_name'] = str(r['answer']).upper()
    jdump(out, R)
    print(f'research ok: {n} rounds, title: {R.get("title")}', flush=True)
    for r in R['rounds']:
        print(f'  {r["index"]:2d}. {r["answer"]}  [{r["bg_key"]}]', flush=True)


def stage_script(ep, cfg, channel):
    # Script lives inside research.json for this format.
    R = jload(ep / 'research.json')
    lines = {'intro': R['intro'], 'outro': R['outro']}
    for r in R['rounds']:
        lines[f'r{r["index"]}_clue'] = r['clue_text']
        lines[f'r{r["index"]}_reveal'] = r['reveal_text']
    jdump(ep / 'script_lines.json', lines)
    print('script lines', len(lines), flush=True)


# ------------------------------------------------------------------ 2 images
STYLE_CHAR = (' Adorable Pixar-style 3D animated storybook character, cute big expressive eyes, soft rounded shapes, '
              'vibrant saturated colors, friendly, full body, centered, entire object visible with generous margin, '
              'soft lighting, high detail, no text, no ground, no floor, no cast shadow, isolated on a pure flat solid white background.')
STYLE_BG = ('Vibrant colorful 3D animated movie storybook background, bright cheerful lighting, soft depth of field, '
            'no characters, no animals, no people, no text, empty calm center area. ')
NEG_CHAR = 'text, letters, words, watermark, signature, logo, frame, border, multiple objects, cropped'
NEG_BG = 'text, letters, words, watermark, signature, logo, characters, animals, people'


def wan_image(prompt, size, out, negative=None, retries=6):
    import httpx
    out = Path(out)
    if out.exists() and out.stat().st_size > 10000:
        return 'cached'
    params = {'size': size, 'prompt_extend': False}
    if negative:
        params['negative_prompt'] = negative
    body = {'model': 'wan2.6-t2i', 'input': {'messages': [{'role': 'user', 'content': [{'text': prompt}]}]}, 'parameters': params}
    last = None
    for a in range(retries):
        try:
            r = httpx.post(DASHSCOPE_IMG, headers={'Authorization': 'Bearer ' + key(), 'Content-Type': 'application/json'},
                           json=body, timeout=300)
            if r.status_code == 200:
                url = None
                for c in r.json()['output']['choices'][0]['message']['content']:
                    if 'image' in c:
                        url = c['image']
                if url:
                    data = httpx.get(url, timeout=180).content
                    tmp = out.with_suffix('.part')
                    tmp.write_bytes(data)
                    from PIL import Image
                    Image.open(tmp).verify()
                    tmp.replace(out)
                    return 'ok'
                last = 'no image url'
            else:
                last = f'HTTP {r.status_code}: {r.text[:200]}'
                if r.status_code in (401, 403):
                    break
        except Exception as e:
            last = f'{type(e).__name__}: {e}'
        time.sleep(min(60, 5 * (2 ** a)))
    raise RuntimeError(f'wan2.6-t2i failed for {out.name}: {last}')


# ---- alpha cut-out (ported from /workspace/kids-demo/work/cutout.py + deshadow*.py, generalized)
def _label(mask):
    from collections import deque
    mask = mask.astype(bool)
    h, w = mask.shape
    lab = np.zeros((h, w), np.int32)
    n = 0
    for y in range(h):
        row = mask[y]
        if not row.any():
            continue
        for x in np.nonzero(row)[0]:
            if lab[y, x] == 0:
                n += 1
                q = deque([(y, int(x))])
                lab[y, x] = n
                while q:
                    cy, cx = q.popleft()
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            ny, nx = cy + dy, cx + dx
                            if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and lab[ny, nx] == 0:
                                lab[ny, nx] = n
                                q.append((ny, nx))
    return lab, n


def _fill_holes(fg):
    lab, n = _label(~fg)
    edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])))
    outside = np.isin(lab, list(edge - {0}))
    return ~outside


def _morph(m, it, op):
    for _ in range(it):
        p = np.pad(m, 1, constant_values=(op == 'e'))
        st = [p[1 + dy:1 + dy + m.shape[0], 1 + dx:1 + dx + m.shape[1]] for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
        m = np.logical_and.reduce(st) if op == 'e' else np.logical_or.reduce(st)
    return m


def _gauss(a, sigma):
    r = int(3 * sigma)
    xs = np.arange(-r, r + 1)
    k = np.exp(-xs ** 2 / (2 * sigma ** 2))
    k /= k.sum()
    p = np.pad(a, ((r, r), (0, 0)), mode='edge')
    b = sum(k[i] * p[i:i + a.shape[0]] for i in range(len(k)))
    p = np.pad(b, ((0, 0), (r, r)), mode='edge')
    return sum(k[i] * p[:, i:i + a.shape[1]] for i in range(len(k)))


def cutout(src, dst, tol=28):
    from PIL import Image
    im = Image.open(src).convert('RGB')
    a = np.asarray(im).astype(np.float32)
    h, w, _ = a.shape
    border = np.concatenate([a[:6].reshape(-1, 3), a[-6:].reshape(-1, 3), a[:, :6].reshape(-1, 3), a[:, -6:].reshape(-1, 3)])
    bg = np.median(border, 0)
    dist = np.sqrt(((a - bg) ** 2).sum(-1))
    cand = dist < tol
    lab, n = _label(cand)
    edge_labels = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    isbg = np.isin(lab, list(edge_labels))
    fg = ~isbg
    fl, fn = _label(fg)
    if fn:
        sizes = np.bincount(fl.ravel(), minlength=fn + 1)
        keep = [i for i in range(1, fn + 1) if sizes[i] > 400]
        fg = np.isin(fl, keep)
    filled = _fill_holes(fg)
    holes = filled & ~fg
    hl, hn = _label(holes)
    if hn:
        hs = np.bincount(hl.ravel(), minlength=hn + 1)
        small = [i for i in range(1, hn + 1) if hs[i] < 3000]
        fg = fg | np.isin(hl, small)
    alpha = fg.astype(np.float32)
    inner = _morph(fg, 2, 'e')
    outer = _morph(fg, 2, 'd')
    band = outer & ~inner
    soft = np.clip((dist - tol * 0.45) / (tol * 1.1), 0, 1)
    alpha[band] = np.where(fg[band], np.maximum(soft[band], 0.55), soft[band] * 0.6)
    alpha = _gauss(alpha, 0.7)
    rgba = np.dstack([a, alpha * 255]).astype(np.uint8)
    out = Image.fromarray(rgba, 'RGBA')
    bb = out.getbbox()
    if bb:
        out = out.crop(bb)
    out.save(dst)
    return out.size


def deshadow(path):
    """Remove bluish-grey floor shadows and pale flat floor streaks left under the object (generic)."""
    from PIL import Image, ImageFilter
    im = Image.open(path).convert('RGBA')
    arr = np.asarray(im).astype(int)
    h, w, _ = arr.shape
    R, G, B, A = [arr[..., i] for i in range(4)]
    mn = np.minimum(np.minimum(R, G), B)
    mx = np.maximum(np.maximum(R, G), B)
    pale = (A > 8) & (mn > 160) & ((mx - mn) < 50)
    pale[: int(h * 0.68)] = False
    lab, k = _label(pale)
    if k:
        for i in range(1, k + 1):
            ys, xs = np.where(lab == i)
            if len(ys) < 6:
                continue
            bw = xs.max() - xs.min() + 1
            bh = ys.max() - ys.min() + 1
            if bh <= 16 and bw >= 18:
                arr[..., 3][lab == i] = 0
            elif bh <= 34 and bw >= 60 and ys.min() > h * 0.88:
                arr[..., 3][lab == i] = 0
    # 3) floor shadows: in the lower part, pale pixels that stick out sideways past the solid body,
    #    or pale pixels below the lowest solid body pixels.
    A = arr[..., 3]
    lum = arr[..., :3].mean(2)
    sat = arr[..., :3].max(2) - arr[..., :3].min(2)
    op = A > 40
    pale = op & (lum > 205) & (sat < 36)
    solid = op & ~pale
    y_start = int(h * 0.62)
    solid_rows = np.nonzero(solid[y_start:].any(1))[0]
    if len(solid_rows):
        last_solid = y_start + int(solid_rows.max())
        for y in range(y_start, h):
            xs = np.nonzero(solid[y])[0]
            if y > last_solid:
                arr[y, pale[y], 3] = 0
                continue
            if len(xs) < 4:
                continue
            left, right = int(xs.min()), int(xs.max())
            row_pale = pale[y]
            # sideways streaks beyond the solid silhouette
            if left > 6:
                arr[y, :left - 2][row_pale[:left - 2]] = 0
            if right < w - 7:
                arr[y, right + 3:][row_pale[right + 3:]] = 0
        # pale floor directly under the feet: rows near the bottom where pale dominates and is flat
        for y in range(max(y_start, last_solid - 6), h):
            row_pale = pale[y] & (arr[y, :, 3] > 40)
            if row_pale.sum() > 12 and row_pale.sum() > 0.55 * max(1, (arr[y, :, 3] > 40).sum()):
                # only if this row is within the bottom 8%
                if y > h * 0.92:
                    arr[y, row_pale, 3] = 0
    # drop tiny leftover specks
    fg = arr[..., 3] > 40
    lab, k = _label(fg)
    if k > 1:
        sizes = np.bincount(lab.ravel(), minlength=k + 1)
        big = sizes[1:].max()
        drop = [i for i in range(1, k + 1) if sizes[i] < max(300, 0.01 * big)]
        if drop:
            arr[..., 3][np.isin(lab, drop)] = 0
    out = Image.fromarray(arr.astype(np.uint8), 'RGBA')
    bb = out.getbbox()
    if bb:
        out = out.crop(bb)
    out.save(path)
    return out.size


def _cutout_quality(path):
    from PIL import Image
    im = Image.open(path).convert('RGBA')
    a = np.asarray(im)[..., 3]
    frac = float((a > 40).mean())
    return im.size, frac


def _bg_key(k):
    return re.sub(r'[^a-z0-9_]+', '_', str(k).lower()).strip('_') or 'bg'


def item_prompt(r, strict=False):
    """Own the isolation instructions: Qwen's image_prompt often adds scenery (rocks, ice, jungle), which breaks the cut-out."""
    subject = str(r.get('answer') or '').strip()
    extra = ' Pure white seamless studio backdrop, nothing else in the picture, no props, no rock, no ice, no water, no plants.' if strict else ''
    return (f'A single cute {subject}, full body, centered, the entire {subject} visible with generous margin, alone on a pure flat solid white background.'
            + STYLE_CHAR + extra)


def _bg_is_white(path, thresh=215):
    from PIL import Image
    im = Image.open(path).convert('RGB')
    a = np.asarray(im).astype(int)
    border = np.concatenate([a[:8].reshape(-1, 3), a[-8:].reshape(-1, 3), a[:, :8].reshape(-1, 3), a[:, -8:].reshape(-1, 3)])
    med = np.median(border, 0)
    spread = float(np.abs(border - med).mean())
    return bool(med.min() >= thresh and spread < 14), [int(x) for x in med], round(spread, 1)



_U2_SESSION = None
U2NET_URL = 'https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx'
U2NET_SHA256 = '8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491'


def _u2net_model():
    """U2Net weights are ~168 MB, so they are cached outside the repo and downloaded on first use."""
    import hashlib
    import urllib.request
    env = os.environ.get('KIDS_U2NET_MODEL')
    candidates = []
    if env:
        candidates.append(Path(env))
    candidates.append(Path(__file__).resolve().parent / 'models' / 'u2net.onnx')
    cache = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache'))) / 'kids_quiz' / 'u2net.onnx'
    candidates.append(cache)
    for c in candidates:
        if c.exists() and c.stat().st_size > 10_000_000:
            return c
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix('.part')
    print('downloading U2Net cutout model', flush=True)
    urllib.request.urlretrieve(U2NET_URL, tmp)
    h = hashlib.sha256(tmp.read_bytes()).hexdigest()
    if h != U2NET_SHA256:
        tmp.unlink(missing_ok=True)
        raise SystemExit('U2Net model checksum mismatch: ' + h)
    tmp.replace(cache)
    return cache


def _u2net_rgba(src):
    global _U2_SESSION
    import onnxruntime as ort
    from PIL import Image
    if _U2_SESSION is None:
        _U2_SESSION = ort.InferenceSession(str(_u2net_model()), providers=['CPUExecutionProvider'])
    im = Image.open(src).convert('RGB')
    small = im.resize((320, 320), Image.LANCZOS)
    x = np.asarray(small).astype(np.float32) / 255.0
    x = x / max(float(x.max()), 1e-6)
    mean = np.array([0.485, 0.456, 0.406], np.float32)
    std = np.array([0.229, 0.224, 0.225], np.float32)
    x = ((x - mean) / std).transpose(2, 0, 1)[None]
    pred = _U2_SESSION.run(None, {_U2_SESSION.get_inputs()[0].name: x})[0][0, 0]
    pred = (pred - pred.min()) / (pred.max() - pred.min() + 1e-8)
    mask = Image.fromarray((pred * 255).astype(np.uint8)).resize(im.size, Image.LANCZOS)
    return np.dstack([np.asarray(im), np.asarray(mask)]).astype(np.uint8)


def _flood_pale_floor(a, lum_t=175, sat_t=90):
    rgb = a[..., :3].astype(int)
    lum = rgb.mean(2)
    sat = rgb.max(2) - rgb.min(2)
    op = a[..., 3] > 40
    pale = op & (lum > lum_t) & (sat < sat_t)
    h, w = op.shape
    cur = ~op
    while True:
        p = np.pad(cur, 1, constant_values=False)
        dil = np.logical_or.reduce([p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
        nxt = cur | (dil & pale)
        if int(nxt.sum()) == int(cur.sum()):
            break
        cur = nxt
    return cur & pale


def _drop_wide_floor(a, floor, ratio=1.7):
    lab, n = _label(floor)
    removed = 0
    for i in range(1, n + 1):
        ys, xs = np.where(lab == i)
        if len(ys) < 20:
            continue
        bw = int(xs.max() - xs.min() + 1)
        bh = int(ys.max() - ys.min() + 1)
        if bw / max(bh, 1) >= ratio:
            a[lab == i, 3] = 0
            removed += len(ys)
    return removed


def _drop_thin_floor_needles(a, thick_max=14, lum_t=165, start=0.80):
    """Drop thin pale horizontal leftovers under the subject. Skip pale animals so feet stay."""
    rgb = a[..., :3].astype(int)
    lum = rgb.mean(2)
    sat = rgb.max(2) - rgb.min(2)
    op = a[..., 3] > 40
    if not op.any():
        return 0
    if float(np.median(sat[op])) < 40:
        return 0
    h, w = op.shape
    thick = np.zeros((h, w), np.int16)
    for x in range(w):
        y = 0
        while y < h:
            if not op[y, x]:
                y += 1
                continue
            y2 = y
            while y2 < h and op[y2, x]:
                y2 += 1
            thick[y:y2, x] = y2 - y
            y = y2
    cand = op & (thick <= thick_max) & (lum > lum_t)
    cand[: int(h * start)] = False
    a[cand, 3] = 0
    return int(cand.sum())


def _fill_small_holes(a, max_area=200):
    fg = a[..., 3] > 40
    lab, n = _label(~fg)
    if not n:
        return 0
    edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])).tolist())
    filled = 0
    for k in range(1, n + 1):
        if k in edge:
            continue
        area = int((lab == k).sum())
        if area <= max_area:
            a[lab == k, 3] = 255
            filled += area
    return filled


def _crop_alpha(a):
    op = a[..., 3] > 40
    ys, xs = np.where(op)
    if not len(ys):
        return a
    return a[int(ys.min()): int(ys.max()) + 1, int(xs.min()): int(xs.max()) + 1]


def cutout_u2net(src, dst):
    """Segment the subject with U2Net, then strip leftover floor plates without eating pale animals."""
    from PIL import Image
    a = _u2net_rgba(src).copy()
    a[..., 3] = np.where(a[..., 3] >= 128, 255, 0)
    floor = _flood_pale_floor(a)
    wide = _drop_wide_floor(a, floor)
    thin = _drop_thin_floor_needles(a)
    holes = _fill_small_holes(a)
    a = _crop_alpha(a)
    Image.fromarray(a.astype(np.uint8), 'RGBA').save(dst)
    return {'wide_floor_px': int(wide), 'thin_floor_px': int(thin), 'filled_holes_px': int(holes), 'size': [int(a.shape[1]), int(a.shape[0])]}


def stage_images(ep, cfg, channel):
    import concurrent.futures as cf
    from PIL import Image
    R = jload(ep / 'research.json')
    raw = ep / 'work/raw'
    raw.mkdir(parents=True, exist_ok=True)
    assets = ep / 'public/assets'
    assets.mkdir(parents=True, exist_ok=True)
    jobs = []
    bgmap = {}
    for b in R['backgrounds']:
        k = _bg_key(b['key'])
        bgmap[b['key']] = k
        prompt = STYLE_BG + str(b.get('prompt') or '')
        jobs.append(('bg', k, prompt, '1280*720', raw / f'{k}.png'))
    if 'bg_intro' not in bgmap.values():
        jobs.append(('bg', 'bg_intro', STYLE_BG + 'Magical bright sky with fluffy clouds, rainbow, floating colorful balloons and stars, dreamy pastel gradient.', '1280*720', raw / 'bg_intro.png'))
    for r in R['rounds']:
        k = f'item_{r["index"]:02d}'
        jobs.append(('item', k, item_prompt(r), '1024*1024', raw / f'{k}.png'))

    def run(j):
        kind, k, prompt, size, out = j
        return k, wan_image(prompt, size, out, NEG_BG if kind == 'bg' else NEG_CHAR)

    errors = []
    with cf.ThreadPoolExecutor(4) as ex:
        futs = {ex.submit(run, j): j for j in jobs}
        for f in cf.as_completed(futs):
            j = futs[f]
            try:
                k, st = f.result()
                print('  image', k, st, flush=True)
            except Exception as e:
                errors.append(f'{j[1]}: {e}')
    if errors:
        raise SystemExit('IMAGES FAILED: ' + '; '.join(errors))

    # backgrounds -> 1920x1080
    for kind, k, prompt, size, out in jobs:
        if kind != 'bg':
            continue
        dst = assets / f'{k}.png'
        im = Image.open(out).convert('RGB')
        im = im.resize((1920, 1080), Image.LANCZOS) if im.size != (1920, 1080) else im
        im.save(dst)
    # items -> cutout + deshadow
    report = {}
    for r in R['rounds']:
        k = f'item_{r["index"]:02d}'
        dst = assets / f'{k}.png'
        for attempt in range(3):
            ok_bg, med, spread = _bg_is_white(raw / f'{k}.png')
            cut_info = cutout_u2net(raw / f'{k}.png', dst)
            sz, frac = _cutout_quality(dst)
            if ok_bg and 0.04 <= frac <= 0.92 and min(sz) >= 80:
                break
            if attempt == 2:
                print(f'  WARNING cutout {k} still suspicious after retries: bg_white={ok_bg} median={med} spread={spread} opaque={frac:.3f}', flush=True)
                break
            print(f'  regenerating {k} ({r["answer"]}): bg_white={ok_bg} median={med} spread={spread} opaque={frac:.3f}', flush=True)
            (raw / f'{k}.png').unlink(missing_ok=True)
            wan_image(item_prompt(r, strict=True), '1024*1024', raw / f'{k}.png', NEG_CHAR + ', scenery, landscape, rock, ice, water, floor, background scene')
        report[k] = {'size': list(sz), 'opaque_frac': round(frac, 3), 'answer': r['answer'], 'cutout': 'u2net', **cut_info}
        if frac < 0.04 or frac > 0.97 or min(sz) < 80:
            print(f'  WARNING cutout {k} suspicious: size={sz} opaque={frac:.3f}', flush=True)
        r['image'] = f'assets/{k}.png'
        r['img_w'], r['img_h'] = sz
        r['bg_file'] = 'assets/' + bgmap.get(r.get('bg_key'), _bg_key(r.get('bg_key'))) + '.png'
        if not (assets / Path(r['bg_file']).name).exists():
            r['bg_file'] = 'assets/bg_intro.png'
    R['bg_intro_file'] = 'assets/bg_intro.png'
    jdump(ep / 'research.json', R)
    jdump(ep / 'work/cutout_report.json', report)
    # contact sheet of cutouts on blue
    ims = [Image.open(assets / f'item_{r["index"]:02d}.png').convert('RGBA') for r in R['rounds']]
    H = 260
    th = [i.resize((max(1, int(i.width * H / i.height)), H)) for i in ims]
    cols = min(6, len(th))
    rows = math.ceil(len(th) / cols)
    cw = max(i.width for i in th) + 16
    sheet = Image.new('RGB', (cols * cw, rows * (H + 16)), (90, 170, 240))
    for i, im in enumerate(th):
        x = (i % cols) * cw + (cw - im.width) // 2
        y = (i // cols) * (H + 16) + 8
        sheet.paste(im, (x, y), im)
    sheet.save(ep / 'work/cutouts_sheet.jpg', quality=86)
    print(f'images ok: {len(R["rounds"])} cutouts, {len([j for j in jobs if j[0] == "bg"])} backgrounds', flush=True)


# ------------------------------------------------------------------ 3 tts
BELLE_B = ('CqSwFbfWKBt9DQkSW9UV', 'f87f057c2250691953ac2e6227859706764bd08c88a055a18c74261957885a51')


def _templates(c):
    data = c._request('GET', '/templates')
    if isinstance(data, dict):
        data = data.get('items') or data.get('data') or []
    return [t for t in data if isinstance(t, dict)]


def kids_template(c, lang):
    name = 'Kids EN Quiz Host v1' if lang == 'en' else f'Kids {lang.upper()} Quiz Host v1'
    items = _templates(c)
    t = next((x for x in items if x.get('name') == name), None)
    if t:
        return t
    if lang == 'en':
        base = next((x for x in items if x.get('name') == 'Factory EN Doku v3'), None) or next(x for x in items if x.get('name') == 'Для Генчика')
        cfg = json.loads(json.dumps(base['config']))
        cfg['tts_settings'].update(voice_id=BELLE_B[0], public_owner_id=BELLE_B[1], language_code='en', model_id='eleven_v3')
    else:
        base = next((x for x in items if x.get('name') == f'Factory {lang.upper()} Doku v3'), None) \
            or next((x for x in items if x.get('name') == 'Для Генчика'), None) or items[0]
        cfg = json.loads(json.dumps(base['config']))
        cfg['tts_settings']['language_code'] = SUPPORTED_LANGUAGES[lang]['tts_language_code']
        cfg['tts_settings']['model_id'] = 'eleven_v3'
    cfg['tts_settings']['voice_settings'] = {'speed': 1.05, 'stability': 0.5}
    cfg.setdefault('pause_settings', {})['default_duration'] = 0.4
    t = c._request('POST', '/templates', json={'service_key': 'elevenlabs', 'name': name, 'config': cfg})
    print('created TTS template', name, flush=True)
    return t


def _load_mono(p):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(p), '-ac', '1', '-ar', str(SR), '-f', 's16le', '-'],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768


def _write_mono(x, p):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 's16le', '-ar', str(SR), '-ac', '1', '-i', '-', '-c:a', 'pcm_s16le', str(p)],
                   input=(np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes(), check=True)


def tighten(x, keep=0.15, thr_db=-40, minlen=0.18):
    win = int(0.01 * SR)
    n = len(x) // win
    if n == 0:
        return x
    db = 20 * np.log10(np.sqrt((x[:n * win].reshape(n, win) ** 2).mean(1)) + 1e-9)
    sil = db < thr_db
    runs = []
    st = None
    for i, v in enumerate(sil):
        if v and st is None:
            st = i
        if not v and st is not None:
            runs.append((st, i))
            st = None
    if st is not None:
        runs.append((st, n))
    keepmask = np.ones(len(x), bool)
    for a, b in runs:
        ta, tb = a * 0.01, b * 0.01
        if tb - ta < minlen:
            continue
        if a == 0:
            keepmask[: int(max(0, tb - 0.03) * SR)] = False
            continue
        if b >= n - 1:
            keepmask[int((ta + 0.08) * SR):] = False
            continue
        m = (ta + tb) / 2
        ka, kb = m - keep / 2, m + keep / 2
        keepmask[int((ta + 0.02) * SR): int(ka * SR)] = False
        keepmask[int(kb * SR): int((tb - 0.02) * SR)] = False
    return x[keepmask]


def stage_tts(ep, cfg, channel):
    from lumean import LumeanClient
    if not os.environ.get('LUNEAN_API_KEY', '').strip():
        raise SystemExit('LUNEAN_API_KEY not set')
    lang = cfg['language']
    if not (ep / 'script_lines.json').exists():
        stage_script(ep, cfg, channel)
    lines = jload(ep / 'script_lines.json')
    tempo = float(os.environ.get('KIDS_QUIZ_TEMPO', channel.get('voice_tempo', 1.2)))
    tempo = max(1.0, min(1.25, tempo))
    vo = ep / 'tts/vo'
    outd = ep / 'tts'
    vo.mkdir(parents=True, exist_ok=True)
    c = LumeanClient()
    t = kids_template(c, lang)
    tid = t['id']
    print('template', t.get('name'), flush=True)
    orders = {}
    for k, text in lines.items():
        h = hashlib.sha1((text + tid + str(tempo)).encode()).hexdigest()[:12]
        meta = outd / f'{k}.json'
        if (outd / f'{k}.wav').exists() and meta.exists() and jload(meta).get('hash') == h:
            continue
        for a in range(4):
            try:
                o = c.create_order(template_id=tid, input_text=text, name=f'kids_quiz {ep.name} {k}'[:120])
                orders[k] = (o['id'], h)
                break
            except Exception as e:
                print('  order retry', k, type(e).__name__, flush=True)
                time.sleep(5 * (a + 1))
        else:
            raise SystemExit(f'TTS order failed for {k}')
    for k, (oid, h) in orders.items():
        t0 = time.time()
        while True:
            last = c.get_order(oid)
            st = last.get('status')
            if st in ('completed', 'result_delivered'):
                break
            if st in ('failed', 'compensated', 'cancelled'):
                raise SystemExit(f'TTS {k} order {oid} {st}')
            if time.time() - t0 > 1200:
                raise SystemExit(f'TTS timeout {k}')
            time.sleep(4)
        res = last.get('result') or {}
        c.download_file(res['files'][0], vo / f'{k}.mp3')
        x = tighten(_load_mono(vo / f'{k}.mp3'))
        tmp = vo / f'{k}_tight.wav'
        _write_mono(x, tmp)
        dst = outd / f'{k}.wav'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(tmp), '-af',
                        f'atempo={tempo},highpass=f=80,acompressor=threshold=-18dB:ratio=3:attack=5:release=120,loudnorm=I=-15:TP=-1.5:LRA=9',
                        '-ar', '48000', '-ac', '1', str(dst)], check=True)
        jdump(outd / f'{k}.json', {'hash': h, 'order_id': oid, 'text': lines[k], 'dur': round(ffprobe_dur(dst), 3), 'tempo': tempo})
        print(f'  tts {k} {ffprobe_dur(dst):.2f}s', flush=True)
    missing = [k for k in lines if not (outd / f'{k}.wav').exists()]
    if missing:
        raise SystemExit('TTS missing: ' + ', '.join(missing))
    print(f'tts ok {len(lines)}/{len(lines)} (tempo {tempo})', flush=True)


# ------------------------------------------------------------------ 4 beats (noop) + 5 build: timeline + master audio
def stage_beats(ep, cfg, channel):
    print('beats: handled inside build for kids_quiz', flush=True)


def _read_wav_stereo(p):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(p), '-ac', '2', '-ar', str(SR), '-f', 'f32le', '-'],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()


def _biome_for(R, r):
    for b in R.get('backgrounds', []):
        if b.get('key') == r.get('bg_key') and b.get('biome') in ('sparkle', 'ocean', 'arctic', 'jungle', 'space', 'savanna'):
            return b['biome']
    k = str(r.get('bg_key', '')).lower()
    for name in ('ocean', 'arctic', 'jungle', 'space'):
        if name in k:
            return name
    return 'savanna'


def build_timeline(ep, cfg):
    R = jload(ep / 'research.json')
    lines = jload(ep / 'script_lines.json')
    ui = ui_for(cfg['language'])
    n = len(R['rounds'])
    D = {k: ffprobe_dur(ep / 'tts' / f'{k}.wav') for k in lines}
    tl = {'fps': FPS, 'voice': [], 'sfx': [], 'rounds': []}

    def add_voice(k, start):
        tl['voice'].append({'key': k, 'start': round(start, 3), 'dur': round(D[k], 3), 'text': lines[k]})
        return start + D[k]

    intro_start = 0.15
    end = add_voice('intro', intro_start)
    tl['intro'] = {'start': 0.0, 'voice_start': intro_start, 'voice_end': round(end, 3),
                   'title': R.get('intro_title') or '', 'subtitle': R.get('intro_subtitle') or '',
                   'bg': R.get('bg_intro_file', 'assets/bg_intro.png')}
    tl['sfx'].append({'name': 'sparkle', 't': 0.05, 'gain': 0.55})
    t = end + 0.15
    for r in R['rounds']:
        i = r['index']
        rr = {
            'index': i, 'answer': r['answer'], 'name': str(r.get('display_name') or r['answer']).upper(),
            'image': r['image'], 'img_w': r.get('img_w'), 'img_h': r.get('img_h'),
            'bg': r['bg_file'], 'biome': _biome_for(R, r), 'accent': ACCENTS[(i - 1) % len(ACCENTS)],
            'bonus': bool(r.get('bonus')), 'fact': re.sub(r'^\s*(fun fact|schon gewusst)\s*[:?!]\s*', '', str(r.get('fun_fact') or ''), flags=re.I),
            'highlight': [w.lower() for w in re.findall(r'[^\W\d_]+', str(r['answer']))],
        }
        rr['start'] = round(t - 0.15, 3)
        tl['sfx'].append({'name': 'whoosh', 't': round(t - 0.25, 3), 'gain': 0.5})
        cs = t
        ce = add_voice(f'r{i}_clue', cs)
        rr['clue_start'] = round(cs, 3)
        rr['clue_end'] = round(ce, 3)
        cd = ce + 0.12
        rr['count_start'] = round(cd, 3)
        rr['ticks'] = [round(cd + k, 3) for k in range(5)]
        for k in range(5):
            tl['sfx'].append({'name': 'tick_last' if k == 4 else ('tick' if k % 2 == 0 else 'tock'), 't': round(cd + k, 3), 'gain': 0.55})
        rv = cd + 5.0
        rr['reveal'] = round(rv, 3)
        tl['sfx'].append({'name': 'fanfare', 't': round(rv, 3), 'gain': 0.6})
        tl['sfx'].append({'name': 'pop', 't': round(rv, 3), 'gain': 0.5})
        re_ = add_voice(f'r{i}_reveal', rv + 0.12)
        rr['reveal_voice_start'] = round(rv + 0.12, 3)
        rr['reveal_voice_end'] = round(re_, 3)
        rr['end'] = round(re_ + 0.35, 3)
        tl['rounds'].append(rr)
        t = re_ + 0.22
    tl['intro']['end'] = tl['rounds'][0]['start']
    os_ = t + 0.05
    tl['sfx'].append({'name': 'whoosh', 't': round(t - 0.1, 3), 'gain': 0.5})
    tl['sfx'].append({'name': 'sparkle', 't': round(os_, 3), 'gain': 0.55})
    oe = add_voice('outro', os_ + 0.1)
    tl['outro'] = {'start': round(os_, 3), 'voice_start': round(os_ + 0.1, 3), 'voice_end': round(oe, 3)}
    T = oe + 0.45
    tl['frames'] = int(round(T * FPS))
    tl['duration'] = round(tl['frames'] / FPS, 4)
    # showcase: up to 4 visually varied rounds for intro silhouettes / outro celebration
    idx = sorted(set([0, n // 3, (2 * n) // 3, n - 1]))
    tl['showcase'] = [{'image': tl['rounds'][j]['image'], 'img_w': tl['rounds'][j]['img_w'], 'img_h': tl['rounds'][j]['img_h']} for j in idx]
    tl['language'] = cfg['language']
    return tl


def mix_master_audio(ep, tl):
    from kids_music import generate_music_and_sfx
    A = ep / 'work/audio_gen'
    if not (A / 'music_loop.wav').exists():
        generate_music_and_sfx(A)
    total = tl['frames'] / FPS
    N = int(round(total * SR)) + SR // 10
    voice = np.zeros((N, 2), np.float32)
    sfx = np.zeros((N, 2), np.float32)
    for v in tl['voice']:
        x = _read_wav_stereo(ep / 'tts' / f'{v["key"]}.wav')
        i = int(round(v['start'] * SR))
        j = min(N, i + len(x))
        voice[i:j] += x[: j - i]
    cache = {}
    for s in tl['sfx']:
        if s['name'] not in cache:
            cache[s['name']] = _read_wav_stereo(A / f'sfx_{s["name"]}.wav')
        x = cache[s['name']] * float(s.get('gain', 0.5))
        i = int(round(max(0.0, s['t']) * SR))
        j = min(N, i + len(x))
        if j > i:
            sfx[i:j] += x[: j - i]
    loop = _read_wav_stereo(A / 'music_loop.wav')
    reps = int(math.ceil(N / len(loop)))
    music = np.tile(loop, (reps, 1))[:N]
    tt = np.arange(N) / SR
    fade = np.clip(tt / 0.8, 0, 1) * np.clip((total - tt) / 1.2, 0, 1)
    # ducking envelope from voice activity (sample-style gentle bed under the host)
    env = np.sqrt((voice ** 2).mean(1))
    win = int(0.05 * SR)
    env = np.convolve(env, np.ones(win) / win, mode='same')
    active = (env > 0.01).astype(np.float32)
    # smooth attack/release
    sm = np.copy(active)
    a_att = math.exp(-1.0 / (0.12 * SR))
    a_rel = math.exp(-1.0 / (0.45 * SR))
    acc = 0.0
    for i in range(N):
        target = active[i]
        coef = a_att if target > acc else a_rel
        acc = coef * acc + (1 - coef) * target
        sm[i] = acc
    music_gain = 0.20 * (1 - 0.55 * sm) * fade
    music = music * music_gain[:, None]
    master = voice * 1.0 + sfx * 0.9 + music
    peak = float(np.abs(master).max() or 1.0)
    if peak > 0.98:
        master *= 0.98 / peak
    outdir = ep / 'public/audio'
    outdir.mkdir(parents=True, exist_ok=True)
    pre = ep / 'work/master_pre.wav'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '2', '-i', '-', '-c:a', 'pcm_s24le', str(pre)],
                   input=master.astype(np.float32).tobytes(), check=True)
    # two-pass loudnorm to -14 LUFS
    p = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(pre), '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'],
                       capture_output=True, text=True)
    t = p.stderr
    j = json.loads(t[t.rindex('{'):t.rindex('}') + 1])
    dst = outdir / 'master.wav'
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', '-i', str(pre), '-af',
                    'loudnorm=I=-14:TP=-1.5:LRA=11:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true,aresample=48000' % (
                        j['input_i'], j['input_tp'], j['input_lra'], j['input_thresh'], j['target_offset']),
                    '-t', f'{total:.4f}', '-c:a', 'pcm_s16le', str(dst)], check=True)
    stems = ep / 'work/stems'
    stems.mkdir(parents=True, exist_ok=True)
    for name, buf in (('voice', voice), ('sfx', sfx), ('music', music)):
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '2', '-i', '-', '-c:a', 'pcm_s16le', str(stems / f'{name}.wav')],
                       input=buf.astype(np.float32).tobytes(), check=True)
    return dst


def chunk_bounds(frames, n_chunks=12):
    n_chunks = max(1, min(n_chunks, frames // 30 or 1))
    b = [int(round(frames * i / n_chunks)) for i in range(n_chunks + 1)]
    b[0] = 0
    b[-1] = frames
    return b


def stage_build(ep, cfg, channel):
    if not (ep / 'script_lines.json').exists():
        stage_script(ep, cfg, channel)
    # fonts into episode public dir (bundle copies only top-level shared files)
    fdir = ep / 'public/fonts'
    fdir.mkdir(parents=True, exist_ok=True)
    remotion = ep.parents[2] / 'remotion'
    for f in (remotion / 'public/fonts').glob('*.ttf'):
        shutil.copy(f, fdir / f.name)
    tl = build_timeline(ep, cfg)
    jdump(ep / 'timeline.json', tl)
    dst = mix_master_audio(ep, tl)
    props = {'format': 'kids_quiz', 'language': cfg['language'], 'timeline': tl, 'ui': ui_for(cfg['language']), 'audio': 'audio/master.wav'}
    jdump(ep / 'episode.json', props)
    C = ep / 'work/chunks'
    C.mkdir(parents=True, exist_ok=True)
    jdump(C / 'bounds.json', chunk_bounds(tl['frames'], 12))
    print(f'build ok: {len(tl["rounds"])} rounds, duration {tl["duration"]:.1f}s, {tl["frames"]} frames, master audio {ffprobe_dur(dst):.1f}s', flush=True)


# ------------------------------------------------------------------ 6 preflight (+ metadata text & thumbnail config)
def _meta_texts(ep, cfg, channel, R):
    lang = cfg['language']
    li = SUPPORTED_LANGUAGES[lang]
    mt_path = ep / 'metadata_text.json'
    if mt_path.exists():
        M = jload(mt_path)
        if M.get('intro') and M.get('outro') and len(M.get('tags', [])) >= 10:
            return M
    answers = [r['answer'] for r in R['rounds']]
    tags = []
    try:
        res = qwen(ep, [
            {'role': 'system', 'content': f'You write YouTube metadata for a family-friendly kids guessing quiz channel. Reply with JSON only. All text strictly in {li["name_en"]} ({li["name"]}).'},
            {'role': 'user', 'content': (
                f'Episode title: "{R.get("title")}". Topic: "{R.get("topic")}". Rounds: {len(answers)}. Answers: {json.dumps(answers, ensure_ascii=False)}\n'
                'Return {"intro": "2-3 sentences for the start of the description, inviting kids and families to play and guess", '
                '"outro": "1-2 sentences asking viewers to comment their score and subscribe", '
                f'"tags": ["15-20 YouTube tags in {li["name_en"]} including the quiz topic and several answers"]}}')},
        ], model='qwen-plus', temperature=0.5)
        M = {'intro': res.get('intro') or R.get('description_intro') or '', 'outro': res.get('outro') or R.get('description_outro') or '',
             'tags': res.get('tags') or []}
    except SystemExit as e:
        print('metadata qwen failed, using research texts:', e, flush=True)
        M = {'intro': R.get('description_intro') or R.get('title'), 'outro': R.get('description_outro') or '', 'tags': list(R.get('tags') or [])}
    tags = [str(t).strip() for t in (M.get('tags') or []) + list(R.get('tags') or []) if str(t).strip()]
    tags = [t for t in tags if _script_ok(t, lang) or lang in ('en',)]
    for t in answers + TAG_EXTRAS.get(lang, TAG_EXTRAS['en']) + [channel.get('name', 'Kids Quiz')]:
        if len(tags) >= 20:
            break
        if t not in tags:
            tags.append(t)
    # dedupe preserving order, keep tags string < 480 chars
    out, total = [], 0
    for t in dict.fromkeys(tags):
        if total + len(t) + 2 > 470:
            break
        out.append(t)
        total += len(t) + 2
    M['tags'] = out
    M['language'] = lang
    if not M.get('intro'):
        M['intro'] = R.get('title', '')
    if not M.get('outro'):
        M['outro'] = R.get('outro', '')
    jdump(mt_path, M)
    print('metadata_text.json ready with', len(out), 'tags', flush=True)
    return M


def _thumb_config(ep, cfg, R):
    p = ep / 'thumbnail_config.json'
    if p.exists():
        T = jload(p)
        if T.get('items') and all((ep / 'public' / it).exists() for it in T['items']) and (ep / T.get('bg', 'x')).exists():
            return T
    n = len(R['rounds'])
    picks = sorted(set([0, n // 2, n - 1]))[:3]
    T = {
        'format': 'kids_quiz',
        'bg': 'public/' + R.get('bg_intro_file', 'assets/bg_intro.png'),
        'items': [R['rounds'][i]['image'] for i in picks],
        'title': (R.get('thumb_title') or R.get('intro_title') or 'GUESS IT!').upper(),
        'badge': (R.get('thumb_badge') or ui_for(cfg['language'])['kids_quiz']).upper(),
        'language': cfg['language'],
    }
    jdump(p, T)
    print('thumbnail_config.json ready', T['items'], flush=True)
    return T


def stage_preflight(ep, cfg, channel):
    from PIL import Image
    R = jload(ep / 'research.json')
    n = rounds_count(channel, cfg)
    fail = []
    if not R or len(R.get('rounds', [])) != n:
        fail.append(f'research.json must have exactly {n} rounds')
    answers = [str(r.get('answer', '')).strip().lower() for r in R.get('rounds', [])]
    if len(set(answers)) != len(answers):
        fail.append('duplicate answers')
    for r in R.get('rounds', []):
        p = ep / 'public' / r.get('image', 'missing')
        if not p.exists():
            fail.append(f'round {r.get("index")}: missing cutout {r.get("image")}')
            continue
        im = Image.open(p)
        if im.mode != 'RGBA' or im.getextrema()[3][0] > 10:
            fail.append(f'round {r.get("index")}: cutout has no transparency')
        if not (ep / 'public' / r.get('bg_file', 'missing')).exists():
            fail.append(f'round {r.get("index")}: missing background {r.get("bg_file")}')
    if not (ep / 'public/assets/bg_intro.png').exists():
        fail.append('missing bg_intro.png')
    E = jload(ep / 'episode.json')
    tl = (E or {}).get('timeline')
    if not tl or len(tl.get('rounds', [])) != n:
        fail.append('episode.json/timeline missing or wrong round count')
    else:
        if tl['frames'] != int(round(tl['duration'] * FPS)):
            fail.append('timeline frames/duration mismatch')
        for rr in tl['rounds']:
            if not (ep / 'public' / rr['image']).exists():
                fail.append(f'timeline image missing {rr["image"]}')
    ma = ep / 'public/audio/master.wav'
    if not ma.exists() or (tl and abs(ffprobe_dur(ma) - tl['duration']) > 0.25):
        fail.append('master audio missing or duration mismatch')
    for f in ('Fredoka.ttf', 'Baloo2.ttf', 'Nunito.ttf', 'NotoSansDevanagari.ttf'):
        if not (ep / 'public/fonts' / f).exists():
            fail.append('missing font ' + f)
    _meta_texts(ep, cfg, channel, R)
    _thumb_config(ep, cfg, R)
    M = jload(ep / 'metadata_text.json', {})
    T = jload(ep / 'thumbnail_config.json', {})
    if not M or not M.get('intro') or not M.get('outro') or len(M.get('tags', [])) < 10:
        fail.append('metadata_text.json invalid (needs intro, outro, >=10 tags)')
    if not T or not (ep / T.get('bg', '')).exists() or not T.get('items') or not all((ep / 'public' / it).exists() for it in T['items']):
        fail.append('thumbnail_config.json invalid')
    if fail:
        raise SystemExit('PREFLIGHT FAILED (kids_quiz): ' + '; '.join(fail))
    print(f'PREFLIGHT PASSED (kids_quiz): {n}/{n} rounds, transparent cutouts, backgrounds, timeline, master audio, fonts, thumb & meta configs ready', flush=True)


# ------------------------------------------------------------------ 7 bundle + render
def stage_bundle(ep, cfg, channel):
    remotion = ep.parents[2] / 'remotion'
    C = ep / 'work/chunks'
    C.mkdir(parents=True, exist_ok=True)
    tl = jload(ep / 'episode.json')['timeline']
    if not (C / 'bounds.json').exists():
        jdump(C / 'bounds.json', chunk_bounds(tl['frames'], 12))
    if (ep / 'work/bundle/index.html').exists() and os.environ.get('FORCE_BUNDLE') != '1':
        print('bundle exists, skip', flush=True)
        return
    log = ep / 'work/bundle.log'
    with open(log, 'w') as bf:
        rb = subprocess.run(['npx', 'remotion', 'bundle', 'src/index.jsx', '--public-dir', str(ep / 'public'), '--out-dir', str(ep / 'work/bundle')],
                            cwd=remotion, stdout=bf, stderr=subprocess.STDOUT)
    if rb.returncode != 0:
        print(log.read_text(errors='replace')[-4000:], flush=True)
        raise SystemExit(f'remotion bundle failed with exit code {rb.returncode}')
    print('bundle ok', flush=True)


def _frames_in(p):
    r = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v', '-show_entries', 'stream=nb_read_frames', '-of', 'csv=p=0', str(p)],
                       capture_output=True, text=True)
    try:
        return int(r.stdout.strip())
    except Exception:
        return -1


def stage_render(ep, cfg, channel):
    remotion = ep.parents[2] / 'remotion'
    C = ep / 'work/chunks'
    C.mkdir(parents=True, exist_ok=True)
    if not (C / 'bounds.json').exists() or not (ep / 'work/bundle/index.html').exists():
        stage_bundle(ep, cfg, channel)
    b = jload(C / 'bounds.json')
    n = len(b) - 1
    cs = max(0, int(os.environ.get('CHUNK_START') or 0))
    ce = min(n - 1, int(os.environ.get('CHUNK_END') or (n - 1)))
    conc = min(int(os.environ.get('RENDER_CONCURRENCY', 6)), max(1, os.cpu_count() or 2))
    print(f'render kids chunks {cs}..{ce} of 0..{n - 1}, concurrency {conc}', flush=True)
    if cs > ce:
        print('no chunks in range, nothing to do', flush=True)
        return
    for i in range(cs, ce + 1):
        s, e = b[i], b[i + 1] - 1
        out = C / f'chunk_{i:02d}.mp4'
        if out.exists() and out.stat().st_size > 0 and _frames_in(out) == e - s + 1:
            print('skip', i, flush=True)
            continue
        rc = 1
        for attempt in range(1, 4):
            if attempt > 1:
                print(f'retrying chunk {i} (attempt {attempt}/3)', flush=True)
                out.unlink(missing_ok=True)
                time.sleep(5)
            cmd = ['npx', 'remotion', 'render', str(ep / 'work/bundle'), 'KidsQuiz', str(out), f'--props={ep / "episode.json"}',
                   f'--frames={s}-{e}', '--codec=h264', '--pixel-format=yuv420p', '--muted', f'--concurrency={conc}', '--log=error']
            if os.environ.get('CHROME_PATH'):
                cmd.append('--browser-executable=' + os.environ['CHROME_PATH'])
            t0 = time.time()
            with open(C / f'chunk_{i:02d}.log', 'w') as lf:
                rc = subprocess.run(cmd, cwd=remotion, stdout=lf, stderr=subprocess.STDOUT).returncode
            if rc == 0 and out.exists() and _frames_in(out) == e - s + 1:
                print(f'chunk {i} frames {s}-{e} ok in {time.time() - t0:.0f}s', flush=True)
                break
            rc = rc or 1
            print(f'chunk {i} attempt {attempt} failed rc={rc} frames={_frames_in(out) if out.exists() else None}', flush=True)
        if rc != 0:
            print((C / f'chunk_{i:02d}.log').read_text(errors='replace')[-3000:], flush=True)
            raise SystemExit(f'kids render chunk {i} failed')
    print('ALLDONE', flush=True)


# ------------------------------------------------------------------ 8 master
def probe_loud(path):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(path), '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'],
                       capture_output=True, text=True)
    t = r.stderr
    return json.loads(t[t.rindex('{'):t.rindex('}') + 1])


def stage_master(ep, cfg, channel):
    C = ep / 'work/chunks'
    b = jload(C / 'bounds.json')
    n = len(b) - 1
    missing = [f'chunk_{i:02d}.mp4' for i in range(n) if not (C / f'chunk_{i:02d}.mp4').exists() or (C / f'chunk_{i:02d}.mp4').stat().st_size < 10240]
    if missing:
        raise SystemExit(f'MASTER FAILED: missing or empty chunks ({len(missing)}/{n}): ' + ', '.join(missing))
    bad = [i for i in range(n) if _frames_in(C / f'chunk_{i:02d}.mp4') != b[i + 1] - b[i]]
    if bad:
        raise SystemExit(f'MASTER FAILED: wrong frame count in chunks {bad}')
    lst = C / 'concat.txt'
    lst.write_text(''.join(f"file '{(C / f'chunk_{i:02d}.mp4').as_posix()}'\n" for i in range(n)))
    silent = C / 'video_only.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', '-f', 'concat', '-safe', '0', '-i', str(lst), '-c:v', 'copy', '-an', str(silent)], check=True)
    master = ep / 'public/audio/master.wav'
    out = ep / ('ep%02d_full_1440p.mp4' % cfg['ep'])
    tl = jload(ep / 'episode.json')['timeline']
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', '-i', str(silent), '-i', str(master),
                    '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2',
                    '-t', f'{tl["duration"]:.4f}', '-movflags', '+faststart', str(out)], check=True)
    L = probe_loud(out)
    print('MASTERDONE', out.name, 'LUFS', L['input_i'], 'TP', L['input_tp'], 'size MB', round(out.stat().st_size / 1e6, 1), flush=True)


# ------------------------------------------------------------------ 9 thumbnail
def _font(ep, size):
    from PIL import ImageFont
    for name in ('Fredoka.ttf', 'Baloo2.ttf', 'Nunito.ttf'):
        p = ep / 'public/fonts' / name
        if p.exists():
            f = ImageFont.truetype(str(p), size)
            try:
                f.set_variation_by_axes([700])
            except Exception:
                pass
            return f
    return ImageFont.load_default()


def _font_for_text(ep, size, text):
    from PIL import ImageFont
    order = ['Fredoka.ttf', 'Baloo2.ttf', 'Nunito.ttf', 'NotoSansDevanagari.ttf']
    if re.search(r'[А-Яа-яЁёІіЇїЄєҐґ]', text):
        order = ['Nunito.ttf', 'NotoSansDevanagari.ttf']
    elif re.search(r'[\u0900-\u097F]', text):
        order = ['Baloo2.ttf', 'NotoSansDevanagari.ttf']
    for name in order:
        p = ep / 'public/fonts' / name
        if not p.exists():
            continue
        f = ImageFont.truetype(str(p), size)
        try:
            f.set_variation_by_axes([700])
        except Exception:
            pass
        return f
    return _font(ep, size)


def _silhouette(im, color=(12, 10, 30)):
    from PIL import Image
    im = im.convert('RGBA')
    a = im.getchannel('A')
    sil = Image.new('RGBA', im.size, color + (0,))
    sil.putalpha(a)
    return sil


def _fit(im, max_w, max_h):
    s = min(max_w / im.width, max_h / im.height)
    return im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), resample=1)


def _outlined_text(base, xy, text, font, fill, outline, stroke, shadow=None):
    from PIL import Image, ImageDraw, ImageFilter
    if shadow:
        sh = Image.new('RGBA', base.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(sh)
        d.text((xy[0] + shadow[0], xy[1] + shadow[1]), text, font=font, fill=shadow[2], stroke_width=stroke, stroke_fill=shadow[2], anchor='mm')
        base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)))
    d = ImageDraw.Draw(base)
    d.text(xy, text, font=font, fill=fill, stroke_width=stroke, stroke_fill=outline, anchor='mm')


def stage_thumb(ep, cfg, channel):
    from PIL import Image, ImageDraw, ImageFilter, ImageEnhance
    T = jload(ep / 'thumbnail_config.json')
    if not T:
        _thumb_config(ep, cfg, jload(ep / 'research.json'))
        T = jload(ep / 'thumbnail_config.json')
    W, H = 1280, 720
    bg = Image.open(ep / T['bg']).convert('RGB')
    s = max(W / bg.width, H / bg.height)
    bg = bg.resize((int(bg.width * s) + 1, int(bg.height * s) + 1), Image.LANCZOS)
    left = (bg.width - W) // 2
    top = (bg.height - H) // 2
    bg = bg.crop((left, top, left + W, top + H))
    bg = ImageEnhance.Color(bg).enhance(1.25)
    bg = ImageEnhance.Brightness(bg).enhance(1.05)
    canvas = bg.convert('RGBA')
    # soft light burst behind the question mark
    glow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy = W // 2, 400
    for rr, alpha in ((330, 60), (250, 80), (180, 110)):
        gd.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=(255, 250, 200, alpha))
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(30)))

    items = [Image.open(ep / 'public' / it).convert('RGBA') for it in T['items']]
    # Keep every silhouette on the sides or along the bottom. The centre is reserved for the question mark.
    if len(items) >= 3:
        slots = [(200, 500, 340, 360), (1080, 500, 340, 360), (430, 575, 250, 230)]
        order = [0, 1, 2]
    else:
        slots = [(230, 490, 400, 400), (1050, 490, 400, 400)]
        order = list(range(len(items)))
    for k, idx in enumerate(order):
        x, y, mw, mh = slots[k]
        sil = _silhouette(items[idx])
        sil = _fit(sil, mw, mh)
        # white outline
        a = sil.getchannel('A')
        outline = Image.new('RGBA', sil.size, (255, 255, 255, 0))
        outline.putalpha(a.filter(ImageFilter.MaxFilter(15)))
        shadow = Image.new('RGBA', sil.size, (0, 0, 0, 0))
        shadow.putalpha(a.filter(ImageFilter.GaussianBlur(10)).point(lambda v: int(v * 0.45)))
        px, py = int(x - sil.width / 2), int(y - sil.height / 2)
        canvas.alpha_composite(shadow, (px + 8, py + 14))
        canvas.alpha_composite(outline, (px, py))
        canvas.alpha_composite(sil, (px, py))

    # glowing question mark
    qfont = _font(ep, 250)
    qg = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    qd = ImageDraw.Draw(qg)
    qd.text((cx, cy), '?', font=qfont, fill=(255, 214, 0, 255), stroke_width=14, stroke_fill=(255, 255, 255, 255), anchor='mm')
    halo = qg.filter(ImageFilter.GaussianBlur(22))
    canvas.alpha_composite(halo)
    canvas.alpha_composite(halo)
    canvas.alpha_composite(qg)

    # title banner
    title = str(T.get('title') or 'GUESS IT!')
    size = 150
    while size > 60:
        f = _font_for_text(ep, size, title)
        bb = f.getbbox(title)
        if bb[2] - bb[0] <= W - 120:
            break
        size -= 6
    _outlined_text(canvas, (W // 2, 118), title, f, (255, 225, 60, 255), (255, 255, 255, 255), 16, shadow=(0, 12, (230, 90, 0, 230)))
    badge = str(T.get('badge') or '')
    if badge:
        bf = _font_for_text(ep, 54, badge)
        bb = bf.getbbox(badge)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        bx, by = W - bw // 2 - 60, H - 62
        d = ImageDraw.Draw(canvas)
        d.rounded_rectangle((bx - bw // 2 - 28, by - bh // 2 - 22, bx + bw // 2 + 28, by + bh // 2 + 26), radius=30,
                            fill=(255, 77, 109, 255), outline=(255, 255, 255, 255), width=7)
        d.text((bx, by), badge, font=bf, fill=(255, 255, 255, 255), anchor='mm')
    out = canvas.convert('RGB')
    out.save(ep / 'thumb.jpg', quality=92)
    out.save(ep / ('thumbnail_ep%02d.png' % cfg['ep']))
    print('thumb ok', ep / 'thumb.jpg', flush=True)


# ------------------------------------------------------------------ 10 meta
def chapters(ep, cfg):
    tl = jload(ep / 'episode.json')['timeline']
    ui = ui_for(cfg['language'])

    def ts(t):
        t = int(t)
        return '%02d:%02d' % divmod(t, 60) if t < 3600 else '%d:%02d:%02d' % (t // 3600, (t % 3600) // 60, t % 60)

    out = [f'00:00 {ui["chapter_intro"]}']
    for r in tl['rounds']:
        label = ui['bonus_round'].rstrip('!') if r.get('bonus') else f'{ui["round"].capitalize()} {r["index"]}'
        out.append(f'{ts(r["start"])} {label}: {r["answer"]}')
    out.append(f'{ts(tl["outro"]["start"])} {ui["chapter_outro"]}')
    return out, tl['duration']


def stage_meta(ep, cfg, channel):
    R = jload(ep / 'research.json')
    M = jload(ep / 'metadata_text.json', {})
    lang = cfg['language']
    ch, total = chapters(ep, cfg)
    labels = SUPPORTED_LANGUAGES[lang]['labels']
    desc = (M.get('intro', '').strip() + '\n\n' + labels['chapters'] + ':\n' + '\n'.join(ch) + '\n\n' + M.get('outro', '').strip()
            + '\n\n' + labels['subscribe'].format(channel=channel.get('name', 'Kids Quiz')) + '\n')
    tags = M.get('tags', [])
    n = cfg['ep']
    meta = {
        'channel': channel.get('name'), 'channel_key': channel.get('id'), 'channel_id': channel.get('youtube_channel_id'),
        'handle': channel.get('handle'), 'title': R['title'], 'title_length': len(R['title']),
        'description': desc, 'description_length': len(desc), 'chapters': ch, 'tags': tags,
        'tags_string': ', '.join(tags), 'tags_string_length': len(', '.join(tags)),
        'playlist': channel.get('playlist'), 'language': lang, 'default_language': SUPPORTED_LANGUAGES[lang]['yt_default_language'],
        'category_id': str(channel.get('youtube_category_id', '27')), 'made_for_kids': bool(channel.get('made_for_kids', False)),
        'publish_at': cfg.get('publish_date', '') + 'T' + cfg.get('publish_time', '17:00') + ':00+01:00',
        'publish_date': cfg.get('publish_date'), 'publish_time': cfg.get('publish_time', '17:00'),
        'timezone': channel.get('timezone', 'Europe/Berlin'), 'visibility': 'scheduled (private until publish)',
        'thumbnail': str(ep / 'thumb.jpg'), 'video': str(ep / ('ep%02d_full_1440p.mp4' % n)),
        'format': 'kids_quiz', 'rounds': len(R['rounds']), 'duration_secs': round(total, 2),
    }
    (ep / 'description_yt.txt').write_text(desc)
    jdump(ep / ('metadata_ep%02d.json' % n), meta)
    jdump(ep / 'youtube_metadata.json', meta)
    print(meta['title'])
    print('\n'.join(ch))
    print('desc len', len(desc), 'tags', len(tags), flush=True)


# ------------------------------------------------------------------ 11 qa
def stage_qa(ep, cfg, channel):
    from PIL import Image, ImageDraw
    n = cfg['ep']
    f = ep / ('ep%02d_full_1440p.mp4' % n)
    S = ep / 'work/stills'
    S.mkdir(parents=True, exist_ok=True)
    rep = {}
    p = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels,nb_frames:format=duration,size', '-of', 'json', str(f)],
                       capture_output=True, text=True)
    rep['ffprobe'] = json.loads(p.stdout)
    d = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(f), '-f', 'null', '-'], capture_output=True, text=True)
    rep['decode_errors'] = d.stderr.strip().splitlines()[:20]
    b = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(f), '-vf', 'blackdetect=d=0.3:pic_th=0.98', '-an', '-f', 'null', '-'], capture_output=True, text=True)
    rep['black'] = [l for l in b.stderr.splitlines() if 'black_start' in l]
    L = probe_loud(f)
    rep['loudness'] = {'LUFS': L['input_i'], 'true_peak_dBTP': L['input_tp'], 'LRA': L['input_lra']}
    rep['size_MB'] = round(f.stat().st_size / 1e6, 1)
    dur = float(rep['ffprobe']['format']['duration'])
    tl = jload(ep / 'episode.json')['timeline']
    # targeted stills: intro, and for each round: silhouette, countdown, reveal, fact; outro
    times = [('intro', tl['intro']['voice_start'] + tl['voice'][0]['dur'] * 0.8)]
    for r in tl['rounds']:
        times.append((f'r{r["index"]} silhouette', (r['clue_start'] + r['clue_end']) / 2))
        times.append((f'r{r["index"]} countdown', r['count_start'] + 2.5))
        times.append((f'r{r["index"]} reveal', r['reveal'] + 0.6))
        times.append((f'r{r["index"]} fact', min(r['end'] - 0.1, r['reveal_voice_start'] + 1.6)))
    times.append(('outro', tl['outro']['voice_start'] + 1.5))
    cols = 4
    w, h = 480, 270
    rows = math.ceil(len(times) / cols)
    sheet = Image.new('RGB', (cols * w, rows * (h + 24)), 'white')
    dr = ImageDraw.Draw(sheet)
    for i, (label, t) in enumerate(times):
        o = S / ('qa_%02d.png' % i)
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', '-ss', '%.2f' % max(0, t), '-i', str(f), '-frames:v', '1', '-vf', f'scale={w}:{h}', str(o)], check=True)
        x, y = (i % cols) * w, (i // cols) * (h + 24)
        sheet.paste(Image.open(o), (x, y))
        dr.text((x + 6, y + h + 4), f'{t:.1f}s {label}', fill='black')
    sheet.save(ep / 'contact_sheet_full.jpg', quality=86)
    rep['chapters'], _ = chapters(ep, cfg)
    rep['expected_duration'] = tl['duration']
    jdump(ep / 'qa_report.json', rep)
    print(json.dumps({k: rep[k] for k in ('loudness', 'size_MB', 'decode_errors', 'black', 'expected_duration')}, ensure_ascii=False), flush=True)
    print('duration', dur, flush=True)


STAGE_FUNCS = {
    'research': stage_research, 'script': stage_script, 'images': stage_images, 'tts': stage_tts,
    'beats': stage_beats, 'build': stage_build, 'preflight': stage_preflight, 'bundle': stage_bundle,
    'render': stage_render, 'master': stage_master, 'thumb': stage_thumb, 'meta': stage_meta, 'qa': stage_qa,
}


def run_stage(name, ep, cfg, channel):
    fn = STAGE_FUNCS.get(name)
    if not fn:
        raise SystemExit(f'unknown kids_quiz stage {name}')
    fn(ep, cfg, channel)
