#!/usr/bin/env python3
"""
Episode Variety System for yt-video-factory.

Rotates BOTH text/narrative dimensions (voice, hook, outro, per-segment story structures,
YouTube title/description style) AND visual dimensions (Remotion theme, HUD, intro card,
camera/transition motion, thumbnail layout) so consecutive episodes are never carbon copies.
"""
import hashlib
import json
from pathlib import Path

VISUAL_THEMES = [
    {
        "id": "amber_archive",
        "label": "Amber Archive (warm gold & dark)",
        "acc": "#F2A23A",
        "acc2": "#D9482B",
        "ink": "#FFF6E6",
        "dark": "#120D09",
        "card": "rgba(18,13,9,0.80)",
        "bg_glow": "#3A2616",
        "head": "Oswald",
        "body": "Inter",
        "stripes": ["#F2A23A", "#E36B2C", "#C2362A"],
        "grade": "sepia(0.22) saturate(1.08) contrast(1.06) brightness(0.97)",
        "tint": "linear-gradient(180deg, rgba(255,170,80,0.05), rgba(255,120,40,0.04))",
        "thumb_accent": [242, 162, 58],
        "thumb_secondary": [192, 59, 46],
        "thumb_dark": [21, 13, 2],
    },
    {
        "id": "cobalt_editorial",
        "label": "Cobalt Editorial (deep navy & ice blue)",
        "acc": "#4DA6FF",
        "acc2": "#1F5FD1",
        "ink": "#F2F7FF",
        "dark": "#09101D",
        "card": "rgba(9,16,29,0.84)",
        "bg_glow": "#14274A",
        "head": "Oswald",
        "body": "Inter",
        "stripes": ["#4DA6FF", "#2E7CE6", "#194899"],
        "grade": "saturate(0.92) contrast(1.09) brightness(0.96) hue-rotate(-6deg)",
        "tint": "linear-gradient(180deg, rgba(77,166,255,0.06), rgba(20,50,120,0.04))",
        "thumb_accent": [77, 166, 255],
        "thumb_secondary": [31, 95, 209],
        "thumb_dark": [9, 16, 29],
    },
    {
        "id": "crimson_dossier",
        "label": "Crimson Dossier (dark slate & crimson)",
        "acc": "#E84A5F",
        "acc2": "#A81E34",
        "ink": "#FFF4F4",
        "dark": "#120B0E",
        "card": "rgba(18,11,14,0.84)",
        "bg_glow": "#38121B",
        "head": "Russo",
        "body": "Inter",
        "stripes": ["#E84A5F", "#C92D44", "#8C1628"],
        "grade": "contrast(1.12) saturate(0.88) brightness(0.95)",
        "tint": "linear-gradient(180deg, rgba(232,74,95,0.05), rgba(140,22,40,0.04))",
        "thumb_accent": [232, 74, 95],
        "thumb_secondary": [168, 30, 52],
        "thumb_dark": [18, 11, 14],
    },
    {
        "id": "emerald_heritage",
        "label": "Emerald Heritage (deep forest & warm brass)",
        "acc": "#52C48A",
        "acc2": "#C89B3C",
        "ink": "#F3FAF6",
        "dark": "#0A1410",
        "card": "rgba(10,20,16,0.84)",
        "bg_glow": "#133024",
        "head": "Playfair",
        "body": "Inter",
        "stripes": ["#52C48A", "#2E9968", "#C89B3C"],
        "grade": "sepia(0.10) saturate(1.04) contrast(1.07) brightness(0.96)",
        "tint": "linear-gradient(180deg, rgba(82,196,138,0.05), rgba(200,155,60,0.04))",
        "thumb_accent": [82, 196, 138],
        "thumb_secondary": [200, 155, 60],
        "thumb_dark": [10, 20, 16],
    },
    {
        "id": "copper_industrial",
        "label": "Copper Industrial (charcoal & burnt copper)",
        "acc": "#E07A3F",
        "acc2": "#9E3B1C",
        "ink": "#FDF5EE",
        "dark": "#141110",
        "card": "rgba(20,17,16,0.84)",
        "bg_glow": "#331D14",
        "head": "Russo",
        "body": "Inter",
        "stripes": ["#E07A3F", "#BD5626", "#7A2812"],
        "grade": "sepia(0.16) contrast(1.10) saturate(1.02) brightness(0.95)",
        "tint": "linear-gradient(180deg, rgba(224,122,63,0.05), rgba(122,40,18,0.04))",
        "thumb_accent": [224, 122, 63],
        "thumb_secondary": [158, 59, 28],
        "thumb_dark": [20, 17, 16],
    },
]

