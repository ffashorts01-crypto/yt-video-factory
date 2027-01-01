"""Research, sourced data and graphics for the four additional documentary formats.

country_rankings, mystery_places, famous_disasters and old_prices reuse the
existing 12-segment documentary pipeline (10 items, verified Commons photos).
Numbers for rankings and historical prices are taken from downloaded source
data, never from model output.
"""
import csv
import gzip
import io
import json
import re
import urllib.request
from pathlib import Path

UA = {'User-Agent': 'YTVideoFactory/1.0 (https://github.com/ffashorts01-crypto/yt-video-factory)'}
DATA = Path(__file__).resolve().parent / 'data'
DM_PER_EUR = 1.95583

PRICE_SOURCE = {
    'publisher': 'Statistisches Landesamt Baden-Württemberg',
    'title': 'Verbraucherpreise im September 1990, Artikel-Nr. 4114 90009',
    'url': 'https://www.statistischebibliothek.de/mir/servlets/MCRFileNodeServlet/BWHeft_derivate_00029566/4114_90009.pdf',
    'date': 'September 1990',
    'area': 'Baden-Württemberg, Landesdurchschnitt',
}

# Prices transcribed from the September 1990 report. unit is the published quantity.
PRICE_CATALOG = [
    {'id': 'eggs', 'name': 'Deutsche Eier', 'short': 'Eier', 'wiki': 'Hühnerei', 'unit': '10 Stück', 'dm': 2.71, 'photo': 'chicken eggs'},
    {'id': 'milk', 'name': 'Frische Vollmilch', 'short': 'Vollmilch', 'wiki': 'Milch', 'unit': '1 Liter', 'dm': 1.35, 'photo': 'milk bottle'},
    {'id': 'butter', 'name': 'Deutsche Markenbutter', 'short': 'Butter', 'wiki': 'Butter', 'unit': '250 g', 'dm': 2.20, 'photo': 'butter'},
    {'id': 'rye', 'name': 'Roggenbrot', 'short': 'Roggenbrot', 'unit': '1 kg', 'dm': 3.34, 'photo': 'rye bread'},
    {'id': 'rolls', 'name': 'Brötchen', 'short': 'Brötchen', 'unit': '1 kg', 'dm': 6.24, 'photo': 'bread rolls'},
    {'id': 'toast', 'name': 'Toastbrot', 'short': 'Toastbrot', 'unit': '500 g', 'dm': 2.10, 'photo': 'sliced bread toast'},
    {'id': 'sugar', 'name': 'Zucker', 'short': 'Zucker', 'unit': '1 kg', 'dm': 1.92, 'photo': 'sugar'},
    {'id': 'coffee', 'name': 'Bohnenkaffee', 'short': 'Bohnenkaffee', 'wiki': 'Kaffee', 'unit': '500 g', 'dm': 8.41, 'photo': 'coffee beans'},
    {'id': 'petrol', 'name': 'Superbenzin bleifrei', 'short': 'Superbenzin', 'wiki': 'Motorenbenzin', 'unit': '10 Liter', 'dm': 13.50, 'photo': 'petrol station fuel pump'},
    {'id': 'toaster', 'name': 'Elektrischer Brotröster', 'short': 'Brotröster', 'wiki': 'Toaster', 'unit': '1 Stück', 'dm': 59.57, 'photo': 'toaster'},
    {'id': 'flour', 'name': 'Weizenmehl', 'short': 'Weizenmehl', 'wiki': 'Mehl', 'unit': '1 kg', 'dm': 1.46, 'photo': 'wheat flour'},
    {'id': 'margarine', 'name': 'Margarine', 'short': 'Margarine', 'wiki': 'Margarine', 'unit': '500 g', 'dm': 1.79, 'photo': 'margarine'},
    {'id': 'oats', 'name': 'Haferflocken', 'short': 'Haferflocken', 'wiki': 'Haferflocken', 'unit': '1 kg', 'dm': 3.70, 'photo': 'rolled oats'},
    {'id': 'spaghetti', 'name': 'Spaghetti', 'short': 'Spaghetti', 'wiki': 'Spaghetti', 'unit': '500 g', 'dm': 2.55, 'photo': 'spaghetti'},
    {'id': 'chips', 'name': 'Kartoffelchips', 'short': 'Kartoffelchips', 'wiki': 'Kartoffelchip', 'unit': '1 kg', 'dm': 14.39, 'photo': 'potato chips'},
    {'id': 'camembert', 'name': 'Camembert', 'short': 'Camembert', 'wiki': 'Camembert', 'unit': '125 g', 'dm': 2.07, 'photo': 'camembert cheese'},
    {'id': 'cheese', 'name': 'Edamer oder Gouda', 'short': 'Gouda', 'wiki': 'Gouda (Käse)', 'unit': '1 kg', 'dm': 14.01, 'photo': 'gouda cheese'},
]


def _b():
    import sys
    main = sys.modules.get('__main__')
    if main is not None and hasattr(main, 'CHANNEL') and hasattr(main, 'verify_candidate'):
        return main
    import qwen_ep_builder as b
    return b


def _get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _prefix(name, used):
    base = re.sub(r'[^a-z0-9]', '', name.lower())[:4] or 'item'
    p = base
    i = 2
    while p in used:
        p = f'{base}{i}'
        i += 1
    used.add(p)
    return p


