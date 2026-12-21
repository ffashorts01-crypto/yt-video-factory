#!/usr/bin/env python3
"""Ask Qwen for 5 new, non-repeating topic ideas for a channel in a given language -> channels/suggested_<channel>.json"""
import os, sys, json, argparse, datetime
from pathlib import Path
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent))
from languages import SUPPORTED_LANGUAGES, get_language
REPO = Path(os.environ.get('GITHUB_WORKSPACE') or Path(__file__).resolve().parent.parent)
ap = argparse.ArgumentParser(); ap.add_argument('--channel', default='blech_asphalt'); ap.add_argument('--language', default='auto')
a = ap.parse_args()
reg = json.loads((REPO / 'channels/registry.json').read_text())
if a.channel not in reg['channels']: raise SystemExit('unknown channel ' + a.channel)
rc = reg['channels'][a.channel]; ch = json.loads((REPO / 'channels' / rc['config']).read_text())
lang = rc['language'] if a.language in ('', 'auto') else a.language; li = get_language(lang)
key = os.environ.get('RADAR_QWEN_API_KEY', '').strip()
if not key: raise SystemExit('RADAR_QWEN_API_KEY not set')
out = REPO / 'channels' / f'suggested_{a.channel}.json'
old = json.loads(out.read_text()) if out.exists() else {'history': []}
used = [e['title'] for e in rc['episodes']] + [t['title'] for h in old.get('history', []) for t in h.get('topics', [])]
rules = f'\n{ch["topic_prompt_rules"]}\n' if ch.get('topic_prompt_rules') else ''
prompt = (
    f'YouTube channel "{ch["name"]}", niche: {ch["niche"]}, format: {ch["format"]} '
    f'({ch["items_per_episode"]} items per video, each needs >= {ch["min_photos_per_item"]} real Wikimedia Commons photos). '
    + rules +
    f'Suggest 5 NEW video topics in {li["name_en"]}, none repeating or overlapping these: {json.dumps(used, ensure_ascii=False)}. '
    'Return JSON {"topics": [{"title": "...", "topic": "short topic for the builder --topic", "why": "one sentence", "example_items": ["..."]}]}'
)
r = requests.post('https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions', headers={'Authorization': 'Bearer ' + key},
                  json={'model': 'qwen-plus', 'messages': [{'role': 'user', 'content': prompt}], 'response_format': {'type': 'json_object'}, 'temperature': 0.8}, timeout=300)
r.raise_for_status()
topics = json.loads(r.json()['choices'][0]['message']['content'])['topics'][:5]
entry = {'generated_at': datetime.datetime.utcnow().isoformat(timespec='seconds') + 'Z', 'language': lang, 'topics': topics}
old['latest'] = entry; old.setdefault('history', []).append(entry)
out.write_text(json.dumps(old, ensure_ascii=False, indent=2) + '\n')
for t in topics: print('-', t['title'])
