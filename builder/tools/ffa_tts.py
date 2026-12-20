"""FFA TTS: Lunean eleven_v3 German narrator, one order per segment, word timings, pause compression.
Usage: python3 ffa_tts.py <episode_dir> [seg_id ...]   (LUNEAN_API_KEY from env, never printed)"""
import sys, os, json, re, time, hashlib, subprocess, wave, difflib, concurrent.futures as cf
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lumean import LumeanClient

LANG_CODE = os.environ.get('FACTORY_TTS_LANGUAGE') or 'de'
TEMPLATE_NAME = os.environ.get('FACTORY_TTS_TEMPLATE') or ('FFA DE Torben Doku v3' if LANG_CODE == 'de' else 'Factory %s Doku v3' % LANG_CODE.upper())
VOICE_ID = os.environ.get('FACTORY_TTS_VOICE_ID') or 'KydzL3M9Qp9DgRpYRFf4'   # Torben - Warm, German Nonfiction Narrator (ElevenLabs library)
OWNER = '77ec198ab2676efd20d00c76f99504b61a85da68e450d88996fb8d46cf7b53e9'
BASE_TEMPLATE = 'Для Генчика'
SR = 48000; G_IN, G_SENT, MAXGAP, PAD = 0.16, 0.30, 0.30, 0.05
TOK = re.compile(r'\{([^|}]*)\|([^}]*)\}|(\S+)')

def tokens(sentence):
    out = []
    for m in TOK.finditer(sentence):
        if m.group(3) is not None: out.append((m.group(3), m.group(3)))
        else: out.append((m.group(1), m.group(2)))
    return out

def norm(w): return re.sub(r'[\W_]', '', w.lower())

def get_template(c):
    items = c._request('GET', '/templates')['items']
    t = next((x for x in items if x.get('name') == TEMPLATE_NAME), None)
    if t: return t
    base = next(x for x in items if x.get('name') == BASE_TEMPLATE)
    cfg = json.loads(json.dumps(base['config']))
    ts = cfg['tts_settings']; ts.update(voice_id=VOICE_ID, public_owner_id=OWNER, language_code=LANG_CODE, model_id='eleven_v3')
    ts['voice_settings'] = {'speed': 1, 'stability': 0.5}
    cfg['pause_settings']['default_duration'] = 0.6
    return c._request('POST', '/templates', json={'service_key': 'elevenlabs', 'name': TEMPLATE_NAME, 'config': cfg})

def order(c, tid, text, wd, name):
    h = hashlib.sha1(text.encode()).hexdigest()[:16]
    meta_p = wd / 'tts_meta.json'
    if meta_p.exists():
        m = json.loads(meta_p.read_text())
        if m.get('hash') == h and (wd / 'vo_raw.mp3').exists(): return m
    o = c.create_order(template_id=tid, input_text=text, name=name)
    t0 = time.time()
    while True:
        last = c.get_order(o['id']); st = last.get('status')
        if st in ('completed', 'result_delivered'): break
        if st in ('failed', 'compensated', 'cancelled'): raise SystemExit(f'order {o["id"]} {st}')
        if time.time() - t0 > 1800: raise SystemExit('timeout')
        time.sleep(6)
    (wd / 'tts_order.json').write_text(json.dumps(last, ensure_ascii=False, indent=1))
    res = last.get('result') or {}
    c.download_file(res['files'][0], wd / 'vo_raw.mp3')
    svc = [f for f in res.get('service_files') or [] if f.endswith('result.json')]
    if svc: c.download_file(svc[0], wd / 'svc_result.json')
    m = dict(hash=h, order_id=o['id'], template_id=tid, voice=VOICE_ID, model='eleven_v3', secs=round(time.time() - t0))
    meta_p.write_text(json.dumps(m)); return m