HUD_STYLES = ["ribbon", "minimal_pill", "editorial_bar"]
INTRO_STYLES = ["left_editorial", "centered_poster", "split_dossier"]
MOTION_PRESETS = ["zoom_pan", "drift_cut", "editorial_slide"]
THUMBNAIL_LAYOUTS = [
    "split_contrast",
    "bold_number_badge",
    "editorial_frame",
    "dramatic_spotlight",
]

NARRATIVE_VOICES = [
    {
        "id": "investigative_doku",
        "label": "Investigative Doku",
        "instruction": (
            "Erzählstimme: Investigativer Doku-Reporter. Ruhig, neugierig, präzise. "
            "Frage bei jedem Eintrag nach dem 'Warum wirklich?' hinter den Schlagzeilen und verbinde konkrete Zahlen mit klaren Ursachen."
        ),
    },
    {
        "id": "sharp_analyst",
        "label": "Scharfe Analyse",
        "instruction": (
            "Erzählstimme: Nüchterner, scharfer Analyst. Kein Pathos, stattdessen glasklare Einordnung von Strategie, "
            "Marktmechanik, Stückzahlen/Umsätzen und dem entscheidenden Wendepunkt."
        ),
    },
    {
        "id": "nostalgic_chronicle",
        "label": "Nostalgische Zeitreise",
        "instruction": (
            "Erzählstimme: Lebendiger Zeitzeuge. Beginne oft mit einer greifbaren Alltagsszene aus der jeweiligen Ära "
            "(Schaufenster, Kataloge, Straßenbild, Familienalltag), bevor du zu den harten Fakten und Zahlen übergehst."
        ),
    },
    {
        "id": "dramatic_rise_fall",
        "label": "Aufstieg & Fall Chronik",
        "instruction": (
            "Erzählstimme: Spannungsgeladener Chronist ohne Hype. Arbeite gezielt den Kontrast zwischen dem absoluten "
            "Höhepunkt und dem plötzlichen oder schleichenden Umbruch heraus."
        ),
    },
    {
        "id": "insider_mythbuster",
        "label": "Insider & Mythencheck",
        "instruction": (
            "Erzählstimme: Sachkundiger Insider, der mit verbreiteten Irrtümern aufräumt. "
            "Nutze immer wieder überraschende Einordnungen ('Viele denken ..., doch tatsächlich ...'), gestützt auf Fakten."
        ),
    },
]

HOOK_STYLES = [
    {
        "id": "shock_stat",
        "label": "Schock-Zahl zuerst",
        "instruction": (
            "Intro-Hook (Schock-Zahl): Eröffne den allerersten Satz mit einer harten, überraschenden Zahl oder Größenordnung "
            "aus dem Thema (Umsatz, Filialen, Stückzahl oder Verlust). Erst danach kündige den Countdown von 10 bis 1 und das Rätsel zu Platz 1 an."
        ),
    },
    {
        "id": "provocative_contrast",
        "label": "Damals-vs.-Heute-Kontrast",
        "instruction": (
            "Intro-Hook (Damals vs. Heute): Eröffne mit einem scharfen Kontrast zwischen dem, was damals in fast jedem Haushalt "
            "oder auf jeder Straße selbstverständlich war, und der Leere bzw. Veränderung von heute. Dann Countdown + Rätsel zu Platz 1."
        ),
    },
    {
        "id": "mystery_teaser",
        "label": "Rätsel zuerst",
        "instruction": (
            "Intro-Hook (Direktes Rätsel): Starte sofort in den ersten zwei Sätzen mit dem unbenannten Rätsel um Platz 1 "
            "(ohne den Namen zu verraten), wecke Neugier ('Welcher das ist, lösen wir ganz am Ende auf') und leite dann in Platz 10 bis 1 über."
        ),
    },
    {
        "id": "myth_buster",
        "label": "Irrtum entlarven",
        "instruction": (
            "Intro-Hook (Mythencheck): Beginne mit einer verbreiteten Annahme oder Erinnerung der Zuschauer über das Thema, "
            "stelle sie sofort mit einem Fakt in Frage und versprich echte Zahlen im Countdown von Platz 10 bis Platz 1 inkl. Platz-1-Rätsel."
        ),
    },
    {
        "id": "time_capsule",
        "label": "Zeitreise-Szene",
        "instruction": (
            "Intro-Hook (Zeitreise): Beginne mit einem konkreten Jahr und einer kurzen, filmischen Alltagsszene "
            "(2–3 präzise Bilder), bevor du auf den Countdown von 10 bis 1, die echten Kennzahlen und das Rätsel zu Platz 1 überleitest."
        ),
    },
]

