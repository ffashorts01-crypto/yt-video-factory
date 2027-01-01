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
import os, sys, io, json, re, time, base64, hashlib, subprocess, shutil, argparse, urllib.request, urllib.parse, urllib.error, math
from pathlib import Path

BUILDER = Path(__file__).resolve().parent
REPO = Path(os.environ.get('GITHUB_WORKSPACE') or BUILDER.parent).resolve()
sys.path.insert(0, str(BUILDER))
from languages import SUPPORTED_LANGUAGES, get_language
import length_plan
from variety import (
    select_variety_profile,
    format_script_variety_block,
    format_meta_variety_block,
    summary_line as variety_summary_line,
)
CHANNEL = {}      # filled in main from channels/<id>.json
LANG = 'de'       # active output language
ROOT = REPO / 'episodes' / 'blech_asphalt'   # per-channel episode workspace (set in main)
REMOTION = REPO / 'remotion'
TOOLS = BUILDER / 'tools'

def L(k):
    return SUPPORTED_LANGUAGES[LANG]['labels'][k]

def is_car_channel():
    return CHANNEL.get('item_kind', 'car') == 'car'

NEW_FORMATS = {'country_rankings', 'mystery_places', 'famous_disasters', 'old_prices'}

def is_new_format():
    return CHANNEL.get('format') in NEW_FORMATS

def channel_name():
    return CHANNEL.get('name') or 'Blech & Asphalt'

def min_photos():
    return int(CHANNEL.get('min_photos_per_item', 6))

def items_count():
    return int(CHANNEL.get('items_per_episode', 10))

def lang_directive():
    """Appended to every system prompt: output language + TTS rules (German prompts are the reference)."""
    li = SUPPORTED_LANGUAGES[LANG]
    if LANG == 'de':
        return ''
    return (
        f' CRITICAL LANGUAGE OVERRIDE: Even though these instructions are written in German, '
        f'you MUST write EVERY viewer-facing field (title, category_word, plural, era_badge, platz1_raetsel, '
        f'script narration segments, metadata intro/outro/tags, thumb_headline, thumb_banner, thumb_badge) '
        f'STRICTLY in natural {li["name_en"]} ({li["name"]}). NEVER output German words or German titles. '
        f'TTS rules for {li["name_en"]}: {li["tts_rules"]}'
    )
BASE_URL = 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1'
UA = {'User-Agent': 'YTVideoFactory/1.0 (https://github.com/ffashorts01-crypto/yt-video-factory)'}
FENCE = chr(96) * 3

def key():
    k = os.environ.get('RADAR_QWEN_API_KEY', '').strip()
    if not k: raise SystemExit('RADAR_QWEN_API_KEY not set')
    return k

# DashScope international rates (USD per 1M tokens: input, output)
QWEN_RATES = {
    'qwen-max': (1.60, 6.40),
    'qwen-plus': (0.40, 1.20),
    'qwen-flash': (0.022, 0.216),
    'qwen3-vl-plus': (0.20, 1.60),
}
_QWEN_USAGE = {}
_USAGE_FILE = None

def _record_qwen_usage(model, usage):
    if not isinstance(usage, dict):
        return
    pt = int(usage.get('prompt_tokens') or 0)
    ct = int(usage.get('completion_tokens') or 0)
    u = _QWEN_USAGE.setdefault(model, {'calls': 0, 'prompt_tokens': 0, 'completion_tokens': 0})
    u['calls'] += 1
    u['prompt_tokens'] += pt
    u['completion_tokens'] += ct
    if _USAGE_FILE is not None:
        try:
            _USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
            prev = jload(_USAGE_FILE, {}) if _USAGE_FILE.exists() else {}
            models = prev.get('models', {})
            pm = models.setdefault(model, {'calls': 0, 'prompt_tokens': 0, 'completion_tokens': 0})
            pm['calls'] += 1
            pm['prompt_tokens'] += pt
            pm['completion_tokens'] += ct
            total_cost = 0.0
            for m, d in models.items():
                rin, rout = QWEN_RATES.get(m, (0.40, 1.20))
                d['cost_usd'] = round((d['prompt_tokens'] * rin + d['completion_tokens'] * rout) / 1_000_000.0, 5)
                total_cost += d['cost_usd']
            jdump(_USAGE_FILE, {'models': models, 'total_cost_usd': round(total_cost, 5)})
        except Exception:
            pass

def print_qwen_cost_summary(ep=None):
    data = None
    if ep is not None and (ep / 'work/qwen_usage.json').exists():
        data = jload(ep / 'work/qwen_usage.json', {})
    models = (data or {}).get('models') or _QWEN_USAGE
    if not models:
        return
    parts = []
    total = 0.0
    for m in sorted(models):
        d = models[m]
        rin, rout = QWEN_RATES.get(m, (0.40, 1.20))
        cost = (d['prompt_tokens'] * rin + d['completion_tokens'] * rout) / 1_000_000.0
        total += cost
        parts.append("%s: %dx (%.1fk/%.1fk tok, $%.4f)" % (m, d['calls'], d['prompt_tokens'] / 1000.0, d['completion_tokens'] / 1000.0, cost))
    print("[qwen-cost] total=$%.4f | " % total + " | ".join(parts), flush=True)

def ensure_variety_profile(ep, cfg):
    vp_path = ep / 'variety_profile.json'
    if vp_path.exists():
        vp = jload(vp_path)
        if isinstance(vp, dict) and vp.get('visual_theme') and vp.get('narrative_voice'):
            return vp
    ch_id = cfg.get('channel') or CHANNEL.get('id') or 'blech_asphalt'
    vp = select_variety_profile(ch_id, cfg.get('ep', 1), repo_root=REPO)
    jdump(vp_path, vp)
    print('[variety]', variety_summary_line(vp), flush=True)
    return vp

def _parse_json_loose(txt):
    t = str(txt or '').strip()
    if t.startswith(FENCE):
        t = t[len(FENCE):]
        if t.startswith('json'): t = t[4:]
        t = t[:t.rfind(FENCE)].strip() if FENCE in t else t.strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    a, b = t.find('{'), t.rfind('}')
    if a != -1 and b > a:
        sub = t[a:b+1]
        try:
            return json.loads(sub)
        except Exception:
            cleaned = re.sub(r',\s*([}\]])', r'\1', sub)
            return json.loads(cleaned)
    raise ValueError(f'No valid JSON object found in Qwen response ({len(t)} chars)')

def qwen(messages, model='qwen-plus', json_mode=True, temperature=0.6, retries=5, max_tokens=None):
    import httpx, random
    models_to_try = [model]
    if model == 'qwen-flash':
        models_to_try.append('qwen-plus')
    last = None
    for active_model in models_to_try:
        body = {'model': active_model, 'messages': messages, 'temperature': temperature}
        if json_mode: body['response_format'] = {'type': 'json_object'}
        if max_tokens: body['max_tokens'] = max_tokens
        for i in range(retries):
            try:
                r = httpx.post(BASE_URL + '/chat/completions', headers={'Authorization': 'Bearer ' + key()}, json=body, timeout=600)
                if r.status_code == 400 and json_mode and 'response_format' in r.text:
                    body.pop('response_format', None); continue
                if r.status_code == 400:
                    raise SystemExit(f'Qwen HTTP 400 ({active_model}): {r.text[:300]}')
                if r.status_code in (429, 500, 502, 503, 504):
                    wait = _retry_after_seconds(r.headers, min(60.0, 4.0 * (2 ** i))) + random.uniform(0.3, 1.8)
                    print(f'[qwen] {active_model} HTTP {r.status_code}, retry {i+1}/{retries} in {wait:.1f}s...', flush=True)
                    last = RuntimeError(f'HTTP {r.status_code}: {r.text[:200]}')
                    time.sleep(wait)
                    continue
                r.raise_for_status()
                rj = r.json()
                _record_qwen_usage(active_model, rj.get('usage'))
                txt = rj['choices'][0]['message']['content']
                if isinstance(txt, list): txt = ''.join(p.get('text', '') for p in txt)
                if not json_mode: return txt
                return _parse_json_loose(txt)
            except SystemExit:
                raise
            except Exception as e:
                last = e
                wait = min(45.0, 3.0 * (2 ** i)) + random.uniform(0.2, 1.5)
                print(f'[qwen] {active_model} {type(e).__name__}: {str(e)[:120]}, retry {i+1}/{retries} in {wait:.1f}s...', flush=True)
                time.sleep(wait)
        if active_model != models_to_try[-1]:
            print(f'[qwen] falling back from {active_model} -> {models_to_try[-1]}', flush=True)
    raise SystemExit(f'Qwen call failed ({model}): {type(last).__name__}: {str(last)[:300]}')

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
BRAND_SUFFIX_RE = re.compile(
    r'\b(GmbH\s*&\s*Co\.?\s*KG|Co\.?\s*KG|Aktiengesellschaft|AG|GmbH|KG|OHG|SE|KGaA|'
    r'e\.?\s*V\.?|e\.?\s*G\.?|e\.?\s*K\.?|Ltd\.?|Inc\.?|Corp\.?|PLC|S\.A\.|N\.V\.|B\.V\.|'
    r'Versandhaus|Versandhandel|Baumarkt|Warenhaus|Kaufhaus|Hausgeräte|Gruppe|Holding|Werke|'
    r'Drogeriemarkt|Handelsgesellschaft|Unternehmensgruppe|Konzern|Unternehmen)\b',
    re.I,
)

def core_brand_name(name):
    s = re.sub(r'\([^)]*\)', '', str(name or '')).strip()
    s = BRAND_SUFFIX_RE.sub('', s)
    s = re.sub(r'[\s,&/-]+$', '', re.sub(r'\s+', ' ', s)).strip()
    return s or re.sub(r'\([^)]*\)', '', str(name or '')).strip()

def _norm_name(n):
    s = re.sub(r'\([^)]*\)', '', str(n or '').lower())
    s = BRAND_SUFFIX_RE.sub(' ', s)
    s = s.replace('&', ' ')
    return re.sub(r'[^a-z0-9äöüß]', '', s)

def _name_keys(n):
    keys = set()
    for s in (n, core_brand_name(n)):
        k = _norm_name(s)
        if k:
            keys.add(k)
    return keys

def clean(s): return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', s or '')).strip()

def _retry_after_seconds(headers, default_sec):
    ra = headers.get('Retry-After') if headers else None
    if ra:
        try:
            return max(1.0, min(60.0, float(ra)))
        except ValueError:
            pass
    return default_sec

def api_get(params, base='https://commons.wikimedia.org/w/api.php', retries=6):
    u = base + '?' + urllib.parse.urlencode(params)
    for k in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60) as resp:
                js = json.loads(resp.read().decode('utf-8'))
            err = js.get('error') if isinstance(js, dict) else None
            if err:
                code = str(err.get('code', ''))
                if code in ('cirrussearch-too-busy-error', 'ratelimited', 'maxlag', 'readonly', 'internal_api_error_DBQueryTimeoutError'):
                    time.sleep(min(30.0, 2.5 * (1.8 ** k)))
                    continue
            return js
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(_retry_after_seconds(e.headers, min(45.0, 3.0 * (2 ** k))))
                continue
            return {}
        except Exception:
            time.sleep(min(30.0, 3.0 * (k + 1)))
    return {}

BIZ_WIKI_RE = re.compile(
    r'\b(unternehmen|marke|konzern|insolvenz|versandhand\w*|baumarkt\w*|warenhaus\w*|kaufhaus\w*|drogerie\w*|'
    r'hersteller|gesellschaft|gmbh|aktiengesellschaft|tochterunternehmen|handelskette\w*|einzelhandel\w*|'
    r'supermarkt\w*|discounter\w*|fluggesellschaft|automobil\w*|elektronik\w*|schuhmarke\w*|textil\w*|modehaus\w*|'
    r'filial\w*|firma|handelshaus|verlag|brauerei|lebensmittel\w*|geschäftsbank|großbank|versicherung\w*|'
    r'telekommunikation\w*|maschinenbau\w*|mischkonzern|holding|markenname|'
    r'company|brand|corporation|retailer|manufacturer|conglomerate|enterprise|retail chain|'
    r'bankrupt\w*|subsidiary|business|airline|department store|electronics|supermarket)\b',
    re.I,
)
CAR_WIKI_RE = re.compile(
    r'\b(automobil\w*|pkw|personenkraftwagen|kleinwagen|kompaktklasse|mittelklasse|oberklasse|'
    r'sportwagen|cabrio\w*|kombi\w*|geländewagen|limousine|coupé|coupe|roadster|fahrzeug\w*|'
    r'baureihe|modellreihe|kraftfahrzeug|motor|hubraum|bauzeit|'
    r'automobile|car|vehicle|sedan|hatchback|convertible|wagon|estate|suv|off-road|sports car|'
    r'supermini|compact car|executive car|produced|manufactured|automaker)\b',
    re.I,
)
NON_BIZ_WIKI_RE = re.compile(
    r'(steht für:|begriffsklärung|gemeinde\s+im|ist eine?\s+(?:[\w-]+\s+)?gemeinde|'
    r'ist ein name folgender orte|adelsgeschlecht|alltagssprachlicher begriff|may refer to:|'
    r'municipality in|disambiguation|\(\*\s*\d{1,2}\.|\bborn\s+(?:\d{1,2}\s+)?[A-Z][a-z]+\s+\d{4}|'
    r'ist ein(?:e)?\s+(?:deutsch|amerikan|alban|österreich|schweiz|brit|französ)[\w-]*\s+'
    r'(?:unternehmer|manager|politiker|schauspieler|musiker|sportler|ingenieur|autor|journalist)|'
    r'is an?\s+(?:[\w-]+\s+){0,2}(?:engineer|executive|entrepreneur|politician|actor|actress|singer|musician|author|businessperson|businessman|businesswoman))',
    re.I,
)
TITLE_BIZ_SUFFIX_RE = re.compile(
    r'^(ag|gmbh|se|kg|ohg|kgaa|group|gruppe|holdings?|holding|versand|versandhaus|reisen|markt|konzern|'
    r'corporation|company|co\.?|inc\.?|ltd\.?|industries|electronics|elektronik|bank|airlines?|airways|'
    r'deutschland|germany|international|europe|werke|hausgeräte|warenhaus|kaufhaus|baumarkt|drogeriemarkt|'
    r'technology|technologies|mobile|systems|solar|energy|energie|bau|media|medien|finanz|capital|verlag|werft|vulkan)$',
    re.I,
)

OKL = re.compile(r'^(CC BY(-SA)? [1-4]\.0.*|CC0|Public domain|PDM.*)$', re.I)
WIKI_ICON_RE = re.compile(
    r'(commons-logo|wikisource|wikiquote|wikinews|wiktionary|symbol_|flag_of_|map_|locate_|'
    r'ambox_|question_book|edit-clear|nuvola_|crystal_clear|red_pog|blue_pog|disambig|p_vip|'
    r'stub_|icon_|badge_|increase|decrease|steady|pictogram|logo_only)',
    re.I,
)
BAD_EXT_RE = re.compile(r'\.(svg|pdf|djvu|ogg|ogv|oga|webm|gif|tif|tiff|webp|mp3|wav|mid|xcf)$', re.I)

def _wiki_title_match_tier(base_title, core_low, name_low, car_mode, core_toks):
    if is_new_format():
        if base_title == core_low or base_title == name_low:
            return 1
        toks = [t for t in core_toks if len(t) >= 4]
        if toks and all(t in base_title for t in toks[:2]):
            return 2
        if core_low and core_low in base_title:
            return 2
        return 0
    if car_mode:
        return 1 if (core_toks and all(t in base_title for t in core_toks[:2])) else 0
    tail = ''
    if base_title.startswith(core_low + ' '):
        tail = base_title[len(core_low) + 1:].strip()
    elif base_title.startswith(core_low + '-'):
        tail = base_title[len(core_low) + 1:].strip()
    if base_title == core_low or base_title == name_low or (tail and TITLE_BIZ_SUFFIX_RE.match(tail)):
        return 1
    # Tier-2 fallback for partial/surname company names (e.g. "Holzmann" -> "Philipp Holzmann")
    if len(core_low) >= 4 and len(base_title.split()) <= 3:
        if re.search(r'(?:^|[\s-])' + re.escape(core_low) + r'(?:$|[\s-])', base_title):
            return 2
    return 0

def _norm_apos(s):
    return str(s or '').replace('\u2019', "'").replace('\u2018', "'").replace('\u00b4', "'").replace('\u02bc', "'")

def _wiki_check_lang(name, core, wiki_lang):
    base = f'https://{wiki_lang}.wikipedia.org/w/api.php'
    core_low = _norm_apos(core).lower()
    name_low = _norm_apos(re.sub(r'\([^)]*\)', '', str(name or '')).strip()).lower()
    car_mode = is_car_channel()
    core_toks = [t for t in re.split(r'[\s/-]+', core_low) if len(t) >= 2]
    for q in list(dict.fromkeys([name, core])):
        js = api_get(dict(action='query', format='json', list='search', srsearch=q, srlimit=8), base=base, retries=4)
        hits = (js.get('query') or {}).get('search', [])
        tiered = []
        for idx, h in enumerate(hits[:7]):
            title = h.get('title', '')
            if NON_BIZ_WIKI_RE.search(title) and not is_new_format():
                continue
            if is_new_format() and re.search(r'disambiguation|begriffsklärung|may refer to', title, re.I):
                continue
            base_title = _norm_apos(re.sub(r'\s*\([^)]*\)$', '', title).strip()).lower()
            tier = _wiki_title_match_tier(base_title, core_low, name_low, car_mode, core_toks)
            if tier == 0:
                continue
            snip = clean(h.get('snippet', ''))
            if NON_BIZ_WIKI_RE.search(snip) and not is_new_format():
                continue
            tiered.append((tier, idx, title))
        tiered.sort(key=lambda x: (x[0], x[1]))
        for _, _, title in tiered[:5]:
            ex_js = api_get(dict(action='query', format='json', titles=title, prop='extracts', exintro=1, explaintext=1, exchars=500, redirects=1), base=base, retries=3)
            for p_obj in (ex_js.get('query') or {}).get('pages', {}).values():
                ext = p_obj.get('extract', '') or ''
                if not ext or (NON_BIZ_WIKI_RE.search(ext[:250]) and not is_new_format()):
                    continue
                if is_new_format():
                    if re.search(r'disambiguation|begriffsklärung|may refer to', ext[:180], re.I):
                        continue
                    return True, f'{wiki_lang}.wp:{title}', title
                if car_mode:
                    if CAR_WIKI_RE.search(ext[:450]):
                        return True, f'{wiki_lang}.wp:{title}', title
                else:
                    if BIZ_WIKI_RE.search(ext[:450]):
                        return True, f'{wiki_lang}.wp:{title}', title
        time.sleep(0.15)
    kind = 'car' if car_mode else 'business'
    return False, f'no {kind} article on {wiki_lang}.wikipedia', None

def verify_wikipedia(name, lang='de'):
    core = core_brand_name(name)
    if len(core) < 2:
        return False, 'name too short', []
    wiki_titles = []
    wp_infos = []
    if is_car_channel():
        langs_to_try = list(dict.fromkeys([lang, 'en']))
        for wl in langs_to_try:
            ok, info, wt = _wiki_check_lang(name, core, wl)
            if ok and wt:
                wiki_titles.append((wl, wt))
                wp_infos.append(info)
        if not wiki_titles:
            return False, f'no car article on {"/".join(langs_to_try)}.wikipedia', []
        return True, ', '.join(wp_infos), wiki_titles
    if lang in ('de', 'en'):
        ok_p, info_p, wt_p = _wiki_check_lang(name, core, lang)
        if not ok_p or not wt_p:
            return False, info_p, []
        wiki_titles.append((lang, wt_p))
        wp_infos.append(info_p)
        if lang != 'en':
            ok_en, info_en, wt_en = _wiki_check_lang(name, core, 'en')
            if ok_en and wt_en:
                wiki_titles.append(('en', wt_en))
                wp_infos.append(info_en)
        return True, ', '.join(wp_infos), wiki_titles
    # Other supported languages (ru, es, pt, uk, hi, fr, pl): check target lang, fallback to en (and de for DACH)
    langs_to_try = list(dict.fromkeys([lang, 'en', 'de']))
    for wl in langs_to_try:
        ok, info, wt = _wiki_check_lang(name, core, wl)
        if ok and wt:
            wiki_titles.append((wl, wt))
            wp_infos.append(info)
            if len(wiki_titles) >= 2:
                break
    if not wiki_titles:
        return False, f'no business article on {"/".join(langs_to_try)}.wikipedia', []
    return True, ', '.join(wp_infos), wiki_titles

def wiki_article_file_titles(title, wiki_lang):
    base = f'https://{wiki_lang}.wikipedia.org/w/api.php'
    js = api_get(dict(action='query', format='json', titles=title, prop='images', imlimit=50, redirects=1), base=base, retries=4)
    files = []
    for p_obj in (js.get('query') or {}).get('pages', {}).values():
        for im in p_obj.get('images', []) or []:
            t = im.get('title', '')
            if not t: continue
            t_norm = re.sub(r'^(Datei|Archivo|Fichier|File):', 'File:', t, flags=re.I)
            if not t_norm.startswith('File:'): continue
            if BAD_EXT_RE.search(t_norm) or WIKI_ICON_RE.search(t_norm): continue
            files.append(t_norm)
    return list(dict.fromkeys(files))