def tts_words(wd):
    r = json.loads((wd / 'svc_result.json').read_text()) if (wd / 'svc_result.json').exists() else {}
    w = r.get('words') or []; src = 'lunean.words'
    if not w and r.get('alignment'):
        A = r['alignment']; cur = None
        for ch, a, b in zip(A['characters'], A['character_start_times_seconds'], A['character_end_times_seconds']):
            if ch.isspace():
                if cur: w.append(cur); cur = None
            elif cur is None: cur = {'word': ch, 'start': a, 'end': b}
            else: cur['word'] += ch; cur['end'] = b
        if cur: w.append(cur)
        src = 'lunean.alignment'
    if not w:
        import httpx
        with open(wd / 'vo_raw.mp3', 'rb') as f:
            rr = httpx.post('https://api.openai.com/v1/audio/transcriptions', headers={'Authorization': 'Bearer ' + os.environ['OPENAI_API_KEY']},
                data={'model': 'whisper-1', 'response_format': 'verbose_json', 'timestamp_granularities[]': 'word', 'language': 'de'},
                files={'file': ('a.mp3', f, 'audio/mpeg')}, timeout=600)
        rr.raise_for_status(); w = [{'word': x['word'], 'start': x['start'], 'end': x['end']} for x in rr.json().get('words', [])]
        src = 'whisper-1'
    return w, src

def align(sw, tw):
    a = [norm(x) for x in sw]; b = [norm(x['word']) for x in tw]
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False); m = [None] * len(a); ex = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            for k in range(i2 - i1): m[i1 + k] = (tw[j1 + k]['start'], tw[j1 + k]['end']); ex += 1
        elif tag == 'replace':
            n = i2 - i1; T0 = tw[j1]['start']; T1 = tw[j2 - 1]['end']
            for k in range(n): m[i1 + k] = (T0 + (T1 - T0) * k / n, T0 + (T1 - T0) * (k + 1) / n)
    for i in range(len(m)):
        if m[i] is None:
            p = next((m[j] for j in range(i - 1, -1, -1) if m[j]), (0, 0))
            q = next((m[j] for j in range(i + 1, len(m)) if m[j]), (p[1] + 0.3, p[1] + 0.3))
            m[i] = (p[1], max(p[1] + 0.05, q[0]))
    return m, ex / max(1, len(a))

def compress(wd, sw, sent_first, tempo):
    """Energy-based pause compression: every silence > 0.22 s is shortened (sentence break 0.30 s, inside 0.14 s); word times are remapped."""
    tw, src = tts_words(wd); times, ratio = align(sw, tw)
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(wd / 'vo_raw.mp3'), '-ac', '1', '-ar', str(SR), '-f', 's16le', '-'], capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32); total = len(x) / SR
    win = int(0.01 * SR); n = len(x) // win
    db = 20 * np.log10(np.sqrt((x[:n * win].reshape(n, win) / 32768.0) ** 2).mean(1) + 1e-9)
    sil = db < -42; runs = []; st = None
    for i, v in enumerate(sil):
        if v and st is None: st = i
        if not v and st is not None: runs.append((st * 0.01, i * 0.01)); st = None
    if st is not None: runs.append((st * 0.01, n * 0.01))
    sent_starts = [times[j][0] for j in sorted(sent_first) if j > 0]
    cuts = []   # (a, b) removed intervals in raw time
    for a, b in runs:
        if b - a < 0.22: continue
        if a < 0.05 or b > total - 0.05:
            keep = 0.0
        else:
            keep = 0.30 if any(a - 0.4 <= s0 <= b + 0.4 for s0 in sent_starts) else 0.14
        m = (a + b) / 2; ka, kb = m - keep / 2, m + keep / 2
        if a < 0.05: cuts.append((0, b - 0.02)); continue
        if b > total - 0.05: cuts.append((a + 0.08, total)); continue
        cuts.append((a + 0.02, ka)); cuts.append((kb, b - 0.02))
    cuts = [(a, b) for a, b in cuts if b - a > 0.005]
    def mp(t):
        r = t
        for a, b in cuts:
            if t >= b: r -= (b - a)
            elif t > a: r -= (t - a)
        return r
    keep_mask = np.ones(len(x), dtype=bool)
    for a, b in cuts: keep_mask[int(a * SR):int(b * SR)] = False
    # tiny fades at each splice
    y = x[keep_mask].copy()
    newt = [(mp(s), mp(e)) for s, e in times]
    lead = np.zeros(int(0.25 * SR), dtype=np.float32); tail = np.zeros(int(0.45 * SR), dtype=np.float32)
    y = np.concatenate([lead, y, tail]).clip(-32768, 32767).astype(np.int16)
    with wave.open(str(wd / 'vo_compact.wav'), 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR); f.writeframes(y.tobytes())
    return times, newt, ratio, src, total, len(y) / SR

