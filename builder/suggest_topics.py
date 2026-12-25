#!/usr/bin/env python3
"""Ask Qwen for 5 new, non-repeating topic ideas for a channel in a given language -> channels/suggested_<channel>.json"""
import os, sys, json, re, argparse, datetime
from pathlib import Path
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from languages import SUPPORTED_LANGUAGES, get_language

REPO = Path(os.environ.get('GITHUB_WORKSPACE') or Path(__file__).resolve().parent.parent)
ap = argparse.ArgumentParser()
ap.add_argument('--channel', default='blech_asphalt')
ap.add_argument('--language', default='auto')
a = ap.parse_args()

reg = json.loads((REPO / 'channels/registry.json').read_text())
if a.channel not in reg['channels']:
    raise SystemExit('unknown channel ' + a.channel)
rc = reg['channels'][a.channel]
ch = json.loads((REPO / 'channels' / rc['config']).read_text())
lang = rc['language'] if a.language in ('', 'auto') else a.language
li = get_language(lang)
key = os.environ.get('RADAR_QWEN_API_KEY', '').strip()
if not key:
    raise SystemExit('RADAR_QWEN_API_KEY not set')

out = REPO / 'channels' / f'suggested_{a.channel}.json'
old = json.loads(out.read_text()) if out.exists() else {'history': []}
used = [e['title'] for e in rc['episodes']] + [
    t['title'] for h in old.get('history', [])[-8:] for t in h.get('topics', []) if isinstance(t, dict) and t.get('title')
]

rules = f'\n{ch["topic_prompt_rules"]}\n' if ch.get('topic_prompt_rules') else ''
non_de_guard = (
    f'CRITICAL OVERRIDE: The target output language is {li["name_en"]} ({li["name"]}), NOT German. '
    f'Even though the channel name, niche description, channel rules, or past episode titles may contain German text, '
    f'you MUST write EVERY "title", "topic", and "why" strictly in natural {li["name_en"]} ({li["name"]}). '
    f'Zero German titles or German sentences are allowed.\n'
) if lang != 'de' else ''

sys_msg = (
    f'You are a YouTube documentary strategist. You MUST output valid JSON only. '
    f'MANDATORY LANGUAGE RULE: Every viewer-facing field ("title", "topic", "why") MUST be written strictly in '
    f'{li["name_en"]} ({li["name"]}) (ISO code: {lang}). '
    + (f'NEVER output German titles or text when the target language is {li["name_en"]}.' if lang != 'de' else '')
)

prompt = (
    f'YouTube channel "{ch["name"]}", niche: {ch["niche"]}, format: {ch["format"]} '
    f'({ch["items_per_episode"]} items per video, each needs >= {ch["min_photos_per_item"]} real Wikimedia Commons photos).\n'
    f'TARGET OUTPUT LANGUAGE: {li["name_en"]} ({li["name"]}, code={lang}).\n'
    + non_de_guard
    + rules +
    f'Suggest 5 NEW video topics written STRICTLY in {li["name_en"]} ({li["name"]}), none repeating or overlapping these existing topics: '
    f'{json.dumps(used, ensure_ascii=False)}.\n'
    f'Requirements for each of the 5 items:\n'
    f'- "title": high-CTR YouTube documentary title strictly in natural {li["name_en"]} ({li["name"]}), adapted for {li["name_en"]}-speaking viewers.\n'
    f'- "topic": concise human-readable topic description strictly in {li["name_en"]} ({li["name"]}) (NOT snake_case, NOT in another language).\n'
    f'- "why": one-sentence rationale strictly in {li["name_en"]} ({li["name"]}).\n'
    f'- "example_items": list of 4-5 real concrete companies/brands/models.\n'
    'Return JSON: {"topics": [{"title": "...", "topic": "...", "why": "...", "example_items": ["..."]}]}'
)

