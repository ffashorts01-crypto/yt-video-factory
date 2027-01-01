"""Build episode.json from script_de.json + audio/<seg>.words.json + beats_plan.json. Append segments to all three to extend the episode."""
import json, sys, subprocess, shutil
from pathlib import Path
ep = Path(sys.argv[1]); sc = json.loads((ep/'script_de.json').read_text()); plan = json.loads((ep/'beats_plan.json').read_text())
MAXC = 34; MAXT = 6
out = {'title': 'Ep01 – 10 deutsche Autos der 80er & 90er', 'fps': 30, 'width': 2560, 'height': 1440, 'music': plan.get('music'), 'segments': []}
bc = ep / 'build_config.json'
if bc.exists():
    try:
        lang = json.loads(bc.read_text()).get('language')
        if lang:
            here = Path(__file__).resolve()
            for anc in here.parents:
                for cand in (anc, anc / 'builder'):
                    if (cand / 'languages.py').exists():
                        sys.path.insert(0, str(cand)); break
                else:
                    continue
                break
            from languages import SUPPORTED_LANGUAGES
            out['rankLabel'] = SUPPORTED_LANGUAGES[lang]['labels']['rank'].upper()
    except Exception:
        pass
vp = ep / 'variety_profile.json'
if vp.exists():
    try:
        vdata = json.loads(vp.read_text())
        if isinstance(vdata.get('remotion'), dict):
            out['variety'] = vdata['remotion']
    except Exception:
        pass
warn = []
for s in sc['segments']:
    sid = s['id']; wj = ep/'audio'/(sid+'.words.json')
    if not wj.exists() or sid not in plan['segments']: continue
    W = json.loads(wj.read_text()); words = W['words']; dur = W['info']['final_secs']
    bysent = {}
    for w in words: bysent.setdefault(w['sent'], []).append(w)
    beats = []
    for b in plan['segments'][sid]:
        b = dict(b); at = b.pop('at')
        if at is None: t = 0.0
        else:
            si, key = at; occ = 1
            if '#' in key: key, occ = key.split('#'); occ = int(occ)
            hits = [w for w in bysent[si] if w['d'].startswith(key)]
            if len(hits) < occ: raise SystemExit(f'anchor not found {sid} {at}')
            t = max(0.0, hits[occ-1]['s'] - 0.06)
        b['t'] = round(t, 3); beats.append(b)
    beats.sort(key=lambda b: b['t'])
    for i, b in enumerate(beats):
        e = beats[i+1]['t'] if i+1 < len(beats) else dur
        if e - b['t'] > 6.0 or e - b['t'] < 1.5: warn.append(f"{sid} beat {i} {b['type']} {e-b['t']:.1f}s")
    subs = []
    sents = sorted(bysent)
    for k, si in enumerate(sents):
        ws = bysent[si]; nxt_s = bysent[sents[k+1]][0]['s'] if k+1 < len(sents) else dur
        chunks = []; cur = []
        for w in ws:
            if cur and (len(cur) >= MAXT or len(' '.join(x['d'] for x in cur+[w])) > MAXC): chunks.append(cur); cur = []
            cur.append(w)
            if w['d'][-1:] in ',:;' and len(cur) >= 3: chunks.append(cur); cur = []
        if cur: chunks.append(cur)
        if len(chunks) > 1 and len(chunks[-1]) == 1: last = chunks.pop(); chunks[-1] += last
        for j, c in enumerate(chunks):
            e = chunks[j+1][0]['s'] if j+1 < len(chunks) else min(nxt_s, c[-1]['e'] + 0.3)
            subs.append({'s': round(c[0]['s'], 3), 'e': round(e, 3), 'toks': [{'d': x['d'], 's': x['s'], 'e': x['e']} for x in c]})
    out['segments'].append({'id': sid, 'audio': f'audio/{sid}.mp3', 'duration': round(dur, 3), 'beats': beats, 'subs': subs})
(ep/'episode.json').write_text(json.dumps(out, ensure_ascii=False, indent=1))
pub = ep/'public'; (pub/'audio').mkdir(parents=True, exist_ok=True)
for s in out['segments']: shutil.copy(ep/s['audio'], pub/s['audio'])
print('segments', [(s['id'], s['duration'], len(s['beats'])) for s in out['segments']], 'total', round(sum(s['duration'] for s in out['segments']), 2))
print('warn', warn)