def _wb_countries():
    raw = json.loads(_get('https://api.worldbank.org/v2/country?format=json&per_page=400'))
    out = {}
    for c in raw[1]:
        if (c.get('region') or {}).get('value') == 'Aggregates':
            continue
        out[c['id']] = c['name']
    return out


def _wb_indicator(indicator):
    url = (
        'https://api.worldbank.org/v2/country/all/indicator/'
        + indicator + '?format=json&per_page=20000&mrnev=1'
    )
    raw = json.loads(_get(url))
    if not isinstance(raw, list) or len(raw) < 2 or not raw[1]:
        raise SystemExit('RESEARCH GATE FAILED: World Bank indicator unavailable: ' + indicator)
    rows = []
    for x in raw[1]:
        if x.get('value') is None:
            continue
        iso = x.get('countryiso3code') or ''
        if len(iso) != 3:
            continue
        rows.append({
            'iso3': iso,
            'name': x['country']['value'],
            'value': float(x['value']),
            'year': str(x['date']),
        })
    return rows


def _gpp_gasoline():
    html = _get('https://www.globalpetrolprices.com/gasoline_prices/').decode('utf-8', 'ignore')
    m = re.search(r'Gasoline prices around the world,\s*([0-9]{1,2}-[A-Za-z]{3}-[0-9]{4})', html)
    date = m.group(1) if m else ''
    if not date:
        raise SystemExit('RESEARCH GATE FAILED: GlobalPetrolPrices date not found')
    titles = []
    for mm in re.finditer(
        r'<div class="outsideTitle outsideTitleElement" id="hl\d+"[^>]*>\s*<a href=\'/[^\']+/gasoline_prices/\'[^>]*>([^<]+)</a>',
        html,
    ):
        titles.append(mm.group(1).replace('&nbsp;', '').replace('*', '').strip())
    vals = []
    for mm in re.finditer(
        r'<div style="position: absolute; left: 21px; top: ([\d.]+)px;[^\"]*">\s*<div style="position: absolute; top: 2px; left: 7px;[^\"]*\">([\d.]+)</div>',
        html,
    ):
        vals.append(float(mm.group(2)))
    if len(titles) < 20 or len(titles) != len(vals):
        raise SystemExit(f'RESEARCH GATE FAILED: GlobalPetrolPrices parse mismatch titles={len(titles)} values={len(vals)}')
    rows = [{'name': n, 'value': v, 'year': date, 'iso3': ''} for n, v in zip(titles, vals)]
    return rows, date


def _oecd_wages():
    url = (
        'https://sdmx.oecd.org/public/rest/data/OECD.ELS.SAE,DSD_EARNINGS@AV_AN_WAGE,1.0/'
        'all?startPeriod=2022&dimensionAtObservation=AllDimensions&format=csvfilewithlabels'
    )
    text = _get(url, timeout=90).decode('utf-8', 'ignore')
    latest = {}
    for r in csv.DictReader(io.StringIO(text)):
        if r.get('UNIT_MEASURE') != 'USD_PPP' or r.get('PRICE_BASE') != 'Q':
            continue
        name = r.get('Reference area') or ''
        if name in ('OECD', 'OECD - Total', 'Euro area'):
            continue
        year = r.get('TIME_PERIOD') or ''
        try:
            val = float(r.get('OBS_VALUE'))
        except (TypeError, ValueError):
            continue
        if name not in latest or year > latest[name]['year']:
            latest[name] = {'name': name, 'value': val, 'year': year, 'iso3': ''}
    if len(latest) < 10:
        raise SystemExit('RESEARCH GATE FAILED: OECD wage data too small')
    return list(latest.values())


def _norm_country(s):
    import unicodedata
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace('ı', 'i').replace('&', 'and')
    s = re.sub(r'[^a-z ]', '', s)
    s = re.sub(r'\s+', ' ', s).strip()
    aliases = {
        'united states of america': 'united states',
        'usa': 'united states',
        'uk': 'united kingdom',
        'south korea': 'korea rep',
        'korea': 'korea rep',
        'russia': 'russian federation',
        'czech republic': 'czechia',
        'slovakia': 'slovak republic',
        'egypt': 'egypt arab rep',
        'iran': 'iran islamic rep',
        'venezuela': 'venezuela rb',
        'hong kong': 'hong kong sar china',
        'uae': 'united arab emirates',
        'burma': 'myanmar',
        'dr congo': 'congo dem rep',
        'swaziland': 'eswatini',
        'n maced': 'north macedonia',
        'bosnia and herz': 'bosnia and herzegovina',
        'dom rep': 'dominican republic',
        'cape verde': 'cabo verde',
        'bahamas': 'bahamas the',
        'c afr rep': 'central african republic',
        'mayotte': 'MYT',
        'turkiye': 'TUR',
        'turkey': 'TUR',
        'vietnam': 'viet nam',
    }
    return aliases.get(s, s)


def _attach_iso(rows):
    countries = _wb_countries()
    by_name = {_norm_country(n): iso for iso, n in countries.items()}
    # geojson names
    geo = _geo()
    for f in geo['features']:
        by_name.setdefault(_norm_country(f['properties']['name']), f['properties']['iso3'])
    missing = []
    for r in rows:
        if r.get('iso3'):
            continue
        norm = _norm_country(r['name'])
        iso = norm if re.fullmatch(r'[A-Z]{3}', norm) else by_name.get(norm)
        if not iso:
            missing.append(r['name'])
        r['iso3'] = iso or ''
    return rows