GERMAN_MARKERS = re.compile(
    r'\b(deutsche[rnms]?|und|die|der|das|verschwanden|verschwunden|verbrannten|pleiten|marken|unternehmen|fabriken|jahrzehnte|heute|kaum|jemand|kennt|einst|wieder|wurden|waren)\b|[äöüßÄÖÜ]',
    re.IGNORECASE,
)

def _looks_wrong_language(topics, target_lang):
    if not topics:
        return True
    titles = [str(t.get('title', '')) for t in topics if isinstance(t, dict)]
    if len(titles) < 3:
        return True
    if target_lang in ('ru', 'uk'):
        # Require Cyrillic letters in titles
        bad = sum(1 for s in titles if len(re.findall(r'[А-Яа-яЁёІіЇїЄєҐґ]', s)) < 5)
        return bad > 0
    if target_lang == 'hi':
        bad = sum(1 for s in titles if len(re.findall(r'[\u0900-\u097F]', s)) < 3)
        return bad > 0
    if target_lang != 'de':
        # Catch German leakage in title (e.g. umlauts or >=2 German stopwords in a single title)
        bad = sum(1 for s in titles if len(GERMAN_MARKERS.findall(s)) >= 2)
        return bad > 0
    return False

def _call_qwen(messages, temp=0.8):
    r = requests.post(
        'https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions',
        headers={'Authorization': 'Bearer ' + key},
        json={
            'model': 'qwen-plus',
            'messages': messages,
            'response_format': {'type': 'json_object'},
            'temperature': temp,
        },
        timeout=300,
    )
    r.raise_for_status()
    return json.loads(r.json()['choices'][0]['message']['content']).get('topics', [])[:5]

if ch.get('format') == 'kids_quiz':
    sys_msg = sys_msg.replace('YouTube documentary strategist', 'YouTube kids & family quiz content strategist')
    prompt += (
        f'\nFORMAT NOTE: this channel is an interactive "Guess it in 5 seconds!" silhouette guessing quiz for kids and families '
        f'({ch.get("rounds_per_episode", 24)} rounds per full episode, about 7-8 minutes; illustrations are generated, no Wikimedia photos needed). '
        'Every topic must be such a visual guessing quiz (animals, dinosaurs, ocean creatures, space, landmarks, flags, vehicles, food, mythical creatures, etc.), '
        'never a documentary or a Top-10 countdown. Titles should be bright quiz titles for kids and parents, '
        f'and "example_items" should list 4-5 concrete things that would be rounds in that quiz. All viewer-facing text strictly in {li["name_en"]}.'
    )
msgs = [{'role': 'system', 'content': sys_msg}, {'role': 'user', 'content': prompt}]
topics = _call_qwen(msgs, temp=0.8)

if _looks_wrong_language(topics, lang):
    print(f'Language check failed for {lang}; retrying with strict correction...', file=sys.stderr)
    msgs.append({'role': 'assistant', 'content': json.dumps({'topics': topics}, ensure_ascii=False)})
    msgs.append({
        'role': 'user',
        'content': (
            f'ERROR: One or more titles were NOT in {li["name_en"]} ({li["name"]}). '
            f'Rewrite ALL 5 topics so that "title", "topic", and "why" are 100% in natural {li["name_en"]} ({li["name"]}) '
            f'with ZERO words from any other language (keep proper brand names as-is). Return the exact same JSON schema.'
        ),
    })
    topics = _call_qwen(msgs, temp=0.5)
    if _looks_wrong_language(topics, lang):
        raise SystemExit(f'Generated topics still failed language check for {lang}: {[t.get("title") for t in topics]}')

entry = {
    'generated_at': datetime.datetime.utcnow().isoformat(timespec='seconds') + 'Z',
    'language': lang,
    'topics': topics,
}
old['latest'] = entry
old.setdefault('by_language', {})[lang] = entry
old.setdefault('history', []).append(entry)
out.write_text(json.dumps(old, ensure_ascii=False, indent=2) + '\n')
for t in topics:
    print('-', t['title'])
