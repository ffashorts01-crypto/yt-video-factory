# YT Video Factory — багатоканальна та багатомовна фабрика YouTube-відео

Автономний пайплайн на GitHub Actions: тема → дослідження (Qwen) → сценарій → перевірені фото з Wikimedia Commons → озвучка (Lunean / eleven_v3) → монтаж у Remotion (1440p) → мастер −14 LUFS (< 480 МБ) → прев'ю, метадані, QA → реліз / завантаження на YouTube.

## Структура
| Шлях | Що там |
|---|---|
| `builder/qwen_ep_builder.py` | Головний збирач (етапи `research … qa`, `all`, `--dry-run`) |
| `builder/languages.py` | `SUPPORTED_LANGUAGES`: назви, `defaultLanguage` YouTube, підписи (Kapitel/Chapters/Главы…), правила TTS |
| `builder/tools/` | `ffa_tts.py` (Lunean), `build_episode.py` (episode.json для Remotion) |
| `builder/youtube_upload.py` | OAuth2 refresh-token + resumable upload YouTube Data API v3 |
| `builder/suggest_topics.py` | 5 нових тем без повторів через Qwen |
| `builder/registry_update.py` | Дописує випуск у реєстр і зсуває наступну дату |
| `channels/registry.json` | Канали, мови, графік, усі випуски |
| `channels/<id>.json` | Налаштування каналу (формат, ніша, плейлист, голос, категорія) |
| `remotion/` | Шаблон відео (src, шрифти, звуки), без node_modules |
| `.github/workflows/` | `build-episode.yml`, `suggest-topics.yml` |

## Перевірки перед рендером (зупиняють збірку)
- рівно 10 позицій, що відповідають темі (перевірка `qwen-max`);
- для кожної позиції ≥ 6 реальних фото з Commons, перевірених Qwen-VL, без підстановки фото інших позицій;
- `stage_preflight`: наявні `thumbnail_config.json` і `metadata_text.json`;
- кредити фото HTML-розекрановані й стиснуті, опис < 4950 символів;
- фінальний файл < 480 МБ.

## Секрети (Settings → Secrets and variables → Actions)
| Секрет | Обов'язковий | Для чого |
|---|---|---|
| `RADAR_QWEN_API_KEY` | так | Qwen (DashScope intl) |
| `LUNEAN_API_KEY` | так | Озвучка |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET` | для завантаження | OAuth-клієнт Google Cloud (YouTube Data API v3) |
| `YT_REFRESH_TOKEN_<КАНАЛ>` (напр. `YT_REFRESH_TOKEN_BLECH_ASPHALT`) або `YT_REFRESH_TOKEN` | для завантаження | Refresh-токен конкретного каналу |

Без YouTube-секретів завантаження просто пропускається (крок завершується успішно), відео лишається в артефактах і релізі.

## Мови
`de` німецька, `en` англійська, `ru` російська, `es` іспанська, `pt` португальська (Бразилія), `uk` українська, `hi` гінді, `fr` французька, `pl` польська.
Мова за замовчуванням береться з каналу (`language` у `registry.json`); `--language` / вхід `language` перевизначає її. Для кожної мови локалізуються розділи опису, підписи «Місце N», «Вступ», «Підсумок», `defaultLanguage` і правила TTS (числа словами, без скорочень).
Для нової мови на каналі варто вказати відповідний голос у `channels/<id>.json → tts.voice_id` (інакше буде голос за замовчуванням).

## Запуск
**GitHub:** Actions → *Build episode* → Run workflow: `channel`, `language` (`auto` або код), `topic`, `episode` (`auto`), `publish_date` (`auto` = наступна за графіком), `publish_time`, `upload_to_youtube`, `dry_run`.
Теми: Actions → *Suggest topics* → результат у `channels/suggested_<channel>.json`.

**Локально:**
```bash
pip install -r builder/requirements.txt && (cd remotion && npm ci)
python3 builder/qwen_ep_builder.py --channel blech_asphalt --language de --dry-run
python3 builder/qwen_ep_builder.py all --channel blech_asphalt --topic "10 Kult-Coupés der 80er & 90er"
python3 builder/qwen_ep_builder.py research --channel business_en --language es --ep 1 --topic "..."
```
Робоча тека випуску: `episodes/<channel>/epNN_<slug>/` (не комітиться). Кожен етап кешується, повторний запуск продовжує з місця зупинки.

## Як додати канал
1. Створи `channels/<id>.json` (скопіюй `business_en.json`): `name`, `niche`, `format`, `languages`, `playlist`, `youtube_category_id`, `tts`.
2. Додай запис у `channels/registry.json → channels`: `config`, `language`, `publish_time`, `timezone`, `cadence_days`, `next_episode: 1`, `next_publish_date`, `episodes: []`.
3. Додай секрет `YT_REFRESH_TOKEN_<ID_ВЕЛИКИМИ>` і пропиши його в `env` кроку *Upload to YouTube* у `build-episode.yml`.
4. Запусти *Build episode* з `dry_run: true`.

## Канали зараз
- `blech_asphalt` — Blech & Asphalt (@BlechUndAsphalt), DE, 17:00 Europe/Berlin кожні 3 дні; 6 випусків, наступний №7 — 2027-01-04.
- `business_de`, `business_en` — шаблони для бізнес-документалок / кейсів.