OUTRO_STYLES = [
    {
        "id": "memory_question",
        "label": "Persönliche Erinnerungsfrage",
        "instruction": (
            "Outro-Stil (Erinnerung): Fasse den Bogen knapp zusammen und stelle eine konkrete persönliche Frage an die Zuschauer "
            "(welchen Eintrag sie selbst erlebt, besessen oder im Alltag gesehen haben), bitte um Kommentare & Abo und verabschiede dich."
        ),
    },
    {
        "id": "verdict_debate",
        "label": "Pointiertes Fazit & Debatte",
        "instruction": (
            "Outro-Stil (Debatte): Ziehe ein klares, leicht streitbares Fazit (z. B. welcher Eintrag heute noch eine Chance hätte "
            "oder zu Unrecht vergessen wurde), fordere die Zuschauer zur Gegenmeinung in den Kommentaren auf, Abo-Bitte und Verabschiedung."
        ),
    },
    {
        "id": "pattern_takeaway",
        "label": "Gemeinsames Muster",
        "instruction": (
            "Outro-Stil (Muster-Fazit): Benenne in 2 prägnanten Sätzen das gemeinsame Muster hinter allen 10 Beispielen "
            "und frage die Zuschauer, welcher Fall in einer Fortsetzung auf keinen Fall fehlen darf, gefolgt von Abo-Bitte und Verabschiedung."
        ),
    },
    {
        "id": "next_episode_bridge",
        "label": "Brücke zur nächsten Folge",
        "instruction": (
            "Outro-Stil (Ausblick): Schließe atmosphärisch ab, frage nach dem persönlichen Favoriten aus der Liste, "
            "kündige an, dass auf dem Kanal regelmäßig weitere tief recherchierte Folgen erscheinen, Abo-Bitte und Verabschiedung."
        ),
    },
]

SEGMENT_PATTERNS = [
    {
        "id": "flashback_from_end",
        "instruction": "Beginne direkt beim Ende, Absturz oder heutigen Status — und blende dann zurück, wie der Aufstieg begann.",
    },
    {
        "id": "concrete_scene_first",
        "instruction": "Starte mit einem konkreten Produkt, Detail oder einer Alltagsszene — und zoome erst danach auf Zahlen und Geschichte heraus.",
    },
    {
        "id": "rival_contrast",
        "instruction": "Eröffne über den Kontrast zu Konkurrenten oder dem Zeitgeist der Epoche, bevor du Aufstieg, Kennzahlen und Wendepunkt erzählst.",
    },
    {
        "id": "peak_number_first",
        "instruction": "Steige sofort mit der eindrucksvollsten Zahl vom Höhepunkt ein, erkläre das Erfolgsrezept und dann den Umbruch.",
    },
    {
        "id": "classic_chronicle",
        "instruction": "Klassischer chronologischer Bogen (Ursprung -> Durchbruch -> Höhepunkt -> Wendepunkt/Heute) mit klarer Schluss-Pointe.",
    },
]