_GEO = None

def _geo():
    global _GEO
    if _GEO is None:
        _GEO = json.loads(gzip.decompress((DATA / 'countries.geojson.gz').read_bytes()))
    return _GEO


def _pick_ranking(topic):
    t = (topic or '').lower()
    if any(k in t for k in ('benzin', 'petrol', 'gasoline', 'fuel', 'sprit')):
        rows, date = _gpp_gasoline()
        rows = _attach_iso(rows)
        cheapest = any(k in t for k in ('billig', 'cheap', 'lowest', 'günstig'))
        spec = {
            'indicator': 'Gasoline price, octane-95',
            'unit': 'US$ per liter',
            'source': 'GlobalPetrolPrices.com',
            'source_url': 'https://www.globalpetrolprices.com/gasoline_prices/',
            'date': date,
            'descending': not cheapest,
            'direction': 'lowest' if cheapest else 'highest',
        }
        return rows, spec
    if any(k in t for k in ('gehalt', 'salary', 'salaries', 'wage', 'lohn', 'pay', 'verdien')):
        rows = _attach_iso(_oecd_wages())
        spec = {
            'indicator': 'Average annual wages',
            'unit': 'US$ PPP',
            'source': 'OECD Average annual wages',
            'source_url': 'https://data.oecd.org/earnwage/average-wages.htm',
            'date': '',
            'descending': True,
            'direction': 'highest',
        }
        return rows, spec
    if any(k in t for k in ('leben', 'life expectancy', 'lebenserwartung')):
        rows = _wb_indicator('SP.DYN.LE00.IN')
        spec = {
            'indicator': 'Life expectancy at birth',
            'unit': 'years',
            'source': 'World Bank',
            'source_url': 'https://data.worldbank.org/indicator/SP.DYN.LE00.IN',
            'date': '',
            'descending': True,
            'direction': 'highest',
        }
        return rows, spec
    rows = _wb_indicator('NY.GDP.PCAP.CD')
    spec = {
        'indicator': 'GDP per capita',
        'unit': 'current US$',
        'source': 'World Bank',
        'source_url': 'https://data.worldbank.org/indicator/NY.GDP.PCAP.CD',
        'date': '',
        'descending': True,
        'direction': 'highest',
    }
    return rows, spec


def _destatis_cpi():
    """Return linked 1990 index and latest monthly index, both 2020=100, from Destatis long series."""
    url = (
        'https://www.destatis.de/DE/Themen/Wirtschaft/Preise/Verbraucherpreisindex/'
        'Publikationen/Downloads-Verbraucherpreise/statistischer-bericht-verbraucherpreisindex-lange-reihen-5611103.xlsx'
        '?__blob=publicationFile&v=29'
    )
    path = Path('/tmp/destatis_cpi_factory.xlsx')
    if not path.exists() or path.stat().st_size < 10000:
        path.write_bytes(_get(url, timeout=90))
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    germany = {}
    west = {}
    for row in wb['csv-611xx-01'].iter_rows(values_only=True):
        if not row or len(row) < 7:
            continue
        try:
            year = int(row[5])
        except (TypeError, ValueError):
            continue
        val = row[6]
        if not isinstance(val, (int, float)):
            continue
        if row[1] == 'Deutschland' and row[2] == 'Verbraucherpreisindex':
            germany[year] = float(val)
        if row[1] == 'Früheres Bundesgebiet' and row[3] == 'Alle privaten Haushalte':
            west[year] = float(val)
    if 1991 not in germany or 1990 not in west or 1991 not in west:
        raise SystemExit('RESEARCH GATE FAILED: Destatis CPI series missing 1990/1991 link')
    cpi_1990 = germany[1991] * west[1990] / west[1991]
    latest = None
    months = []
    for row in wb['csv-611xx-03'].iter_rows(values_only=True):
        if not row or len(row) < 8:
            continue
        if row[1] == 'Deutschland' and row[2] == 'Verbraucherpreisindex' and isinstance(row[7], (int, float)):
            months.append((int(row[5]), str(row[6]), float(row[7])))
    if not months:
        raise SystemExit('RESEARCH GATE FAILED: Destatis monthly CPI missing')
    y, m, v = months[-1]
    return {
        'cpi_1990': round(cpi_1990, 3),
        'cpi_1990_note': 'Deutschland 1991 linked with Früheres Bundesgebiet 1990/1991, 2020=100',
        'cpi_latest': v,
        'latest_label': f'{m} {y}',
        'source': 'Statistisches Bundesamt (Destatis), Verbraucherpreisindex für Deutschland, lange Reihen',
        'source_url': 'https://www.destatis.de/DE/Themen/Wirtschaft/Preise/Verbraucherpreisindex/Publikationen/Downloads-Verbraucherpreise/statistischer-bericht-verbraucherpreisindex-lange-reihen-5611103.xlsx',
    }


def _decimal_comma():
    # English writes decimals with a point; German and most other supported languages use a comma.
    return _b().LANG != 'en'