def commons_discover_categories(core, max_cats=6):
    if not core or len(core) < 3:
        return []
    core_low = core.lower()
    found = []
    bad_cat_re = re.compile(r'(surname|nachname|family|familie|graves?|grab|cemetery|friedhof|disambiguation|politicians?|actors?|people|persons?|biograph)', re.I)
    for pref in list(dict.fromkeys([core, core[0].upper() + core[1:]])):
        js = api_get(dict(action='query', format='json', list='allcategories', acprefix=pref, aclimit=15), retries=4)
        for c in (js.get('query') or {}).get('allcategories', []):
            cname = c.get('*', '') or c.get('category', '')
            if not cname or bad_cat_re.search(cname): continue
            cl = cname.lower()
            if cl == core_low or cl.startswith(core_low + ' ') or cl.startswith(core_low + '-') or cl.startswith(core_low + '('):
                found.append(cname)
    found = list(dict.fromkeys(found))
    found.sort(key=lambda x: (0 if x.lower() == core_low else 1, len(x)))
    return found[:max_cats]

def _collect_real_photo_pages(pages, seen, ordered, min_w=800, ar_min=1.05, ar_max=2.4, allow_png=True):
    n = 0
    for p_obj in pages:
        t = p_obj.get('title', '')
        if not t or t in seen or BAD_EXT_RE.search(t) or WIKI_ICON_RE.search(t):
            continue
        ii = (p_obj.get('imageinfo') or [None])[0]
        if not ii: continue
        mime = ii.get('mime', '').lower()
        mime_ok = ('jpeg' in mime) or (allow_png and 'png' in mime)
        if not mime_ok: continue
        w, h = int(ii.get('width') or 0), int(ii.get('height') or 0)
        if w < min_w or h < 350: continue
        ar = w / max(1, h)
        if not (ar_min <= ar <= ar_max): continue
        em = ii.get('extmetadata', {}); lic = em.get('LicenseShortName', {}).get('value', '').strip()
        if not OKL.match(lic): continue
        seen.add(t); ordered.append(t); n += 1
    return n

def probe_real_photos(name, core, wiki_titles, min_w=800, ar_min=1.05, ar_max=2.4, allow_png=True, target=28):
    seen, ordered = set(), []
    # 1) Wikipedia article images (DB query, immune to CirrusSearch rate limits)
    wfiles = []
    for wl, wt in (wiki_titles or []):
        wfiles.extend(wiki_article_file_titles(wt, wl))
    wfiles = list(dict.fromkeys(wfiles))[:80]
    for i in range(0, len(wfiles), 40):
        js = api_get(dict(action='query', format='json', titles='|'.join(wfiles[i:i+40]), prop='imageinfo', iiprop='size|extmetadata|mime'), retries=4)
        _collect_real_photo_pages((js.get('query') or {}).get('pages', {}).values(), seen, ordered, min_w=min_w, ar_min=ar_min, ar_max=ar_max, allow_png=allow_png)
        if len(ordered) >= target:
            return len(ordered), ordered
    # 2) Commons exact/prefix categories (DB query)
    cats = commons_discover_categories(core, max_cats=5)
    cfiles = []
    for cat in cats:
        if len(cfiles) >= 100: break
        js = api_get(dict(action='query', format='json', list='categorymembers', cmtitle='Category:' + cat, cmlimit=100, cmtype='file|subcat'), retries=4)
        subs = []
        for m in (js.get('query') or {}).get('categorymembers', []):
            mt = m.get('title', '')
            if mt.startswith('Category:'): subs.append(mt)
            elif not BAD_EXT_RE.search(mt) and not WIKI_ICON_RE.search(mt): cfiles.append(mt)
        for s in subs[:5]:
            if len(cfiles) >= 100: break
            js2 = api_get(dict(action='query', format='json', list='categorymembers', cmtitle=s, cmlimit=60, cmtype='file'), retries=3)
            for m in (js2.get('query') or {}).get('categorymembers', []):
                mt = m.get('title', '')
                if not BAD_EXT_RE.search(mt) and not WIKI_ICON_RE.search(mt): cfiles.append(mt)
    cfiles = list(dict.fromkeys(cfiles))[:100]
    for i in range(0, len(cfiles), 40):
        js = api_get(dict(action='query', format='json', titles='|'.join(cfiles[i:i+40]), prop='imageinfo', iiprop='size|extmetadata|mime'), retries=4)
        _collect_real_photo_pages((js.get('query') or {}).get('pages', {}).values(), seen, ordered, min_w=min_w, ar_min=ar_min, ar_max=ar_max, allow_png=allow_png)
        if len(ordered) >= target:
            return len(ordered), ordered
    # 3) Commons search fallback
    for q in list(dict.fromkeys([core, name])):
        js = api_get(dict(action='query', format='json', generator='search', gsrnamespace=6, gsrlimit=50, gsrsearch=q, prop='imageinfo', iiprop='size|extmetadata|mime'), retries=5)
        _collect_real_photo_pages((js.get('query') or {}).get('pages', {}).values(), seen, ordered, min_w=min_w, ar_min=ar_min, ar_max=ar_max, allow_png=allow_png)
        if len(ordered) >= target:
            return len(ordered), ordered
        time.sleep(0.3)
    return len(ordered), ordered

def vl_probe_candidate(name, titles, need):
    """Download candidate thumbs, normalize to RGB JPEG, and return (ok_count, verified_list[(title, vl_dict)])."""
    from PIL import Image
    if not titles:
        return 0, []
    tmpd = Path('/tmp/vl_probe') / hashlib.sha1(name.encode()).hexdigest()[:10]
    tmpd.mkdir(parents=True, exist_ok=True)
    thumb_map = {}
    sample = titles[:36]
    for i in range(0, len(sample), 40):
        js = api_get(dict(action='query', format='json', titles='|'.join(sample[i:i+40]), prop='imageinfo', iiprop='url', iiurlwidth=448), retries=4)
        for pg in (js.get('query') or {}).get('pages', {}).values():
            ii = (pg.get('imageinfo') or [None])[0]
            if ii and ii.get('thumburl'):
                thumb_map[pg['title']] = ii['thumburl']
    car = {'name': name, 'short_name': name, 'prefix': 'probe'}
    verified = []
    car_mode = is_car_channel()
    for start in range(0, len(sample), 6):
        if len(verified) >= need:
            break
        if start >= 24 and len(verified) < max(1, need - 2):
            break
        batch = []
        for t in sample[start:start+6]:
            u = thumb_map.get(t)
            if not u:
                continue
            tp = tmpd / (hashlib.sha1(t.encode()).hexdigest()[:12] + '.jpg')
            if not tp.exists():
                if not dl(u, tp, retries=3):
                    continue
                time.sleep(0.15)
            try:
                im = Image.open(tp).convert('RGB')
                im.thumbnail((448, 448))
                im.save(tp, format='JPEG', quality=80)
            except Exception:
                tp.unlink(missing_ok=True)
                continue
            batch.append((len(batch), str(tp), t))
        if not batch:
            continue
        res = vl_check(car, batch)
        for it in batch:
            v = res.get(it[0], {})
            if car_mode:
                passed = v.get('correct_model') and v.get('body_ok', True) and v.get('exterior') and not v.get('watermark') and v.get('is_photo', True)
            else:
                passed = v.get('correct_subject') and v.get('framing_ok', True) and not v.get('watermark') and v.get('is_usable', True)
            if passed:
                verified.append((it[2], v))
    return len(verified), verified

def verify_candidate(name, lang='de'):
    """Single-pass gate for one candidate: Wikipedia + Commons photo count + VL photo verification."""
    core = core_brand_name(name)
    if len(core) < 2:
        return False, 'name too short', {}
    ok_wp, wp_info, wiki_titles = verify_wikipedia(name, lang=lang)
    if not ok_wp:
        return False, wp_info, {}
    min_w = 1200 if is_car_channel() else 800
    ar_min, ar_max = (1.25, 2.0) if is_car_channel() else (1.05, 2.4)
    allow_png = not is_car_channel()
    min_pool = min_photos()
    real_cnt, ordered = probe_real_photos(
        name, core, wiki_titles,
        min_w=min_w, ar_min=ar_min, ar_max=ar_max, allow_png=allow_png, target=36,
    )
    if real_cnt < min_pool:
        return False, f'too few real Commons/Wiki photos ({real_cnt} < {min_pool})', {}
    need = min_photos()
    vl_ok, verified_items = vl_probe_candidate(name, ordered, need=need)
    if vl_ok < need:
        return False, f'VL verified only {vl_ok}/{need} photos', {}
    return True, f'{wp_info}, pool={real_cnt}, vl_ok>={vl_ok}', {
        'wiki_titles': wiki_titles,
        'real_cnt': real_cnt,
        'vl_ok': vl_ok,
        'verified_titles': [t for t, _ in verified_items],
        'verified_vl': {t: v for t, v in verified_items},
        'probe_titles': ordered[:40],
    }

def _research_sysmsg():
    ch_name = channel_name()
    niche = CHANNEL.get('niche', '')
    fmt = CHANNEL.get('format', 'top10_countdown')
    if is_car_channel():
        return (
            f'Du bist Redakteur eines YouTube-Kanals über Auto-Nostalgie der 80er und 90er ("{ch_name}"). '
            'Du kennst echte technische Daten, Bauzeiten, Karosserieformen, Stückzahlen und aktuelle Marktwerte (Dezember 2026) von Youngtimern. '
            'Antworte ausschließlich als JSON.'
        ) + lang_directive()
    return (
        f'Du bist Redakteur und Wirtschaftsjournalist für den YouTube-Kanal "{ch_name}" '
        f'(Nische: {niche}, Format: {fmt}). '
        'Du kennst verifizierte Unternehmensgeschichte, Gründungsjahre, Blütezeiten, Umsatz-, Filial- oder Mitarbeiterzahlen, '
        'ikonische Produkte und historische Wendepunkte (Stand Dezember 2026). Antworte ausschließlich als JSON.'
    ) + lang_directive()

def _clean_candidate_list(raw_list, exclude_keys):
    out = []
    seen = set(exclude_keys)
    for item in (raw_list or []):
        s = item.get('name') if isinstance(item, dict) else item
        if not isinstance(s, str):
            continue
        s = re.sub(r'^\s*\d+[\.\)\-:\s]+', '', s).strip()
        if not (2 <= len(s) <= 65) or len(s.split()) > 7:
            continue
        ks = _name_keys(s)
        if not ks or (ks & seen):
            continue
        seen.update(ks)
        out.append(s)
    return out

def _topic_status_mode(topic_text):
    """Classify business episode topic into status mode so prompts & filters match the actual topic."""
    t = str(topic_text or '').lower()
    if re.search(r'(weltmarktführer|hidden\s*champion|marktführer|mittelstand|geheime\s+.*führer|erfolgreich)', t):
        return 'active_champions'
    if re.search(r'(pleite|insolvenz|bankrott|milliarden\s+verbrannt|kollaps|verschwunden|untergegangen|ausgestorben|geschlossen|aufgelöst|defunct|bankrupt|collapsed|vanished|disappeared)', t):
        return 'defunct_strict'
    return 'legacy_or_mixed'

def generate_candidate_pool(cfg, prev, sysmsg, exclude_names, count=28, need_header=True, batch_num=1, retry_note=''):
    """Step A: Ask Qwen for a large pool of 24-28 candidate items up front (and episode framing on batch 1)."""
    n_items = items_count()
    niche = CHANNEL.get('niche', '')
    has_fixed_topic = bool(cfg.get('topic'))
    topic_hint = cfg.get('topic') or (
        'Wähle ein frisches Top-10-Thema (z. B. Kult-Cabrios, Kult-Kleinwagen, Kult-Geländewagen der 80er & 90er)'
        if is_car_channel() else f'Wähle ein starkes Top-{n_items}-Thema passend zur Nische: {niche}'
    )
    status_mode = _topic_status_mode(topic_hint) if not is_car_channel() else 'car'
    # Only inject channel topic-selection rules when inventing a topic; avoid distracting Qwen when a specific episode topic is given
    extra_rules = CHANNEL.get('topic_prompt_rules', '') if not has_fixed_topic else ''
    rules_block = ('\n' + extra_rules + '\n') if extra_rules else ''
    excl_list = sorted({str(x).strip() for x in (exclude_names or []) if str(x).strip()})
    excl_block = ', '.join(excl_list) if excl_list else '(keine)'
    prev_titles = [p.get('title') for p in (prev or []) if p.get('title')]
    prev_block = json.dumps(prev_titles, ensure_ascii=False)
    refill_block = ''
    if batch_num > 1:
        refill_block = (
            f'\nWICHTIG — NACHFÜLL-RUNDE {batch_num}: Liefere exakt {count} KOMPLETT NEUE, noch NICHT in der Ausschlussliste genannte Namen! '
            'Wiederhole KEINEN einzigen ausgeschlossenen Namen und brich die Liste NICHT nach wenigen Einträgen ab. '
            + (
                f'Bleibe STRIKT im exakten Thema "{topic_hint}" — nenne KEINE fachfremden Branchen und erfinde KEINE generischen Orts- oder VEB-Namen! '
                'Liefere ausschließlich echte, bekannte Unternehmen mit eigenem Wikipedia-Artikel und vielen Fotos auf Wikimedia Commons.'
                if not is_car_channel() else
                'Denke systematisch über alle Hersteller (Deutschland, Italien, Frankreich, Japan, Großbritannien, Schweden, USA) hinweg.'
            )
        )
    if retry_note:
        refill_block += '\n' + retry_note
    if is_car_channel():
        header_json = (
            '"topic": "...", "title": "10 Kult-… (max 80 Zeichen)", "category_word": "...", "plural": "...", "era_badge": "80er & 90er", '
            if need_header else ''
        )
        prompt = f"""Bisherige Folgen (NICHT wiederholen): {prev_block}
VERBOTENE / BEREITS GEPRÜFTE NAMEN (KEINEN davon nennen): {excl_block}

Folge {cfg['ep']}. Exaktes Thema: {topic_hint}{refill_block}
Liefere einen breiten Pool von exakt {count} verschiedenen, echten Kult-Autos, die zu 100% exakt zum Thema, zur Epoche und zur Karosserieform passen (z. B. bei Cabrios NUR echte Cabrios/Roadster, KEINE Coupés/Limousinen).
Jedes Modell muss einen eigenen Wikipedia-Artikel und viele echte Außenfotos auf Wikimedia Commons haben.
Keine Duplikate, keine obskuren Prototypen. Sortiere grob nach Bekanntheit (bekannteste zuerst).
JSON: {{{header_json}"candidates": ["Marke Modell 1", "Marke Modell 2", ...]}}"""
    else:
        header_json = (
            '"topic": "...", "title": "klickstarker seriöser Doku-Titel max 80 Zeichen", "category_word": "z. B. Marke", "plural": "z. B. Marken", "era_badge": "max 14 Zeichen, z. B. 80er & 90er", '
            if need_header else ''
        )
        if status_mode == 'active_champions':
            status_rules = (
                '- STATUS (Weltmarktführer / Hidden Champions): NUR reale, AKTIVE und erfolgreiche deutsche/DACH Weltmarktführer & Mittelstands-Champions '
                '(vor allem B2B, Maschinenbau, Optik, Medizintechnik, Sensorik, Werkzeuge, Spezialindustrie — z. B. Würth, Kärcher, Stihl, Trumpf, Festo, '
                'Rational, Krones, Jungheinrich, KUKA, Sartorius, Gerresheimer, Carl Zeiss, Heraeus, Drägerwerk, B. Braun, Heidelberger Druckmaschinen, '
                'Koenig & Bauer, Herrenknecht, Putzmeister, Grohe, Sennheiser, Rohde & Schwarz, Sick AG, Knorr-Bremse, Voith, Claas, Liebherr, Rittal, Wago, Phoenix Contact, Enercon).\n'
                '- STRIKT VERBOTEN bei Hidden-Champions-Themen: insolvente/verschwundene Firmen sowie weltbekannte Endkunden-Riesen wie VW, BMW, Mercedes, Deutsche Telekom, Deutsche Bahn, Aldi, Lidl.'
            )
        elif status_mode == 'defunct_strict':
            status_rules = (
                '- STATUS (Pleiten / verschwundene Marken & Ketten): NUR Unternehmen/Ketten mit real dokumentierter Insolvenz, Schließung, Zerschlagung, '
                'Übernahme mit Markenverschwinden oder wirtschaftlichem Kollaps (z. B. bei Pleiten: Wirecard, Philipp Holzmann, Kirch-Gruppe, Signa Holding, '
                'Herstatt-Bank, CargoLifter, Bremer Vulkan, SolarWorld, Qimonda, BenQ Mobile, Air Berlin, Arcandor, Praktiker, Borgward, AEG, Thomas Cook; '
                'bei verschwundenen Supermarkt-/Kaufhausketten: Horten AG, Wertheim (Warenhaus), Warenhaus Tietz, Kaufhalle, Hertie Waren- und Kaufhaus, Centrum Warenhaus, '
                'Intershop (Handel), Konsum (DDR), Handelsorganisation, Plus Warenhandelsgesellschaft, Real (Einzelhandel), Kaiser\'s Tengelmann, Minimal (Supermarkt), '
                'Extra (Supermarkt), Bolle (Supermarkt), co op AG, Ihr Platz, SinnLeffers, Woolworth Deutschland, Sky (Supermarkt), HL-Markt, Deutscher Supermarkt, '
                'Massa (Unternehmen), Allkauf, Wertkauf, Plaza (SB-Warenhaus), Stüssgen, Tengelmann (Unternehmen) — natürlich NUR sofern NICHT in der Ausschlussliste!).n'
                '- STRIKT VERBOTEN bei Pleite-/Verschwunden-Themen: heute noch aktiv erfolgreiche, regulär laufende Ketten/Konzerne (NIEMALS Aldi, Lidl, Edeka, Rewe, Media Markt, Saturn, Fielmann, Siemens, Opel, Bosch, VW, BMW, DM, Rossmann, Netto Marken-Discount!).'
            )
        else:
            status_rules = (
                '- STATUS (Legendäre / historische Marken & Technik-Pioniere): Wähle bekannte deutsche/DACH Traditionsmarken, die exakt zur Branche und Epoche des Themas passen — '
                'SOWOHL heute verschwundene/insolvente/verkaufte Legenden (z. B. Grundig, Telefunken, AEG, Dual, Loewe Technology, Blaupunkt, Nixdorf Computer, Nordmende, Saba, Metz, '
                'Schaub-Lorenz, Graetz, Rollei, Voigtländer, Revox, Uher, Agfa, Braun, Osram, Qimonda, SolarWorld, BenQ Mobile) ALS AUCH historische Pioniere, die ihre einstige Weltmarktführerschaft verloren oder übernommen/umstrukturiert wurden '
                '(natürlich NUR sofern NICHT in der Ausschlussliste!).'
            )
        prompt = f"""Bisherige Folgen (NICHT wiederholen): {prev_block}
VERBOTENE / BEREITS GEPRÜFTE NAMEN (KEINEN davon nennen): {excl_block}
{rules_block}
Folge {cfg['ep']}. Exaktes Thema: {topic_hint}{refill_block}
Liefere einen breiten Pool von exakt {count} verschiedenen, bekannten, historisch belegten Unternehmen/Marken/Handelsketten, die zu 100% EXAKT zum Thema, zu Land/Region, Branche, Epoche und Status passen:
- Bei deutschen Themen NUR wirklich in Deutschland (oder DACH, falls passend) gegründete/ansässige Unternehmen (NIEMALS ausländische Firmen wie Sanyo, Kronenbourg, JET, C&A, Nokia, Kodak, Blockbuster, Enron, Lehman Brothers).
{status_rules}
- Verwende IMMER den offiziellen, eindeutigen Unternehmensnamen, genau wie der Artikel auf de.wikipedia.org heißt (z. B. "Philipp Holzmann" statt "Holzmann", "Kirch-Gruppe" statt "Kirch", "Signa Holding" statt "Signa", "Herstatt-Bank" statt "Herstatt", "Loewe Technology" statt "Loewe", "Plus Warenhandelsgesellschaft" statt "Plus" — NIEMALS mehrdeutige Nachnamen).
- Jedes Unternehmen muss einen eigenen deutschsprachigen Wikipedia-Artikel und viele echte Wikimedia-Commons-Fotos (Zentrale, Filialen, Werke, Produkte, Logos/Schilder) haben.
Sortiere grob nach Bekanntheit und historischer Bedeutung (bekannteste zuerst). Das Array "candidates" MUSS exakt {count} NEUE Einträge enthalten.
JSON: {{{header_json}"candidates": ["Unternehmen 1", "Unternehmen 2", ...]}}"""
    temp = 0.45 if (need_header and batch_num == 1) else min(0.85, 0.6 + 0.08 * (batch_num - 1))
    return qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': prompt}], model='qwen-plus', temperature=temp, max_tokens=2000)

