#!/usr/bin/env python3
"""
qwen_ep_builder.py – Qwen-driven episode builder for Blech & Asphalt (FFA Auto-Nostalgie).

Uses the dedicated key $RADAR_QWEN_API_KEY (never printed) on the DashScope international
OpenAI-compatible endpoint. Text: qwen-plus / qwen-max. Vision (photo check): qwen3-vl-plus.

Stages (each caches its output in <ep_dir>, re-running skips finished work):
  research   Qwen picks topic + 10 cars (no overlap with earlier episodes) and collects facts -> research.json
  script     Qwen writes German narration in ep02/ep03 style -> script_de.json ({Anzeige|gesprochen} syntax)
  images     Wikimedia Commons search, metadata filter (JPEG, >=1200px, landscape, CC/PD), then Qwen-VL
             checks every candidate (correct model/body, exterior, no watermark) -> picks -> img/, credits
  tts        Lunean "FFA DE Torben Doku v3" (eleven_v3) via tools/ffa_tts.py (cached per text hash)
  beats      visual beat plan anchored on spoken words -> beats_plan.json
  build      build_episode.py -> episode.json
  render     remotion bundle + checkpointed per-segment chunk render (ffa_auto_nostalgie/remotion only)
  master     concat + 2-pass loudnorm -14 LUFS, CRF tuned so file < 480 MB -> epNN_full_1440p.mp4
  thumb      thumbnail_epNN.png 1280x720 in channel style
  meta       metadata_epNN.json with chapters from the real timeline + attributions
  qa         ffprobe, decode errors, black/freeze detection, loudness, size, contact sheets
  all        everything in order

Usage: python3 builder/qwen_ep_builder.py <stage|all> --channel blech_asphalt [--language de] --ep 7 [--topic "..."]
       python3 builder/qwen_ep_builder.py --channel business_en --language es --dry-run
"""
import os, sys, json, re, time, base64, hashlib, subprocess, shutil, argparse, urllib.request, urllib.parse, math
from pathlib import Path

BUILDER = Path(__file__).resolve().parent
REPO = Path(os.environ.get('GITHUB_WORKSPACE') or BUILDER.parent).resolve()
sys.path.insert(0, str(BUILDER))
from languages import SUPPORTED_LANGUAGES, get_language
CHANNEL = {}      # filled in main from channels/<id>.json
LANG = 'de'       # active output language
ROOT = REPO / 'episodes' / 'blech_asphalt'   # per-channel episode workspace (set in main)
REMOTION = REPO / 'remotion'
TOOLS = BUILDER / 'tools'

def L(k):
    return SUPPORTED_LANGUAGES[LANG]['labels'][k]

def lang_directive():
    """Appended to every system prompt: output language + TTS rules (German prompts are the reference)."""
    li = SUPPORTED_LANGUAGES[LANG]
    return (f' WICHTIG: Alle Texte für Zuschauer (Titel, Kapitel, Sprechertext, Metadaten, Tags) ausschließlich in {li["name_en"]} ({li["name"]}) schreiben. '
            f'TTS-Regeln: {li["tts_rules"]}') if LANG != 'de' else ''
BASE_URL = 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1'
UA = {'User-Agent': 'BlechUndAsphaltResearch/1.0 (contact via commons)'}
FENCE = chr(96) * 3

def key():
    k = os.environ.get('RADAR_QWEN_API_KEY', '').strip()
    if not k: raise SystemExit('RADAR_QWEN_API_KEY not set')
    return k

def qwen(messages, model='qwen-plus', json_mode=True, temperature=0.6, retries=4, max_tokens=None):
    import httpx
    body = {'model': model, 'messages': messages, 'temperature': temperature}
    if json_mode: body['response_format'] = {'type': 'json_object'}
    if max_tokens: body['max_tokens'] = max_tokens
    last = None
    for i in range(retries):
        try:
            r = httpx.post(BASE_URL + '/chat/completions', headers={'Authorization': 'Bearer ' + key()}, json=body, timeout=600)
            if r.status_code == 400 and json_mode and 'response_format' in r.text:
                body.pop('response_format'); continue
            r.raise_for_status()
            txt = r.json()['choices'][0]['message']['content']
            if isinstance(txt, list): txt = ''.join(p.get('text', '') for p in txt)
            if not json_mode: return txt
            t = txt.strip()
            if t.startswith(FENCE):
                t = t[len(FENCE):]
                if t.startswith('json'): t = t[4:]
                t = t[:t.rfind(FENCE)].strip() if FENCE in t else t.strip()
            try: return json.loads(t)
            except Exception:
                a, b = t.find('{'), t.rfind('}')
                return json.loads(t[a:b+1])
        except Exception as e:
            last = e; time.sleep(4 * (i + 1))
    raise SystemExit(f'Qwen call failed: {type(last).__name__}: {str(last)[:300]}')

def jload(p, default=None):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else default

def jdump(p, obj):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=1))

def sh(cmd, **kw):
    return subprocess.run(cmd, shell=isinstance(cmd, str), check=kw.pop('check', True), **kw)

def prev_episodes():
    st = {'episodes': CHANNEL.get('episodes', [])}
    out = []
    for e in st['episodes']:
        cars = list(e.get('items', []))
        for d in ROOT.glob('ep%02d_*' % e['ep']):
            bp = jload(d / 'beats_plan.json', {})
            for seg in bp.get('segments', {}).values():
                for b in seg:
                    if b.get('type') == 'rank': cars.append(b['name'])
        out.append({'ep': e['ep'], 'title': e['title'], 'cars': cars})
    return out