TITLE_META_STYLES = [
    {
        "id": "number_shock",
        "label": "Zahlen- & Größenfokus",
        "instruction": (
            "Metadaten-Stil (Zahlenfokus): Beginne die Beschreibung mit einer konkreten Größenordnung/Dimension aus der Folge; "
            "Thumbnail-Headline knackig und faktenstark (z. B. MILLIARDEN WEG! oder AUSGELÖSCHT!)."
        ),
    },
    {
        "id": "nostalgia_question",
        "label": "Erinnerung & Wiedererkennung",
        "instruction": (
            "Metadaten-Stil (Nostalgie): Beginne die Beschreibung mit einer direkten Wiedererkennungs-Frage aus dem Alltag der Ära; "
            "Thumbnail-Headline emotional-neugierig (z. B. NOCH GEKANNT? oder VERSCHWUNDEN!)."
        ),
    },
    {
        "id": "investigative_dossier",
        "label": "Dossier & Ursachen",
        "instruction": (
            "Metadaten-Stil (Dossier): Formuliere den Beschreibungseinstieg wie ein kompaktes Wirtschafts-/Zeitgeschichte-Dossier "
            "('Warum sie wirklich verschwanden...'); Thumbnail-Headline analytisch-scharf (z. B. DER WAHRE GRUND! oder AKTE GESCHLOSSEN)."
        ),
    },
    {
        "id": "contrast_verdict",
        "label": "Damals vs. Heute Kontrast",
        "instruction": (
            "Metadaten-Stil (Kontrast): Beginne die Beschreibung mit einem harten Damals-vs.-Heute-Satz; "
            "Thumbnail-Headline kontraststark (z. B. EINST RIESIG! oder VOM THRON GESTÜRZT)."
        ),
    },
]


def _pick_non_repeating(items, idx, avoid_id=None):
    n = len(items)
    chosen = items[idx % n]
    cid = chosen["id"] if isinstance(chosen, dict) else chosen
    if avoid_id and cid == avoid_id and n > 1:
        chosen = items[(idx + 1) % n]
    return chosen


def _load_recent_variety(channel_id, ep_num, repo_root):
    """Look for the immediately preceding episode's variety_profile.json if available locally."""
    ep_root = Path(repo_root) / "episodes" / channel_id
    if not ep_root.exists():
        return {}
    prev_num = ep_num - 1
    if prev_num < 1:
        return {}
    for d in sorted(ep_root.glob(f"ep{prev_num:02d}_*")):
        vp = d / "variety_profile.json"
        if vp.exists():
            try:
                return json.loads(vp.read_text())
            except Exception:
                pass
    return {}


def select_variety_profile(channel_id: str, ep_num: int, repo_root: Path = None) -> dict:
    """Deterministically select a rich, non-repeating variety profile for (channel_id, ep_num)."""
    ch_hash = int(hashlib.sha256(str(channel_id).encode("utf-8")).hexdigest()[:8], 16)
    ep_i = max(1, int(ep_num))
    prev = _load_recent_variety(channel_id, ep_i, repo_root) if repo_root else {}

    # Coprime / offset strides ensure consecutive episodes rotate every dimension independently
    theme = _pick_non_repeating(VISUAL_THEMES, ep_i - 1 + (ch_hash % 5), (prev.get("visual_theme") or {}).get("id"))
    hud_style = _pick_non_repeating(HUD_STYLES, ep_i - 1 + ((ch_hash >> 3) % 3), prev.get("hud_style"))
    intro_style = _pick_non_repeating(INTRO_STYLES, (ep_i - 1) * 2 + ((ch_hash >> 5) % 3), prev.get("intro_style"))
    motion_preset = _pick_non_repeating(MOTION_PRESETS, ep_i + ((ch_hash >> 7) % 3), prev.get("motion_preset"))
    thumb_layout = _pick_non_repeating(THUMBNAIL_LAYOUTS, ep_i - 1 + ((ch_hash >> 9) % 4), prev.get("thumbnail_layout"))

    voice = _pick_non_repeating(NARRATIVE_VOICES, (ep_i - 1) * 2 + ((ch_hash >> 11) % 5), (prev.get("narrative_voice") or {}).get("id"))
    hook = _pick_non_repeating(HOOK_STYLES, (ep_i - 1) * 3 + ((ch_hash >> 13) % 5), (prev.get("hook_style") or {}).get("id"))
    outro = _pick_non_repeating(OUTRO_STYLES, ep_i - 1 + ((ch_hash >> 15) % 4), (prev.get("outro_style") or {}).get("id"))
    title_meta = _pick_non_repeating(TITLE_META_STYLES, (ep_i - 1) * 3 + ((ch_hash >> 17) % 4), (prev.get("title_meta_style") or {}).get("id"))

    # Assign varied per-segment storytelling structures for ranks 10..1 so no two consecutive
    # items inside the episode use the exact same structural template.
    seg_offset = (ep_i * 2 + (ch_hash >> 19)) % len(SEGMENT_PATTERNS)
    segment_plan = {}
    for idx in range(10):
        rank = 10 - idx
        pat = SEGMENT_PATTERNS[(seg_offset + idx) % len(SEGMENT_PATTERNS)]
        segment_plan[str(rank)] = {"id": pat["id"], "instruction": pat["instruction"]}

    profile = {
        "version": 1,
        "channel": channel_id,
        "episode": ep_i,
        "visual_theme": theme,
        "hud_style": hud_style,
        "intro_style": intro_style,
        "motion_preset": motion_preset,
        "thumbnail_layout": thumb_layout,
        "narrative_voice": voice,
        "hook_style": hook,
        "outro_style": outro,
        "title_meta_style": title_meta,
        "segment_plan": segment_plan,
        "remotion": {
            "theme": {
                "id": theme["id"],
                "acc": theme["acc"],
                "acc2": theme["acc2"],
                "ink": theme["ink"],
                "dark": theme["dark"],
                "card": theme["card"],
                "bg_glow": theme["bg_glow"],
                "head": theme["head"],
                "body": theme["body"],
            },
            "stripes": theme["stripes"],
            "grade": theme["grade"],
            "tint": theme["tint"],
            "hud": hud_style,
            "intro": intro_style,
            "motion": motion_preset,
        },
    }
    return profile