def filter_candidates_by_topic(topic, title, cands, sysmsg):
    """Step B: Single strict LLM topic-fit gate on the candidate pool."""
    if not cands:
        return [], []
    if is_car_channel():
        criteria = (
            'Prüfe streng JEDES Auto aus der Liste:\n'
            '1) Existiert dieses reale Serienmodell wirklich?\n'
            '2) Passt es zu 100% zum Thema, zur Epoche/Bauzeit und exakt zur Karosserieform (z. B. Cabrio vs. Coupé, Kombi vs. Limousine)?\n'
            '3) Ist es kein Duplikat eines anderen Modells in der Liste?\n'
        )
    else:
        status_mode = _topic_status_mode(f'{topic} {title}')
        if status_mode == 'active_champions':
            status_criterion = (
                '3) Passt der Status zum Thema Weltmarktführer / Hidden Champions: Ist es ein REALES, AKTIVES (heute existierendes) deutsches/DACH Unternehmen, '
                'das in seiner Nische weltweit führend oder hochbedeutend ist (B2B, Technik, Industrie, Spezialmaschinen, Medizintechnik, Optik, Werkzeuge usw.)? '
                'Aktive erfolgreiche Unternehmen sind hier ERWÜNSCHT! ABLEHNEN dagegen: insolvente/verschwundene Firmen sowie überbekannte Alltagskonzerne wie Deutsche Bahn, Deutsche Telekom, Aldi, Lidl, VW.\n'
            )
        elif status_mode == 'defunct_strict':
            status_criterion = (
                '3) Passt der Status zum Thema (verschwunden / Pleite / untergegangen): Ist das ursprüngliche Unternehmen/die Handelskette insolvent, geschlossen, zerschlagen, '
                'übernommen/umgeflaggt oder aus dem deutschen Alltag verschwunden? Traditionsmarken & verschwundene Ketten wie Grundig, Telefunken, Quelle, Neckermann, Karstadt, Hertie, '
                'Horten, Wertheim, Warenhaus Tietz, Kaufhalle, Plus (Plus Warenhandelsgesellschaft, 2009 verschwunden), Real (SB-Warenhaus, 2024 geschlossen), Kaiser\x27s Tengelmann, Minimal, '
                'Extra, Bolle, Allkauf, Wertkauf, Coop AG, Spar Deutschland, Praktiker, Schlecker, Air Berlin, Borgward, Wirecard, Philipp Holzmann, CargoLifter, SolarWorld, Qimonda, Arcandor '
                'sind OK — auch wenn der Markenname später verkauft/lizenziert oder Filialen übernommen wurden! '
                'Streng ABLEHNEN: heute noch regulär unter eigenem Namen aktiv erfolgreiche Ketten/Konzerne (z. B. Aldi, Lidl, Edeka, Rewe, MediaMarkt, Siemens, Opel, Fielmann, Netto Marken-Discount).\n'
            )
        else:
            status_criterion = (
                '3) Passt der Status & die Branche zum Thema: Ist es eine echte, bekannte deutsche/DACH Traditionsmarke aus der im Thema genannten Branche '
                '(z. B. Technik/Elektronik/Industrie/Mode), die einst prägend oder weltmarktführend war? '
                'SOWOHL verschwundene/insolvente/verkaufte Marken (AEG, Grundig, Telefunken, Dual, Loewe, Blaupunkt, Nixdorf, Nordmende, Saba, Metz, Rollei, Voigtländer, Revox, Uher, Agfa, Braun, Osram, Qimonda, SolarWorld, BenQ Mobile) '
                'ALS AUCH historische Legenden, deren Markenname heute unter neuen Eigentümern oder in einer Nische weiterlebt, sind OK! '
                'ABLEHNEN nur: völlig falsche Branche, nicht aus DACH, oder obskurer/erfundener Name.\n'
            )
        criteria = (
            'Prüfe streng JEDE Marke / JEDES Unternehmen aus der Liste:\n'
            '1) Passt es zu 100% zum Land/zur Region des Themas (bei deutschen Marken: ursprünglich in Deutschland/DACH gegründet — KEINE ausländischen Marken wie Sanyo, Kronenbourg, JET, C&A, Nokia, Kodak)?\n'
            '2) Passt es zur Branche und Epoche des Themas?\n'
            + status_criterion +
            '4) Ist es ein bekanntes reales Unternehmen (kein obskurer/erfundener Name wie "VEB Mikroelektronik <Stadt>") und kein Duplikat in der Liste?\n'
        )
    filter_msgs = [{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': (
        f'Thema: "{title}" ({topic}).\n'
        f'Kandidatenliste: {json.dumps(cands, ensure_ascii=False)}\n'
        + criteria +
        'Hinweis: Echte deutsche historische Handelsketten wie co op AG (Frankfurt), Centrum Warenhaus, Intershop, Konsum/HO, Massa, Plaza, Ihr Platz, Sky, HL-Markt sind echte deutsche Unternehmen.\n'
        'Antworte NUR als JSON: {"results": [{"name": "...", "ok": true, "reason": "kurzer Grund"}]}'
    )}]
    chk = None
    try:
        chk = qwen(filter_msgs, model='qwen-flash', temperature=0.1, retries=2)
        if not isinstance(chk, dict) or not isinstance(chk.get('results'), list) or not chk['results']:
            raise ValueError('malformed qwen-flash topic filter response')
    except (Exception, SystemExit) as e:
        print(f'  topic-fit qwen-flash fallback -> qwen-plus ({str(e)[:100]})', flush=True)
        chk = qwen(filter_msgs, model='qwen-plus', temperature=0.1)
    by_key = {}
    for r in (chk.get('results') or []):
        if isinstance(r, dict) and r.get('name'):
            by_key[_norm_name(r['name'])] = (bool(r.get('ok')), str(r.get('reason') or ''))
    kept, dropped = [], []
    for s in cands:
        res_pair = by_key.get(_norm_name(s))
        if res_pair and res_pair[0]:
            kept.append(s)
        else:
            reason = res_pair[1] if res_pair else 'not approved by topic filter'
            dropped.append(f'{s} ({reason})')
    return kept, dropped

def build_item_research_prompt(cfg, res, c, prev):
    if is_car_channel():
        return f"""Folge {cfg['ep']}: "{res.get('title')}". Auto auf {L('rank')} {c['rank']}: {c['name']}.
Frühere Folgen (Überschneidungen vermeiden): {json.dumps([p['cars'] for p in prev], ensure_ascii=False)}

Liefere geprüfte Fakten und Suchparameter für Wikimedia Commons. JSON (ein Objekt, alle Felder ausgefüllt):
{{"rank": {c['rank']}, "name": "vollständiger Name", "short": "kurzer Name für Einblendungen", "prefix": "2 Kleinbuchstaben Kürzel",
 "years": "1980 – 1990", "from": 1980, "to": 1990,
 "commons_queries": ["3-5 englische Suchbegriffe"], "commons_categories": ["Commons-Kategorien ohne 'Category:'"],
 "title_regex": "Regex für Dateinamen dieses Modells", "exclude_regex": "Regex für falsche Generationen/Modelle (oder leer)",
 "vl_description": "Aussehen und Erkennungsmerkmale dieser Generation", "chapter": "{L('rank')} {c['rank']}: Name",
 "facts": {{"bauzeit": "...", "motoren_leistung": "...", "besonderheiten": ["..."], "stueckzahl": "...", "geschichte": ["..."], "marktwert_dez_2026_eur": "z. B. 8.000 bis 12.000", "marktwert_hinweis": "Zustand"}},
 "confidence_notes": "wo Zahlen unsicher sind"}}"""
    return f"""Folge {cfg['ep']}: "{res.get('title')}". Unternehmen/Marke auf {L('rank')} {c['rank']}: {c['name']}.
Frühere Folgen (Überschneidungen vermeiden): {json.dumps([p['cars'] for p in prev], ensure_ascii=False)}

Liefere geprüfte Wirtschaftsfakten und Suchparameter für Wikimedia Commons (reale Fotos von Filialen, Firmenzentrale, Werken, ikonischen Produkten, historischen Schildern/Logos).
WICHTIG für title_regex: Halte den Regex breit genug für echte Dateinamen dieser Marke (z. B. Markenname), nicht zu eng!
JSON (ein Objekt, alle Felder ausgefüllt):
{{"rank": {c['rank']}, "name": "vollständiger Marken-/Firmenname", "short": "kurzer Name für Einblendungen (max 22 Zeichen)", "prefix": "2 Kleinbuchstaben Kürzel",
 "years": "z. B. 1927 – 2009 oder seit 1945", "from": 1927, "to": 2009,
 "commons_queries": ["4-6 praktische Suchbegriffe auf Deutsch und Englisch, z. B. Markenname + Filiale/Gebäude/Zentrale/Produkt/store/headquarters"],
 "commons_categories": ["2-4 echte Commons-Kategorien ohne 'Category:'"],
 "title_regex": "breiter Regex, der Dateinamen dieser Marke/Firma trifft",
 "exclude_regex": "Regex für falsche Homonyme/fremde Themen (oder leer)",
 "vl_description": "woran man echte Fotos dieser Firma/Marke/Produkte/Filialen/Logos erkennt",
 "chapter": "{L('rank')} {c['rank']}: Name",
 "facts": {{"gruendung": "Jahr und Ort", "bluetezeit": "Zeitraum des Höhepunkts", "kennzahlen": "Umsatz, Filialen oder Mitarbeiter auf dem Höhepunkt", "besonderheiten": ["ikonisches Produkt oder Geschäftsmodell", "Meilenstein 2", "Meilenstein 3"], "geschichte": ["Aufstieg ...", "Höhepunkt ...", "Krise/Wendepunkt ..."], "ende_oder_status": "Insolvenz/Ende mit Jahr oder heutiger Status (Stand Dez. 2026)", "headline_metric": "kurze prägnante Kennzahl für Einblendung (max 22 Zeichen, z. B. 14.000 Filialen oder Insolvenz 2009)", "headline_metric_sub": "kurze Einordnung (z. B. Höhepunkt oder Status heute)"}},
 "confidence_notes": "wo Zahlen unsicher sind"}}"""

def stage_research(ep, cfg):
    """Clean, linear, zero-warning research pipeline:
    A) Candidate pool (25-30) -> B) Strict topic filter -> C) Single-pass Wiki + Commons + VL verify ->
    D) Refill up to 3 batches -> E) Hard gate (fail fast if <10) -> F) Rank 10->1 & build facts -> research.json.
    """
    out = ep / 'research.json'
    if out.exists():
        return
    if is_new_format():
        import new_formats
        new_formats.stage_research(ep, cfg)
        return
    prev = prev_episodes()
    n_items = items_count()
    sysmsg = _research_sysmsg()
    prev_names = [x for p in prev for x in (p.get('cars') or [])]
    tried_keys = set()
    for nm in prev_names:
        tried_keys.update(_name_keys(nm))
    tried_names = list(prev_names)
    accepted = []          # list of (verified_name, meta_dict)
    accepted_keys = set()
    rejections = []
    header = {}
    max_batches = 7

    for batch_num in range(1, max_batches + 1):
        if len(accepted) >= n_items:
            break
        pool_size = 28 if batch_num == 1 else 24
        print(f'research batch {batch_num}/{max_batches}: requesting {pool_size} candidates (have {len(accepted)}/{n_items})', flush=True)
        excl_now = tried_names + [a[0] for a in accepted]
        raw = generate_candidate_pool(
            cfg, prev, sysmsg,
            exclude_names=excl_now,
            count=pool_size,
            need_header=(batch_num == 1),
            batch_num=batch_num,
        )
        if batch_num == 1:
            default_cat = ('Auto' if is_car_channel() else 'Marke') if LANG == 'de' else ('Car' if is_car_channel() else 'Brand')
            default_pl = ('Autos' if is_car_channel() else 'Marken') if LANG == 'de' else ('Cars' if is_car_channel() else 'Brands')
            default_era = '80er & 90er' if LANG == 'de' else '80s & 90s'
            header = {
                'topic': raw.get('topic') or cfg.get('topic') or '',
                'title': raw.get('title') or cfg.get('topic') or f'Top {n_items}',
                'category_word': raw.get('category_word') or default_cat,
                'plural': raw.get('plural') or default_pl,
                'era_badge': raw.get('era_badge') or default_era,
            }
            print('  topic/title:', header['title'], flush=True)
        raw_cands = _clean_candidate_list(raw.get('candidates') or raw.get('cars') or [], tried_keys | accepted_keys)
        print(f'  pool received: {len(raw_cands)} unique new candidates', flush=True)
        if len(raw_cands) < 10 and len(accepted) + len(raw_cands) < n_items + 4:
            print(f'  pool too small ({len(raw_cands)} < 10), retrying batch {batch_num} with stronger diversity prompt...', flush=True)
            extra_excl = excl_now + raw_cands
            extra_keys = tried_keys | accepted_keys | {k for c in raw_cands for k in _name_keys(c)}
            raw2 = generate_candidate_pool(
                cfg, prev, sysmsg,
                exclude_names=extra_excl,
                count=pool_size,
                need_header=False,
                batch_num=batch_num + 1,
                retry_note=f'Die vorherige Antwort enthielt nur {len(raw_cands)} neue Namen. Liefere diesmal UNBEDINGT mindestens {pool_size} KOMPLETT NEUE Namen außerhalb der Ausschlussliste!',
            )
            more = _clean_candidate_list(raw2.get('candidates') or raw2.get('cars') or [], extra_keys)
            raw_cands.extend(more)
            print(f'  retry added {len(more)} unique new candidates (total={len(raw_cands)})', flush=True)
        if not raw_cands:
            continue

        # Step B: Strict topic-fit filter
        topic_str = cfg.get('topic') or header.get('topic') or ''
        title_str = header.get('title') or topic_str
        kept, dropped = filter_candidates_by_topic(topic_str, title_str, raw_cands, sysmsg)
        for nm in raw_cands:
            if nm not in kept:
                tried_keys.update(_name_keys(nm))
                tried_names.append(nm)
        print(f'  topic-fit filter: {len(kept)}/{len(raw_cands)} kept', flush=True)
        if dropped:
            print('  dropped by topic filter:', '; '.join(dropped[:10]), flush=True)
            rejections.extend([f'topic:{d}' for d in dropped])

        # Step C: Single-pass verification (Wikipedia + Commons + VL)
        for cand in kept:
            if len(accepted) >= n_items:
                break
            ks = _name_keys(cand)
            if not ks or (ks & (tried_keys | accepted_keys)):
                continue
            tried_keys.update(ks)
            tried_names.append(cand)
            ok, info, meta = verify_candidate(cand, lang=LANG)
            if ok:
                accepted.append((cand, meta))
                accepted_keys.update(ks)
                print(f'  [ACCEPT {len(accepted)}/{n_items}] {cand} ({info})', flush=True)
            else:
                rejections.append(f'{cand}: {info}')
                print(f'  [REJECT] {cand} -> {info}', flush=True)

    # Step E: Hard gate — NEVER pass an unverified item
    if len(accepted) < n_items:
        acc_names = [a[0] for a in accepted]
        raise SystemExit(
            f'RESEARCH GATE FAILED: only {len(accepted)}/{n_items} verified items after {max_batches} batches. '
            f'Accepted: {json.dumps(acc_names, ensure_ascii=False)}. '
            f'Rejections: {json.dumps(rejections[-15:], ensure_ascii=False)}'
        )

    # Step F: Rank 10 -> 1 and build structured facts ONLY for the 10 verified items
    verified_names = [a[0] for a in accepted[:n_items]]
    rank_resp = qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': (
        f'Thema: "{header["title"]}" ({header["topic"]}).\n'
        f'Hier sind die exakt {n_items} verifizierten Einträge: {json.dumps(verified_names, ensure_ascii=False)}\n'
        f'Sortiere EXAKT diese {n_items} Einträge von {L("rank")} {n_items} bis {L("rank")} 1 '
        f'({L("rank")} 1 = bekanntestes/ikonischstes Beispiel, ideal als Rätsel im Intro). '
        'Verändere KEINEN Namen und füge KEINE neuen Namen hinzu.\n'
        f'Schreibe außerdem ein spannendes Intro-Rätsel für {L("rank")} 1 OHNE den Namen zu verraten.\n'
        f'JSON: {{"ranked": [{{"rank": {n_items}, "name": "..."}}, ..., {{"rank": 1, "name": "..."}}], '
        '"platz1_raetsel": "1-2 Sätze Hinweis auf Platz 1 ohne Namen", "platz1_raetsel_kurz": "kurze Rätselzeile max 36 Zeichen"}}'
    )}], model='qwen-plus', temperature=0.3)

    # Map ranked output strictly back to the exact verified names
    v_by_key = {_norm_name(v): v for v in verified_names}
    ordered_verified = []
    used_v = set()
    for r in sorted(rank_resp.get('ranked') or [], key=lambda x: -int(x.get('rank', 0))):
        vk = _norm_name(r.get('name', ''))
        if vk in v_by_key and vk not in used_v:
            ordered_verified.append(v_by_key[vk])
            used_v.add(vk)
    for v in verified_names:
        if _norm_name(v) not in used_v:
            ordered_verified.append(v)

    res = dict(header)
    res['platz1_raetsel'] = rank_resp.get('platz1_raetsel') or ''
    res['platz1_raetsel_kurz'] = rank_resp.get('platz1_raetsel_kurz') or ''
    res['wrong_topic'] = []

    def _normalize_item_detail(d, rk, vname):
        if not isinstance(d, dict):
            return None
        if isinstance(d.get('cars'), list) and d['cars'] and isinstance(d['cars'][0], dict):
            d = d['cars'][0]
        if not isinstance(d.get('facts'), dict) or not d['facts']:
            return None
        d = dict(d)
        d['rank'] = rk
        d['short_name'] = vname
        if not d.get('name'):
            d['name'] = vname
        if not d.get('short'):
            d['short'] = vname[:22]
        for k in ('commons_queries', 'commons_categories'):
            if isinstance(d.get(k), str):
                d[k] = [d[k]]
            elif not isinstance(d.get(k), list):
                d[k] = []
        return d

    def _build_batch_research_prompt(batch_entries):
        sample_item = build_item_research_prompt(cfg, res, batch_entries[0], prev)
        listing = json.dumps(batch_entries, ensure_ascii=False)
        return (
            f'Erstelle geprüfte Fakten-Objekte für EXAKT diese {len(batch_entries)} Einträge in EINEM JSON-Array "items":\n'
            f'{listing}\n\n'
            'Halte dich für JEDES Objekt im Array "items" exakt an dieses Schema und alle Regeln:\n'
            + sample_item +
            '\n\nAntworte NUR als JSON: {"items": [ { ... }, ... ]}'
        )

    ranked_pairs = [{'rank': n_items - idx, 'name': vname} for idx, vname in enumerate(ordered_verified)]
    detailed_by_rank = {}
    for b_start in range(0, len(ranked_pairs), 5):
        batch_entries = ranked_pairs[b_start:b_start + 5]
        try:
            br = qwen([
                {'role': 'system', 'content': sysmsg},
                {'role': 'user', 'content': _build_batch_research_prompt(batch_entries)},
            ], model='qwen-plus', temperature=0.3, max_tokens=6000)
            raw_items = br.get('items') or br.get('cars') or []
            by_rk = {}
            by_nm = {}
            for it in raw_items:
                if isinstance(it, dict):
                    if it.get('rank') is not None:
                        try: by_rk[int(it['rank'])] = it
                        except Exception: pass
                    if it.get('name'):
                        by_nm[_norm_name(it['name'])] = it
            for be in batch_entries:
                cand = by_rk.get(be['rank']) or by_nm.get(_norm_name(be['name']))
                norm = _normalize_item_detail(cand, be['rank'], be['name'])
                if norm is not None:
                    detailed_by_rank[be['rank']] = norm
        except (Exception, SystemExit) as e:
            print(f'  batch research ({len(batch_entries)} items) failed, falling back per-item: {str(e)[:120]}', flush=True)

    detailed = []
    for be in ranked_pairs:
        rk, vname = be['rank'], be['name']
        d = detailed_by_rank.get(rk)
        if d is None:
            print(f'  fallback single-item research for rank {rk}: {vname}', flush=True)
            raw_d = qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': build_item_research_prompt(cfg, res, {'rank': rk, 'name': vname}, prev)}], model='qwen-plus', temperature=0.3)
            d = _normalize_item_detail(raw_d, rk, vname)
            if d is None:
                d = dict(raw_d) if isinstance(raw_d, dict) else {}
                d['rank'] = rk; d['short_name'] = vname; d.setdefault('name', vname); d.setdefault('short', vname[:22])
                if not isinstance(d.get('facts'), dict):
                    d['facts'] = {'bauzeit' if is_car_channel() else 'gruendung': str(d.get('facts', ''))}
                for k in ('commons_queries', 'commons_categories'):
                    if not isinstance(d.get(k), list): d[k] = [d[k]] if isinstance(d.get(k), str) else []
        detailed.append(d)
        print('  facts', rk, d['name'], flush=True)

    # Unique 2-letter prefixes
    prefs = set()
    for i, c in enumerate(detailed):
        p_code = re.sub(r'[^a-z]', '', str(c.get('prefix', '')).lower())[:2] or 'c%d' % i
        while p_code in prefs:
            p_code += 'x'
        prefs.add(p_code)
        c['prefix'] = p_code

    # Fact-number polish pass (numbers/years only; never swaps out verified items)
    fc = qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': (
        f'Thema: "{res.get("title")}". Prüfe NUR sachliche Zahlen/Jahre (Bauzeiten/Gründungsjahre, Stückzahlen/Filialen/Umsatz, Marktwerte/Insolvenzjahre, Stand Dez. 2026) auf offensichtliche Fehler. '
        'Gib NUR JSON zurück: {"corrections": [{"rank": 10, "field": "facts.kennzahlen", "corrected_value": "...", "reason": "..."}]}\n\n'
        + json.dumps(detailed, ensure_ascii=False)
    )}], model='qwen-plus', temperature=0.2)
    res['factcheck_corrections'] = fc.get('corrections', [])
    by_rank = {int(c['rank']): c for c in detailed}
    for corr in res['factcheck_corrections']:
        tgt = by_rank.get(int(corr.get('rank', -1)))
        if not tgt or not corr.get('field') or corr.get('corrected_value') is None:
            continue
        parts = str(corr['field']).split('.')
        obj = tgt
        for p_k in parts[:-1]:
            if isinstance(obj, dict) and p_k in obj:
                obj = obj[p_k]
            else:
                obj = None; break
        if isinstance(obj, dict) and parts[-1] in obj:
            obj[parts[-1]] = corr['corrected_value']

    res['cars'] = sorted(detailed, key=lambda c: -int(c['rank']))
    # Save VL-verified Commons photo cache in a separate file (never bloat research.json / LLM prompts!)
    meta_by_key = {_norm_name(nm): m for nm, m in accepted}
    rv_cache = {}
    for c in res['cars']:
        m_info = meta_by_key.get(_norm_name(c.get('short_name') or c.get('name', ''))) or {}
        if m_info:
            entry = {
                'verified_titles': list(m_info.get('verified_titles') or []),
                'verified_vl': dict(m_info.get('verified_vl') or {}),
                'probe_titles': list(m_info.get('probe_titles') or []),
                'wiki_titles': list(m_info.get('wiki_titles') or []),
            }
            rv_cache[c['prefix']] = entry
            rv_cache[_norm_name(c.get('short_name') or c.get('name', ''))] = entry
    (ep / 'work/commons').mkdir(parents=True, exist_ok=True)
    jdump(ep / 'work/commons/research_verified.json', rv_cache)
    jdump(out, res)
    print('research:', res.get('title'))
    for c in res['cars']:
        f = c.get('facts'); f = f if isinstance(f, dict) else {}
        metric = f.get('marktwert_dez_2026_eur') if is_car_channel() else (f.get('headline_metric') or f.get('ende_oder_status') or f.get('kennzahlen'))
        print(' ', c['rank'], c['name'], c.get('years'), '|', metric)