# ---------------------------------------------------------------- 1 research
def stage_research(ep, cfg):
    out = ep / 'research.json'
    if out.exists(): print('research cached'); return
    prev = prev_episodes()
    topic_hint = cfg.get('topic') or 'Wähle ein frisches Top-10-Thema (z. B. Kult-Cabrios, Kult-Kleinwagen, Kult-Geländewagen der 80er & 90er)'
    sysmsg = ('Du bist Redakteur eines deutschen YouTube-Kanals über Auto-Nostalgie der 80er und 90er ("Blech & Asphalt"). '
              'Du kennst echte technische Daten, Bauzeiten, Stückzahlen und aktuelle Marktwerte (Dezember 2026) von Youngtimern. '
              'Antworte ausschließlich als JSON.')
    user = f"""Bisherige Folgen (Thema und Autos NICHT wiederholen, keine starken Überschneidungen):
{json.dumps(prev, ensure_ascii=False, indent=1)}

Aufgabe: Plane Folge {cfg['ep']}. Thema: {topic_hint}
Wähle 10 passende Kult-Autos, Reihenfolge Platz 10 -> Platz 1 (Platz 1 = bekanntestes/begehrtestes Modell, gut als Rätsel im Intro).
Titel im Stil der bisherigen Folgen: "10 Kult-… der 80er & 90er, …" (max. 80 Zeichen, neugierig machend, ohne Clickbait-Lügen).

Gib JSON:
{{
 "topic": "...", "title": "...", "category_word": "z. B. Geländewagen", "plural": "z. B. Geländewagen",
 "cars": [{{
   "rank": 10, "name": "vollständiger Name", "short": "kurzer Name für Einblendungen", "prefix": "2 Buchstaben Kürzel",
   "years": "1980 – 1990", "from": 1980, "to": 1990,
   "commons_queries": ["Suchbegriffe für Wikimedia Commons"], "commons_categories": ["Kategorienamen ohne 'Category:'"],
   "title_regex": "Regex, der Dateinamen dieses Modells trifft", "exclude_regex": "Regex für falsche Modelle/Generationen/Karosserien",
   "vl_description": "genaue Beschreibung, wie das Modell aussieht und woran man es erkennt (Generation, Karosserieform)",
   "chapter": "Platz 10: Name",
   "facts": {{"bauzeit": "...", "motoren_leistung": "...", "besonderheiten": ["..."], "stueckzahl": "...", "geschichte": ["..."], "marktwert_dez_2026_eur": "...", "marktwert_hinweis": "Zustand"}},
   "confidence_notes": "wo Zahlen unsicher sind"
 }}],
 "intro_hook_idee": "...", "platz1_raetsel": "Hinweis auf Platz 1 ohne den Namen zu nennen"
}}"""
    lst = qwen([{'role': 'system', 'content': sysmsg + lang_directive()}, {'role': 'user', 'content': f"""Bisherige Folgen (Thema und Autos NICHT wiederholen, keine starken Überschneidungen):
{json.dumps(prev, ensure_ascii=False)}

Plane Folge {cfg['ep']}. Thema: {topic_hint}
Wähle genau 10 passende Kult-Autos, sortiert von Platz 10 bis Platz 1 (Platz 1 = bekanntestes/begehrtestes Modell).
Titel im Stil: "10 Kult-… der 80er & 90er, …" (max. 80 Zeichen).
JSON: {{"topic": "...", "title": "...", "category_word": "...", "plural": "...", "cars": [{{"rank": 10, "name": "..."}}, ... genau 10 ...], "platz1_raetsel": "Hinweis auf Platz 1 ohne Namen"}}"""}], model='qwen-max', temperature=0.5)
    cars = [c for c in lst.get('cars', []) if isinstance(c, dict)]
    assert len(cars) == 10, f'car list has {len(cars)} entries'
    res = {k: v for k, v in lst.items() if k != 'cars'}; res['cars'] = []
    for c in sorted(cars, key=lambda c: -int(c['rank'])):
        d = qwen([{'role': 'system', 'content': sysmsg + lang_directive()}, {'role': 'user', 'content': f"""Folge {cfg['ep']}: "{res.get('title')}". Auto auf Platz {c['rank']}: {c['name']}.
Frühere Folgen (Überschneidungen vermeiden): {json.dumps([p['cars'] for p in prev], ensure_ascii=False)}

Liefere geprüfte Fakten und Suchparameter für Wikimedia Commons. JSON (ein Objekt, alle Felder ausgefüllt):
{{"rank": {c['rank']}, "name": "vollständiger Name", "short": "kurzer Name für Einblendungen", "prefix": "2 Kleinbuchstaben Kürzel",
 "years": "1980 – 1990", "from": 1980, "to": 1990,
 "commons_queries": ["3-5 englische Suchbegriffe"], "commons_categories": ["Commons-Kategorien ohne 'Category:'"],
 "title_regex": "Regex für Dateinamen dieses Modells", "exclude_regex": "Regex für falsche Generationen/Modelle (oder leer)",
 "vl_description": "Aussehen und Erkennungsmerkmale dieser Generation", "chapter": "Platz {c['rank']}: Name",
 "facts": {{"bauzeit": "...", "motoren_leistung": "...", "besonderheiten": ["..."], "stueckzahl": "...", "geschichte": ["..."], "marktwert_dez_2026_eur": "z. B. 8.000 bis 12.000", "marktwert_hinweis": "Zustand"}},
 "confidence_notes": "wo Zahlen unsicher sind"}}"""}], model='qwen-max', temperature=0.3)
        if isinstance(d.get('cars'), list) and d['cars'] and isinstance(d['cars'][0], dict): d = d['cars'][0]
        d['rank'] = int(c['rank'])
        if not isinstance(d.get('facts'), dict): d['facts'] = {'bauzeit': str(d.get('facts', ''))}
        for k in ('commons_queries', 'commons_categories'):
            if isinstance(d.get(k), str): d[k] = [d[k]]
        res['cars'].append(d)
        print('  facts', d['rank'], d.get('name'), flush=True)
    prefs = set()
    for i, c in enumerate(res['cars']):
        p = re.sub(r'[^a-z]', '', str(c.get('prefix', '')).lower())[:2] or 'c%d' % i
        while p in prefs: p += 'x'
        prefs.add(p); c['prefix'] = p
    chk = qwen([{'role': 'system', 'content': sysmsg + lang_directive()}, {'role': 'user', 'content':
        f'Thema dieser Folge: "{res.get("title")}" (Kategorie: {res.get("category_word")}).\n'
        'Prüfe kritisch ZWEI Dinge:\n'
        '1) Passt JEDES der 10 Autos wirklich zum Thema und zur Karosserieform (z. B. bei Cabrios KEIN Coupé wie Mazda MX-3, bei Kombis KEINE Limousine)? '
        'Liste jedes unpassende Auto unter "wrong_topic" mit Grund und einem passenden Ersatzmodell auf.\n'
        '2) Prüfe Bauzeiten, Stückzahlen, Motoren und Marktwerte (Stand Dez. 2026) auf Fehler.\n'
        'Gib NUR JSON zurück: {"wrong_topic": [{"rank": 9, "name": "...", "reason": "...", "replacement": "..."}], '
        '"corrections": [{"rank": 10, "field": "facts.stueckzahl", "corrected_value": "...", "reason": "..."}]}\n\n' + json.dumps(res['cars'], ensure_ascii=False)}], model='qwen-max', temperature=0.2)
    res['corrections'] = chk.get('corrections', []) if isinstance(chk, dict) else chk
    res['wrong_topic'] = chk.get('wrong_topic', []) if isinstance(chk, dict) else []
    res['cars'].sort(key=lambda c: -int(c['rank']))
    jdump(out, res)
    if res['wrong_topic']:
        raise SystemExit('RESEARCH GATE FAILED (unpassende Modelle für das Thema): ' + json.dumps(res['wrong_topic'], ensure_ascii=False))
    print('research:', res.get('title'))
    for c in res['cars']:
        f = c.get('facts'); f = f if isinstance(f, dict) else {}
        print(' ', c['rank'], c['name'], c.get('years'), '|', f.get('marktwert_dez_2026_eur'))

# ---------------------------------------------------------------- 2 script
STYLE_RULES = """Regeln (wie in Folge 2 und 3):
- 12 Segmente: seg_00_intro, seg_01_platz10 … seg_10_platz1, seg_11_outro. Jedes Segment = Liste von Sätzen (Feld "text").
- Intro (~100 Wörter): atmosphärischer Einstieg mit Alltagsszene, Ankündigung des Countdowns von Platz zehn bis Platz eins, "Mit echten Zahlen: Bauzeit, …, Stückzahlen, und was sie heute kosten.", Rätsel auf Platz eins OHNE Namen, "Welcher das ist, verrate ich ganz am Ende."
- Jedes Auto-Segment (~125–140 Wörter, 9–11 Sätze): beginnt mit "Platz {10:|zehn:} der/das …", dann Geschichte, Technik, Besonderheiten, Stückzahlen, Ende der Bauzeit, heutiger Marktwert in Euro.
- Outro (~75 Wörter): Zusammenfassung, Frage an die Zuschauer, Bitte um Kommentare, Abo-Bitte, "Bis zum nächsten Mal, hier auf Blech und Asphalt."
- Ton: ruhiger Doku-Erzähler, lebendig und sachlich, kein Hype, keine Floskeln wie "Tauche ein", "unglaublich", "Legendär!". Kurze Sätze, gesprochene Sprache.
- Zahlen, Jahreszahlen, Abkürzungen, Modellbezeichnungen mit Ziffern werden als {Anzeige|gesprochen} geschrieben, z. B. {1985|neunzehnhundertfünfundachtzig}, {80er|Achtziger}, {2,3|zwei Komma drei}, {5.500 bis 7.500 Euro.|fünfeinhalb- bis siebeneinhalbtausend Euro.}, {115 PS.|hundertfünfzehn Pferdestärken.}, {B2|Be zwei}. Im gesprochenen Teil NIE Ziffern.
- Gesamtlänge ca. 1400–1500 Wörter (ergibt ca. 9,5–10,5 Minuten).
- Nur belegte Fakten aus der Recherche; bei unsicheren Zahlen vorsichtig formulieren ("rund", "etwa")."""

def stage_script(ep, cfg):
    out = ep / 'script_de.json'
    if out.exists(): print('script cached'); return
    R = jload(ep / 'research.json')
    ex = jload(BUILDER / 'style_examples' / CHANNEL.get('style_example', 'blech_asphalt/script_de.json'))['segments']
    example = {s['id']: s['text'] for s in ex if s['id'] in ('seg_00_intro', 'seg_01_platz10', 'seg_11_outro')}
    res = qwen([{'role': 'system', 'content': 'Du schreibst deutsche Doku-Sprechertexte für YouTube. Antworte nur als JSON.' + lang_directive()},
                {'role': 'user', 'content': f"""Schreibe den Sprechertext für Folge {cfg['ep']} "{R['title']}".
{STYLE_RULES}

Beispiel aus Folge 3 (Stil exakt übernehmen, Inhalt neu):
{json.dumps(example, ensure_ascii=False, indent=1)}

Recherche:
{json.dumps(R, ensure_ascii=False)}

Ausgabe-JSON: {{"lang": "de", "segments": [{{"id": "seg_00_intro", "kind": "intro", "text": ["satz", ...]}}, ...]}}"""}],
               model='qwen-max', temperature=0.7, max_tokens=8192)
    res = script_fix(res)
    jdump(out, res)
    n = sum(len(' '.join(s['text']).split()) for s in res['segments'])
    print('script segments', len(res['segments']), 'words', n)

def script_fix(res):
    ids = ['seg_00_intro'] + ['seg_%02d_platz%d' % (i, 11 - i) for i in range(1, 11)] + ['seg_11_outro']
    segs = res['segments']
    assert len(segs) == 12, f'expected 12 segments, got {len(segs)}'
    for s, i in zip(segs, ids):
        s['id'] = i; s.setdefault('kind', 'intro' if 'intro' in i else 'outro' if 'outro' in i else 'car')
        if isinstance(s['text'], str): s['text'] = re.split(r'(?<=[.!?])\s+', s['text'])
    return res