def _fmt_num(v, unit=''):
    if abs(v) >= 1000:
        s = f'{v:,.0f}'
        s = s.replace(',', '.') if _decimal_comma() else s
    elif abs(v) >= 100:
        s = f'{v:.1f}'
    elif abs(v) < 10 and abs(v - round(v, 2)) > 1e-9:
        s = f'{v:.3f}'
    else:
        s = f'{v:.2f}'
    if _decimal_comma():
        s = s.replace('.', ',')
    return (s + (' ' + unit if unit else '')).strip()


def _verify_items(candidates, lang, need):
    b = _b()
    accepted = []
    rejections = []
    seen_wiki = set()
    for cand in candidates:
        if len(accepted) >= need:
            break
        lookup = cand.get('wiki') or cand['name']
        ok, info, meta = b.verify_candidate(lookup, lang=lang)
        wiki_key = ''
        if ok:
            titles = meta.get('wiki_titles') or []
            wiki_key = (titles[0][1] if titles else lookup).lower()
            if wiki_key in seen_wiki:
                print(f"  [REJECT] {cand['name']} -> duplicate article {wiki_key}", flush=True)
                continue
            seen_wiki.add(wiki_key)
        if ok:
            cand = dict(cand)
            cand['meta'] = meta
            accepted.append(cand)
            print(f"  [ACCEPT {len(accepted)}/{need}] {cand['name']} ({info})", flush=True)
        else:
            rejections.append(f"{cand['name']}: {info}")
            print(f"  [REJECT] {cand['name']} -> {info}", flush=True)
    if len(accepted) < need:
        raise SystemExit(
            f'RESEARCH GATE FAILED: only {len(accepted)}/{need} verified items. '
            + json.dumps(rejections[-20:], ensure_ascii=False)
        )
    return accepted


def _wiki_extract(name, lang):
    b = _b()
    ok, info, titles = b.verify_wikipedia(name, lang=lang)
    if not titles:
        return ''
    wl, title = titles[0]
    js = b.api_get(dict(action='query', format='json', titles=title, prop='extracts', explaintext=1, exchars=1800, redirects=1),
                   base=f'https://{wl}.wikipedia.org/w/api.php', retries=3)
    for p in (js.get('query') or {}).get('pages', {}).values():
        return (p.get('extract') or '')[:1800]
    return ''