# ---------------------------------------------------------------- 2 script
def _slim_research_for_llm(R):
    """Strip internal/media-search fields before sending research to LLMs (keeps prompts lean & well under token limits)."""
    drop_top = {'factcheck_corrections', 'wrong_topic'}
    drop_item = {'verified_titles', 'verified_vl', 'probe_titles', 'wiki_titles', 'commons_queries', 'commons_categories', 'title_regex', 'exclude_regex', 'vl_description'}
    slim = {k: v for k, v in (R or {}).items() if k not in drop_top and k != 'cars'}
    slim['cars'] = [{k: v for k, v in c.items() if k not in drop_item} for c in (R or {}).get('cars', [])]
    return slim

def build_script_prompts(ep_num, R, example, variety_profile=None):
    ch_name = channel_name()
    li = SUPPORTED_LANGUAGES[LANG]
    if is_car_channel():
        rules = f"""Regeln (wie in Folge 2 und 3):
- 12 Segmente: seg_00_intro, seg_01_platz10 … seg_10_platz1, seg_11_outro. Jedes Segment = Liste von Sätzen (Feld "text").
- Intro (~100 Wörter): atmosphärischer Einstieg mit Alltagsszene, Ankündigung des Countdowns von Platz zehn bis Platz eins, "Mit echten Zahlen: Bauzeit, …, Stückzahlen, und was sie heute kosten.", Rätsel auf Platz eins OHNE Namen, "Welcher das ist, verrate ich ganz am Ende."
- Jedes Auto-Segment (~125–140 Wörter, 9–11 Sätze): beginnt mit "Platz {{10:|zehn:}} der/das …", dann Geschichte, Technik, Besonderheiten, Stückzahlen, Ende der Bauzeit, heutiger Marktwert in Euro.
- Outro (~75 Wörter): Zusammenfassung, Frage an die Zuschauer, Bitte um Kommentare, Abo-Bitte, "Bis zum nächsten Mal, hier auf {ch_name}."
- Ton: ruhiger Doku-Erzähler, lebendig und sachlich, kein Hype, keine Floskeln wie "Tauche ein", "unglaublich", "Legendär!". Kurze Sätze, gesprochene Sprache.
- Zahlen, Jahreszahlen, Abkürzungen, Modellbezeichnungen mit Ziffern werden als {{Anzeige|gesprochen}} geschrieben, z. B. {{1985|neunzehnhundertfünfundachtzig}}, {{80er|Achtziger}}, {{2,3|zwei Komma drei}}, {{5.500 bis 7.500 Euro.|fünfeinhalb- bis siebeneinhalbtausend Euro.}}, {{115 PS.|hundertfünfzehn Pferdestärken.}}, {{B2|Be zwei}}. Im gesprochenen Teil NIE Ziffern.
- Gesamtlänge ca. 1400–1500 Wörter (ergibt ca. 9,5–10,5 Minuten).
- Nur belegte Fakten aus der Recherche; bei unsicheren Zahlen vorsichtig formulieren ("rund", "etwa")."""
        ex_block = f"""Beispiel aus Folge 3 (Stil exakt übernehmen, Inhalt neu):
{json.dumps(example, ensure_ascii=False, indent=1)}"""
    else:
        niche = CHANNEL.get('niche', 'Business-Dokumentation')
        rules = f"""Regeln für den Kanal "{ch_name}" ({niche}):
- 12 Segmente: seg_00_intro, seg_01_platz10 … seg_10_platz1, seg_11_outro. Jedes Segment = Liste von Sätzen (Feld "text").
- Intro (~100 Wörter): atmosphärischer Einstieg mit Alltagsszene aus der damaligen Zeit, Ankündigung des Countdowns von {L('rank')} zehn bis {L('rank')} eins, Ankündigung echter Zahlen (Gründung, Höhepunkt, Umsatz oder Filialen, und was am Ende passierte), Rätsel auf {L('rank')} eins OHNE den Namen zu nennen, und der Satz, dass es ganz am Ende aufgelöst wird.
- Jedes der 10 Unternehmens-/Marken-Segmente MUSS 125–145 Wörter (9–11 ausführliche, flüssige Sätze) lang sein — KEINE kurzen 60-Wort-Zusammenfassungen! Beginnt mit "{L('rank')} {{10:|zehn:}} …" (in {li['name']}), dann Gründung und Aufstieg, ikonische Produkte oder Geschäftsmodell, Höhepunkt mit konkreten Zahlen (Umsatz, Filialen, Mitarbeiter), Wendepunkt/Krise und Ende oder heutiger Status.
- Outro (~75–90 Wörter): prägnante Zusammenfassung, Frage an die Zuschauer, Bitte um Kommentare, Abo-Bitte, und Verabschiedung im Namen von "{ch_name}".
- Ton: ruhiger, seriöser Wirtschafts- und Doku-Erzähler, lebendig und sachlich, kein Hype, keine Floskeln wie "Tauche ein", "unglaublich", "Legendär!". Kurze Sätze, gesprochene Sprache.
- Zahlen, Jahreszahlen, Währungen und Abkürzungen werden als {{Anzeige|gesprochen}} geschrieben, z. B. {{1985|neunzehnhundertfünfundachtzig}}, {{80er|Achtziger}}, {{14.000 Filialen|vierzehntausend Filialen}}, {{10 Milliarden Euro|zehn Milliarden Euro}}, {{DM|D-Mark}}, {{AG|A Ge}} (in der Zielsprache {li['name']}). Im gesprochenen Teil NIE Ziffern.
- Gesamtlänge ZWINGEND ca. 1400–1550 Wörter (ergibt ca. 9,5–10,5 Minuten Doku-Länge).
- Nur belegte Fakten aus der Recherche; bei unsicheren Zahlen vorsichtig formulieren ("rund", "etwa")."""
        ex_block = f"""Format-Referenz für Rhythmus und {{Anzeige|gesprochen}}-Syntax (NUR Struktur/Syntax übernehmen, NICHT das alte Thema oder alte Kanalnamen):
{json.dumps(example, ensure_ascii=False, indent=1)}"""
    sysmsg = (f'Du schreibst Doku-Sprechertexte für den YouTube-Kanal "{ch_name}" in {li["name"]}. '
              'Antworte nur als JSON.') + lang_directive()
    v_block = ('\n\n' + format_script_variety_block(variety_profile) + '\n') if variety_profile else ''
    user = f"""Schreibe den Sprechertext für Folge {ep_num} "{R['title']}".
{rules}{v_block}

{ex_block}

Recherche:
{json.dumps(_slim_research_for_llm(R), ensure_ascii=False)}

Ausgabe-JSON: {{"lang": "{LANG}", "segments": [{{"id": "seg_00_intro", "kind": "intro", "text": ["satz", ...]}}, ...]}}"""
    if is_new_format():
        user += chr(10)+chr(10) + _new_format_script_rules()
    return sysmsg, user


def _new_format_script_rules():
    fmt = CHANNEL.get('format')
    common = (
        'FORMAT OVERRIDE: Ignore company, brand, revenue, store-count and founding-story instructions above '
        'when they do not fit this channel. Keep exactly 12 segments and the {display|spoken} syntax. '
        'Use ONLY facts and numbers that are present in the research JSON. Never invent a number, date, price or cause. '
        'If a figure is missing, do not guess it.'
    )
    extra = {
        'country_rankings': (
            ' This is a country ranking by one measured indicator. Each item segment must state the country, its rank, '
            'the exact value, the unit, and the data date/source from the research. Compare neighbouring ranks briefly. '
            'Do not turn countries into companies.'
        ),
        'mystery_places': (
            ' This is a documentary countdown of mysteries and unusual places. Explain what is known, what remains uncertain, '
            'and why the place is unusual. Do not present speculation as fact.'
        ),
        'famous_disasters': (
            ' This is a respectful, factual countdown of accidents and disasters. Explain causes using official findings. '
            'No sensationalism, no gore, no jokes about victims. Mention human cost only factually if it is in the research.'
        ),
        'old_prices': (
            ' This compares historical German prices with today via the Deutsche Mark conversion 1 euro = 1.95583 DM '
            'and Destatis consumer-price inflation. Each item must state the historical price, unit, date, source, '
            'the euro equivalent at the fixed conversion, and the inflation-adjusted value for the stated comparison date. '
            'Do not present the inflation-adjusted value as a current shelf price.'
        ),
    }.get(fmt, '')
    return common + extra


def _spoken_word_count(res):
    total = 0
    for seg in (res or {}).get('segments', []):
        for sent in seg.get('text', []):
            spoken = re.sub(r'\{([^{}|]*)\|([^{}]*)\}', lambda m: m.group(2), str(sent))
            total += len(spoken.split())
    return total


def apply_length_budget(user, b):
    """Rewrite the default word-count rules in the script prompt for a custom target length. Keep 10 items."""
    repl = [
        ('- Intro (~100 Wörter):', f'- Intro (~{b["intro"]} Wörter):'),
        ('- Jedes Auto-Segment (~125–140 Wörter, 9–11 Sätze):', f'- Jedes Auto-Segment (~{b["item_lo"]}–{b["item_hi"]} Wörter, {b["item_sents"]}–{b["item_sents"] + 2} Sätze):'),
        ('- Outro (~75 Wörter):', f'- Outro (~{b["outro"]} Wörter):'),
        ('- Gesamtlänge ca. 1400–1500 Wörter (ergibt ca. 9,5–10,5 Minuten).',
         f'- Gesamtlänge ca. {int(b["total"] * 0.95)}–{int(b["total"] * 1.05)} Wörter (ergibt ca. {b["minutes"]:g} Minuten). Alle 10 Plätze bleiben erhalten; die Länge wird über die Länge jedes Segments gesteuert.'),
        ('- Intro (~100 Wörter): atmosphärischer Einstieg mit Alltagsszene aus der damaligen Zeit', f'- Intro (~{b["intro"]} Wörter): atmosphärischer Einstieg mit Alltagsszene aus der damaligen Zeit'),
        ('MUSS 125–145 Wörter (9–11 ausführliche, flüssige Sätze) lang sein — KEINE kurzen 60-Wort-Zusammenfassungen!',
         f'MUSS {b["item_lo"]}–{b["item_hi"]} Wörter ({b["item_sents"]}–{b["item_sents"] + 2} flüssige Sätze) lang sein!'),
        ('- Outro (~75–90 Wörter):', f'- Outro (~{b["outro"]} Wörter):'),
        ('- Gesamtlänge ZWINGEND ca. 1400–1550 Wörter (ergibt ca. 9,5–10,5 Minuten Doku-Länge).',
         f'- Gesamtlänge ZWINGEND ca. {int(b["total"] * 0.95)}–{int(b["total"] * 1.05)} Wörter (ergibt ca. {b["minutes"]:g} Minuten Doku-Länge). Alle 10 Plätze bleiben erhalten.'),
    ]
    for a_, b_ in repl:
        user = user.replace(a_, b_)
    user += (
        f'\n\nSTRIKTES LÄNGENZIEL (höchste Priorität): Das Beispiel oben hat eine andere Länge — übernimm NUR den Stil, NICHT die Länge! '
        f'Schreibe insgesamt ca. {b["total"]} gesprochene Wörter (erlaubt: {int(b["total"] * 0.92)}–{int(b["total"] * 1.08)} Wörter): '
        f'Intro ~{b["intro"]} Wörter, jedes der 10 Platz-Segmente {b["item_lo"]}–{b["item_hi"]} Wörter, Outro ~{b["outro"]} Wörter.'
    )
    return user

def stage_script(ep, cfg):
    out = ep / 'script_de.json'
    if out.exists(): print('script cached'); return
    R = jload(ep / 'research.json')
    ex = jload(BUILDER / 'style_examples' / CHANNEL.get('style_example', 'blech_asphalt/script_de.json'))['segments']
    example = {s['id']: s['text'] for s in ex if s['id'] in ('seg_00_intro', 'seg_01_platz10', 'seg_11_outro')}
    vp = ensure_variety_profile(ep, cfg)
    sysmsg, user = build_script_prompts(cfg['ep'], R, example, variety_profile=vp)
    _budget = None
    if cfg.get('length_minutes') not in (None, '', 'auto'):
        _budget = length_plan.documentary_budget(float(cfg['length_minutes']), LANG)
        user = apply_length_budget(user, _budget)
        print(f"length target {_budget['minutes']:g} min -> script budget ~{_budget['total']} words ({LANG}, {_budget['wpm']} wpm), item {_budget['item_lo']}-{_budget['item_hi']} words", flush=True)
    res = None
    last_err = None
    for attempt in range(3):
        u_msg = user if attempt == 0 else (
            user + f'\n\nWICHTIG (Korrektur): Deine letzte Antwort hatte nicht exakt 12 Segmente ({last_err}). '
            'Liefere UNBEDINGT genau 12 Segmente: seg_00_intro, seg_01_platz10, seg_02_platz9, seg_03_platz8, '
            'seg_04_platz7, seg_05_platz6, seg_06_platz5, seg_07_platz4, seg_08_platz3, seg_09_platz2, seg_10_platz1, seg_11_outro.'
        )
        cand = qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': u_msg}],
                    model='qwen-max', temperature=0.6 if attempt else 0.7, max_tokens=8192)
        try:
            res = script_fix(cand)
            break
        except Exception as e:
            last_err = e
            print(f'script attempt {attempt+1} invalid ({e}), retrying...', flush=True)
    if res is None:
        raise SystemExit(f'stage_script failed after 3 attempts: {last_err}')
    n = sum(len(' '.join(s['text']).split()) for s in res['segments'])
    if _budget is None and not is_car_channel() and n < 1200:
        print(f'script too short ({n} words < 1200), running expansion pass...', flush=True)
        exp_user = (
            f'Der folgende Doku-Sprechertext hat nur {n} Wörter und ist zu kurz für ein 9–10-Minuten-Video.\n'
            'Erweitere JEDES der 10 Platz-Segmente (seg_01_platz10 bis seg_10_platz1) auf 125–145 Wörter (9–11 Sätze) '
            'mit konkreten historischen Details, Produkten, Zahlen und Wendepunkten aus der Recherche, sodass der gesamte Text ca. 1400–1500 Wörter hat.\n'
            'Behalte exakt die 12 Segment-IDs, den ruhigen Doku-Ton und die {Anzeige|gesprochen}-Syntax bei (im gesprochenen Teil NIE Ziffern).\n\n'
            f'Aktueller Entwurf:\n{json.dumps(res, ensure_ascii=False)}\n\n'
            f'Recherche:\n{json.dumps(_slim_research_for_llm(R), ensure_ascii=False)}\n\n'
            f'Ausgabe-JSON: {{"lang": "{LANG}", "segments": [{{"id": "seg_00_intro", "kind": "intro", "text": ["satz", ...]}}, ...]}}'
        )
        res2 = qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': exp_user}],
                    model='qwen-max', temperature=0.7, max_tokens=8192)
        try:
            res2 = script_fix(res2)
            n2 = sum(len(' '.join(s['text']).split()) for s in res2['segments'])
            if n2 > n:
                res, n = res2, n2
        except Exception as e:
            print('script expansion skipped:', e, flush=True)
    if _budget is not None:
        n = _spoken_word_count(res)
        for pass_i in range(3):
            if 0.94 * _budget['total'] <= n <= 1.06 * _budget['total']:
                break
            targets = {}
            counts = {}
            for seg in res['segments']:
                c = _spoken_word_count({'segments': [seg]})
                counts[seg['id']] = c
                if seg['id'] == 'seg_00_intro':
                    targets[seg['id']] = _budget['intro']
                elif seg['id'] == 'seg_11_outro':
                    targets[seg['id']] = _budget['outro']
                else:
                    targets[seg['id']] = int(round((_budget['item_lo'] + _budget['item_hi']) / 2))
            ranked = sorted(res['segments'], key=lambda seg: abs(counts[seg['id']] - targets[seg['id']]), reverse=True)
            focus = [seg['id'] for seg in ranked if abs(counts[seg['id']] - targets[seg['id']]) >= 4] or [seg['id'] for seg in ranked[:6]]
            focus_lines = '\n'.join(
                f"- {sid}: jetzt {counts[sid]} gesprochene Wörter, Ziel {targets[sid]} gesprochene Wörter"
                for sid in focus
            )
            direction = 'erweitere' if n < _budget['total'] else 'kürze'
            fix_user = (
                f'Der folgende Doku-Sprechertext hat {n} gesprochene Wörter, Ziel sind STRIKT ca. {_budget["total"]} gesprochene Wörter '
                f'(Video ca. {_budget["minutes"]:g} Minuten). Bitte {direction} vor allem die Segmente, die am weitesten vom Ziel entfernt sind.\n'
                f'Ändere NUR diese Segmente und gib trotzdem alle 12 Segmente zurück. Die übrigen Segmente unverändert lassen.\n'
                f'{focus_lines}\n'
                'Behalte exakt die 12 Segment-IDs, alle 10 Plätze, den ruhigen Doku-Ton '
                'und die {Anzeige|gesprochen}-Syntax bei (im gesprochenen Teil NIE Ziffern). Nur belegte Fakten aus der Recherche.\n\n'
                f'Aktueller Entwurf:\n{json.dumps(res, ensure_ascii=False)}\n\n'
                f'Recherche:\n{json.dumps(_slim_research_for_llm(R), ensure_ascii=False)}\n\n'
                f'Ausgabe-JSON: {{"lang": "{LANG}", "segments": [{{"id": "seg_00_intro", "kind": "intro", "text": ["satz", ...]}}, ...]}}'
            )
            print(f'length adjust pass {pass_i+1}: script {n} spoken words vs target {_budget["total"]}, focus {focus}', flush=True)
            try:
                res2 = script_fix(qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': fix_user}],
                                       model='qwen-max', temperature=0.4, max_tokens=8192))
                by_id = {seg['id']: seg for seg in res2['segments']}
                merged = {'lang': res.get('lang', LANG), 'segments': []}
                for seg in res['segments']:
                    cand = by_id.get(seg['id'])
                    merged['segments'].append(cand if seg['id'] in focus and cand else seg)
                n2 = _spoken_word_count(merged)
                if abs(n2 - _budget['total']) < abs(n - _budget['total']):
                    res, n = merged, n2
                    print(f'length adjust pass {pass_i+1} result: {n} spoken words', flush=True)
                else:
                    print(f'length adjust pass {pass_i+1} result: kept {n} spoken words (candidate {n2})', flush=True)
                    break
            except Exception as e:
                print(f'length adjust pass {pass_i+1} skipped:', e, flush=True)
                break
        if n > 1.06 * _budget['total']:
            before = n
            n = trim_script_to_budget(res, _budget)
            print(f'length trim: {before} -> {n} spoken words (target {_budget["total"]})', flush=True)
    jdump(out, res)
    print('script segments', len(res['segments']), 'words', n)


def _sentence_spoken_words(sent):
    spoken = re.sub(r'\{([^{}|]*)\|([^{}]*)\}', lambda m: m.group(2), str(sent))
    return len(spoken.split())