# ---------------------------------------------------------------- 3 images
OKL = re.compile(r'^(CC BY(-SA)? [1-4]\.0.*|CC0|Public domain|PDM.*)$', re.I)

def api_get(params):
    u = 'https://commons.wikimedia.org/w/api.php?' + urllib.parse.urlencode(params)
    for k in range(5):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60))
        except Exception: time.sleep(4 * (k + 1))
    return {}

def clean(s): return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', s or '')).strip()

def add_pages(F, car, pages, rx, ex):
    have = {c['title'] for c in F}; n = 0
    for p in pages:
        ii = (p.get('imageinfo') or [None])[0]
        if not ii or p['title'] in have: continue
        if not rx.search(p['title']) or (ex and ex.search(p['title'])): continue
        em = ii.get('extmetadata', {}); lic = em.get('LicenseShortName', {}).get('value', '').strip()
        if 'jpeg' not in ii.get('mime', '') or ii['width'] < 1200: continue
        ar = ii['width'] / max(1, ii['height'])
        if not (1.25 <= ar <= 2.0) or not OKL.match(lic): continue
        F.append(dict(car=car, title=p['title'], w=ii['width'], h=ii['height'], lic=lic, author=clean(em.get('Artist', {}).get('value', '')),
                      url=ii['url'], thumb=ii.get('thumburl') or ii['url'], page=ii['descriptionurl'],
                      desc=clean(em.get('ImageDescription', {}).get('value', ''))[:300]))
        have.add(p['title']); n += 1
    return n

def commons_search(F, car, rx, ex, queries):
    n = 0
    for q in queries:
        js = api_get(dict(action='query', format='json', generator='search', gsrnamespace=6, gsrlimit=50, gsrsearch=q,
                          prop='imageinfo', iiprop='url|size|extmetadata|mime', iiurlwidth=640))
        n += add_pages(F, car, (js.get('query') or {}).get('pages', {}).values(), rx, ex); time.sleep(0.7)
    return n

def commons_cat(F, car, rx, ex, cats):
    n = 0
    for cat in cats:
        files, subs, cont = [], [], {}
        for _ in range(3):
            js = api_get(dict(action='query', format='json', list='categorymembers', cmtitle='Category:' + cat, cmlimit=500, cmtype='file|subcat', **cont))
            for m in (js.get('query') or {}).get('categorymembers', []):
                (subs if m['title'].startswith('Category:') else files).append(m['title'])
            if 'continue' in js: cont = js['continue']
            else: break
        for s in subs[:30]:
            js = api_get(dict(action='query', format='json', list='categorymembers', cmtitle=s, cmlimit=500, cmtype='file'))
            files += [m['title'] for m in (js.get('query') or {}).get('categorymembers', [])]
        for i in range(0, len(files), 40):
            js = api_get(dict(action='query', format='json', titles='|'.join(files[i:i+40]), prop='imageinfo', iiprop='url|size|extmetadata|mime', iiurlwidth=640))
            n += add_pages(F, car, (js.get('query') or {}).get('pages', {}).values(), rx, ex); time.sleep(0.4)
    return n

def dl(url, dst):
    for k in range(4):
        try:
            data = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90).read()
            Path(dst).write_bytes(data); return True
        except Exception: time.sleep(3 * (k + 1))
    return False