def format_script_variety_block(profile: dict) -> str:
    """Build the text/narrative variety directive injected into build_script_prompts()."""
    voice = profile["narrative_voice"]
    hook = profile["hook_style"]
    outro = profile["outro_style"]
    seg_plan = profile.get("segment_plan", {})
    seg_lines = []
    for rk in range(10, 0, -1):
        sp = seg_plan.get(str(rk))
        if sp:
            seg_lines.append(f"  - Platz {rk} ({sp['id']}): {sp['instruction']}")
    parts = [
        "VARIETÄTS-PROFIL DIESER FOLGE (verbindlich für spürbare Abwechslung im Text — KEINE Kopiervorlage!):",
        f"- {voice['instruction']}",
        f"- {hook['instruction']}",
        f"- {outro['instruction']}",
        "- Abwechslung innerhalb der 10 Einträge (NICHT jedes Segment mechanisch nach 'Gegründet X -> Höhepunkt Y -> Ende Z' aufbauen!):",
        *seg_lines,
        "- Anti-Wiederholungs-Regeln:",
        "  * Variiere die Satzanfänge direkt nach 'Platz X: ...' — keine zwei aufeinanderfolgenden Einträge dürfen gleich eröffnen.",
        "  * Baue 1–2 kurze, natürliche Quervergleiche zwischen Einträgen dieser Folge ein (z. B. ein kurzer Rückbezug auf einen früheren Platz).",
        "  * Variiere das Satztempo: wechsle kurze, pointierte 6–9-Wort-Sätze mit ausführlicheren 14–18-Wort-Erzählsätzen ab.",
        "  * Vermeide abgenutzte KI-Floskeln ('Tauche ein', 'Kaum zu glauben', 'In einer Welt, in der...', 'Legendär!', 'unglaublich').",
    ]
    return "\n".join(parts)


def format_meta_variety_block(profile: dict) -> str:
    """Build the metadata & thumbnail text variety directive for build_meta_prompts()."""
    tm = profile["title_meta_style"]
    hook = profile["hook_style"]
    return "\n".join([
        f"Varietäts-Vorgabe für Metadaten & Thumbnail (Folge {profile['episode']}):",
        f"- {tm['instruction']}",
        f"- Passend zum gewählten Hook-Stil ({hook['label']}) und Thumbnail-Layout ({profile['thumbnail_layout']}).",
    ])


def summary_line(profile: dict) -> str:
    return (
        f"ep{profile['episode']:02d} | theme={profile['visual_theme']['id']} "
        f"hud={profile['hud_style']} intro={profile['intro_style']} motion={profile['motion_preset']} "
        f"thumb={profile['thumbnail_layout']} | voice={profile['narrative_voice']['id']} "
        f"hook={profile['hook_style']['id']} outro={profile['outro_style']['id']} meta={profile['title_meta_style']['id']}"
    )