def trim_script_to_budget(res, budget):
    """Drop whole sentences from the segments furthest over their target until the
    spoken-word count is within about 3% of the budget. Never removes the first
    sentence of a segment and keeps at least 3 sentences per segment."""
    segs = res.get('segments') or []
    targets = {}
    for seg in segs:
        if seg['id'] == 'seg_00_intro':
            targets[seg['id']] = budget['intro']
        elif seg['id'] == 'seg_11_outro':
            targets[seg['id']] = budget['outro']
        else:
            targets[seg['id']] = int(round((budget['item_lo'] + budget['item_hi']) / 2))

    def seg_words(seg):
        return sum(_sentence_spoken_words(x) for x in seg.get('text') or [])

    total = sum(seg_words(seg) for seg in segs)
    guard = 0
    while total > 1.03 * budget['total'] and guard < 500:
        guard += 1
        best = None
        for seg in segs:
            text = seg.get('text') or []
            if len(text) <= 3:
                continue
            over = seg_words(seg) - targets[seg['id']]
            for i in range(1, len(text)):
                w = _sentence_spoken_words(text[i])
                if w <= 0 or total - w < 0.97 * budget['total']:
                    continue
                score = (over, i)
                if best is None or score > best[0]:
                    best = (score, seg, i, w)
        if best is None:
            break
        _, seg, i, w = best
        del seg['text'][i]
        total -= w
    return total


def script_fix(res):
    ids = ['seg_00_intro'] + ['seg_%02d_platz%d' % (i, 11 - i) for i in range(1, 11)] + ['seg_11_outro']
    segs = res['segments']
    assert len(segs) == 12, f'expected 12 segments, got {len(segs)}'
    for s, i in zip(segs, ids):
        s['id'] = i; s.setdefault('kind', 'intro' if 'intro' in i else 'outro' if 'outro' in i else 'car')
        if isinstance(s['text'], str): s['text'] = re.split(r'(?<=[.!?])\s+', s['text'])
    return res

# ---------------------------------------------------------------- 3 images
def add_pages(F, car, pages, rx, ex, min_w=1200, ar_min=1.25, ar_max=2.0, allow_png=False):
    have = {c['title'] for c in F}; n = 0
    for p in pages:
        ii = (p.get('imageinfo') or [None])[0]
        if not ii or p['title'] in have: continue
        if BAD_EXT_RE.search(p['title']) or (allow_png and WIKI_ICON_RE.search(p['title'])): continue
        if rx and not rx.search(p['title']): continue
        if ex and ex.search(p['title']): continue
        em = ii.get('extmetadata', {}); lic = em.get('LicenseShortName', {}).get('value', '').strip()
        mime = ii.get('mime', '').lower()
        mime_ok = ('jpeg' in mime) or (allow_png and 'png' in mime)
        if not mime_ok or ii['width'] < min_w: continue
        ar = ii['width'] / max(1, ii['height'])
        if not (ar_min <= ar <= ar_max) or not OKL.match(lic): continue
        F.append(dict(car=car, title=p['title'], w=ii['width'], h=ii['height'], lic=lic, author=clean(em.get('Artist', {}).get('value', '')),
                      url=ii['url'], thumb=ii.get('thumburl') or ii['url'], page=ii['descriptionurl'],
                      desc=clean(em.get('ImageDescription', {}).get('value', ''))[:300]))
        have.add(p['title']); n += 1
    return n

def wiki_article_photos(F, car_prefix, name, lang='de', ex=None, **kw):
    core = core_brand_name(name)
    wfiles = []
    for wl in list(dict.fromkeys([lang, 'en'])):
        ok_wl, _, wt = _wiki_check_lang(name, core, wl)
        if ok_wl and wt:
            wfiles.extend(wiki_article_file_titles(wt, wl))
    wfiles = list(dict.fromkeys(wfiles))[:80]
    n = 0
    for i in range(0, len(wfiles), 40):
        js = api_get(dict(action='query', format='json', titles='|'.join(wfiles[i:i+40]),
                          prop='imageinfo', iiprop='url|size|extmetadata|mime', iiurlwidth=640), retries=4)
        n += add_pages(F, car_prefix, (js.get('query') or {}).get('pages', {}).values(), None, ex, allow_png=True, **kw)
        time.sleep(0.2)
    return n

def commons_search(F, car, rx, ex, queries, **kw):
    n = 0
    for q in queries:
        js = api_get(dict(action='query', format='json', generator='search', gsrnamespace=6, gsrlimit=50, gsrsearch=q,
                          prop='imageinfo', iiprop='url|size|extmetadata|mime', iiurlwidth=640))
        n += add_pages(F, car, (js.get('query') or {}).get('pages', {}).values(), rx, ex, **kw); time.sleep(0.5)
    return n

def commons_cat(F, car, rx, ex, cats, max_items=40, **kw):
    n = 0
    for cat in cats:
        if n >= max_items: break
        files, subs, cont = [], [], {}
        for _ in range(2):
            js = api_get(dict(action='query', format='json', list='categorymembers', cmtitle='Category:' + cat, cmlimit=200, cmtype='file|subcat', **cont))
            for m in (js.get('query') or {}).get('categorymembers', []):
                (subs if m['title'].startswith('Category:') else files).append(m['title'])
            if 'continue' in js and len(files) < 160: cont = js['continue']
            else: break
        for s in subs[:10]:
            if len(files) >= 160: break
            js = api_get(dict(action='query', format='json', list='categorymembers', cmtitle=s, cmlimit=100, cmtype='file'))
            files += [m['title'] for m in (js.get('query') or {}).get('categorymembers', [])]
        files = list(dict.fromkeys(files))[:160]
        for i in range(0, len(files), 40):
            if n >= max_items: break
            js = api_get(dict(action='query', format='json', titles='|'.join(files[i:i+40]), prop='imageinfo', iiprop='url|size|extmetadata|mime', iiurlwidth=640))
            n += add_pages(F, car, (js.get('query') or {}).get('pages', {}).values(), rx, ex, **kw); time.sleep(0.35)
    return n

def dl(url, dst, retries=5):
    for k in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as resp:
                data = resp.read()
            if not data:
                time.sleep(2 * (k + 1))
                continue
            Path(dst).write_bytes(data)
            return True
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return False
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(_retry_after_seconds(e.headers, min(45.0, 4.0 * (2 ** k))))
                continue
            return False
        except Exception:
            time.sleep(min(30.0, 3.0 * (k + 1)))
    return False

def _download_verified_photo(c, dst):
    from PIL import Image
    thumb_1600 = None
    info = api_get(dict(action='query', format='json', titles=c['title'], prop='imageinfo', iiprop='url', iiurlwidth=1600), retries=4)
    for p in (info.get('query') or {}).get('pages', {}).values():
        ii = (p.get('imageinfo') or [{}])[0]
        thumb_1600 = ii.get('thumburl') or ii.get('url')
        if thumb_1600:
            break
    orig = c.get('url')
    # Prefer original CDN file when <= 2400px wide (avoids dynamic thumbnailer 429s), else 1600px thumb first, with automatic fallback
    urls = [orig, thumb_1600] if (c.get('w', 0) <= 2400) else [thumb_1600, orig]
    urls = [u for u in dict.fromkeys(urls) if u]
    for u in urls:
        if not dl(u, dst):
            continue
        try:
            with Image.open(dst) as raw_im:
                im = raw_im.convert('RGB')
                if im.width < 600 or im.height < 350:
                    raise ValueError(f'too small: {im.width}x{im.height}')
                im.save(dst, quality=92)
            return True
        except Exception:
            Path(dst).unlink(missing_ok=True)
    return False

def build_vl_prompt(item):
    if is_car_channel():
        return (
            f"Du prüfst Fotos für ein YouTube-Video über: {item['name']} ({item.get('years','')}). Erkennungsmerkmale: {item.get('vl_description','')}\n"
            "Für jedes Bild (in Reihenfolge, nummeriert ab 0) beurteile: correct_model (genau dieses Modell/diese Generation, keine anderen Generationen), "
            "body_ok (richtige Karosserieform, z. B. Cabrio/Kombi/Geländewagen falls im Namen), exterior (Außenansicht, das ganze Auto gut sichtbar, kein reiner Innenraum/Detail/Motor), "
            "watermark (Wasserzeichen, eingeblendeter Text, Zeitstempel, Rahmen), quality (1-5: Schärfe, Belichtung, Bildwirkung), "
            "is_photo (echtes Foto, keine Zeichnung/Modellauto/Spielzeug). Antworte nur JSON: "
            '{"items":[{"i":0,"correct_model":true,"body_ok":true,"exterior":true,"watermark":false,"is_photo":true,"quality":4,"note":""}]}'
        )
    short_n = item.get('short_name') or ''
    label_n = f"{short_n} / {item['name']}" if (short_n and short_n.lower() != str(item['name']).lower()) else item['name']
    if is_new_format():
        subject = {
            'country_rankings': 'das Land bzw. einen klar erkennbaren Ort, eine Landschaft, Stadt oder ein Wahrzeichen DIESES Landes',
            'mystery_places': 'genau diesen Ort, dieses Bauwerk, diese Insel oder diesen Fund',
            'famous_disasters': 'genau dieses Ereignis, den Ort, Wracks, Schäden oder Archivaufnahmen DIESES Ereignisses',
            'old_prices': 'genau dieses Produkt oder diesen Gegenstand',
        }.get(CHANNEL.get('format'), 'genau dieses Motiv')
        return (
            f"Du prüfst Fotos für eine YouTube-Dokumentation. Gesuchtes Motiv: {label_n}. Es muss {subject} zeigen. "
            f"Erkennungsmerkmale: {item.get('vl_description','')}\n"
            "Nutze Dateinamen und Beschreibungen als Kontext. Lehne Fotos eines anderen Landes, Ortes, Ereignisses oder Produkts ab. "
            "Für jedes Bild (in Reihenfolge, nummeriert ab 0) beurteile: "
            "correct_subject (zeigt wirklich das gesuchte Motiv, nicht ein anderes), "
            "framing_ok (brauchbarer 16:9-Ausschnitt, Motiv erkennbar), "
            "watermark (Wasserzeichen oder störender eingeblendeter Text), "
            "is_usable (echtes Foto oder brauchbare historische Aufnahme, kein leeres Diagramm), "
            "quality (1-5). Antworte nur JSON: "
            '{"items":[{"i":0,"correct_subject":true,"framing_ok":true,"watermark":false,"is_usable":true,"quality":4,"note":""}]}'
        )
    return (
        f"Du prüfst Fotos für eine YouTube-Business-Dokumentation über das Unternehmen / die Marke: {label_n} ({item.get('years','')}). "
        f"Erkennungsmerkmale: {item.get('vl_description','')}\n"
        "Nutze die mitgelieferten Wikimedia-Dateinamen/Beschreibungen als Kontext, um historische Firmensitze, Filialen, Fabriken, Kataloge und Produkte dieser Marke korrekt zu erkennen (auch wenn kein großes Logo im Bild steht) — lehne aber klar unpassende Motive (z. B. Gräber, fremde Personen, zufällige Straßen ohne Bezug) ab.\n"
        "Für jedes Bild (in Reihenfolge, nummeriert ab 0) beurteile: "
        "correct_subject (zeigt das Bild wirklich diese Firma, Marke, Filiale, Zentrale, Fabrik, ein ikonisches Produkt oder ein echtes historisches Schild/Logo dieses Unternehmens — KEIN fremdes Unternehmen, kein Grab, kein zufälliges Straßenbild, kein unzusammenhängendes Objekt), "
        "framing_ok (brauchbarer Bildausschnitt für ein 16:9-Video, Hauptmotiv klar erkennbar, nicht stark abgeschnitten), "
        "watermark (Stock-Wasserzeichen, eingeblendeter Copyright-Text, Datumsstempel, störender Rahmen), "
        "is_usable (echtes Foto oder hochwertiges historisches Produkt-/Schild-/Werbefoto — keine grobe Zeichnung, kein unleserlicher Text-Screenshot, kein leeres Diagramm), "
        "quality (1-5: Schärfe, Belichtung, dokumentarische Bildwirkung). Antworte nur JSON: "
        '{"items":[{"i":0,"correct_subject":true,"framing_ok":true,"watermark":false,"is_usable":true,"quality":4,"note":""}]}'
    )

MAX_VL_BATCH = 6

def _encode_vl_image_bytes(p_path):
    from PIL import Image
    with Image.open(p_path) as im:
        im = im.convert('RGB')
        im.thumbnail((576, 576))
        buf = io.BytesIO()
        im.save(buf, format='JPEG', quality=72, optimize=True)
        return buf.getvalue()