def vl_check(car, items):
    content = [{'type': 'text', 'text':
        f"Du prüfst Fotos für ein YouTube-Video über: {car['name']} ({car.get('years','')}). Erkennungsmerkmale: {car.get('vl_description','')}\n"
        "Für jedes Bild (in Reihenfolge, nummeriert ab 0) beurteile: correct_model (genau dieses Modell/diese Generation, keine anderen Generationen), "
        "body_ok (richtige Karosserieform, z. B. Cabrio/Kombi/Geländewagen falls im Namen), exterior (Außenansicht, das ganze Auto gut sichtbar, kein reiner Innenraum/Detail/Motor), "
        "watermark (Wasserzeichen, eingeblendeter Text, Zeitstempel, Rahmen), quality (1-5: Schärfe, Belichtung, Bildwirkung), "
        "is_photo (echtes Foto, keine Zeichnung/Modellauto/Spielzeug). Antworte nur JSON: {\"items\":[{\"i\":0,\"correct_model\":true,\"body_ok\":true,\"exterior\":true,\"watermark\":false,\"is_photo\":true,\"quality\":4,\"note\":\"\"}]}"}]
    for idx, p in items:
        content.append({'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(Path(p).read_bytes()).decode()}})
    try:
        r = qwen([{'role': 'user', 'content': content}], model='qwen3-vl-plus', temperature=0.1)
        return {int(x['i']): x for x in r.get('items', [])}
    except SystemExit as e:
        print('VL error', e); return {}

def stage_images(ep, cfg, per_car=9):
    from PIL import Image, ImageStat, ImageFilter
    R = jload(ep / 'research.json'); C = ep / 'work/commons'
    Ff = C / 'candidates.json'; F = jload(Ff, [])
    done = jload(C / 'searched.json', [])
    for car in R['cars']:
        if car['prefix'] in done: continue
        rx = re.compile(car['title_regex'], re.I); ex = re.compile(car['exclude_regex'], re.I) if car.get('exclude_regex') else None
        a = commons_search(F, car['prefix'], rx, ex, car.get('commons_queries', []))
        b = commons_cat(F, car['prefix'], rx, ex, car.get('commons_categories', []))
        tot = sum(1 for c in F if c['car'] == car['prefix'])
        if tot < 12:
            # Auto-broaden search with cleaned model name and relaxed regex before giving up
            clean_name = re.sub(r'\([^)]*\)', '', car['name']).strip()
            toks = [t for t in re.split(r'[\s/-]+', clean_name) if len(t) >= 2]
            loose_rx = re.compile('.*'.join(re.escape(t) for t in toks[:2]), re.I) if len(toks) >= 2 else rx
            extra_q = list(dict.fromkeys([clean_name, car['name'], ' '.join(toks[:3])]))
            c_add = commons_search(F, car['prefix'], loose_rx, ex, extra_q)
            tot = sum(1 for c in F if c['car'] == car['prefix'])
            print(car['prefix'], 'auto-broadened +', c_add, 'total', tot, flush=True)
        done.append(car['prefix']); jdump(Ff, F); jdump(C / 'searched.json', done)
        print(car['prefix'], car['name'], 'candidates +', a + b, 'total', tot, flush=True)
    picks = jload(C / 'picks.json', {})
    (C / 'th').mkdir(exist_ok=True)
    for car in R['cars']:
        pre = car['prefix']
        if pre in picks: continue
        cands = [c for c in F if c['car'] == pre][:60]
        batch = []
        for j, c in enumerate(cands):
            tp = C / 'th' / (hashlib.sha1(c['title'].encode()).hexdigest()[:12] + '.jpg')
            if not tp.exists() and not dl(c['thumb'], tp): continue
            try:
                im = Image.open(tp).convert('RGB'); im.thumbnail((512, 512)); im.save(tp, quality=85)
                g = im.convert('L'); sharp = ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0]
            except Exception: continue
            batch.append((j, tp, sharp))
        vl = {}
        for k in range(0, len(batch), 8):
            part = batch[k:k+8]
            res = vl_check(car, [(i, b[1]) for i, b in enumerate(part)])
            for i, b in enumerate(part):
                if i in res: vl[b[0]] = res[i]
        scored = []
        for j, tp, sharp in batch:
            v = vl.get(j, {})
            ok = v.get('correct_model') and v.get('body_ok', True) and v.get('exterior') and not v.get('watermark') and v.get('is_photo', True)
            c = dict(cands[j]); c.update(vl=v, sharp=round(sharp, 1), thumb_path=str(tp), ok=bool(ok))
            c['score'] = (float(v.get('quality', 0) or 0) * 10 + min(sharp, 3000) / 300 + min(c['w'], 4000) / 1000) if ok else -1
            scored.append(c)
        scored.sort(key=lambda c: -c['score'])
        jdump(C / f'scored_{pre}.json', scored)
        picks[pre] = [c for c in scored if c['ok']][:per_car + 3]
        jdump(C / 'picks.json', picks)
        print(pre, 'checked', len(scored), 'ok', sum(c['ok'] for c in scored), flush=True)
    credits = []
    for car in R['cars']:
        pre = car['prefix']
        for k, c in enumerate(picks[pre]):
            iid = f'{pre}_{k:02d}'
            dst = ep / 'img' / f'{iid}.jpg'
            if not dst.exists():
                u = c['url']
                info = api_get(dict(action='query', format='json', titles=c['title'], prop='imageinfo', iiprop='url', iiurlwidth=2560))
                for p in (info.get('query') or {}).get('pages', {}).values():
                    ii = (p.get('imageinfo') or [{}])[0]; u = ii.get('thumburl') or ii.get('url') or u
                if not dl(u, dst): continue
                time.sleep(0.3)
            try:
                im = Image.open(dst).convert('RGB'); im.save(dst, quality=92)
            except Exception: dst.unlink(missing_ok=True); continue
            c['id'] = iid
            credits.append(dict(id=iid, title=c['title'], url=c['url'], license=c['lic'], author=c['author'] or 'unbekannt', page=c['page'], size=[c['w'], c['h']]))
    jdump(C / 'picks.json', picks)
    jdump(ep / 'image_credits.json', credits)
    (ep / 'public/img').mkdir(parents=True, exist_ok=True)
    for f in (ep / 'img').glob('*.jpg'): shutil.copy(f, ep / 'public/img' / f.name)
    print('images', len(credits))
    # Hard gate: every single car must have at least 6 real verified photos
    low = []
    for car in R['cars']:
        pre = car['prefix']
        cnt = len(list((ep / 'img').glob(f'{pre}_*.jpg')))
        if cnt < 6:
            low.append(f"{car['name']} ({pre}): {cnt} photos (min 6)")
    if low:
        raise SystemExit('IMAGE GATE FAILED — zu wenig Fotos vor dem Render: ' + '; '.join(low))

# ---------------------------------------------------------------- 4 beats
def disp_tokens(sentence):
    out = []
    for m in re.finditer(r'\{([^|}]*)\|([^}]*)\}|(\S+)', sentence):
        out.append(m.group(3) if m.group(3) is not None else m.group(1))
    return out

def anchor_key(words_sent, tok):
    """Return an anchor key (prefix) that uniquely identifies tok among words_sent, with occurrence."""
    key = tok
    occ = sum(1 for w in words_sent[:words_sent.index(tok)] if w.startswith(key)) + 1 if tok in words_sent else 1
    return key if occ == 1 else f'{key}#{occ}'

def cut(t, n):
    t = str(t)
    return t if len(t) <= n else t[:n].rsplit(' ', 1)[0].rstrip(',.:') + '…'

def stage_beats(ep, cfg):
    R = jload(ep / 'research.json'); sc = jload(ep / 'script_de.json')
    overrides = jload(ep / 'beats_overrides.json', {})
    cars = {int(c['rank']): c for c in R['cars']}
    seg_car = {}
    ids = [s['id'] for s in sc['segments']]
    imgs = {}
    for c in R['cars']:
        imgs[c['prefix']] = sorted('img/' + p.name for p in (ep / 'img').glob(c['prefix'] + '_*.jpg'))
    allp = [p for c in R['cars'] for p in imgs[c['prefix']]]
    def im(prefix, k):
        L = imgs.get(prefix)
        if not L:
            raise SystemExit(f'BEATS GATE FAILED: no photos for prefix {prefix!r} — refusing to substitute another car')
        return L[k % len(L)]
    def any_im(k):
        order = [c['prefix'] for c in R['cars']]
        p = order[(k * 3) % len(order)]
        return im(p, k // len(order))
    plan = {'music': {'file': 'music_pad.wav', 'db': -26}, 'segments': {}}
    cat = R.get('category_word', 'Autos')
    for si_seg, s in enumerate(sc['segments']):
        sid = s['id']; W = jload(ep / 'audio' / (sid + '.words.json'))
        words = W['words']; dur = W['info']['final_secs']
        bysent = {}
        for w in words: bysent.setdefault(w['sent'], []).append(w)
        sents = s['text']; ns = len(sents)
        beats = []
        def add(at, **b):
            beats.append(dict(at=at, **b))
        # sentence start times
        st = [bysent[i][0]['s'] if i in bysent else 0 for i in range(ns)] + [dur]
        if sid.endswith('intro'):
            mos = [any_im(k) for k in range(6)]
            add(None, type='mosaic', imgs=mos, title='80er & 90er', sub='Die Kult-' + R.get('plural', cat))
            k = 1
            for i in range(1, ns):
                first = bysent[i][0]['d']
                txt = ' '.join(disp_tokens(sents[i]))
                if i == ns - 1 or 'Platz eins' in txt or 'Platz {1' in sents[i] and i >= ns - 2:
                    add([i, first], type='mystery', img=im(R['cars'][-1]['prefix'], 3 if i == ns - 1 else 2), sub=R.get('platz1_raetsel_kurz', 'Wer steht auf Platz 1?'))
                elif 'herunter' in txt or 'Wir zählen' in txt:
                    add([i, first], type='title', img=any_im(7), kicker='Der Countdown', lines=['10 Kult-' + R.get('plural', cat), 'Platz 10 → 1'])
                    if st[i+1] - st[i] > 5.5:
                        mid = bysent[i][len(bysent[i]) // 2]['d']
                        add([i, mid], type='photo', img=any_im(8), dir=-1)
                elif 'Zahlen' in txt:
                    add([i, first], type='photo', img=any_im(9), tags=['Bauzeit', 'Technik', 'Stückzahlen', 'Preis heute'])
                else:
                    b = dict(type='photo', img=any_im(k))
                    if k % 2 == 0: b['dir'] = -1
                    add([i, first], **b); k += 1
                    if st[i+1] - st[i] > 6.0:
                        mid = bysent[i][len(bysent[i]) * 3 // 5]['d']
                        add([i, mid], type='photo', img=any_im(k + 10), cap=None)
        elif sid.endswith('outro'):
            add(None, type='mosaic', imgs=[im(c['prefix'], 1) for c in R['cars'][:6]], title='Top 10', sub='Kult-' + R.get('plural', cat) + ' der 80er & 90er')
            for i in range(1, ns):
                first = bysent[i][0]['d']; txt = ' '.join(disp_tokens(sents[i]))
                if 'Welcher' in txt:
                    add([i, first], type='mosaic', imgs=[im(c['prefix'], 2) for c in R['cars'][4:]], title='Euer ' + cat + '?', sub='Schreibt es in die Kommentare')
                elif 'Abo' in txt:
                    add([i, first], type='title', img=im(R['cars'][-1]['prefix'], 4), kicker='Blech & Asphalt', lines=['Abo da lassen!'])
                elif 'nächsten Mal' in txt:
                    add([i, first], type='photo', img=im(R['cars'][-1]['prefix'], 0), big='Bis bald!', sub='Blech & Asphalt')
                elif 'Manche' in txt:
                    lo = min(R['cars'], key=lambda c: float(re.sub(r'[^\d]', '', str(c['facts'].get('marktwert_dez_2026_eur', '0')).split('bis')[0]) or 0))
                    hi = R['cars'][-1]
                    fv = lambda c: str(c['facts'].get('marktwert_dez_2026_eur', '')).replace(' bis ', '–') + ' €'
                    add([i, first], type='compare', vs='↔', sides=[dict(img=im(lo['prefix'], 0), name='noch günstig', value='ab ' + str(lo['facts'].get('marktwert_dez_2026_eur', '')).split(' bis ')[0] + ' €', sub='z. B. ' + lo['short']),
                                                                   dict(img=im(hi['prefix'], 0), name='gesuchter Klassiker', value='bis ' + str(hi['facts'].get('marktwert_dez_2026_eur', '')).split(' bis ')[-1] + ' €', sub='z. B. ' + hi['short'], win=True)])
                else:
                    add([i, first], type='photo', img=any_im(i + 3))
        else:
            rank = 11 - si_seg
            c = cars[rank]; p = c['prefix']
            add(None, type='rank', img=im(p, 0), rank=rank, name=c['name'] if len(c['name']) <= 34 else c['short'], sub=c['years'])
            k = 1
            used_timeline = used_spec = False
            for i in range(1, ns):
                ws = bysent[i]; first = ws[0]['d']
                txt = ' '.join(disp_tokens(sents[i]))
                last = i == ns - 1
                seglen = st[i+1] - st[i]
                if last and ('Euro' in txt or 'kostet' in txt or 'liegt' in txt):
                    val = str(c['facts'].get('marktwert_dez_2026_eur', '')).replace(' bis ', '–') + ' €'
                    heute = next((w['d'] for w in ws if w['d'].startswith('Heute') or w['d'].startswith('Ein') or w['d'].startswith('Für')), first)
                    add([i, heute], type='photo', img=im(p, k), big=val, sub=c['short'] + ' · guter Zustand', dir=-1); k += 1
                    continue
                if i == 1 and not used_timeline:
                    ys_ = [int(y) for y in re.findall(r'\d{4}', str(c.get('years', '')))]
                    fr = ys_[0] if ys_ else int(c.get('from') or 1980); to = ys_[1] if len(ys_) > 1 else (2016 if c['prefix'] == 'lr' else 1999)
                    marks = [dict(y=fr, label=c['short'][:18])]
                    yrs = [int(y) for y in re.findall(r'\b(19[7-9]\d|20[0-2]\d)\b', ' '.join(t for x in sents for t in disp_tokens(x)))]
                    for y in sorted(set(yrs)):
                        if fr < y < to and len(marks) < 4: marks.append(dict(y=y, label=str(y)))
                    if to > fr: marks.append(dict(y=to, label='Facelift' if str(c.get('years','')).startswith('seit') else ('Ende' if to < 2010 else str(to))))
                    add([i, first], type='timeline', img=im(p, k), title=c['short'] + ' · Bauzeit', **{'from': fr, 'to': to}, marks=marks[:5]); k += 1
                    used_timeline = True
                    if seglen > 6.5:
                        mid = ws[len(ws) // 2]['d']
                        add([i, mid], type='photo', img=im(p, k), dir=-1); k += 1
                    continue
                if not used_spec and i in (3, 4, 5) and ('Motor' in txt or 'Technik' in txt or 'Leiterrahmen' in txt or 'Allrad' in txt or 'Unter' in txt):
                    rows = [dict(k='Bauzeit', v=c['years'])]
                    mot = str(c['facts'].get('motoren_leistung', ''))
                    if mot: rows.append(dict(k='Motoren', v=cut(mot, 30)))
                    for bi, b in enumerate(c['facts'].get('besonderheiten', [])[:3]):
                        rows.append(dict(k='Merkmal' if bi == 0 else ' ', v=cut(b, 30), **({'hl': True} if bi == 0 else {})))
                    add([i, first], type='spec', img=im(p, k), title=c['short'], rows=rows[:5]); k += 1
                    used_spec = True
                    continue
                m = re.search(r'\b(\d[\d\.]*)\s*(Millionen|Exemplare|Stück)', txt)
                if m and ('entstanden' in txt or 'gebaut' in txt or 'Produktion' in txt):
                    num = m.group(1).replace('.', '')
                    try:
                        v = float(m.group(1).replace('.', '').replace(',', '.')) if '.' not in m.group(1) or len(m.group(1).split('.')[-1]) == 3 else float(m.group(1))
                    except Exception: v = None
                    if ',' in m.group(1):
                        v = float(m.group(1).replace(',', '.'))
                        add([i, first], type='counter', img=im(p, k), value=v, dec=1, unit='Mio.', label=c['short'] + ' gebaut'); k += 1; continue
                    if v and v >= 1000:
                        add([i, first], type='counter', img=im(p, k), value=int(v), label=c['short'] + ' gebaut', sub=txt[:40]); k += 1; continue
                b = dict(type='photo', img=im(p, k)); k += 1
                if i % 3 == 0: b['dir'] = -1
                yr = re.search(r'\b(19[7-9]\d|20[01]\d)\b', txt)
                if yr and i % 2 == 1: b['cap'] = c['short'] + ' · ' + yr.group(1)
                elif yr: b['stamp'] = yr.group(1)
                add([i, first], **b)
                if seglen > 6.2:
                    # split long sentence at a word near the middle (prefer after comma)
                    j = len(ws) // 2
                    commas = [jj for jj, w in enumerate(ws) if w['d'].endswith(',') and len(ws) * 0.3 < jj < len(ws) * 0.75]
                    if commas: j = commas[0] + 1
                    if 0 < j < len(ws):
                        tgt = ws[j]['d']
                        occ = sum(1 for w in ws[:j] if w['d'].startswith(tgt)) + 1
                        key = tgt if occ == 1 else f'{tgt}#{occ}'
                        add([i, key], type='photo', img=im(p, k), dir=-1 if 'dir' not in b else None); k += 1
        # split beats longer than ~5.8 s using word timings
        def bt(b):
            if b['at'] is None: return 0.0
            si, key = b['at']; occ = 1
            if '#' in key: key, occ = key.split('#'); occ = int(occ)
            hits = [w for w in bysent[int(si)] if w['d'].startswith(key)]
            return max(0.0, hits[occ - 1]['s'] - 0.06) if len(hits) >= occ else 0.0
        guard = 0
        while guard < 60:
            guard += 1
            timed = sorted([(bt(b), idx) for idx, b in enumerate(beats)], key=lambda x: (x[0], x[1]))
            split_done = False
            for j, (t0, idx) in enumerate(timed):
                t1 = timed[j + 1][0] if j + 1 < len(timed) else dur
                b = beats[idx]
                if t1 - t0 <= 5.9 or b['type'] in ('mystery',): continue
                cand = [w for w in words if t0 + 2.0 <= w['s'] <= t1 - 2.0]
                if not cand: continue
                midt = (t0 + t1) / 2
                w = min(cand, key=lambda w: abs(w['s'] - midt) - (0.8 if w['d'].endswith(',') else 0))
                si = w['sent']; ws = bysent[si]; pos = ws.index(w)
                occ = sum(1 for x in ws[:pos] if x['d'].startswith(w['d'])) + 1
                key = w['d'] if occ == 1 else f"{w['d']}#{occ}"
                pfx = None
                for key2 in ('img',):
                    pfx = b.get(key2)
                if pfx is None:
                    for sd in b.get('sides', []) or []:
                        pfx = sd.get('img')
                if pfx is None and b.get('imgs'): pfx = b['imgs'][0]
                pre = pfx.split('/')[-1].split('_')[0] if pfx else None
                pool = imgs.get(pre) or allp
                nb = dict(at=[si, key], type='photo', img=pool[(len(beats) * 5 + j) % len(pool)])
                if len(beats) % 2: nb['dir'] = -1
                beats.append(nb); split_done = True
                break
            if not split_done: break
        if sid in overrides: beats = overrides[sid]
        # cleanup None values
        beats = [{kk: vv for kk, vv in b.items() if vv is not None or kk == 'at'} for b in beats]
        plan['segments'][sid] = beats
    jdump(ep / 'beats_plan.json', plan)
    print('beats', {k: len(v) for k, v in plan['segments'].items()})

# ---------------------------------------------------------------- 5 tts
def stage_tts(ep, cfg):
    env = dict(os.environ)
    if not env.get('LUNEAN_API_KEY', '').strip(): raise SystemExit('LUNEAN_API_KEY not set')
    env['FACTORY_TTS_LANGUAGE'] = SUPPORTED_LANGUAGES[LANG]['tts_language_code']
    env['FACTORY_TTS_TEMPLATE'] = CHANNEL.get('tts', {}).get('template_name', '')
    env['FACTORY_TTS_VOICE_ID'] = CHANNEL.get('tts', {}).get('voice_id', '')
    r = subprocess.run(['python3', str(TOOLS / 'ffa_tts.py'), str(ep)], env=env, capture_output=True, text=True)
    (ep / 'tts/run.log').write_text(r.stdout + r.stderr)
    print('\n'.join(l for l in (r.stdout + r.stderr).splitlines() if 'final_secs' in l or 'Error' in l or 'error' in l))
    if r.returncode: raise SystemExit('tts failed')

# ---------------------------------------------------------------- 6 build
def stage_build(ep, cfg):
    src = (TOOLS / 'build_episode.py').read_text()
    src = re.sub(r"'title': '[^']*'", "'title': 'Ep%02d – %s'" % (cfg['ep'], jload(ep / 'research.json')['title'].split(',')[0]), src, count=1)
    bp = ep / 'tools/build_episode.py'; bp.write_text(src)
    r = subprocess.run(['python3', str(bp), str(ep)], capture_output=True, text=True)
    print(r.stdout, r.stderr)
    if r.returncode: raise SystemExit('build failed')

def seg_bounds(ep):
    e = jload(ep / 'episode.json'); b = [0]; t = 0.0
    for s in e['segments']:
        t += s['duration']; b.append(round(t * 30))
    return b


# ---------------------------------------------------------------- 6b preflight (hard gate before 50-min render)
def ensure_thumb_and_meta_configs(ep, cfg):
    R = jload(ep / 'research.json')
    tc_path = ep / 'thumbnail_config.json'
    if not tc_path.exists():
        # Pick Platz 1 photo 0 as hero bg and Platz 2 photo 0 as inset
        by_rank = {int(c['rank']): c for c in R['cars']}
        p1 = by_rank[1]['prefix']; p2 = by_rank[2]['prefix']
        bg_files = sorted((ep / 'img').glob(f'{p1}_*.jpg'))
        in_files = sorted((ep / 'img').glob(f'{p2}_*.jpg'))
        if not bg_files or not in_files:
            raise SystemExit('PREFLIGHT FAILED: cannot auto-create thumbnail_config.json (missing Platz 1/2 photos)')
        cat_pl = R.get('plural') or R.get('category_word') or 'AUTOS'
        tc = {
            'bg': 'img/' + bg_files[0].name,
            'bg_focus': [0.5, 0.58],
            'inset': 'img/' + in_files[0].name,
            'inset_focus': [0.5, 0.55],
            'headline': f'KULT-{cat_pl.upper()}!',
            'banner': 'ECHTE KLASSIKER DER 80ER & 90ER',
            'accent': [242, 162, 58]
        }
        jdump(tc_path, tc)
        print('preflight: auto-created thumbnail_config.json', tc['bg'], tc['inset'])
    mt_path = ep / 'metadata_text.json'
    if not mt_path.exists():
        car_names = [c['name'] for c in sorted(R['cars'], key=lambda x: -int(x['rank']))]
        mt = qwen([
            {'role': 'system', 'content': 'Du schreibst YouTube-Metadaten auf Deutsch für den Kanal "Blech & Asphalt". Antworte nur als JSON.' + lang_directive()},
            {'role': 'user', 'content': (
                f'Folge {cfg["ep"]}: "{R["title"]}". Kategorie: {R.get("category_word")}.\n'
                f'Autos (Platz 10 -> Platz 1): {json.dumps(car_names, ensure_ascii=False)}\n'
                f'Platz-1-Rätsel: {R.get("platz1_raetsel", "")}\n\n'
                'Erzeuge JSON mit genau diesen Feldern:\n'
                '{"intro": "2-4 Sätze für den Anfang der YouTube-Beschreibung mit Hinweis auf Platz 1 ohne Namen", '
                '"outro": "1-2 Sätze Frage an die Zuschauer für Kommentare", '
                '"tags": ["genau 20 deutsche YouTube-Tags inkl. aller 10 Autos und 80er/90er/Youngtimer"]}'
            )}
        ], model='qwen-max', temperature=0.4)
        tags = list(dict.fromkeys(mt.get('tags', [])))
        while len(tags) < 20:
            for extra in ['Autos der 80er', 'Autos der 90er', 'Youngtimer', 'Auto Nostalgie', 'Klassiker', 'Blech und Asphalt', 'Oldtimer']:
                if extra not in tags and len(tags) < 20: tags.append(extra)
            break
        mt['tags'] = tags[:20]
        jdump(mt_path, mt)
        print('preflight: auto-created metadata_text.json with', len(mt['tags']), 'tags')

def stage_preflight(ep, cfg):
    R = jload(ep / 'research.json')
    if not R or len(R.get('cars', [])) != 10:
        raise SystemExit('PREFLIGHT FAILED: research.json must have exactly 10 cars')
    if R.get('wrong_topic'):
        raise SystemExit('PREFLIGHT FAILED: unresolved wrong_topic entries in research.json: ' + json.dumps(R['wrong_topic'], ensure_ascii=False))
    # 1. Verify >=6 photos per car in both img/ and public/img/
    for c in R['cars']:
        pre = c['prefix']
        n_img = len(list((ep / 'img').glob(f'{pre}_*.jpg')))
        n_pub = len(list((ep / 'public/img').glob(f'{pre}_*.jpg')))
        if n_img < 6 or n_pub < 6:
            raise SystemExit(f'PREFLIGHT FAILED: {c["name"]} ({pre}) has only {n_img} img / {n_pub} public/img photos (min 6)')
    # 2. Verify episode.json car segments use ONLY their own car's photos
    E = jload(ep / 'episode.json')
    if not E or not E.get('segments'):
        raise SystemExit('PREFLIGHT FAILED: episode.json missing or empty')
    by_rank = {int(c['rank']): c['prefix'] for c in R['cars']}
    segs = list(E['segments'].values()) if isinstance(E['segments'], dict) else E['segments']
    mismatches = []
    for s in segs:
        sid = s.get('id', '')
        m = re.search(r'platz(\d+)$', sid)
        if not m: continue
        rank = int(m.group(1))
        expected = by_rank.get(rank)
        found = set()
        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in ('img', 'image', 'src') and isinstance(v, str) and 'img/' in v:
                        found.add(v.split('/')[-1].split('_')[0])
                    elif k == 'imgs' and isinstance(v, list):
                        for x in v:
                            if isinstance(x, str) and 'img/' in x: found.add(x.split('/')[-1].split('_')[0])
                    else: walk(v)
            elif isinstance(o, list):
                for x in o: walk(x)
        walk(s)
        wrong = found - {expected}
        if not found or wrong:
            mismatches.append(f'{sid}: expected={expected}, found={sorted(found)}')
    if mismatches:
        raise SystemExit('PREFLIGHT FAILED (wrong car photos in segments): ' + '; '.join(mismatches))
    # 3. Ensure thumbnail_config.json and metadata_text.json exist and are valid before rendering
    ensure_thumb_and_meta_configs(ep, cfg)
    T = jload(ep / 'thumbnail_config.json')
    M = jload(ep / 'metadata_text.json')
    if not T or not (ep / T.get('bg', '')).exists() or not (ep / T.get('inset', '')).exists():
        raise SystemExit('PREFLIGHT FAILED: thumbnail_config.json invalid or referenced images missing')
    if not M or not M.get('intro') or not M.get('outro') or len(M.get('tags', [])) != 20:
        raise SystemExit('PREFLIGHT FAILED: metadata_text.json invalid (needs intro, outro, 20 tags)')
    print('PREFLIGHT PASSED: 10/10 cars verified, >=6 photos each, 0 cross-car mismatches, thumb & meta configs ready')

# ---------------------------------------------------------------- 7 render
def stage_render(ep, cfg):
    C = ep / 'work/chunks'; C.mkdir(parents=True, exist_ok=True)
    jdump(C / 'bounds.json', seg_bounds(ep))
    subprocess.run(['npx', 'remotion', 'bundle', 'src/index.jsx', '--public-dir', str(ep / 'public'), '--out-dir', str(ep / 'work/bundle')],
                   cwd=REMOTION, check=True, stdout=open(ep / 'work/bundle.log', 'w'), stderr=subprocess.STDOUT)
    n = len(seg_bounds(ep)) - 1
    script = f'''#!/bin/bash
EP={ep}
cd {REMOTION}
arr=($(python3 -c "import json;print(' '.join(map(str,json.load(open('$EP/work/chunks/bounds.json')))))"))
for i in $(seq 0 {n-1}); do
  s=${{arr[$i]}}; e=$(( ${{arr[$((i+1))]}} - 1 ))
  out=$EP/work/chunks/chunk_$(printf %02d $i).mp4
  if [ -s "$out" ] && ffprobe -v error -count_frames -select_streams v -show_entries stream=nb_read_frames -of csv=p=0 "$out" | grep -qx "$((e-s+1))"; then echo "skip $i"; continue; fi
  echo "chunk $i frames $s-$e start $(date +%T)"
  npx remotion render $EP/work/bundle Episode "$out" --props=$EP/episode.json --frames=$s-$e --codec=h264 --pixel-format=yuv420p --audio-codec=aac --concurrency={os.environ.get('RENDER_CONCURRENCY', cfg.get('concurrency', 6))} --browser-executable={os.environ.get('CHROME_PATH', '/usr/bin/google-chrome')} > $EP/work/chunks/chunk_$(printf %02d $i).log 2>&1
  echo "chunk $i exit $? end $(date +%T)"
done
echo ALLDONE
'''
    (C / 'render_chunks.sh').write_text(script)
    with open(C / 'render_all.log', 'a') as log:
        subprocess.run(['bash', str(C / 'render_chunks.sh')], stdout=log, stderr=subprocess.STDOUT, check=True)
    print(open(C / 'render_all.log').read()[-1500:])

# ---------------------------------------------------------------- 8 master
def probe_loud(path):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(path), '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'], capture_output=True, text=True)
    t = r.stderr; return json.loads(t[t.rindex('{'):t.rindex('}') + 1])

def stage_master(ep, cfg):
    C = ep / 'work/chunks'; b = jload(C / 'bounds.json'); n = len(b) - 1
    v, a, ins = [], [], []
    for i in range(n):
        ins += ['-i', str(C / ('chunk_%02d.mp4' % i))]
        v.append('[%d:v:0]setpts=PTS-STARTPTS[v%d];[%d:a:0]aresample=48000,atrim=end_sample=%d,asetpts=PTS-STARTPTS[a%d]' % (i, i, i, (b[i+1] - b[i]) * 1600, i))
    fc = ';'.join(v) + ';' + ''.join('[v%d][a%d]' % (i, i) for i in range(n)) + 'concat=n=%d:v=1:a=1[v][a]' % n
    r = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin'] + ins + ['-filter_complex', fc + ';[a]loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json[ao]', '-map', '[v]', '-f', 'null', '-', '-map', '[ao]', '-f', 'null', '-'], capture_output=True, text=True)
    t = r.stderr; j = json.loads(t[t.rindex('{'):t.rindex('}') + 1]); jdump(C / 'loud1.json', j); print(j)
    out = ep / ('ep%02d_full_1440p.mp4' % cfg['ep'])
    limit = 470 * 1024 * 1024
    for crf in cfg.get('crf_list', [20, 21, 22, 23, 24]):
        subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-y'] + ins + ['-filter_complex',
            fc + ';[v]fps=30,scale=2560:1440:flags=lanczos,format=yuv420p[vo];[a]loudnorm=I=-14:TP=-1.5:LRA=11:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true:print_format=summary,aresample=48000[ao]' % (j['input_i'], j['input_tp'], j['input_lra'], j['input_thresh'], j['target_offset']),
            '-map', '[vo]', '-map', '[ao]', '-c:v', 'libx264', '-preset', 'slow', '-crf', str(crf), '-maxrate', '6500k', '-bufsize', '13000k', '-pix_fmt', 'yuv420p', '-r', '30',
            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2', '-movflags', '+faststart', str(out)], check=True, stderr=open(C / 'master_pass2.log', 'w'))
        size = out.stat().st_size
        L = probe_loud(out)
        print('crf', crf, 'size MB', round(size / 1e6, 1), 'LUFS', L['input_i'], 'TP', L['input_tp'], flush=True)
        if size < limit and float(L['input_tp']) <= -1.0: break
    print('MASTERDONE', out)

# ---------------------------------------------------------------- chapters
def chapters(ep):
    e = jload(ep / 'episode.json'); R = jload(ep / 'research.json')
    names = {10 - i: c['chapter'].split(':', 1)[1].strip() for i, c in enumerate(R['cars'])}
    out = []; t = 0.0
    for s in e['segments']:
        mm, ss = divmod(int(t), 60)
        sid = s['id']
        if sid.endswith('intro'): label = L('intro')
        elif sid.endswith('outro'): label = L('conclusion')
        else:
            rank = 11 - int(sid.split('_')[1]); label = '%s %d: %s' % (L('rank'), rank, names[rank])
        out.append('%02d:%02d %s' % (mm, ss, label)); t += s['duration']
    return out, t

# ---------------------------------------------------------------- 9 thumbnail
def stage_thumb(ep, cfg):
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
    T = jload(ep / 'thumbnail_config.json')
    if not T: raise SystemExit('thumbnail_config.json missing')
    PUB = str(ep / 'public') + '/'
    W, H = 1280, 720
    ACC = tuple(T.get('accent', [242, 162, 58])); CREAM = (255, 246, 230); RED = (192, 59, 46); DARK = (21, 13, 2)
    def cover(p, w, h, fx=0.5, fy=0.5):
        im = Image.open(p).convert('RGB'); s = max(w / im.width, h / im.height); im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
        x = int((im.width - w) * fx); y = int((im.height - h) * fy); return im.crop((x, y, x + w, y + h))
    bg = cover(ep / T['bg'], W, H, *T.get('bg_focus', [0.5, 0.6]))
    bg = ImageEnhance.Color(bg).enhance(1.15); bg = ImageEnhance.Contrast(bg).enhance(1.08)
    grad = Image.new('L', (W, H)); gd = ImageDraw.Draw(grad)
    for y in range(H): gd.line([(0, y), (W, y)], fill=int(max(0, 170 * (1 - y / 330))))
    bg = Image.composite(Image.new('RGB', (W, H), (0, 0, 0)), bg, grad)
    d = ImageDraw.Draw(bg)
    def font(name, size, wght=None):
        f = ImageFont.truetype(PUB + name, size)
        if wght:
            try: f.set_variation_by_axes([wght])
            except Exception: pass
        return f
    def shadow_text(xy, txt, f, fill, sh=6):
        x, y = xy
        for dx, dy in [(sh, sh), (sh + 2, sh + 2)]: d.text((x + dx, y + dy), txt, font=f, fill=DARK)
        d.text((x, y), txt, font=f, fill=fill, stroke_width=3, stroke_fill=DARK)
    size = 118
    while True:
        fh = font('oswald.ttf', size, 700); bb = d.textbbox((0, 0), T['headline'], font=fh)
        if bb[2] - bb[0] <= 990 or size < 70: break
        size -= 4
    shadow_text((40, 14), T['headline'], fh, CREAM)
    fb = font('oswald.ttf', 58, 700); t = T['banner']; bb = d.textbbox((0, 0), t, font=fb)
    bw = bb[2] - bb[0] + 44; d.rectangle([34, 158, 34 + bw, 158 + 84], fill=ACC); d.text((56, 158 + (84 - (bb[3] - bb[1])) / 2 - bb[1]), t, font=fb, fill=DARK)
    cx, cy, r = 1180, 82, 68
    d.ellipse([cx - r - 5, cy - r - 5, cx + r + 5, cy + r + 5], fill=CREAM); d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ACC)
    fn = font('oswald.ttf', 92, 700); bb = d.textbbox((0, 0), '10', font=fn); d.text((cx - (bb[2] - bb[0]) / 2 - bb[0], cy - (bb[3] - bb[1]) / 2 - bb[1]), '10', font=fn, fill=DARK)
    pw, ph = 440, 272; pol = cover(ep / T['inset'], pw, ph, *T.get('inset_focus', [0.5, 0.55]))
    fr = Image.new('RGB', (pw + 24, ph + 24), CREAM); fr.paste(pol, (12, 12))
    fr = fr.convert('RGBA').rotate(4, expand=True, resample=Image.BICUBIC)
    sh = Image.new('RGBA', fr.size, (0, 0, 0, 0)); sh.paste((0, 0, 0, 150), mask=fr.split()[3]); sh = sh.filter(ImageFilter.GaussianBlur(10))
    bg = bg.convert('RGBA'); bg.alpha_composite(sh, (W - fr.width - 22, H - fr.height - 12)); bg.alpha_composite(fr, (W - fr.width - 30, H - fr.height - 22))
    d = ImageDraw.Draw(bg)
    fp = font('inter.ttf', 40, 800); t = '80er & 90er'; bb = d.textbbox((0, 0), t, font=fp)
    pw2 = bb[2] - bb[0] + 48; d.rounded_rectangle([30, H - 96, 30 + pw2, H - 30], radius=16, fill=RED); d.text((54, H - 63 - (bb[3] - bb[1]) / 2 - bb[1]), t, font=fp, fill=CREAM)
    out = ep / ('thumbnail_ep%02d.png' % cfg['ep'])
    bg.convert('RGB').save(out); print(out, Image.open(out).size)

# ---------------------------------------------------------------- 10 metadata
def credits_text(ep):
    import html
    C = jload(ep / 'image_credits.json', [])
    groups = {}
    order = []
    for c in C:
        a = html.unescape(c.get('author') or 'unbekannt').strip()
        l = html.unescape(c.get('license') or '').strip()
        k = (a, l)
        if k not in groups: groups[k] = []; order.append(k)
        t = html.unescape(c['title'].replace('File:', '').rsplit('.', 1)[0])
        if t not in groups[k]: groups[k].append(t)
    lines = ['Bildnachweise (alle Fotos: Wikimedia Commons):']
    for a, l in order: lines.append('%s (%s): %s' % (a, l, '; '.join(groups[(a, l)])))
    cred = '\n'.join(lines)
    if len(cred) > 3200:
        cred = 'Bildnachweise (alle Fotos: Wikimedia Commons):\n' + '; '.join(f'{a} ({l})' for a, l in order)
    full = ['Bildnachweise (alle Fotos: Wikimedia Commons):'] + ['%s – %s – %s – %s' % (c['title'].replace('File:', ''), html.unescape(c.get('author') or 'unbekannt'), html.unescape(c.get('license') or ''), c['page']) for c in C]
    return cred, '\n'.join(full)

def stage_meta(ep, cfg):
    R = jload(ep / 'research.json'); M = jload(ep / 'metadata_text.json', {})
    ch, total = chapters(ep)
    cred, full = credits_text(ep)
    (ep / 'image_credits_for_description.txt').write_text(cred)
    (ep / 'image_credits_for_description_full_links.txt').write_text(full)
    desc = M['intro'].strip() + '\n\n' + L('chapters') + ':\n' + '\n'.join(ch) + '\n\n' + M['outro'].strip() + \
        '\n\n' + L('subscribe').format(channel=CHANNEL.get('name', '')) + '\n\n' + L('disclaimer') + '\n\n' + cred
    tags = M['tags']; assert len(tags) == 20, len(tags)
    title = R['title']
    n = cfg['ep']
    meta = {'channel': CHANNEL.get('name'), 'channel_key': CHANNEL.get('id'), 'channel_id': CHANNEL.get('youtube_channel_id'), 'handle': CHANNEL.get('handle'),
            'title': title, 'title_length': len(title), 'description': desc, 'description_length': len(desc), 'chapters': ch,
            'tags': tags, 'tags_string': ', '.join(tags), 'tags_string_length': len(', '.join(tags)),
            'playlist': CHANNEL.get('playlist'), 'language': LANG, 'default_language': SUPPORTED_LANGUAGES[LANG]['yt_default_language'], 'category_id': CHANNEL.get('youtube_category_id', '2'), 'made_for_kids': False,
            'publish_at': cfg.get('publish_date', '2026-12-26') + 'T' + cfg.get('publish_time', '17:00') + ':00+01:00', 'publish_date': cfg.get('publish_date', '2026-12-26'), 'publish_time': cfg.get('publish_time', '17:00'), 'timezone': CHANNEL.get('timezone', 'Europe/Berlin'),
            'visibility': 'scheduled (private until publish)', 'thumbnail': str(ep / ('thumbnail_ep%02d.png' % n)), 'video': str(ep / ('ep%02d_full_1440p.mp4' % n)),
            'upload_note': 'builder/youtube_upload.py (file must be < 480 MB)', 'duration_secs': round(total, 2)}
    assert len(desc) < 4950, f'description too long for YouTube: {len(desc)}'
    (ep / 'description_yt.txt').write_text(desc)
    jdump(ep / ('metadata_ep%02d.json' % n), meta); jdump(ep / 'youtube_metadata.json', meta)
    print(title); print('\n'.join(ch)); print('desc len', len(desc), 'tags len', meta['tags_string_length'])

# ---------------------------------------------------------------- 11 qa
def stage_qa(ep, cfg):
    from PIL import Image
    n = cfg['ep']; f = ep / ('ep%02d_full_1440p.mp4' % n); S = ep / 'work/stills'; S.mkdir(parents=True, exist_ok=True)
    rep = {}
    p = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels,nb_frames:format=duration,size', '-of', 'json', str(f)], capture_output=True, text=True)
    rep['ffprobe'] = json.loads(p.stdout)
    d = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(f), '-f', 'null', '-'], capture_output=True, text=True)
    rep['decode_errors'] = d.stderr.strip().splitlines()[:20]
    b = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(f), '-vf', 'blackdetect=d=0.3:pic_th=0.98', '-an', '-f', 'null', '-'], capture_output=True, text=True)
    rep['black'] = [l for l in b.stderr.splitlines() if 'black_start' in l]
    z = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(f), '-vf', 'freezedetect=n=-60dB:d=3', '-an', '-f', 'null', '-'], capture_output=True, text=True)
    rep['freeze'] = [l.split('] ')[-1] for l in z.stderr.splitlines() if 'freeze_start' in l or 'freeze_duration' in l]
    L = probe_loud(f); rep['loudness'] = {'LUFS': L['input_i'], 'true_peak_dBTP': L['input_tp'], 'LRA': L['input_lra']}
    rep['size_MB'] = round(f.stat().st_size / 1e6, 1)
    dur = float(rep['ffprobe']['format']['duration'])
    times = [dur * (i + 0.5) / 16 for i in range(16)]
    ims = []
    for i, t in enumerate(times):
        o = S / ('qa_%02d.png' % i)
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', '-ss', '%.2f' % t, '-i', str(f), '-frames:v', '1', '-vf', 'scale=640:360', str(o)], check=True)
        ims.append(Image.open(o))
    sheet = Image.new('RGB', (640 * 4, 360 * 4))
    for i, im in enumerate(ims): sheet.paste(im, ((i % 4) * 640, (i // 4) * 360))
    sheet.save(ep / 'contact_sheet_full.png')
    rep['chapters'], _ = chapters(ep)
    jdump(ep / 'qa_report.json', rep)
    print(json.dumps(rep, ensure_ascii=False, indent=1))

def stage_sheet(ep, cfg):
    """Contact sheet of downloaded picks with ids, for visual review."""
    from PIL import Image, ImageDraw, ImageFont
    C = jload(ep / 'image_credits.json', [])
    cols = 6; w, h = 320, 200
    rows = math.ceil(len(C) / cols)
    sheet = Image.new('RGB', (cols * w, rows * (h + 22)), 'white'); d = ImageDraw.Draw(sheet)
    for i, c in enumerate(C):
        p = ep / 'img' / (c['id'] + '.jpg')
        if not p.exists(): continue
        im = Image.open(p).convert('RGB'); im.thumbnail((w, h))
        x, y = (i % cols) * w, (i // cols) * (h + 22)
        sheet.paste(im, (x, y)); d.text((x + 4, y + h + 3), c['id'] + ' ' + c['title'][5:45], fill='black')
    sheet.save(ep / 'work/commons/picks_sheet.jpg', quality=85); print('sheet', len(C))

STAGES = ['research', 'script', 'images', 'tts', 'beats', 'build', 'preflight', 'render', 'master', 'thumb', 'meta', 'qa']

def load_channel(cid):
    reg = jload(REPO / 'channels' / 'registry.json')
    if not reg or cid not in reg.get('channels', {}):
        raise SystemExit(f'Unknown channel {cid!r}; known: {", ".join((reg or {}).get("channels", {}))}')
    ch = jload(REPO / 'channels' / reg['channels'][cid]['config'])
    ch['id'] = cid; ch.update({k: v for k, v in reg['channels'][cid].items() if k != 'config'})
    return reg, ch

def dry_run(ch, lang):
    ok = True
    def chk(name, cond, detail=''):
        nonlocal ok; ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + (' - ' + detail if detail else ''), flush=True)
    li = SUPPORTED_LANGUAGES[lang]
    chk('channel config', ch.get('name') and ch.get('format'), f"{ch['id']} ({ch.get('name')}), format={ch.get('format')}")
    chk('language', lang in SUPPORTED_LANGUAGES and all(k in li['labels'] for k in ('chapters', 'rank', 'intro', 'conclusion')) and li.get('tts_rules'),
        f"{lang} = {li['name']} (YouTube defaultLanguage={li['yt_default_language']}, labels: {li['labels']['chapters']}/{li['labels']['rank']}/{li['labels']['conclusion']})")
    chk('channel languages', lang in ch.get('languages', [lang]), 'allowed: ' + ','.join(ch.get('languages', [])))
    for v in ('RADAR_QWEN_API_KEY', 'LUNEAN_API_KEY'):
        chk('env ' + v, bool(os.environ.get(v, '').strip()), 'set' if os.environ.get(v, '').strip() else 'missing')
    if os.environ.get('RADAR_QWEN_API_KEY', '').strip():
        try:
            import httpx
            r = httpx.post(BASE_URL + '/chat/completions', headers={'Authorization': 'Bearer ' + key()},
                           json={'model': 'qwen-plus', 'messages': [{'role': 'user', 'content': 'Reply with OK.'}], 'max_tokens': 5}, timeout=60)
            chk('qwen ping', r.status_code == 200, f'HTTP {r.status_code}')
        except Exception as e:
            chk('qwen ping', False, type(e).__name__)
    for b in ('ffmpeg', 'ffprobe', 'node', 'npx'):
        chk('binary ' + b, shutil.which(b), shutil.which(b) or 'not found')
    chk('remotion sources', (REMOTION / 'package.json').exists() and (REMOTION / 'src/index.jsx').exists())
    chk('builder tools', (TOOLS / 'ffa_tts.py').exists() and (TOOLS / 'build_episode.py').exists())
    print('DRY RUN ' + ('OK' if ok else 'FAILED'))
    return 0 if ok else 1

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('stage', nargs='?', default='all')
    ap.add_argument('--channel', default='blech_asphalt')
    ap.add_argument('--language', default=None, help='override channel default: ' + '|'.join(SUPPORTED_LANGUAGES))
    ap.add_argument('--ep', type=int, default=None); ap.add_argument('--dir'); ap.add_argument('--topic')
    ap.add_argument('--publish-date', default=None); ap.add_argument('--publish-time', default=None)
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    reg, CHANNEL = load_channel(a.channel)
    LANG = a.language if a.language not in (None, '', 'auto') else CHANNEL.get('language', 'de')
    get_language(LANG)
    ROOT = REPO / 'episodes' / a.channel
    if a.dry_run: sys.exit(dry_run(CHANNEL, LANG))
    ROOT.mkdir(parents=True, exist_ok=True)
    n = a.ep or CHANNEL.get('next_episode', 1)
    if a.dir: ep = ROOT / a.dir
    else:
        found = [p.name for p in ROOT.glob('ep%02d_*' % n)]
        ep = ROOT / (found[0] if found else 'ep%02d_%s' % (n, re.sub(r'[^a-z0-9]+', '_', (a.topic or 'episode').lower()).strip('_')[:40]))
    for sub in ('img', 'public', 'work/commons', 'tts', 'tools'): (ep / sub).mkdir(parents=True, exist_ok=True)
    cfg = {'ep': n, 'topic': a.topic, 'language': LANG, 'channel': a.channel,
           'publish_date': a.publish_date or (CHANNEL.get('next_publish_date') if CHANNEL.get('next_episode') == n else None) or time.strftime('%Y-%m-%d'),
           'publish_time': a.publish_time or CHANNEL.get('publish_time', '17:00')}
    jdump(ep / 'build_config.json', cfg)
    for f in (REMOTION / 'public').iterdir():   # shared SFX / fonts into the episode public dir
        if f.is_file() and not (ep / 'public' / f.name).exists(): shutil.copy(f, ep / 'public' / f.name)
    for s in (STAGES if a.stage == 'all' else [a.stage]):
        print('=== stage', s, flush=True); globals()['stage_' + s](ep, cfg)