def main():
    ep = Path(sys.argv[1]); only = sys.argv[2:]
    sc = json.loads((ep / 'script_de.json').read_text())
    tempo_cfg = json.loads((ep / 'tts_tempo.json').read_text()) if (ep / 'tts_tempo.json').exists() else {}
    c = LumeanClient(); t = get_template(c); tid = t['id']
    print('template', t['name'], tid, flush=True)
    segs = [s for s in sc['segments'] if not only or s['id'] in only]
    def do(s):
        wd = ep / 'tts' / s['id']; wd.mkdir(parents=True, exist_ok=True)
        text = '\n\n'.join(' '.join(v for d, v in tokens(sent)) for sent in s['text'])
        return s['id'], order(c, tid, text, wd, 'FFA ' + s['id'])
    workers = max(1, int(os.environ.get('TTS_WORKERS', '2')))
    with cf.ThreadPoolExecutor(workers) as ex:
        for sid, m in ex.map(do, segs): print('tts', sid, 'order', m['order_id'], 'secs', m.get('secs'), flush=True)
    for s in segs:
        wd = ep / 'tts' / s['id']
        sw = []; sent_first = set(); tokmap = []   # tokmap: (sentence_idx, display, [voice word idx])
        for si, sent in enumerate(s['text']):
            for ti, (d, v) in enumerate(tokens(sent)):
                idx = []
                for vw in v.split():
                    if ti == 0 and not idx: sent_first.add(len(sw))
                    idx.append(len(sw)); sw.append(vw)
                tokmap.append((si, d, idx))
        times, newt, ratio, src, raw_s, comp_s = compress(wd, sw, sent_first, 1.0)
        tempo = float(tempo_cfg.get(s['id'], tempo_cfg.get('default', 1.0)))
        out_mp3 = ep / 'audio' / (s['id'] + '.mp3'); out_wav = wd / 'vo.wav'
        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        af = f'atempo={tempo:.4f},' if abs(tempo - 1) > 1e-3 else ''
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(wd / 'vo_compact.wav'), '-af', af + 'aresample=48000', '-ac', '2', str(out_wav)], check=True)
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(out_wav), '-c:a', 'libmp3lame', '-b:a', '192k', str(out_mp3)], check=True)
        dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(out_wav)], capture_output=True, text=True).stdout)
        L = 0.25
        words = []
        for si, d, idx in tokmap:
            st = (L + newt[idx[0]][0]) / tempo; en = (L + newt[idx[-1]][1]) / tempo
            words.append({'d': d, 's': round(st, 3), 'e': round(en, 3), 'sent': si})
        sents = []
        for si in range(len(s['text'])):
            ws = [w for w in words if w['sent'] == si]
            sents.append({'s': ws[0]['s'], 'e': ws[-1]['e'], 'text': ' '.join(w['d'] for w in ws)})
        info = dict(timing_source=src, align_exact=round(ratio, 3), raw_secs=round(raw_s, 2), compact_secs=round(comp_s, 2), tempo=tempo, final_secs=round(dur, 3),
                    wpm=round(len(sw) / (dur / 60), 1), voice_words=len(sw))
        (ep / 'audio' / (s['id'] + '.words.json')).write_text(json.dumps({'info': info, 'words': words, 'sentences': sents}, ensure_ascii=False, indent=1))
        print(s['id'], json.dumps(info), flush=True)

if __name__ == '__main__': main()