def vl_check(car, items):
    if not items:
        return {}
    if len(items) > MAX_VL_BATCH:
        merged = {}
        for s_i in range(0, len(items), MAX_VL_BATCH):
            merged.update(vl_check(car, items[s_i:s_i + MAX_VL_BATCH]))
        return merged
    prompt = build_vl_prompt(car)
    if not is_car_channel():
        meta_lines = []
        for local_i, it in enumerate(items):
            if len(it) >= 3 and it[2]:
                meta_lines.append(f"Bild {local_i}: {it[2]}")
        if meta_lines:
            prompt = prompt + "\n\nWikimedia-Kontext zu den Bildern:\n" + "\n".join(meta_lines)
    content = [{'type': 'text', 'text': prompt}]
    for local_i, it in enumerate(items):
        orig_idx, p_path = it[0], it[1]
        try:
            raw = _encode_vl_image_bytes(p_path)
        except Exception:
            raw = Path(p_path).read_bytes()
        content.append({'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(raw).decode()}})
    try:
        r = qwen([{'role': 'user', 'content': content}], model='qwen3-vl-plus', temperature=0.1, retries=3)
        out = {}
        for x in r.get('items', []):
            li = int(x['i'])
            if 0 <= li < len(items):
                out[items[li][0]] = x
        return out
    except SystemExit as e:
        if len(items) > 1:
            mid = len(items) // 2
            print(f'VL batch({len(items)}) failed, splitting -> {mid}+{len(items)-mid}: {str(e)[:120]}', flush=True)
            res = {}
            res.update(vl_check(car, items[:mid]))
            res.update(vl_check(car, items[mid:]))
            return res
        print('VL single-image error', e, flush=True)
        return {}

def _fetch_titles_to_pool(F, car_prefix, titles, min_w=800, ar_min=1.0, ar_max=2.5, allow_png=True):
    """Fetch full imageinfo for exact Commons File: titles (immune to regex/search drift)."""
    titles = [t for t in dict.fromkeys(titles or []) if t]
    if not titles:
        return 0
    added = 0
    for i in range(0, len(titles), 40):
        js = api_get(dict(
            action='query', format='json', titles='|'.join(titles[i:i+40]),
            prop='imageinfo', iiprop='url|size|extmetadata|mime', iiurlwidth=800,
        ), retries=5)
        added += add_pages(
            F, car_prefix, (js.get('query') or {}).get('pages', {}).values(),
            None, None, min_w=min_w, ar_min=ar_min, ar_max=ar_max, allow_png=allow_png,
        )
    return added

def stage_images(ep, cfg, per_car=9):
    from PIL import Image, ImageStat, ImageFilter
    R = jload(ep / 'research.json'); C = ep / 'work/commons'
    rv_cache = jload(C / 'research_verified.json', {})
    def _rv_for(car):
        return rv_cache.get(car['prefix']) or rv_cache.get(_norm_name(car.get('short_name') or car.get('name', ''))) or {}
    Ff = C / 'candidates.json'; F = jload(Ff, [])
    done = jload(C / 'searched.json', [])
    min_w_init = 1200 if is_car_channel() else 800
    ar_min_init, ar_max_init = (1.25, 2.0) if is_car_channel() else (1.05, 2.4)
    allow_png = not is_car_channel()
    for car in R['cars']:
        if car['prefix'] in done: continue
        rx = re.compile(car['title_regex'], re.I) if car.get('title_regex') else None
        ex = re.compile(car['exclude_regex'], re.I) if car.get('exclude_regex') else None
        rv = _rv_for(car)
        v_titles = rv.get('verified_titles') or car.get('verified_titles') or []
        p_titles = rv.get('probe_titles') or car.get('probe_titles') or []
        seed_titles = list(dict.fromkeys(v_titles + p_titles))
        seed_add = _fetch_titles_to_pool(F, car['prefix'], seed_titles, min_w=min_w_init, ar_min=ar_min_init, ar_max=ar_max_init, allow_png=allow_png)
        if seed_add:
            print(f"  {car['prefix']} seeded {seed_add} candidates directly from stage_research (verified={len(v_titles)})", flush=True)
        w_add = 0
        d_add = 0
        already = sum(1 for c in F if c['car'] == car['prefix'])
        if not is_car_channel() and already < 24:
            lookup_name = car.get('short_name') or car['name']
            core = core_brand_name(lookup_name)
            w_add = wiki_article_photos(F, car['prefix'], lookup_name, lang=LANG, ex=None, min_w=min_w_init, ar_min=ar_min_init, ar_max=ar_max_init)
            disc_cats = commons_discover_categories(core, max_cats=6)
            if disc_cats:
                d_add = commons_cat(F, car['prefix'], None, None, disc_cats, max_items=60, min_w=min_w_init, ar_min=ar_min_init, ar_max=ar_max_init, allow_png=True)
        a = commons_search(F, car['prefix'], rx, ex, car.get('commons_queries', []), min_w=min_w_init, ar_min=ar_min_init, ar_max=ar_max_init, allow_png=allow_png)
        b = commons_cat(F, car['prefix'], rx if is_car_channel() else None, ex, car.get('commons_categories', []), min_w=min_w_init, ar_min=ar_min_init, ar_max=ar_max_init, allow_png=allow_png)
        tot = sum(1 for c in F if c['car'] == car['prefix'])
        target_pool = 12 if is_car_channel() else 18
        if tot < target_pool:
            # Auto-broaden search with cleaned core name and relaxed regex before giving up
            clean_name = re.sub(r'\([^)]*\)', '', car['name']).strip()
            toks = [t for t in re.split(r'[\s/-]+', clean_name) if len(t) >= 2]
            if is_car_channel():
                loose_rx = re.compile('.*'.join(re.escape(t) for t in toks[:2]), re.I) if len(toks) >= 2 else rx
                extra_q = list(dict.fromkeys([clean_name, car['name'], ' '.join(toks[:3])]))
                c_add = commons_search(F, car['prefix'], loose_rx, ex, extra_q, min_w=1200, ar_min=1.25, ar_max=2.0)
            else:
                core = core_brand_name(car.get('short_name') or car['name'])
                loose_rx = re.compile(re.escape(core), re.I) if len(core) >= 3 else None
                extra_q = list(dict.fromkeys([
                    core,
                    f'{core} Filiale',
                    f'{core} Gebäude',
                    f'{core} Produkt',
                ]))
                c_add = commons_search(F, car['prefix'], loose_rx, ex, extra_q, min_w=800, ar_min=1.0, ar_max=2.4, allow_png=True)
                if sum(1 for c in F if c['car'] == car['prefix']) < 16 and car.get('commons_categories'):
                    c_add += commons_cat(F, car['prefix'], None, ex, car.get('commons_categories', []), min_w=800, ar_min=1.05, ar_max=2.4, allow_png=True)
            tot = sum(1 for c in F if c['car'] == car['prefix'])
            print(car['prefix'], 'auto-broadened +', c_add, 'total', tot, flush=True)
        done.append(car['prefix']); jdump(Ff, F); jdump(C / 'searched.json', done)
        print(car['prefix'], car['name'], f'candidates (wiki={w_add} cat={d_add} q={a+b}) total', tot, flush=True)
    picks = jload(C / 'picks.json', {})
    (C / 'th').mkdir(exist_ok=True)
    target_ok = max(per_car, min_photos() + 2)
    hq_target = max(8, min_photos())
    for car in R['cars']:
        pre = car['prefix']
        if pre in picks: continue
        all_cands = [c for c in F if c['car'] == pre]
        rv = _rv_for(car)
        verified_vl = rv.get('verified_vl') or car.get('verified_vl') or {}
        verified_set = set(rv.get('verified_titles') or car.get('verified_titles') or [])
        scored = []
        ok_count = 0
        hq_count = 0
        remaining_cands = []
        for c in all_cands:
            if c['title'] in verified_set:
                v = verified_vl.get(c['title']) or {'correct_subject': True, 'correct_model': True, 'exterior': True, 'framing_ok': True, 'is_usable': True, 'is_photo': True, 'watermark': False, 'quality': 4}
                tp = C / 'th' / (hashlib.sha1(c['title'].encode()).hexdigest()[:12] + '.jpg')
                sharp = 800.0
                if not tp.exists():
                    dl(c['thumb'], tp, retries=3)
                if tp.exists():
                    try:
                        im = Image.open(tp).convert('RGB'); im.thumbnail((448, 448)); im.save(tp, format='JPEG', quality=80)
                        sharp = ImageStat.Stat(im.convert('L').filter(ImageFilter.FIND_EDGES)).var[0]
                    except Exception:
                        tp.unlink(missing_ok=True)
                sc_item = dict(c); sc_item.update(vl=v, sharp=round(sharp, 1), thumb_path=str(tp), ok=True)
                sc_item['score'] = float(v.get('quality', 4) or 4) * 10 + min(sharp, 3000) / 300 + min(c['w'], 4000) / 1000
                scored.append(sc_item)
                ok_count += 1
                if float(v.get('quality', 4) or 4) >= 4:
                    hq_count += 1
            else:
                remaining_cands.append(c)
        if ok_count:
            print(f'  {pre} reused {ok_count} VL-verified photos from stage_research', flush=True)
        cands = remaining_cands[:60]
        for start in range(0, len(cands), MAX_VL_BATCH):
            if ok_count >= target_ok or (ok_count >= hq_target and hq_count >= hq_target):
                break
            chunk_idx = list(range(start, min(start + MAX_VL_BATCH, len(cands))))
            part = []
            for j in chunk_idx:
                c = cands[j]
                tp = C / 'th' / (hashlib.sha1(c['title'].encode()).hexdigest()[:12] + '.jpg')
                if not tp.exists():
                    if not dl(c['thumb'], tp, retries=4):
                        continue
                    time.sleep(0.25)
                try:
                    im = Image.open(tp).convert('RGB'); im.thumbnail((448, 448)); im.save(tp, format='JPEG', quality=80)
                    g = im.convert('L'); sharp = ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0]
                except Exception:
                    tp.unlink(missing_ok=True)
                    continue
                part.append((j, tp, sharp))
            if not part:
                continue
            res = vl_check(car, [(i, b[1], f"{cands[b[0]]['title']} — {cands[b[0]].get('desc','')[:100]}") for i, b in enumerate(part)])
            for i, (j, tp, sharp) in enumerate(part):
                v = res.get(i, {})
                if is_car_channel():
                    ok = v.get('correct_model') and v.get('body_ok', True) and v.get('exterior') and not v.get('watermark') and v.get('is_photo', True)
                else:
                    ok = v.get('correct_subject') and v.get('framing_ok', True) and not v.get('watermark') and v.get('is_usable', True)
                c = dict(cands[j]); c.update(vl=v, sharp=round(sharp, 1), thumb_path=str(tp), ok=bool(ok))
                c['score'] = (float(v.get('quality', 0) or 0) * 10 + min(sharp, 3000) / 300 + min(c['w'], 4000) / 1000) if ok else -1
                scored.append(c)
                if ok:
                    ok_count += 1
                    if float(v.get('quality', 0) or 0) >= 4:
                        hq_count += 1
        if not is_car_channel() and ok_count < min_photos():
            # Rescue pass 1: accept images that show the correct subject but were only rejected for framing/usability
            for c in scored:
                v = c.get('vl') or {}
                if not c['ok'] and v.get('correct_subject') and not v.get('watermark'):
                    c['ok'] = True; ok_count += 1
                    c['score'] = float(v.get('quality', 0) or 0) * 8 + min(c.get('sharp', 0), 3000) / 300
            print(pre, 'rescue relaxed-accept ->', ok_count, flush=True)
        if not is_car_channel() and ok_count < min_photos():
            # Rescue pass 2: broader Commons search (products, catalogue, logo, ads) with relaxed size filters, then VL-check only new files
            core = core_brand_name(car.get('short_name') or car['name'])
            seen = {c['title'] for c in scored}
            extra_q = list(dict.fromkeys([core, f'{core} Versand', f'{core} Kaufhaus', f'{core} Werbung', f'{core} Katalog', f'{core} building']))
            loose_rx = re.compile(re.escape(core), re.I) if len(core) >= 3 else None
            commons_search(F, pre, loose_rx, None, extra_q, min_w=550, ar_min=0.75, ar_max=2.6, allow_png=True)
            jdump(Ff, F)
            new_c = [c for c in F if c['car'] == pre and c['title'] not in seen][:48]
            print(pre, 'rescue broadened new candidates', len(new_c), flush=True)
            for start in range(0, len(new_c), MAX_VL_BATCH):
                if ok_count >= target_ok: break
                part = []
                for c in new_c[start:start + MAX_VL_BATCH]:
                    tp = C / 'th' / (hashlib.sha1(c['title'].encode()).hexdigest()[:12] + '.jpg')
                    if not tp.exists():
                        if not dl(c['thumb'], tp, retries=4): continue
                        time.sleep(0.25)
                    try:
                        im = Image.open(tp).convert('RGB'); im.thumbnail((448, 448)); im.save(tp, format='JPEG', quality=80)
                        sharp = ImageStat.Stat(im.convert('L').filter(ImageFilter.FIND_EDGES)).var[0]
                    except Exception:
                        tp.unlink(missing_ok=True); continue
                    part.append((c, tp, sharp))
                if not part: continue
                res = vl_check(car, [(i, b[1], f"{b[0]['title']} — {b[0].get('desc','')[:100]}") for i, b in enumerate(part)])
                for i, (c0, tp, sharp) in enumerate(part):
                    v = res.get(i, {})
                    ok = bool(v.get('correct_subject') and not v.get('watermark'))
                    c = dict(c0); c.update(vl=v, sharp=round(sharp, 1), thumb_path=str(tp), ok=ok)
                    c['score'] = (float(v.get('quality', 0) or 0) * 8 + min(sharp, 3000) / 300) if ok else -1
                    scored.append(c)
                    if ok: ok_count += 1
            print(pre, 'rescue broadened ok ->', ok_count, flush=True)
        scored.sort(key=lambda c: -c['score'])
        jdump(C / f'scored_{pre}.json', scored)
        picks[pre] = [c for c in scored if c['ok']][:24]
        jdump(C / 'picks.json', picks)
        print(pre, 'checked', len(scored), 'ok', ok_count, flush=True)
    credits = []
    target_save = 10 if not is_car_channel() else per_car
    for car in R['cars']:
        pre = car['prefix']
        pool = list(picks.get(pre, []))
        seen_titles = {c['title'] for c in pool}
        for sc in jload(C / f'scored_{pre}.json', []):
            if sc.get('ok') and sc['title'] not in seen_titles:
                pool.append(sc); seen_titles.add(sc['title'])
        saved = []
        for c in pool:
            if len(saved) >= target_save:
                break
            iid = f'{pre}_{len(saved):02d}'
            dst = ep / 'img' / f'{iid}.jpg'
            if dst.exists():
                try:
                    with Image.open(dst) as raw_im:
                        raw_im.verify()
                except Exception:
                    dst.unlink(missing_ok=True)
            if not dst.exists():
                if not _download_verified_photo(c, dst):
                    continue
                time.sleep(0.4)
            c['id'] = iid
            saved.append(c)
            credits.append(dict(id=iid, title=c['title'], url=c['url'], license=c['lic'], author=c['author'] or 'unbekannt', page=c['page'], size=[c['w'], c['h']]))
        picks[pre] = saved
        print(f'  saved {pre} ({car["name"]}): {len(saved)}/{target_save}', flush=True)
    jdump(C / 'picks.json', picks)
    jdump(ep / 'image_credits.json', credits)
    (ep / 'public/img').mkdir(parents=True, exist_ok=True)
    for f in (ep / 'img').glob('*.jpg'): shutil.copy(f, ep / 'public/img' / f.name)
    print('images', len(credits))
    # Hard gate: every single item must have at least min_photos_per_item (default 6) real verified photos
    min_p = min_photos()
    low = []
    for car in R['cars']:
        pre = car['prefix']
        cnt = len(list((ep / 'img').glob(f'{pre}_*.jpg')))
        if cnt < min_p:
            low.append(f"{car['name']} ({pre}): {cnt} photos (min {min_p})")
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
        L_im = imgs.get(prefix)
        if not L_im:
            raise SystemExit(f'BEATS GATE FAILED: no photos for prefix {prefix!r} — refusing to substitute another item')
        return L_im[k % len(L_im)]
    def any_im(k):
        order = [c['prefix'] for c in R['cars']]
        p = order[(k * 3) % len(order)]
        return im(p, k // len(order))
    plan = {'music': {'file': 'music_pad.wav', 'db': -26}, 'segments': {}}
    ch_name = channel_name()
    car_mode = is_car_channel()
    cat = R.get('category_word', 'Autos' if car_mode else 'Marken')
    plural = R.get('plural') or cat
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
            if car_mode:
                add(None, type='mosaic', imgs=mos, title='80er & 90er', sub='Die Kult-' + plural)
            else:
                add(None, type='mosaic', imgs=mos, title=cut(R.get('era_badge') or 'Top 10', 18), sub=cut(plural, 32))
            k = 1
            for i in range(1, ns):
                first = bysent[i][0]['d']
                txt = ' '.join(disp_tokens(sents[i]))
                if i == ns - 1 or ('Platz eins' in txt or 'Platz {1' in sents[i] or (L('rank').lower() in txt.lower() and i >= ns - 2)):
                    add([i, first], type='mystery', img=im(R['cars'][-1]['prefix'], 3 if i == ns - 1 else 2), sub=R.get('platz1_raetsel_kurz', f'Wer steht auf {L("rank")} 1?'))
                elif 'herunter' in txt or 'Wir zählen' in txt or 'countdown' in txt.lower():
                    if car_mode:
                        add([i, first], type='title', img=any_im(7), kicker='Der Countdown', lines=['10 Kult-' + plural, 'Platz 10 → 1'])
                    else:
                        add([i, first], type='title', img=any_im(7), kicker='Top 10', lines=[cut(plural, 26), f'{L("rank")} 10 → 1'])
                    if st[i+1] - st[i] > 5.5:
                        mid = bysent[i][len(bysent[i]) // 2]['d']
                        add([i, mid], type='photo', img=any_im(8), dir=-1)
                elif 'Zahlen' in txt or 'numbers' in txt.lower():
                    tags = ['Bauzeit', 'Technik', 'Stückzahlen', 'Preis heute'] if car_mode else (
                        ['Founded', 'Peak', 'Numbers', 'Status'] if LANG == 'en' else ['Gründung', 'Blütezeit', 'Zahlen', 'Status heute']
                    )
                    add([i, first], type='photo', img=any_im(9), tags=tags)
                else:
                    b = dict(type='photo', img=any_im(k))
                    if k % 2 == 0: b['dir'] = -1
                    add([i, first], **b); k += 1
                    if st[i+1] - st[i] > 6.0:
                        mid = bysent[i][len(bysent[i]) * 3 // 5]['d']
                        add([i, mid], type='photo', img=any_im(k + 10), cap=None)
        elif sid.endswith('outro'):
            if car_mode:
                add(None, type='mosaic', imgs=[im(c['prefix'], 1) for c in R['cars'][:6]], title='Top 10', sub='Kult-' + plural + ' der 80er & 90er')
            else:
                add(None, type='mosaic', imgs=[im(c['prefix'], 1) for c in R['cars'][:6]], title='Top 10', sub=cut(plural, 32))
            for i in range(1, ns):
                first = bysent[i][0]['d']; txt = ' '.join(disp_tokens(sents[i]))
                if 'Welcher' in txt or 'Welche' in txt or 'Kommentar' in txt or 'comment' in txt.lower():
                    add([i, first], type='mosaic', imgs=[im(c['prefix'], 2) for c in R['cars'][4:]],
                        title=('Euer ' + cat + '?' if car_mode else ('Your favorite?' if LANG == 'en' else 'Euer Favorit?')),
                        sub=('Write it in the comments' if LANG == 'en' else 'Schreibt es in die Kommentare'))
                elif 'Abo' in txt or 'subscribe' in txt.lower():
                    add([i, first], type='title', img=im(R['cars'][-1]['prefix'], 4), kicker=ch_name, lines=['Subscribe!' if LANG == 'en' else 'Abo da lassen!'])
                elif 'nächsten Mal' in txt or 'next time' in txt.lower() or i == ns - 1:
                    add([i, first], type='photo', img=im(R['cars'][-1]['prefix'], 0), big=('See you soon!' if LANG == 'en' else 'Bis bald!'), sub=ch_name)
                elif car_mode and 'Manche' in txt:
                    lo = min(R['cars'], key=lambda c: float(re.sub(r'[^\d]', '', str(c['facts'].get('marktwert_dez_2026_eur', '0')).split('bis')[0]) or 0))
                    hi = R['cars'][-1]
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
                if car_mode and last and ('Euro' in txt or 'kostet' in txt or 'liegt' in txt):
                    val = str(c['facts'].get('marktwert_dez_2026_eur', '')).replace(' bis ', '–') + ' €'
                    heute = next((w['d'] for w in ws if w['d'].startswith('Heute') or w['d'].startswith('Ein') or w['d'].startswith('Für')), first)
                    add([i, heute], type='photo', img=im(p, k), big=val, sub=c['short'] + ' · guter Zustand', dir=-1); k += 1
                    continue
                if not car_mode and last:
                    hm = str(c['facts'].get('headline_metric') or c['facts'].get('ende_oder_status') or '').strip()
                    if hm:
                        hsub = str(c['facts'].get('headline_metric_sub') or '').strip()
                        sub_txt = c['short'] + (f' · {hsub}' if hsub else '')
                        add([i, first], type='photo', img=im(p, k), big=cut(hm, 24), sub=cut(sub_txt, 38), dir=-1); k += 1
                        continue
                if i == 1 and not used_timeline and not (is_new_format() and CHANNEL.get('format') == 'famous_disasters'):
                    ys_ = [int(y) for y in re.findall(r'\d{4}', str(c.get('years', '')))]
                    fr = ys_[0] if ys_ else int(c.get('from') or 1980)
                    if len(ys_) > 1:
                        to = ys_[1]
                    elif is_new_format() and CHANNEL.get('format') == 'famous_disasters' and ys_:
                        to = ys_[0] + 1
                    elif car_mode:
                        to = 2016 if c['prefix'] == 'lr' else 1999
                    else:
                        to = int(c.get('to') or 2026)
                    marks = [dict(y=fr, label=c['short'][:18])]
                    yr_pat = r'\b(19[7-9]\d|20[0-2]\d)\b' if car_mode else r'\b(18\d\d|19\d\d|20[0-2]\d)\b'
                    yrs = [int(y) for y in re.findall(yr_pat, ' '.join(t for x in sents for t in disp_tokens(x)))]
                    for y in sorted(set(yrs)):
                        if fr < y < to and len(marks) < 4: marks.append(dict(y=y, label=str(y)))
                    if to > fr:
                        if car_mode:
                            end_lbl = 'Facelift' if str(c.get('years', '')).startswith('seit') else ('Ende' if to < 2010 else str(to))
                        else:
                            end_lbl = ('Today' if LANG == 'en' else 'Heute') if str(c.get('years', '')).lower().startswith(('seit', 'since')) else str(to)
                        marks.append(dict(y=to, label=end_lbl))
                    tl_suffix = ' · Bauzeit' if car_mode else (' · Timeline' if LANG == 'en' else ' · Historie')
                    add([i, first], type='timeline', img=im(p, k), title=c['short'] + tl_suffix, **{'from': fr, 'to': to}, marks=marks[:5]); k += 1
                    used_timeline = True
                    if seglen > 6.5:
                        mid = ws[len(ws) // 2]['d']
                        add([i, mid], type='photo', img=im(p, k), dir=-1); k += 1
                    continue
                if car_mode and not used_spec and i in (3, 4, 5) and ('Motor' in txt or 'Technik' in txt or 'Leiterrahmen' in txt or 'Allrad' in txt or 'Unter' in txt):
                    rows = [dict(k='Bauzeit', v=c['years'])]
                    mot = str(c['facts'].get('motoren_leistung', ''))
                    if mot: rows.append(dict(k='Motoren', v=cut(mot, 30)))
                    for bi, b in enumerate(c['facts'].get('besonderheiten', [])[:3]):
                        rows.append(dict(k='Merkmal' if bi == 0 else ' ', v=cut(b, 30), **({'hl': True} if bi == 0 else {})))
                    add([i, first], type='spec', img=im(p, k), title=c['short'], rows=rows[:5]); k += 1
                    used_spec = True
                    continue
                if not car_mode and not used_spec and i in (3, 4, 5) and (i == 4 or any(w in txt for w in ('Umsatz', 'Filial', 'Mitarbeiter', 'Marke', 'Produkt', 'Konzern', 'Gründung', 'Milliarden', 'Millionen', 'revenue', 'stores', 'employees', 'founded'))):
                    rows = []
                    f_ = c['facts']
                    if f_.get('gruendung'): rows.append(dict(k='Founded' if LANG == 'en' else 'Gründung', v=cut(f_['gruendung'], 30)))
                    elif c.get('years'): rows.append(dict(k='Era' if LANG == 'en' else 'Zeitraum', v=cut(c['years'], 30)))
                    if f_.get('bluetezeit'): rows.append(dict(k='Peak' if LANG == 'en' else 'Blütezeit', v=cut(f_['bluetezeit'], 30)))
                    if f_.get('kennzahlen'): rows.append(dict(k='Scale' if LANG == 'en' else 'Kennzahlen', v=cut(f_['kennzahlen'], 30), hl=True))
                    if f_.get('ende_oder_status'): rows.append(dict(k='Status', v=cut(f_['ende_oder_status'], 30)))
                    for bi, b in enumerate(f_.get('besonderheiten', [])[:2]):
                        if len(rows) < 5:
                            rows.append(dict(k=('Highlight' if LANG == 'en' else 'Merkmal') if bi == 0 else ' ', v=cut(b, 30)))
                    if rows:
                        add([i, first], type='spec', img=im(p, k), title=c['short'], rows=rows[:5]); k += 1
                        used_spec = True
                        continue
                if car_mode:
                    m = re.search(r'\b(\d[\d\.]*)\s*(Millionen|Exemplare|Stück)', txt)
                    if m and ('entstanden' in txt or 'gebaut' in txt or 'Produktion' in txt):
                        try:
                            v = float(m.group(1).replace('.', '').replace(',', '.')) if '.' not in m.group(1) or len(m.group(1).split('.')[-1]) == 3 else float(m.group(1))
                        except Exception: v = None
                        if ',' in m.group(1):
                            v = float(m.group(1).replace(',', '.'))
                            add([i, first], type='counter', img=im(p, k), value=v, dec=1, unit='Mio.', label=c['short'] + ' gebaut'); k += 1; continue
                        if v and v >= 1000:
                            add([i, first], type='counter', img=im(p, k), value=int(v), label=c['short'] + ' gebaut', sub=txt[:40]); k += 1; continue
                else:
                    m = re.search(r'\b(\d[\d\.,]*)\s*(Milliarden|Millionen|Filialen|Mitarbeiter|Märkte|Standorte|stores|employees|billion|million)', txt, re.I)
                    if m:
                        raw_n = m.group(1)
                        unit_w = m.group(2)
                        try:
                            v = float(raw_n.replace('.', '').replace(',', '.')) if ('.' not in raw_n or len(raw_n.split('.')[-1]) == 3) else float(raw_n)
                        except Exception: v = None
                        if v and unit_w.lower() in ('milliarden', 'billion'):
                            add([i, first], type='counter', img=im(p, k), value=v, dec=(1 if ',' in raw_n or '.' in raw_n else 0), unit='Mrd.' if LANG == 'de' else 'B', label=c['short']); k += 1; continue
                        if v and unit_w.lower() in ('millionen', 'million'):
                            add([i, first], type='counter', img=im(p, k), value=v, dec=(1 if ',' in raw_n or '.' in raw_n else 0), unit='Mio.' if LANG == 'de' else 'M', label=c['short']); k += 1; continue
                        if v and v >= 100:
                            add([i, first], type='counter', img=im(p, k), value=int(v), label=f"{c['short']} · {unit_w}"); k += 1; continue
                b = dict(type='photo', img=im(p, k)); k += 1
                if i % 3 == 0: b['dir'] = -1
                yr = re.search(r'\b(19[7-9]\d|20[01]\d)\b' if car_mode else r'\b(18\d\d|19\d\d|20[0-2]\d)\b', txt)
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
    if is_new_format():
        import new_formats
        new_formats.decorate_beats(ep, plan)
    jdump(ep / 'beats_plan.json', plan)
    print('beats', {k: len(v) for k, v in plan['segments'].items()})

# ---------------------------------------------------------------- 5 tts

def apply_length_tempo(ep, cfg, env):
    """Nudge cached narration toward a custom target length, within -8%..+10% tempo.
    Reprocesses cached vo_raw.mp3 only. On failure, restore the previous audio and continue."""
    sc = jload(ep / 'script_de.json')
    def total_secs():
        return sum(jload(ep / 'audio' / (seg['id'] + '.words.json'))['info']['final_secs'] for seg in sc['segments'])
    missing_raw = [seg['id'] for seg in sc['segments'] if not (ep / 'tts' / seg['id'] / 'vo_raw.mp3').exists()]
    if missing_raw:
        print('length tempo trim skipped: missing cached vo_raw for ' + ', '.join(missing_raw), flush=True)
        return
    actual_secs = total_secs()
    target_secs = float(cfg['length_minutes']) * 60.0
    tempo_cfg = jload(ep / 'tts_tempo.json', {}) or {}
    cur_tempo = float(tempo_cfg.get('default', 1.0))
    base_secs = actual_secs * cur_tempo
    new_tempo = round(max(0.92, min(1.10, base_secs / max(1.0, target_secs))), 4)
    if abs(actual_secs - target_secs) / max(1.0, target_secs) <= 0.04 and abs(cur_tempo - 1.0) < 1e-3:
        print(f'length tempo trim: {actual_secs:.1f}s already within 4% of {target_secs:.1f}s', flush=True)
        return
    if abs(new_tempo - cur_tempo) < 0.015:
        print(f'length tempo trim: already at tempo {cur_tempo}, {actual_secs:.1f}s vs target {target_secs:.1f}s', flush=True)
        return
    print(f'length tempo trim: {actual_secs:.1f}s vs target {target_secs:.1f}s -> atempo={new_tempo}', flush=True)
    backup = ep / 'work/tts_tempo_backup'
    if backup.exists():
        shutil.rmtree(backup)
    backup.mkdir(parents=True)
    shutil.copytree(ep / 'audio', backup / 'audio')
    if (ep / 'tts_tempo.json').exists():
        shutil.copy2(ep / 'tts_tempo.json', backup / 'tts_tempo.json')
    try:
        jdump(ep / 'tts_tempo.json', {'default': new_tempo})
        r2 = subprocess.run(['python3', str(TOOLS / 'ffa_tts.py'), str(ep)], env=env, capture_output=True, text=True)
        (ep / 'tts/run.log').write_text(r2.stdout + r2.stderr)
        if r2.returncode:
            raise RuntimeError('ffa_tts exit ' + str(r2.returncode))
        final_secs = total_secs()
        print(f'length tempo trim done: {final_secs:.1f}s (target {target_secs:.1f}s, tempo {new_tempo})', flush=True)
    except Exception as e:
        print('length tempo trim failed, restoring original audio:', e, flush=True)
        if (ep / 'audio').exists():
            shutil.rmtree(ep / 'audio')
        shutil.copytree(backup / 'audio', ep / 'audio')
        if (backup / 'tts_tempo.json').exists():
            shutil.copy2(backup / 'tts_tempo.json', ep / 'tts_tempo.json')
        elif (ep / 'tts_tempo.json').exists():
            (ep / 'tts_tempo.json').unlink()

def stage_tts(ep, cfg):
    env = dict(os.environ)
    if not env.get('LUNEAN_API_KEY', '').strip(): raise SystemExit('LUNEAN_API_KEY not set')
    env['FACTORY_TTS_LANGUAGE'] = SUPPORTED_LANGUAGES[LANG]['tts_language_code']
    ch_default_lang = CHANNEL.get('language', 'de')
    # Only use the channel's pinned TTS template when building in the channel's default language;
    # for overridden languages, let ffa_tts.py use/create the language-matched template (Factory <LANG> Doku v3).
    env['FACTORY_TTS_TEMPLATE'] = CHANNEL.get('tts', {}).get('template_name', '') if LANG == ch_default_lang else ''
    env['FACTORY_TTS_VOICE_ID'] = CHANNEL.get('tts', {}).get('voice_id', '')
    r = subprocess.run(['python3', str(TOOLS / 'ffa_tts.py'), str(ep)], env=env, capture_output=True, text=True)
    (ep / 'tts/run.log').write_text(r.stdout + r.stderr)
    print('\n'.join(l for l in (r.stdout + r.stderr).splitlines() if 'final_secs' in l or 'Error' in l or 'error' in l))
    if r.returncode: raise SystemExit('tts failed')
    # Modest post-TTS tempo trim (max -8%..+10%) when a custom target length is set;
    # re-runs ffa_tts.py locally against cached vo_raw.mp3 (zero extra Lunean API calls).
    if cfg.get('length_minutes') not in (None, '', 'auto'):
        apply_length_tempo(ep, cfg, env)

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
def build_meta_prompts(ep_num, R, variety_profile=None):
    ch_name = channel_name()
    li = SUPPORTED_LANGUAGES[LANG]
    item_names = [c['name'] for c in sorted(R['cars'], key=lambda x: -int(x['rank']))]
    if is_car_channel():
        sysmsg = f'Du schreibst YouTube-Metadaten für den Kanal "{ch_name}" in {li["name"]}. Antworte nur als JSON.' + lang_directive()
        user = (
            f'Folge {ep_num}: "{R["title"]}". Kategorie: {R.get("category_word")}.\n'
            f'Autos (Platz 10 -> Platz 1): {json.dumps(item_names, ensure_ascii=False)}\n'
            f'Platz-1-Rätsel: {R.get("platz1_raetsel", "")}\n\n'
            'Erzeuge JSON mit genau diesen Feldern:\n'
            '{"intro": "2-4 Sätze für den Anfang der YouTube-Beschreibung mit Hinweis auf Platz 1 ohne Namen", '
            '"outro": "1-2 Sätze Frage an die Zuschauer für Kommentare", '
            f'"thumb_headline": "klickstarke Thumbnail-Headline in GROSSBUCHSTABEN in {li["name"]} (1-3 Wörter, max 18 Zeichen)", '
            f'"thumb_banner": "kurzer Banner-Text in GROSSBUCHSTABEN in {li["name"]} (max 34 Zeichen)", '
            f'"thumb_badge": "kurzes Badge in {li["name"]} (max 14 Zeichen)", '
            f'"tags": ["genau 20 YouTube-Tags in {li["name"]} inkl. aller 10 Autos und 80er/90er/Youngtimer"]}}'
        )
    else:
        niche = CHANNEL.get('niche', 'Business-Dokumentation')
        sysmsg = f'Du schreibst YouTube-Metadaten und Thumbnail-Texte für den Kanal "{ch_name}" ({niche}) in {li["name"]}. Antworte nur als JSON.' + lang_directive()
        user = (
            f'Folge {ep_num}: "{R["title"]}". Kategorie: {R.get("category_word")}.\n'
            f'Einträge ({L("rank")} 10 -> {L("rank")} 1): {json.dumps(item_names, ensure_ascii=False)}\n'
            f'Platz-1-Rätsel: {R.get("platz1_raetsel", "")}\n\n'
            'Erzeuge JSON mit genau diesen Feldern:\n'
            '{"intro": "2-4 Sätze für den Anfang der YouTube-Beschreibung mit Hinweis auf Platz 1 ohne Namen", '
            '"outro": "1-2 Sätze Frage an die Zuschauer für Kommentare", '
            '"thumb_headline": "klickstarke Thumbnail-Headline in GROSSBUCHSTABEN (1-3 Wörter, max 18 Zeichen, z. B. VERSCHWUNDEN! oder PLEITE-GIGANTEN!)", '
            '"thumb_banner": "kurzer Banner-Text in GROSSBUCHSTABEN (max 34 Zeichen, z. B. 10 DEUTSCHE KULT-MARKEN)", '
            '"thumb_badge": "kurzes Badge (max 14 Zeichen, z. B. 80er & 90er oder BUSINESS DOKU)", '
            f'"tags": ["genau 20 YouTube-Tags in {li["name"]} inkl. aller 10 Marken/Unternehmen plus Wirtschaftsgeschichte/Business-Doku-Tags"]}}'
        )
    if variety_profile:
        user = user + '\n\n' + format_meta_variety_block(variety_profile)
    if is_new_format():
        user += ' FORMAT OVERRIDE for metadata: this is not a car or business channel. Use tags describing this documentary topic: ' + str(CHANNEL.get('niche', '')) + '. Describe sources and dates only as given in the research above; do not invent source dates.'
        if CHANNEL.get('format') == 'famous_disasters':
            user += ' Keep title, description and thumbnail respectful. Do not use death counts or sensational words on the thumbnail; focus on causes and lessons.'
    return sysmsg, user

def ensure_thumb_and_meta_configs(ep, cfg):
    R = jload(ep / 'research.json')
    vp = ensure_variety_profile(ep, cfg)
    mt_path = ep / 'metadata_text.json'
    if not mt_path.exists():
        sysmsg, user = build_meta_prompts(cfg['ep'], R, variety_profile=vp)
        mt = qwen([
            {'role': 'system', 'content': sysmsg},
            {'role': 'user', 'content': user}
        ], model='qwen-plus', temperature=0.4)
        tags = list(dict.fromkeys(str(t).strip() for t in mt.get('tags', []) if str(t).strip()))
        if is_car_channel():
            if LANG == 'de':
                extras = ['Autos der 80er', 'Autos der 90er', 'Youngtimer', 'Auto Nostalgie', 'Klassiker', channel_name(), 'Oldtimer', 'Kultautos', 'Autogeschichte', 'Top 10 Autos']
            elif LANG == 'en':
                extras = ['80s Cars', '90s Cars', 'Classic Cars', 'Car Nostalgia', 'Retro Cars', channel_name(), 'Automotive History', 'Top 10 Cars', 'Forgotten Cars', 'Vintage Cars']
            else:
                extras = ['Top 10', channel_name(), '80s', '90s']
        elif LANG == 'en':
            extras = ['Business Documentary', 'Company History', 'Corporate Collapse', 'Business Case Study', 'Brand History', 'Vanished Brands', 'Economics', 'Top 10', 'Business Stories', channel_name()]
        elif LANG == 'de':
            extras = ['Wirtschaftsgeschichte', 'Deutsche Marken', 'Business Doku', 'Unternehmensgeschichte', 'Kultmarken', 'Insolvenz', 'Wirtschaft', 'Dokumentation', 'Top 10', 'Markengeschichte', channel_name(), '80er und 90er']
        else:
            extras = ['Top 10', channel_name()]
        for extra in extras:
            if extra not in tags and len(tags) < 20:
                tags.append(extra)
        mt['tags'] = tags[:20]
        if CHANNEL.get('format') == 'famous_disasters' and LANG in ('en', 'de'):
            if LANG == 'de':
                mt.update(thumb_headline='WAS GING SCHIEF?', thumb_banner='10 UNGLÜCKE UND IHRE URSACHEN', thumb_badge='DOKU')
            else:
                mt.update(thumb_headline='WHAT WENT WRONG?', thumb_banner='10 DISASTERS AND THEIR CAUSES', thumb_badge='CAUSES EXPLAINED')
        jdump(mt_path, mt)
        print('preflight: auto-created metadata_text.json with', len(mt['tags']), 'tags')
    M = jload(mt_path, {})
    tc_path = ep / 'thumbnail_config.json'
    if not tc_path.exists():
        # Pick Platz 1 photo 0 as hero bg and Platz 2 photo 0 as inset
        by_rank = {int(c['rank']): c for c in R['cars']}
        p1 = by_rank[1]['prefix']; p2 = by_rank[2]['prefix']
        bg_files = sorted((ep / 'img').glob(f'{p1}_*.jpg'))
        in_files = sorted((ep / 'img').glob(f'{p2}_*.jpg'))
        if not bg_files or not in_files:
            raise SystemExit('PREFLIGHT FAILED: cannot auto-create thumbnail_config.json (missing Platz 1/2 photos)')
        if is_car_channel():
            cat_pl = R.get('plural') or R.get('category_word') or ('AUTOS' if LANG == 'de' else 'CARS')
            if LANG == 'de':
                headline = (M.get('thumb_headline') or f'KULT-{cat_pl.upper()}!')[:22]
                banner = (M.get('thumb_banner') or 'ECHTE KLASSIKER DER 80ER & 90ER')[:36]
                badge = (M.get('thumb_badge') or R.get('era_badge') or '80er & 90er')[:16]
            else:
                headline = (M.get('thumb_headline') or f'TOP 10 {cat_pl.upper()}!')[:22]
                banner = (M.get('thumb_banner') or cut(R.get('title', cat_pl), 34).upper())[:36]
                badge = (M.get('thumb_badge') or R.get('era_badge') or 'TOP 10')[:16]
        else:
            cat_pl = R.get('plural') or R.get('category_word') or ('BRANDS' if LANG == 'en' else 'MARKEN')
            headline = (M.get('thumb_headline') or f'TOP 10 {cat_pl.upper()}!')[:22]
            banner = (M.get('thumb_banner') or cut(R.get('title', cat_pl), 34).upper())[:36]
            badge = (M.get('thumb_badge') or R.get('era_badge') or 'TOP 10')[:16]
        vt = (vp or {}).get('visual_theme') or {}
        tc = {
            'bg': 'img/' + bg_files[0].name,
            'bg_focus': [0.5, 0.58],
            'inset': 'img/' + in_files[0].name,
            'inset_focus': [0.5, 0.55],
            'headline': headline,
            'banner': banner,
            'badge': badge,
            'layout': (vp or {}).get('thumbnail_layout', 'bold_number_badge'),
            'accent': vt.get('thumb_accent', [242, 162, 58]),
            'secondary': vt.get('thumb_secondary', [192, 59, 46]),
            'dark': vt.get('thumb_dark', [21, 13, 2]),
        }
        jdump(tc_path, tc)
        print('preflight: auto-created thumbnail_config.json', tc['bg'], tc['inset'])

def stage_preflight(ep, cfg):
    R = jload(ep / 'research.json')
    n_expected = items_count()
    min_p = min_photos()
    if not R or len(R.get('cars', [])) != n_expected:
        raise SystemExit(f'PREFLIGHT FAILED: research.json must have exactly {n_expected} items')
    if R.get('wrong_topic'):
        raise SystemExit('PREFLIGHT FAILED: unresolved wrong_topic entries in research.json: ' + json.dumps(R['wrong_topic'], ensure_ascii=False))
    # 1. Verify >=min_photos photos per item in both img/ and public/img/
    for c in R['cars']:
        pre = c['prefix']
        n_img = len(list((ep / 'img').glob(f'{pre}_*.jpg')))
        n_pub = len(list((ep / 'public/img').glob(f'{pre}_*.jpg')))
        if n_img < min_p or n_pub < min_p:
            raise SystemExit(f'PREFLIGHT FAILED: {c["name"]} ({pre}) has only {n_img} img / {n_pub} public/img photos (min {min_p})')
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
    if not M or not M.get('intro') or not M.get('outro') or len(M.get('tags', [])) < 10:
        raise SystemExit('PREFLIGHT FAILED: metadata_text.json invalid (needs intro, outro, >=10 tags)')
    # 4. Verify all Remotion public assets referenced by episode.json actually exist
    pub = ep / 'public'
    req_assets = ['grain.png', 'oswald.ttf', 'inter.ttf', 'playfair.ttf', 'russo.ttf', 'whoosh.wav', 'whoosh2.wav', 'whoosh3.wav', 'swipe.wav', 'boom.wav', 'pop.wav']
    if isinstance(E.get('music'), dict) and E['music'].get('file'):
        req_assets.append(E['music']['file'])
    for s in segs:
        if s.get('audio'): req_assets.append(s['audio'])
        for b in s.get('beats', []):
            if b.get('img'): req_assets.append(b['img'])
            for im_p in (b.get('imgs') or []): req_assets.append(im_p)
            for sd in (b.get('sides') or []):
                if isinstance(sd, dict) and sd.get('img'): req_assets.append(sd['img'])
            if isinstance(b.get('sfx'), str): req_assets.append(b['sfx'])
    missing_assets = sorted({a for a in req_assets if not (pub / a).exists()})
    if missing_assets:
        raise SystemExit('PREFLIGHT FAILED: missing public assets for Remotion: ' + ', '.join(missing_assets[:20]))
    print(f'PREFLIGHT PASSED: {n_expected}/{n_expected} items verified, >={min_p} photos each, 0 cross-item mismatches, all public assets, thumb & meta configs ready')

# ---------------------------------------------------------------- 7 render
def stage_bundle(ep, cfg):
    C = ep / 'work/chunks'; C.mkdir(parents=True, exist_ok=True)
    jdump(C / 'bounds.json', seg_bounds(ep))
    if (ep / 'work/bundle/index.html').exists() and os.environ.get('FORCE_BUNDLE') != '1':
        print('bundle exists, skip', flush=True); return
    bundle_log = ep / 'work/bundle.log'
    with open(bundle_log, 'w') as bf:
        rb = subprocess.run(['npx', 'remotion', 'bundle', 'src/index.jsx', '--public-dir', str(ep / 'public'), '--out-dir', str(ep / 'work/bundle')],
                            cwd=REMOTION, stdout=bf, stderr=subprocess.STDOUT)
    if rb.returncode != 0:
        print('=== REMOTION BUNDLE FAILED ===', flush=True)
        print(bundle_log.read_text(errors='replace')[-4000:], flush=True)
        raise SystemExit(f'remotion bundle failed with exit code {rb.returncode}')

def stage_render(ep, cfg):
    C = ep / 'work/chunks'; C.mkdir(parents=True, exist_ok=True)
    if not (C / 'bounds.json').exists() or not (ep / 'work/bundle/index.html').exists():
        stage_bundle(ep, cfg)
    n = len(jload(C / 'bounds.json')) - 1
    cs = max(0, int(os.environ.get('CHUNK_START') or 0))
    ce = min(n - 1, int(os.environ.get('CHUNK_END') or (n - 1)))
    conc = min(int(os.environ.get('RENDER_CONCURRENCY', cfg.get('concurrency', 6))), max(1, os.cpu_count() or 2))
    print(f'render chunks {cs}..{ce} of 0..{n-1}, concurrency {conc}', flush=True)
    if cs > ce:
        print('no chunks in range, nothing to do', flush=True); return
    script = f'''#!/bin/bash
EP="{ep}"
cd "{REMOTION}"
arr=($(python3 -c "import json;print(' '.join(map(str,json.load(open('$EP/work/chunks/bounds.json')))))"))
for i in $(seq {cs} {ce}); do
  s=${{arr[$i]}}; e=$(( ${{arr[$((i+1))]}} - 1 ))
  out="$EP/work/chunks/chunk_$(printf %02d $i).mp4"
  if [ -s "$out" ] && ffprobe -v error -count_frames -select_streams v -show_entries stream=nb_read_frames -of csv=p=0 "$out" | grep -qx "$((e-s+1))"; then echo "skip $i"; continue; fi
  echo "chunk $i frames $s-$e start $(date +%T)"
  BROWSER_ARG=""; [ -n "${{CHROME_PATH:-}}" ] && BROWSER_ARG="--browser-executable=$CHROME_PATH"
  rc=1
  for attempt in 1 2 3; do
    [ "$attempt" -gt 1 ] && echo "retrying chunk $i (attempt $attempt/3) after 5s..." && rm -f "$out" && sleep 5
    npx remotion render "$EP/work/bundle" Episode "$out" --props="$EP/episode.json" --frames=$s-$e --codec=h264 --pixel-format=yuv420p --audio-codec=aac --concurrency={conc} $BROWSER_ARG 2>&1 | tr '\\r' '\\n' | tee "$EP/work/chunks/chunk_$(printf %02d $i).log" | awk 'NR%25==1 || /rror/ {{print "  [chunk '$i'] " $0; fflush()}}'
    rc=${{PIPESTATUS[0]}}
    if [ "$rc" -eq 0 ] && [ -s "$out" ]; then break; fi
    echo "chunk $i attempt $attempt failed with rc=$rc"
  done
echo "chunk $i exit $rc end $(date +%T)"
  if [ "$rc" -ne 0 ]; then
    echo "=== FAILED CHUNK $i LOG ==="
    tail -n 120 "$EP/work/chunks/chunk_$(printf %02d $i).log"
    exit $rc
  fi
done
echo ALLDONE
'''
    (C / 'render_chunks.sh').write_text(script)
    all_log = C / 'render_all.log'
    with open(all_log, 'a') as log:
        pr = subprocess.Popen(['bash', str(C / 'render_chunks.sh')], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in pr.stdout:
            print(line, end='', flush=True); log.write(line); log.flush()
        rc = pr.wait()
    if rc != 0:
        raise SystemExit(f'render_chunks.sh failed with exit code {rc}')

# ---------------------------------------------------------------- 8 master
def probe_loud(path):
    r = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(path), '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'], capture_output=True, text=True)
    t = r.stderr; return json.loads(t[t.rindex('{'):t.rindex('}') + 1])

def stage_master(ep, cfg):
    C = ep / 'work/chunks'; b = jload(C / 'bounds.json'); n = len(b) - 1
    missing = [f'chunk_{i:02d}.mp4' for i in range(n) if not (C / ('chunk_%02d.mp4' % i)).exists() or (C / ('chunk_%02d.mp4' % i)).stat().st_size < 10240]
    if missing:
        raise SystemExit(f'MASTER FAILED: missing or empty chunks ({len(missing)}/{n}): ' + ', '.join(missing))
    v, a, ins = [], [], []
    for i in range(n):
        ins += ['-i', str(C / ('chunk_%02d.mp4' % i))]
        v.append('[%d:v:0]setpts=PTS-STARTPTS[v%d];[%d:a:0]aresample=48000,atrim=end_sample=%d,asetpts=PTS-STARTPTS[a%d]' % (i, i, i, (b[i+1] - b[i]) * 1600, i))
    fc = ';'.join(v) + ';' + ''.join('[v%d][a%d]' % (i, i) for i in range(n)) + 'concat=n=%d:v=1:a=1[v][a]' % n
    r = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin'] + ins + ['-filter_complex', fc + ';[a]loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json[ao]', '-map', '[v]', '-f', 'null', '-', '-map', '[ao]', '-f', 'null', '-'], capture_output=True, text=True)
    if r.returncode != 0 or '{' not in r.stderr:
        raise SystemExit(f'MASTER pass1 ffmpeg failed (rc={r.returncode}): ' + r.stderr[-1500:])
    t = r.stderr; j = json.loads(t[t.rindex('{'):t.rindex('}') + 1]); jdump(C / 'loud1.json', j); print(j)
    out = ep / ('ep%02d_full_1440p.mp4' % cfg['ep'])
    crf = cfg.get('crf', 20)
    if True:
        subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-y'] + ins + ['-filter_complex',
            fc + ';[v]fps=30,scale=2560:1440:flags=lanczos,format=yuv420p[vo];[a]loudnorm=I=-14:TP=-1.5:LRA=11:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true:print_format=summary,aresample=48000[ao]' % (j['input_i'], j['input_tp'], j['input_lra'], j['input_thresh'], j['target_offset']),
            '-map', '[vo]', '-map', '[ao]', '-c:v', 'libx264', '-preset', 'fast', '-crf', str(crf), '-maxrate', '6500k', '-bufsize', '13000k', '-pix_fmt', 'yuv420p', '-r', '30',
            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2', '-movflags', '+faststart', str(out)], check=True, stderr=open(C / 'master_pass2.log', 'w'))
        size = out.stat().st_size
        L = probe_loud(out)
        print('crf', crf, 'size MB', round(size / 1e6, 1), 'LUFS', L['input_i'], 'TP', L['input_tp'], flush=True)
    print('MASTERDONE', out)

# ---------------------------------------------------------------- chapters
def chapters(ep):
    e = jload(ep / 'episode.json'); R = jload(ep / 'research.json')
    names = {int(c['rank']): (c.get('chapter', '').split(':', 1)[1].strip() if ':' in str(c.get('chapter', '')) else c['name']) for c in R['cars']}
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
    ACC = tuple(T.get('accent', [242, 162, 58]))
    CREAM = (255, 246, 230)
    SEC = tuple(T.get('secondary', [192, 59, 46]))
    DARK = tuple(T.get('dark', [21, 13, 2]))
    layout = T.get('layout', 'bold_number_badge')
    badge_txt = T.get('badge') or ('80er & 90er' if is_car_channel() else 'TOP 10')

    def cover(p, w, h, fx=0.5, fy=0.5):
        im = Image.open(p).convert('RGB'); s = max(w / im.width, h / im.height); im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
        x = int((im.width - w) * fx); y = int((im.height - h) * fy); return im.crop((x, y, x + w, y + h))

    def font(name, size, wght=None):
        f = ImageFont.truetype(PUB + name, size)
        if wght:
            try: f.set_variation_by_axes([wght])
            except Exception: pass
        return f

    def fit_font(draw, txt, fname, start_sz, max_w, min_sz=44):
        sz = start_sz
        while True:
            f = font(fname, sz, 700)
            bb = draw.textbbox((0, 0), txt, font=f)
            if bb[2] - bb[0] <= max_w or sz <= min_sz:
                return f, bb
            sz -= 4

    def shadow_text(draw, xy, txt, f, fill, sh=6):
        x, y = xy
        for dx, dy in [(sh, sh), (sh + 2, sh + 2)]: draw.text((x + dx, y + dy), txt, font=f, fill=DARK)
        draw.text((x, y), txt, font=f, fill=fill, stroke_width=3, stroke_fill=DARK)

    if layout == 'split_contrast':
        half = W // 2
        left = cover(ep / T['bg'], half, H, *T.get('bg_focus', [0.5, 0.55]))
        right = cover(ep / T['inset'], W - half, H, *T.get('inset_focus', [0.5, 0.55]))
        left = ImageEnhance.Color(left).enhance(1.18); right = ImageEnhance.Contrast(right).enhance(1.10)
        bg = Image.new('RGB', (W, H), DARK); bg.paste(left, (0, 0)); bg.paste(right, (half, 0))
        grad = Image.new('L', (W, H)); gd = ImageDraw.Draw(grad)
        for y in range(H):
            top_a = int(max(0, 185 * (1 - y / 290)))
            bot_a = int(max(0, 195 * ((y - (H - 220)) / 220))) if y > H - 220 else 0
            gd.line([(0, y), (W, y)], fill=max(top_a, bot_a))
        bg = Image.composite(Image.new('RGB', (W, H), DARK), bg, grad)
        d = ImageDraw.Draw(bg)
        d.rectangle([half - 7, 0, half + 7, H], fill=ACC)
        fh, _ = fit_font(d, T['headline'], 'oswald.ttf', 116, 1000, 66)
        shadow_text(d, (42, 18), T['headline'], fh, CREAM)
        fb, bb = fit_font(d, T['banner'], 'oswald.ttf', 56, 1080, 38)
        bw = bb[2] - bb[0] + 48
        d.rectangle([42, H - 122, 42 + bw, H - 40], fill=ACC)
        d.text((66, H - 122 + (82 - (bb[3] - bb[1])) / 2 - bb[1]), T['banner'], font=fb, fill=DARK)
        cx, cy, r = 1178, 86, 70
        d.ellipse([cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6], fill=CREAM)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=SEC)
        fn = font('oswald.ttf', 92, 700); bb = d.textbbox((0, 0), '10', font=fn)
        d.text((cx - (bb[2] - bb[0]) / 2 - bb[0], cy - (bb[3] - bb[1]) / 2 - bb[1]), '10', font=fn, fill=CREAM)
        fp = font('inter.ttf', 38, 800); bb = d.textbbox((0, 0), badge_txt, font=fp)
        pw2 = bb[2] - bb[0] + 44
        d.rounded_rectangle([W - pw2 - 34, H - 104, W - 34, H - 40], radius=14, fill=SEC)
        d.text((W - pw2 - 12, H - 72 - (bb[3] - bb[1]) / 2 - bb[1]), badge_txt, font=fp, fill=CREAM)
    elif layout == 'editorial_frame':
        bg = cover(ep / T['bg'], W, H, *T.get('bg_focus', [0.65, 0.55]))
        bg = ImageEnhance.Color(bg).enhance(1.12); bg = ImageEnhance.Contrast(bg).enhance(1.08)
        grad = Image.new('L', (W, H)); gd = ImageDraw.Draw(grad)
        for x in range(W):
            a = int(max(0, 235 * (1 - x / 760)))
            gd.line([(x, 0), (x, H)], fill=a)
        bg = Image.composite(Image.new('RGB', (W, H), DARK), bg, grad)
        d = ImageDraw.Draw(bg)
        d.rectangle([14, 14, W - 14, H - 14], outline=ACC, width=8)
        d.rectangle([42, 46, 58, H - 46], fill=ACC)
        fp = font('inter.ttf', 38, 800); bb = d.textbbox((0, 0), badge_txt, font=fp)
        d.rounded_rectangle([84, 52, 132 + (bb[2] - bb[0]), 112], radius=10, fill=SEC)
        d.text((108, 82 - (bb[3] - bb[1]) / 2 - bb[1]), badge_txt, font=fp, fill=CREAM)
        fh, _ = fit_font(d, T['headline'], 'oswald.ttf', 112, 740, 62)
        shadow_text(d, (84, 150), T['headline'], fh, CREAM)
        fb, bb = fit_font(d, T['banner'], 'oswald.ttf', 52, 720, 34)
        bw = bb[2] - bb[0] + 40
        d.rectangle([84, 320, 84 + bw, 400], fill=ACC)
        d.text((104, 320 + (80 - (bb[3] - bb[1])) / 2 - bb[1]), T['banner'], font=fb, fill=DARK)
        fn = font('oswald.ttf', 120, 700)
        shadow_text(d, (84, H - 190), 'TOP 10', fn, ACC)
        pw, ph = 390, 240; pol = cover(ep / T['inset'], pw, ph, *T.get('inset_focus', [0.5, 0.55]))
        fr = Image.new('RGB', (pw + 18, ph + 18), ACC); fr.paste(pol, (9, 9))
        bg.paste(fr, (W - fr.width - 42, H - fr.height - 42))
    elif layout == 'dramatic_spotlight':
        bg = cover(ep / T['bg'], W, H, *T.get('bg_focus', [0.55, 0.5]))
        bg = ImageEnhance.Color(bg).enhance(1.20); bg = ImageEnhance.Contrast(bg).enhance(1.12)
        grad = Image.new('L', (W, H)); gd = ImageDraw.Draw(grad)
        for y in range(H):
            a = int(max(0, 225 * ((y - 260) / (H - 260)))) if y > 260 else 25
            gd.line([(0, y), (W, y)], fill=a)
        bg = Image.composite(Image.new('RGB', (W, H), DARK), bg, grad)
        pw, ph = 380, 236; pol = cover(ep / T['inset'], pw, ph, *T.get('inset_focus', [0.5, 0.55]))
        fr = Image.new('RGB', (pw + 18, ph + 18), ACC); fr.paste(pol, (9, 9))
        fr = fr.convert('RGBA').rotate(-3, expand=True, resample=Image.BICUBIC)
        sh = Image.new('RGBA', fr.size, (0, 0, 0, 0)); sh.paste((0, 0, 0, 160), mask=fr.split()[3]); sh = sh.filter(ImageFilter.GaussianBlur(10))
        bg = bg.convert('RGBA')
        bg.alpha_composite(sh, (W - fr.width - 28, 34)); bg.alpha_composite(fr, (W - fr.width - 36, 26))
        d = ImageDraw.Draw(bg)
        fp = font('inter.ttf', 40, 800); bb = d.textbbox((0, 0), badge_txt, font=fp)
        d.rounded_rectangle([38, 32, 86 + (bb[2] - bb[0]), 98], radius=14, fill=SEC)
        d.text((62, 65 - (bb[3] - bb[1]) / 2 - bb[1]), badge_txt, font=fp, fill=CREAM)
        fh, _ = fit_font(d, T['headline'], 'oswald.ttf', 124, 1020, 68)
        shadow_text(d, (42, H - 270), T['headline'], fh, CREAM)
        fb, bb = fit_font(d, T['banner'], 'oswald.ttf', 56, 1000, 38)
        bw = bb[2] - bb[0] + 44
        d.rectangle([42, H - 118, 42 + bw, H - 36], fill=ACC)
        d.text((64, H - 118 + (82 - (bb[3] - bb[1])) / 2 - bb[1]), T['banner'], font=fb, fill=DARK)
        cx, cy, r = 1178, H - 102, 72
        d.ellipse([cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6], fill=CREAM)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ACC)
        fn = font('oswald.ttf', 96, 700); bb = d.textbbox((0, 0), '10', font=fn)
        d.text((cx - (bb[2] - bb[0]) / 2 - bb[0], cy - (bb[3] - bb[1]) / 2 - bb[1]), '10', font=fn, fill=DARK)
    else:
        bg = cover(ep / T['bg'], W, H, *T.get('bg_focus', [0.5, 0.6]))
        bg = ImageEnhance.Color(bg).enhance(1.15); bg = ImageEnhance.Contrast(bg).enhance(1.08)
        grad = Image.new('L', (W, H)); gd = ImageDraw.Draw(grad)
        for y in range(H): gd.line([(0, y), (W, y)], fill=int(max(0, 170 * (1 - y / 330))))
        bg = Image.composite(Image.new('RGB', (W, H), (0, 0, 0)), bg, grad)
        d = ImageDraw.Draw(bg)
        fh, _ = fit_font(d, T['headline'], 'oswald.ttf', 118, 990, 70)
        shadow_text(d, (40, 14), T['headline'], fh, CREAM)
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
        fp = font('inter.ttf', 40, 800); bb = d.textbbox((0, 0), badge_txt, font=fp)
        pw2 = bb[2] - bb[0] + 48; d.rounded_rectangle([30, H - 96, 30 + pw2, H - 30], radius=16, fill=SEC); d.text((54, H - 63 - (bb[3] - bb[1]) / 2 - bb[1]), badge_txt, font=fp, fill=CREAM)
    out = ep / ('thumbnail_ep%02d.png' % cfg['ep'])
    bg.convert('RGB').save(out); print(out, f'layout={layout}', Image.open(out).size)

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
    hdr = L('credits') + ':'
    lines = [hdr]
    for a, l in order: lines.append('%s (%s): %s' % (a, l, '; '.join(groups[(a, l)])))
    cred = '\n'.join(lines)
    compact = hdr + '\n' + '; '.join(f'{a} ({l})' for a, l in order)
    if len(cred) > 3200:
        cred = compact
    full = [hdr] + ['%s – %s – %s – %s' % (c['title'].replace('File:', ''), html.unescape(c.get('author') or 'unbekannt'), html.unescape(c.get('license') or ''), c['page']) for c in C]
    return cred, '\n'.join(full), compact

def channel_disclaimer():
    if is_car_channel():
        return L('disclaimer')
    if is_new_format():
        fmt = CHANNEL.get('format')
        if fmt == 'country_rankings':
            return 'Hinweis: Die Zahlen stammen aus der genannten Quelle und gelten für das angezeigte Datum.' if LANG == 'de' else 'Note: Figures come from the cited source and apply to the date shown on screen.'
        if fmt == 'old_prices':
            return 'Hinweis: Preise von September 1990 laut Statistischem Landesamt Baden-Württemberg. „Heute“ ist der inflationsbereinigte Wert nach dem Destatis-Verbraucherpreisindex, kein aktueller Ladenpreis. 1 Euro = 1,95583 DM.' if LANG == 'de' else 'Note: September 1990 prices are from the Baden-Württemberg statistical office. “Today” is the inflation-adjusted value from the Destatis consumer price index, not a current shelf price. 1 euro = 1.95583 DM.'
        if fmt == 'famous_disasters':
            return 'Hinweis: Ursachen und Zahlen folgen den zitierten Wikipedia-Artikeln und den dort genannten Untersuchungen.' if LANG == 'de' else 'Note: Causes and figures follow the cited Wikipedia articles and the investigations named there.'
        return 'Hinweis: Angaben zu den Orten folgen den zitierten Wikipedia-Artikeln.' if LANG == 'de' else 'Note: Place details follow the cited Wikipedia articles.'
    if LANG == 'de':
        return 'Hinweis: Historische Umsatz-, Filial- und Mitarbeiterzahlen beruhen auf öffentlich zugänglichen Quellen und können je nach Quelle leicht variieren.'
    if LANG == 'en':
        return 'Note: Historical revenue, store, and employee figures are based on publicly available sources and may vary slightly by source.'
    return ''

def stage_meta(ep, cfg):
    R = jload(ep / 'research.json'); M = jload(ep / 'metadata_text.json', {})
    ch, total = chapters(ep)
    cred, full, compact = credits_text(ep)
    (ep / 'image_credits_for_description.txt').write_text(cred)
    (ep / 'image_credits_for_description_full_links.txt').write_text(full)
    disc = channel_disclaimer()
    disc_block = ('\n\n' + disc) if disc else ''
    base_desc = M['intro'].strip() + '\n\n' + L('chapters') + ':\n' + '\n'.join(ch) + '\n\n' + M['outro'].strip() + \
        '\n\n' + L('subscribe').format(channel=CHANNEL.get('name', '')) + disc_block + '\n\n'
    desc = base_desc + cred
    if is_new_format() and R.get('sources'):
        src_lines = ['Sources:' if LANG != 'de' else 'Quellen:']
        for src in R['sources']:
            src_lines.append('- ' + str(src))
        desc = desc + chr(10)+chr(10) + chr(10).join(src_lines)
    if len(desc) >= 4950:
        desc = base_desc + compact
    if len(desc) >= 4950:
        desc = desc[:4940].rsplit(';', 1)[0] + '…'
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

ALIASES = {'prepare': ['research', 'script', 'images', 'tts', 'beats', 'build', 'preflight', 'bundle'], 'finalize': ['master', 'thumb', 'meta', 'qa']}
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
    chk('channel config', ch.get('name') and ch.get('format'), f"{ch['id']} ({ch.get('name')}), format={ch.get('format')}, item_kind={ch.get('item_kind', 'car')}")
    chk('language', lang in SUPPORTED_LANGUAGES and all(k in li['labels'] for k in ('chapters', 'rank', 'intro', 'conclusion')) and li.get('tts_rules'),
        f"{lang} = {li['name']} (YouTube defaultLanguage={li['yt_default_language']}, labels: {li['labels']['chapters']}/{li['labels']['rank']}/{li['labels']['conclusion']})")
    chk('channel languages', lang in ch.get('languages', [lang]), 'allowed: ' + ','.join(ch.get('languages', [])))
    for v in ('RADAR_QWEN_API_KEY', 'LUNEAN_API_KEY'):
        chk('env ' + v, bool(os.environ.get(v, '').strip()), 'set' if os.environ.get(v, '').strip() else 'missing')
    if os.environ.get('RADAR_QWEN_API_KEY', '').strip():
        try:
            import httpx
            for m_id in ('qwen-plus', 'qwen-flash'):
                r = httpx.post(BASE_URL + '/chat/completions', headers={'Authorization': 'Bearer ' + key()},
                               json={'model': m_id, 'messages': [{'role': 'user', 'content': 'Reply with OK.'}], 'max_tokens': 5}, timeout=60)
                chk(f'qwen ping ({m_id})', r.status_code == 200, f'HTTP {r.status_code}')
        except Exception as e:
            chk('qwen ping', False, type(e).__name__)
    for b in ('ffmpeg', 'ffprobe', 'node', 'npx'):
        chk('binary ' + b, shutil.which(b), shutil.which(b) or 'not found')
    chk('remotion sources', (REMOTION / 'package.json').exists() and (REMOTION / 'src/index.jsx').exists())
    chk('builder tools', (TOOLS / 'ffa_tts.py').exists() and (TOOLS / 'build_episode.py').exists())
    if ch.get('format') == 'kids_quiz':
        chk('kids_quiz module', (BUILDER / 'kids_quiz.py').exists() and (BUILDER / 'kids_music.py').exists())
        chk('kids_quiz composition', (REMOTION / 'src/KidsQuiz.jsx').exists() and 'KidsQuiz' in (REMOTION / 'src/Root.jsx').read_text())
        chk('kids_quiz fonts', all((REMOTION / 'public/fonts' / f).exists() for f in ('Fredoka.ttf', 'Baloo2.ttf', 'Nunito.ttf', 'NotoSansDevanagari.ttf')))
    print('DRY RUN ' + ('OK' if ok else 'FAILED'))
    return 0 if ok else 1

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('stage', nargs='?', default='all')
    ap.add_argument('--channel', default='blech_asphalt')
    ap.add_argument('--language', default=None, help='override channel default: ' + '|'.join(SUPPORTED_LANGUAGES))
    ap.add_argument('--ep', type=int, default=None); ap.add_argument('--dir'); ap.add_argument('--topic')
    ap.add_argument('--publish-date', default=None); ap.add_argument('--publish-time', default=None)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--length-minutes', default=None, help='target video length in minutes, or auto (default)')
    a = ap.parse_args()
    reg, CHANNEL = load_channel(a.channel)
    LANG = a.language if a.language not in (None, '', 'auto') else CHANNEL.get('language', 'de')
    get_language(LANG)
    ROOT = REPO / 'episodes' / a.channel
    if a.dry_run:
        length_plan.resolve_length(a.length_minutes, CHANNEL, None)
        sys.exit(dry_run(CHANNEL, LANG))
    ROOT.mkdir(parents=True, exist_ok=True)
    n = a.ep or CHANNEL.get('next_episode', 1)
    if a.dir: ep = ROOT / a.dir
    else:
        found = [p.name for p in ROOT.glob('ep%02d_*' % n)]
        ep = ROOT / (found[0] if found else 'ep%02d_%s' % (n, re.sub(r'[^a-z0-9]+', '_', (a.topic or 'episode').lower()).strip('_')[:40]))
    for sub in ('img', 'public', 'work/commons', 'tts', 'tools'): (ep / sub).mkdir(parents=True, exist_ok=True)
    _prev_cfg = jload(ep / 'build_config.json', {}) if (ep / 'build_config.json').exists() else {}
    LENGTH_MINUTES = length_plan.resolve_length(a.length_minutes, CHANNEL, _prev_cfg)
    cfg = {'ep': n, 'topic': a.topic, 'language': LANG, 'channel': a.channel,
           'length_minutes': LENGTH_MINUTES if LENGTH_MINUTES is not None else 'auto',
           'publish_date': a.publish_date or (CHANNEL.get('next_publish_date') if CHANNEL.get('next_episode') == n else None) or time.strftime('%Y-%m-%d'),
           'publish_time': a.publish_time or CHANNEL.get('publish_time', '17:00')}
    jdump(ep / 'build_config.json', cfg)
    _USAGE_FILE = ep / 'work/qwen_usage.json'
    ensure_variety_profile(ep, cfg)
    for f in (REMOTION / 'public').iterdir():   # shared SFX / fonts into the episode public dir
        if f.is_file() and not (ep / 'public' / f.name).exists(): shutil.copy(f, ep / 'public' / f.name)
    if CHANNEL.get('format') == 'kids_quiz':
        import kids_quiz
        for f in (REMOTION / 'public' / 'fonts').glob('*.ttf'):
            (ep / 'public' / 'fonts').mkdir(parents=True, exist_ok=True)
            if not (ep / 'public' / 'fonts' / f.name).exists(): shutil.copy(f, ep / 'public' / 'fonts' / f.name)
        for st in (STAGES if a.stage == 'all' else ALIASES.get(a.stage, [a.stage])):
            print('=== stage', st, '(kids_quiz)', flush=True)
            kids_quiz.run_stage(st, ep, cfg, CHANNEL)
        print_qwen_cost_summary(ep)
        sys.exit(0)
    for s in (STAGES if a.stage == 'all' else ALIASES.get(a.stage, [a.stage])):
        print('=== stage', s, flush=True); globals()['stage_' + s](ep, cfg)
    print_qwen_cost_summary(ep)