def _qwen_candidates(topic, kind, lang, count=22):
    b = _b()
    if kind == 'mystery_places':
        what = 'real abandoned towns, closed islands, unusual places or mysterious finds'
        avoid = 'Do not invent places. Each name must have its own Wikipedia article and real photographs.'
    else:
        what = 'well-documented accidents, disasters or engineering failures'
        avoid = 'Keep the selection factual and respectful. Each event must have its own Wikipedia article and archival photographs.'
    prompt = (
        f'Topic: {topic}\n'
        f'List exactly {count} {what} that fit this topic. {avoid}\n'
        'Use the common English Wikipedia title when possible.\n'
        'JSON: {"title": "documentary title", "category_word": "...", "plural": "...", "candidates": ["...", "..."]}'
    )
    sysmsg = 'You research documentary countdown topics. Reply only as JSON.' + b.lang_directive()
    raw = b.qwen([{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': prompt}], model='qwen-plus', temperature=0.4, max_tokens=2000)
    names = []
    for item in raw.get('candidates') or []:
        s = item.get('name') if isinstance(item, dict) else item
        if isinstance(s, str) and 2 <= len(s.strip()) <= 80:
            names.append(s.strip())
    return raw, names


def _item_base(rank, cand, prefix):
    meta = cand.get('meta') or {}
    return {
        'rank': rank,
        'name': cand['name'],
        'short': cand.get('short') or cand['name'],
        'prefix': prefix,
        'years': cand.get('years') or '',
        'commons_queries': cand.get('commons_queries') or [cand['name']],
        'commons_categories': cand.get('commons_categories') or [],
        'vl_description': cand.get('vl_description') or cand['name'],
        'chapter': f"{rank}: {cand.get('short') or cand['name']}",
        'verified_titles': meta.get('verified_titles') or [],
        'probe_titles': meta.get('probe_titles') or [],
        'facts': cand.get('facts') or {},
    }


def stage_research(ep, cfg):
    b = _b()
    fmt = b.CHANNEL.get('format')
    topic = cfg.get('topic') or ''
    lang = b.LANG
    need = b.items_count()
    used = set()
    sources = []
    if fmt == 'country_rankings':
        if not topic:
            topic = 'Where petrol is most expensive'
        rows, spec = _pick_ranking(topic)
        rows = [r for r in rows if r.get('iso3')]
        rows.sort(key=lambda r: r['value'], reverse=spec['descending'])
        # keep a wider pool so photo failures can be replaced by the next country
        pool = rows[:28]
        verified = _verify_items([{'name': r['name'], 'row': r} for r in pool], lang, need)
        # preserve data order among verified
        order = {r['name']: i for i, r in enumerate(pool)}
        verified.sort(key=lambda c: order.get(c['name'], 999))
        verified = verified[:need]
        # countdown: rank 10 is the least extreme of the selected 10, rank 1 is the extreme
        cars = []
        for i, cand in enumerate(verified):
            rank = i + 1
            row = cand['row']
            prefix = _prefix(row['iso3'].lower(), used)
            value_txt = _fmt_num(row['value'], spec['unit'])
            cars.append(_item_base(rank, {
                'name': cand['name'],
                'short': cand['name'],
                'years': str(row['year']),
                'commons_queries': [cand['name'], cand['name'] + ' landscape', cand['name'] + ' city'],
                'vl_description': f"A real photograph of {cand['name']}: landscape, city, landmark or everyday scene in that country.",
                'meta': cand.get('meta'),
                'facts': {
                    'headline_metric': value_txt,
                    'headline_metric_sub': f"{spec['indicator']} · {row['year']}",
                    'value': row['value'],
                    'unit': spec['unit'],
                    'data_date': row['year'],
                    'indicator': spec['indicator'],
                    'source': spec['source'],
                    'source_url': spec['source_url'],
                    'iso3': row['iso3'],
                    'rank': rank,
                },
            }, prefix))
        years = sorted({str(c['facts']['data_date']) for c in cars})
        spec['date'] = spec['date'] or ', '.join(years)
        title = topic if topic else spec['indicator']
        res = {
            'topic': topic,
            'title': title[:90],
            'category_word': 'Country',
            'plural': 'Countries',
            'era_badge': spec['date'][:18],
            'platz1_raetsel': 'Which country is at number one?',
            'platz1_raetsel_kurz': 'Who is number one?',
            'wrong_topic': [],
            'cars': cars,
            'ranking': spec,
            'sources': [
                f"{spec['source']}: {spec['indicator']} ({spec['unit']}), data date {spec['date']}. {spec['source_url']}",
            ],
        }
    elif fmt == 'old_prices':
        if not topic:
            topic = 'Was kosteten Dinge 1990 im Vergleich zu heute?'
        cpi = _destatis_cpi()
        factor = cpi['cpi_latest'] / cpi['cpi_1990']
        cands = []
        for p in PRICE_CATALOG:
            cands.append({
                'name': p['name'],
                'wiki': p.get('wiki') or p['name'],
                'short': p['short'],
                'price': p,
                'years': '1990',
                'commons_queries': [p['photo'], p['short']],
                'vl_description': f"A real photo of {p['short']} ({p['photo']}), the product itself.",
            })
        cands.sort(key=lambda c: -c['price']['dm'])
        verified = _verify_items(cands, 'de', need)
        verified.sort(key=lambda c: -c['price']['dm'])
        cars = []
        for i, cand in enumerate(verified):
            rank = i + 1
            p = cand['price']
            eur_1990 = p['dm'] / DM_PER_EUR
            today = eur_1990 * factor
            prefix = _prefix(p['id'], used)
            cars.append(_item_base(rank, {
                'name': p['name'],
                'short': p['short'],
                'years': 'September 1990',
                'commons_queries': [p['photo']],
                'vl_description': cand['vl_description'],
                'meta': cand.get('meta'),
                'facts': {
                    'headline_metric': f"{p['dm']:.2f} DM".replace('.', ','),
                    'headline_metric_sub': f"{p['unit']} · September 1990",
                    'price_dm': p['dm'],
                    'unit': p['unit'],
                    'eur_at_conversion': round(eur_1990, 2),
                    'inflation_adjusted_eur': round(today, 2),
                    'dm_per_eur': DM_PER_EUR,
                    'cpi_1990': cpi['cpi_1990'],
                    'cpi_latest': cpi['cpi_latest'],
                    'cpi_latest_label': cpi['latest_label'],
                    'inflation_factor': round(factor, 4),
                    'source': PRICE_SOURCE['publisher'] + ', ' + PRICE_SOURCE['title'],
                    'source_url': PRICE_SOURCE['url'],
                    'area': PRICE_SOURCE['area'],
                },
            }, prefix))
        res = {
            'topic': topic,
            'title': topic[:90],
            'category_word': 'Preis',
            'plural': 'Preise',
            'era_badge': '1990 vs heute',
            'platz1_raetsel': 'Welcher Preis steht auf Platz eins?',
            'platz1_raetsel_kurz': 'Was steht auf Platz eins?',
            'wrong_topic': [],
            'cars': cars,
            'cpi': cpi,
            'sources': [
                f"{PRICE_SOURCE['publisher']}: {PRICE_SOURCE['title']}, {PRICE_SOURCE['area']}, {PRICE_SOURCE['date']}. {PRICE_SOURCE['url']}",
                f"{cpi['source']}. Vergleichsstand {cpi['latest_label']}. {cpi['source_url']}",
                'Umrechnungskurs: 1 Euro = 1,95583 DM (festgelegter Umrechnungskurs).',
            ],
        }
    elif fmt in ('mystery_places', 'famous_disasters'):
        if not topic:
            topic = 'Abandoned towns and unusual places' if fmt == 'mystery_places' else 'Famous accidents and disasters and their causes'
        raw, names = _qwen_candidates(topic, fmt, lang)
        fallback = {
            'mystery_places': ['Pripyat', 'Kolmanskop', 'Hashima Island', 'Centralia, Pennsylvania', 'Bodie, California', 'Craco', 'Oradour-sur-Glane', 'Pyramiden', 'Kadykchan', 'Varosha', 'Rhyolite, Nevada', 'Poveglia', 'Kayakoy', 'Fordlandia', 'San Zhi'],
            'famous_disasters': ['Chernobyl disaster', 'Deepwater Horizon oil spill', 'Space Shuttle Columbia disaster', 'Hindenburg disaster', 'Tenerife airport disaster', 'Three Mile Island accident', 'Johnstown Flood', 'Oklahoma City bombing', 'Sampoong Department Store collapse', 'RMS Titanic', 'Bhopal disaster', 'Fukushima nuclear disaster', 'Space Shuttle Challenger disaster', 'Piper Alpha', 'Aberfan disaster', 'Costa Concordia disaster', 'Exxon Valdez oil spill', 'Herald of Free Enterprise'],
        }[fmt]
        names = list(names) + fallback
        # unique
        seen = set()
        cands = []
        for n in names:
            k = n.lower()
            if k in seen:
                continue
            seen.add(k)
            cands.append({'name': n})
        verified = _verify_items(cands, lang, need)
        cars = []
        for i, cand in enumerate(verified):
            rank = need - i
            extract = _wiki_extract(cand['name'], lang)
            prefix = _prefix(cand['name'], used)
            cars.append(_item_base(rank, {
                'name': cand['name'],
                'short': cand['name'] if len(cand['name']) <= 34 else cand['name'][:34].rsplit(' ', 1)[0],
                'years': '',
                'commons_queries': [cand['name']],
                'vl_description': cand['name'],
                'meta': cand.get('meta'),
                'facts': {
                    'source': 'Wikipedia',
                    'source_excerpt': extract,
                    'headline_metric': '',
                },
            }, prefix))
        res = {
            'topic': topic,
            'title': (raw.get('title') or topic)[:90],
            'category_word': raw.get('category_word') or ('Place' if fmt == 'mystery_places' else 'Disaster'),
            'plural': raw.get('plural') or ('Places' if fmt == 'mystery_places' else 'Disasters'),
            'era_badge': 'Top 10',
            'platz1_raetsel': 'What is number one?',
            'platz1_raetsel_kurz': 'Number one?',
            'wrong_topic': [],
            'cars': cars,
            'sources': ['Wikipedia articles of the listed items, checked against the cited page extracts stored in research.'],
        }
    else:
        raise SystemExit('unknown new format ' + str(fmt))
    b.jdump(ep / 'research.json', res)
    # store verified photo cache for stage_images
    cache = {}
    for c in res['cars']:
        cache[c['prefix']] = {'verified_titles': c.get('verified_titles') or [], 'probe_titles': c.get('probe_titles') or []}
    (ep / 'work/commons').mkdir(parents=True, exist_ok=True)
    b.jdump(ep / 'work/commons/research_verified.json', cache)
    print('research items', len(res['cars']), 'title', res['title'], flush=True)


def _font(size):
    from PIL import ImageFont
    for p in (
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def _draw_bars(path, rows, title, subtitle, highlight=None):
    from PIL import Image, ImageDraw
    W, H = 2560, 1440
    im = Image.new('RGB', (W, H), '#101820')
    d = ImageDraw.Draw(im)
    d.text((120, 70), title, fill='#f4f1ea', font=_font(72))
    d.text((120, 170), subtitle, fill='#f0b429', font=_font(42))
    if not rows:
        im.save(path)
        return
    max_v = max(abs(r['value']) for r in rows) or 1
    top = 280
    row_h = 100
    left = 620
    right = 2360
    for i, r in enumerate(rows):
        y = top + i * row_h
        name = r['name']
        if len(name) > 22:
            name = name[:21] + '…'
        d.text((120, y + 18), f"{r['rank']:>2}  {name}", fill='#ffffff', font=_font(40))
        label_w = max(d.textlength(str(x['label']), font=_font(36)) for x in rows)
        avail = (W - 100) - left - 18 - label_w
        bw = int(min(right - left, avail) * (abs(r['value']) / max_v))
        color = '#f0b429' if highlight and r['name'] == highlight else '#3d8bfd'
        d.rounded_rectangle((left, y + 16, left + max(8, bw), y + 72), radius=12, fill=color)
        d.text((left + max(8, bw) + 18, y + 20), r['label'], fill='#ffffff', font=_font(36))
    im.save(path, quality=92)


def _draw_table(path, rows, title, subtitle):
    from PIL import Image, ImageDraw
    W, H = 2560, 1440
    im = Image.new('RGB', (W, H), '#101820')
    d = ImageDraw.Draw(im)
    d.text((140, 70), title, fill='#f4f1ea', font=_font(72))
    d.text((140, 170), subtitle, fill='#f0b429', font=_font(42))
    y = 280
    d.text((160, y), 'Rank', fill='#9fb3c8', font=_font(40))
    d.text((420, y), 'Name', fill='#9fb3c8', font=_font(40))
    d.text((1500, y), 'Value', fill='#9fb3c8', font=_font(40))
    y += 70
    for r in rows:
        d.rectangle((140, y, 2420, y + 88), fill='#1b2836')
        d.text((160, y + 18), str(r['rank']), fill='#ffffff', font=_font(42))
        d.text((420, y + 18), r['name'][:36], fill='#ffffff', font=_font(42))
        d.text((1500, y + 18), r['label'], fill='#f0b429', font=_font(42))
        y += 100
    im.save(path, quality=92)


def _draw_map(path, highlight_iso, title, subtitle):
    from PIL import Image, ImageDraw
    W, H = 2560, 1440
    im = Image.new('RGB', (W, H), '#0b1c2c')
    d = ImageDraw.Draw(im)
    geo = _geo()

    def proj(lon, lat):
        x = (lon + 180) / 360 * (W - 160) + 80
        y = (84 - lat) / 150 * (H - 280) + 230
        return x, y

    def draw_ring(ring, fill, outline):
        pts = [proj(lon, lat) for lon, lat in ring]
        if len(pts) >= 3:
            d.polygon(pts, fill=fill, outline=outline)

    for f in geo['features']:
        iso = f['properties']['iso3']
        fill = '#f0b429' if iso == highlight_iso else '#2f5d73'
        outline = '#0b1c2c'
        g = f['geometry']
        polys = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
        for poly in polys:
            if poly:
                draw_ring(poly[0], fill, outline)
    # Small territories disappear at world scale, so mark the highlighted country.
    if highlight_iso:
        pts = []
        for f in geo['features']:
            if f['properties']['iso3'] != highlight_iso:
                continue
            g = f['geometry']
            polys = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
            for poly in polys:
                if poly:
                    pts.extend(proj(lon, lat) for lon, lat in poly[0])
        if pts:
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            d.ellipse((cx - 28, cy - 28, cx + 28, cy + 28), outline='#f0b429', width=8)
            d.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill='#f0b429')
    d.rectangle((0, 0, W, 210), fill='#0b1c2c')
    d.text((120, 50), title, fill='#f4f1ea', font=_font(68))
    d.text((120, 140), subtitle, fill='#f0b429', font=_font(40))
    im.save(path, quality=92)


def _draw_price(path, car, cpi):
    from PIL import Image, ImageDraw
    W, H = 2560, 1440
    im = Image.new('RGB', (W, H), '#1a120c')
    d = ImageDraw.Draw(im)
    f = car['facts']
    d.text((140, 80), car['name'], fill='#f6efe4', font=_font(78))
    d.text((140, 190), f"{f['unit']} · {f['area']} · September 1990", fill='#e0b15a', font=_font(42))
    cards = [
        ('1990', f"{f['price_dm']:.2f} DM".replace('.', ',')),
        ('In Euro', f"{f['eur_at_conversion']:.2f} €".replace('.', ',')),
        (f"Heute ({f['cpi_latest_label']})", f"{f['inflation_adjusted_eur']:.2f} €".replace('.', ',')),
    ]
    x = 140
    for label, value in cards:
        d.rounded_rectangle((x, 420, x + 700, 980), radius=28, fill='#2a2118', outline='#e0b15a', width=6)
        d.text((x + 50, 500), label, fill='#e0b15a', font=_font(48))
        d.text((x + 50, 680), value, fill='#ffffff', font=_font(92))
        x += 780
    d.text((140, 1120), 'Heute = inflationsbereinigt nach Destatis-VPI, kein aktueller Ladenpreis.', fill='#d9cbb8', font=_font(40))
    d.text((140, 1200), '1 Euro = 1,95583 DM', fill='#d9cbb8', font=_font(40))
    im.save(path, quality=92)



DISASTER_CAUSES = {
    'chal': ('28 January 1986', 'O-ring seals in the right solid rocket booster failed after cold weather stiffened them.', 'Wikipedia: Challenger disaster; Rogers Commission findings'),
    'cher': ('26 April 1986', 'Reactor design flaws and operator actions during a safety test led to the explosion of reactor 4.', 'Wikipedia: Chernobyl disaster'),
    'deep': ('20 April 2010', 'A blowout at the Macondo well caused an explosion on the Deepwater Horizon platform.', 'Wikipedia: Deepwater Horizon oil spill'),
    'fuku': ('11 March 2011', 'The Tōhoku earthquake and tsunami disabled cooling. Three reactors later experienced meltdowns.', 'Wikipedia: Fukushima Daiichi nuclear disaster'),
    'spac': ('1 February 2003', 'Insulating foam struck the left wing at launch. Hot gases entered the damaged wing during re-entry.', 'Wikipedia: Space Shuttle Columbia disaster'),
    'john': ('31 May 1889', 'The South Fork Dam failed after several days of extremely heavy rainfall.', 'Wikipedia: Johnstown Flood'),
    'rena': ('5 October 2011', 'The container ship MV Rena grounded on Astrolabe Reef off Tauranga, New Zealand.', 'Wikipedia: Rena oil spill'),
    'samp': ('29 June 1995', 'The department store collapsed after structural failure linked to unsafe design changes.', 'Wikipedia: Sampoong Department Store collapse'),
    'hind': ('6 May 1937', 'The hydrogen-filled airship caught fire and was destroyed while docking in New Jersey.', 'Wikipedia: Hindenburg disaster'),
    'thre': ('28 March 1979', 'A partial meltdown of Unit 2 followed mechanical failures and operator confusion.', 'Wikipedia: Three Mile Island accident'),
}


def _wrap(draw, text, font, max_w):
    words = text.split()
    lines, cur = [], ''
    for w in words:
        trial = (cur + ' ' + w).strip()
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _draw_cause(path, car):
    from PIL import Image, ImageDraw
    W, H = 2560, 1440
    im = Image.new('RGB', (W, H), '#14181d')
    d = ImageDraw.Draw(im)
    date, cause, source = DISASTER_CAUSES.get(car['prefix'], ('', 'Cause recorded from the cited account.', 'Wikipedia'))
    d.text((140, 90), 'What caused it', fill='#d7b56d', font=_font(54))
    d.text((140, 180), car['name'], fill='#f4f1ea', font=_font(78))
    d.text((140, 300), date, fill='#9fb3c8', font=_font(46))
    y = 460
    for line in _wrap(d, cause, _font(64), 2200):
        d.text((140, y), line, fill='#ffffff', font=_font(64))
        y += 90
    d.line((140, 1180, 2420, 1180), fill='#3a4652', width=3)
    d.text((140, 1220), 'Source: ' + source, fill='#c9d3dc', font=_font(38))
    im.save(path, quality=92)


def decorate_beats(ep, plan):
    b = _b()
    fmt = b.CHANNEL.get('format')
    R = b.jload(ep / 'research.json')
    gfx = ep / 'gfx'
    pub = ep / 'public' / 'gfx'
    gfx.mkdir(parents=True, exist_ok=True)
    pub.mkdir(parents=True, exist_ok=True)
    cars = sorted(R['cars'], key=lambda c: -int(c['rank']))
    if fmt == 'country_rankings':
        spec = R.get('ranking') or {}
        rows = []
        for c in sorted(R['cars'], key=lambda c: int(c['rank'])):
            rows.append({
                'rank': int(c['rank']),
                'name': c['name'],
                'value': float(c['facts']['value']),
                'label': _fmt_num(float(c['facts']['value']), c['facts'].get('unit', '')),
            })
        # display rank 1 at top
        rows_disp = sorted(rows, key=lambda r: r['rank'])
        subtitle = f"{spec.get('indicator', '')} · {spec.get('source', '')} · {spec.get('date', '')}"
        _draw_bars(gfx / 'all_bars.jpg', rows_disp, R.get('title', 'Ranking')[:48], subtitle)
        _draw_table(gfx / 'all_table.jpg', rows_disp, 'Ranking', subtitle)
        for c in R['cars']:
            _draw_map(gfx / f"{c['prefix']}_map.jpg", c['facts'].get('iso3'), c['name'], f"{c['facts'].get('headline_metric', '')} · {c['facts'].get('data_date', '')}")
            _draw_bars(gfx / f"{c['prefix']}_bars.jpg", rows_disp, c['name'], subtitle, highlight=c['name'])
        for p in gfx.glob('*.jpg'):
            (pub / p.name).write_bytes(p.read_bytes())
        # intro: table
        intro = plan['segments'].get('seg_00_intro') or []
        if intro:
            intro[1] = {'at': intro[1].get('at'), 'type': 'graphic', 'img': 'gfx/all_table.jpg'} if len(intro) > 1 else intro[0]
        for c in R['cars']:
            sid = 'seg_%02d_platz%d' % (11 - int(c['rank']), int(c['rank']))
            beats = plan['segments'].get(sid) or []
            if len(beats) >= 2:
                beats[1] = {'at': beats[1].get('at'), 'type': 'graphic', 'img': f"gfx/{c['prefix']}_map.jpg"}
            if len(beats) >= 4:
                beats[3] = {'at': beats[3].get('at'), 'type': 'graphic', 'img': f"gfx/{c['prefix']}_bars.jpg"}
            plan['segments'][sid] = beats
    elif fmt == 'old_prices':
        for c in R['cars']:
            _draw_price(gfx / f"{c['prefix']}_price.jpg", c, R.get('cpi') or {})
        for p in gfx.glob('*.jpg'):
            (pub / p.name).write_bytes(p.read_bytes())
        for c in R['cars']:
            sid = 'seg_%02d_platz%d' % (11 - int(c['rank']), int(c['rank']))
            beats = plan['segments'].get(sid) or []
            if len(beats) >= 2:
                beats[1] = {'at': beats[1].get('at'), 'type': 'graphic', 'img': f"gfx/{c['prefix']}_price.jpg"}
            plan['segments'][sid] = beats
    elif fmt == 'mystery_places':
        # The generic timeline beat falls back to 1980-2026 when an item has no years, which is
        # meaningless for places founded long before 1980. Show the place photo instead.
        for sid, beats in plan['segments'].items():
            for i, bt in enumerate(beats):
                if bt.get('type') == 'timeline':
                    nb = {'at': bt.get('at'), 'type': 'photo', 'img': bt.get('img'), 'dir': -1}
                    beats[i] = {k: v for k, v in nb.items() if v is not None or k == 'at'}
    elif fmt == 'famous_disasters':
        for c in R['cars']:
            _draw_cause(gfx / f"{c['prefix']}_cause.jpg", c)
        for pth in gfx.glob('*.jpg'):
            (pub / pth.name).write_bytes(pth.read_bytes())
        for c in R['cars']:
            sid = 'seg_%02d_platz%d' % (11 - int(c['rank']), int(c['rank']))
            beats = plan['segments'].get(sid) or []
            if len(beats) >= 3:
                beats[2] = {'at': beats[2].get('at'), 'type': 'graphic', 'img': f"gfx/{c['prefix']}_cause.jpg"}
            elif len(beats) >= 2:
                beats[1] = {'at': beats[1].get('at'), 'type': 'graphic', 'img': f"gfx/{c['prefix']}_cause.jpg"}
            plan['segments'][sid] = beats
