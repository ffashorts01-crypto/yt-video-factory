#!/usr/bin/env python3
"""Append a finished episode to channels/registry.json and advance next_episode / next_publish_date."""
import json, argparse, datetime
from pathlib import Path
REPO = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser(); ap.add_argument('--channel', required=True); ap.add_argument('--ep-dir', required=True); ap.add_argument('--status', default='built')
a = ap.parse_args()
rp = REPO / 'channels/registry.json'; reg = json.loads(rp.read_text()); ch = reg['channels'][a.channel]
ep = Path(a.ep_dir); cfg = json.loads((ep / 'build_config.json').read_text())
meta = json.loads((ep / 'youtube_metadata.json').read_text()) if (ep / 'youtube_metadata.json').exists() else {}
up = json.loads((ep / 'youtube_upload_result.json').read_text()) if (ep / 'youtube_upload_result.json').exists() else {}
items = []
r = ep / 'research.json'
if r.exists(): _rj = json.loads(r.read_text()); items = [c.get('name') for c in _rj.get('cars', [])] or [c.get('answer') for c in _rj.get('rounds', [])]
entry = {'ep': cfg['ep'], 'slug': ep.name, 'title': meta.get('title', ''), 'url': up.get('url'), 'publish_date': cfg['publish_date'],
         'publish_time': cfg['publish_time'], 'language': cfg['language'], 'status': 'scheduled' if up else a.status, 'items': items}
ch['episodes'] = [e for e in ch['episodes'] if e.get('ep') != cfg['ep']] + [entry]
ch['next_episode'] = max(ch.get('next_episode', 1), cfg['ep'] + 1)
d = datetime.date.fromisoformat(cfg['publish_date'])
ch['last_scheduled_date'] = cfg['publish_date']
ch['next_publish_date'] = (d + datetime.timedelta(days=ch.get('cadence_days', 3))).isoformat()
rp.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + '\n')
print('registry updated', a.channel, 'next', ch['next_episode'], ch['next_publish_date'])
