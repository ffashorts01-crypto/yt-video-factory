import { useEffect, useMemo, useState, useCallback, useRef } from "react";
type L = "uk" | "ru" | "en";
const T: Record<string, [string, string, string]> = {
  connected: ["Підключено", "Подключено", "Connected"], offline: ["Немає зв'язку", "Нет связи", "Offline"],
  channels: ["Канали", "Каналы", "Channels"], addChannel: ["+ Додати канал", "+ Добавить канал", "+ Add channel"],
  episode: ["Випуск", "Выпуск", "Episode"], launch: ["Новий випуск", "Новый выпуск", "New episode"],
  topic: ["Тема випуску", "Тема выпуска", "Episode topic"], suggest: ["Підібрати теми", "Подобрать темы", "Suggest topics"],
  suggesting: ["Підбираємо теми в GitHub Actions (~1 хв)…", "Подбираем темы в GitHub Actions (~1 мин)…", "Suggesting topics in GitHub Actions (~1 min)…"],
  vlang: ["Мова відео", "Язык видео", "Video language"], epno: ["Випуск №", "Выпуск №", "Episode #"],
  pdate: ["Дата публікації", "Дата публикации", "Publish date"], ptime: ["Час публікації", "Время публикации", "Publish time"],
  upload: ["Автозавантаження на YouTube", "Автозагрузка на YouTube", "Auto-upload to YouTube"],
  dry: ["Тестовий прогін (dry-run)", "Тестовый прогон (dry-run)", "Test run (dry-run)"],
  run: ["Запустити збірку в GitHub Actions", "Запустить сборку в GitHub Actions", "Start build in GitHub Actions"],
  started: ["Збірку запущено!", "Сборка запущена!", "Build started!"], err: ["Помилка", "Ошибка", "Error"],
  runs: ["Запуски в реальному часі", "Запуски в реальном времени", "Live runs"], queued: ["У черзі", "В очереди", "Queued"],
  rendering: ["Рендериться", "Рендерится", "Rendering"], done: ["Готово", "Готово", "Done"], failed: ["Помилка", "Ошибка", "Failed"],
  cancelled: ["Скасовано", "Отменено", "Cancelled"], cancel: ["Скасувати", "Отменить", "Cancel"],
  rerun: ["Перезапустити", "Перезапустить", "Rerun"], rerunOk: ["Перезапуск запущено!", "Перезапуск запущен!", "Rerun triggered!"],
  logs: ["Логи", "Логи", "Logs"], details: ["Етапи", "Этапы", "Stages"],
  history: ["Готові відео та історія", "Готовые видео и история", "Completed videos & history"],
  releases: ["Релізи GitHub (завантаження)", "Релизы GitHub (скачивание)", "GitHub releases (downloads)"],
  none: ["Поки порожньо", "Пока пусто", "Nothing yet"],
  name: ["Назва", "Название", "Name"], slug: ["ID (slug)", "ID (slug)", "ID slug"], handle: ["Handle", "Handle", "Handle"],
  dlang: ["Мова за замовчуванням", "Язык по умолчанию", "Default language"], niche: ["Ніша / стиль", "Ниша / стиль", "Niche / style"],
  cadence: ["Періодичність (днів)", "Периодичность (дней)", "Cadence (days)"], voice: ["Шаблон голосу", "Шаблон голоса", "Voice template"],
  playlist: ["Плейлист YouTube", "Плейлист YouTube", "YouTube playlist"], cat: ["ID категорії", "ID категории", "Category ID"],
  save: ["Зберегти в GitHub", "Сохранить в GitHub", "Save to GitHub"], close: ["Закрити", "Закрыть", "Close"],
  saved: ["Канал додано", "Канал добавлен", "Channel added"], refresh: ["Оновити все", "Обновить всё", "Refresh all"],
  vlen: ["Довжина відео (приблизно)", "Длина видео (примерно)", "Video length (approximate)"],
  lenAuto: ["Авто — як зараз", "Авто — как сейчас", "Auto — current default"],
  lenCustom: ["Своя, хв", "Своя, мин", "Custom, min"],
  lenHint: ["Приблизна тривалість. Авто зберігає поточну довжину каналу.", "Примерная длительность. Авто сохраняет текущую длину канала.", "Approximate duration. Auto keeps this channel's current length."],
  lenBad: ["Довжина поза дозволеним діапазоном", "Длина вне допустимого диапазона", "Length is outside the allowed range"],
  minShort: ["хв", "мин", "min"],
};
const LANGS: [string, string][] = [["de","Deutsch"],["en","English"],["ru","Русский"],["es","Español"],["pt","Português BR"],["uk","Українська"],["hi","हिन्दी"],["fr","Français"],["pl","Polski"]];
const api = async (p: string, init?: RequestInit) => {
  const r = await fetch("/api/github/" + p, { ...init, headers: { "content-type": "application/json" } });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((d as any).error || ("HTTP " + r.status));
  return d as any;
};
const inp = "w-full rounded-lg bg-zinc-900 border border-zinc-800 px-3 py-2 text-sm text-zinc-100 focus:outline-none focus:border-red-500";
const card = "rounded-2xl border border-zinc-800 bg-zinc-900/60 p-5";
const fmtMB = (b?: number) => b && b > 1048576 ? (b / 1048576).toFixed(0) + " MB" : b && b > 1024 ? Math.round(b / 1024) + " KB" : "";

type Sug = { title: string; topic: string; why?: string };
type JobInfo = { id: number; name: string; status: string; conclusion: string | null; failed_step: string | null; active_step: string | null; html_url: string };

export default function App() {
  const [lang, setLang] = useState<L>((localStorage.getItem("ui") as L) || "uk");
  const t = (k: string) => T[k]?.[["uk","ru","en"].indexOf(lang)] ?? k;
  const [reg, setReg] = useState<any>(null); const [ok, setOk] = useState<boolean | null>(null); const [repo, setRepo] = useState("ffashorts01-crypto/yt-video-factory");
  const [ch, setCh] = useState(""); const [runs, setRuns] = useState<any[]>([]); const [rels, setRels] = useState<any[]>([]);
  const [apiErr, setApiErr] = useState<string | null>(null);
  const [jobsMap, setJobsMap] = useState<Record<number, JobInfo[]>>({});
  const [topic, setTopic] = useState(""); const [vl, setVl] = useState("de"); const [ep, setEp] = useState(""); const [pd, setPd] = useState(""); const [pt, setPt] = useState("17:00");
  const [vlen, setVlen] = useState("auto"); const [vlenCustom, setVlenCustom] = useState("");
  const [up, setUp] = useState(false); const [dry, setDry] = useState(false); const [toast, setToast] = useState<{ m: string; e?: boolean } | null>(null);
  const [sugg, setSugg] = useState<Sug[]>([]); const [sGen, setSGen] = useState<string | null>(null); const [sLang, setSLang] = useState<string | null>(null); const [sBusy, setSBusy] = useState(false); const [busy, setBusy] = useState(false); const [modal, setModal] = useState(false);
  useEffect(() => { localStorage.setItem("ui", lang); }, [lang]);
  const say = (m: string, e = false) => { setToast({ m, e }); setTimeout(() => setToast(null), 5000); };

  const loadReg = useCallback(async () => {
    try { const d = await api("registry"); setReg(d.registry); setRepo(d.repo); setOk(true); setApiErr(null); setCh(c => c || d.registry.default_channel || Object.keys(d.registry.channels)[0]); }
    catch (e: any) { setOk(false); setApiErr("Registry: " + e.message); }
  }, []);
  const loadJobs = useCallback(async (runId: number) => {
    try { const d = await api("runs/" + runId + "/jobs"); setJobsMap(prev => ({ ...prev, [runId]: d.jobs || [] })); } catch {}
  }, []);
  const loadRuns = useCallback(async () => {
    try {
      const d = await api("runs");
      const list = d.workflow_runs || [];
      setRuns(list);
      setApiErr(prev => prev?.startsWith("Runs:") ? null : prev);
      // Auto-load job breakdown for active runs and the latest 3 failed runs
      const interesting = list.filter((r: any) => r.status !== "completed" || r.conclusion === "failure").slice(0, 4);
      interesting.forEach((r: any) => loadJobs(r.id));
    } catch (e: any) { setApiErr("Runs: " + e.message); }
  }, [loadJobs]);
  const loadRels = useCallback(async () => {
    try { const d = await api("releases"); setRels(Array.isArray(d) ? d : []); setApiErr(prev => prev?.startsWith("Releases:") ? null : prev); }
    catch (e: any) { setApiErr("Releases: " + e.message); }
  }, []);
  const refreshAll = useCallback(() => { loadReg(); loadRuns(); loadRels(); }, [loadReg, loadRuns, loadRels]);

  useEffect(() => { refreshAll(); }, [refreshAll]);
  const active = runs.some(r => r.status !== "completed");
  useEffect(() => { if (!active) return; const id = setInterval(loadRuns, 15000); return () => clearInterval(id); }, [active, loadRuns]);

  // Refresh releases & registry whenever any run completes
  const seenCompleted = useRef<Set<number>>(new Set());
  useEffect(() => {
    const first = seenCompleted.current.size === 0;
    let newlyDone = false;
    let newlySugg = false;
    for (const r of runs) {
      if (r.status === "completed" && !seenCompleted.current.has(r.id)) {
        seenCompleted.current.add(r.id);
        if (!first) {
          newlyDone = true;
          if (/suggest/i.test(r.name || "")) newlySugg = true;
        }
      }
    }
    if (first && runs.length) seenCompleted.current.add(-1);
    if (newlyDone) { loadRels(); loadReg(); }
    if (newlySugg) { loadSugg(); }
  }, [runs]);

  const c = reg?.channels?.[ch];
  const norm = (d: any): Sug[] => { const a = Array.isArray(d) ? d : d?.latest?.topics || d?.topics || d?.suggestions || []; return a.map((x: any) => typeof x === "string" ? { title: x, topic: x } : { title: x.title || x.topic || "", topic: x.topic || x.title || "", why: x.why || "" }).filter((x: Sug) => x.title).slice(0, 20); };
  const gen = (d: any) => d?.latest?.generated_at || d?.generated_at || null;
  const loadSugg = useCallback(async (targetLang?: string) => {
    const useLang = targetLang || vl;
    if (!ch || !useLang) return null;
    try {
      const d = await api("suggestions?channel=" + ch + "&language=" + encodeURIComponent(useLang) + "&_=" + Date.now());
      setSugg(norm(d));
      setSGen(gen(d));
      setSLang(d?.language || useLang);
      return d;
    } catch { return null; }
  }, [ch, vl]);
  const prevChRef = useRef<string>("");
  useEffect(() => {
    if (!c) return;
    if (prevChRef.current !== ch) {
      prevChRef.current = ch;
      setVl(c.language);
      setEp(String(c.next_episode ?? ""));
      setPd(c.next_publish_date || "");
      setPt(c.publish_time || "17:00");
      setVlen("auto");
      setVlenCustom("");
    }
  }, [ch, c]);
  useEffect(() => {
    if (!ch || !vl) return;
    setSugg([]);
    setSGen(null);
    setSLang(vl);
    loadSugg(vl);
  }, [ch, vl, loadSugg]);

  const suggest = async () => {
    const reqLang = vl;
    setSBusy(true);
    try {
      await api("dispatch", { method: "POST", body: JSON.stringify({ workflow: "suggest-topics.yml", inputs: { channel: ch, language: reqLang } }) });
      say(t("started")); setTimeout(loadRuns, 3000);
      const bg = sGen, bs = JSON.stringify(sugg);
      for (let i = 0; i < 15; i++) {
        await new Promise(r => setTimeout(r, 8000));
        if (i % 2 === 1) loadRuns();
        const d = await api("suggestions?channel=" + ch + "&language=" + encodeURIComponent(reqLang) + "&_=" + Date.now()).catch(() => null);
        const s = norm(d);
        if (s.length && (gen(d) !== bg || JSON.stringify(s) !== bs)) { setSugg(s); setSGen(gen(d)); setSLang(d?.language || reqLang); break; }
      }
    } catch (e: any) { say(t("err") + ": " + e.message, true); }
    setSBusy(false); loadRuns();
  };
  const lenRange = (): [number, number] => ch === "kids_quiz" ? [3, 14] : [5, 15];
  const lenPresets = ch === "kids_quiz" ? [3, 5, 8, 10, 12] : [5, 7, 10, 12, 15];
  const launch = async () => {
    if (!topic.trim()) return say(t("topic") + "?", true);
    let length_minutes = "auto";
    if (vlen === "custom") {
      const m = Number(String(vlenCustom).replace(",", "."));
      const [lo, hi] = lenRange();
      if (!Number.isFinite(m) || m < lo || m > hi) return say(`${t("lenBad")} (${lo}–${hi} ${t("minShort")})`, true);
      length_minutes = String(Math.round(m * 10) / 10);
    } else if (vlen !== "auto") length_minutes = vlen;
    setBusy(true);
    try {
      await api("dispatch", { method: "POST", body: JSON.stringify({ workflow: "build-episode.yml", inputs: { channel: ch, language: vl, topic, episode: ep || "auto", publish_date: pd || "auto", publish_time: pt, upload_to_youtube: up, dry_run: dry, length_minutes } }) });
      say(t("started")); setTimeout(loadRuns, 3000); setTimeout(loadRuns, 9000);
    } catch (e: any) { say(t("err") + ": " + e.message, true); }
    setBusy(false);
  };
  const cancel = async (id: number) => { try { await api("runs/" + id + "/cancel", { method: "POST" }); setTimeout(loadRuns, 2000); } catch (e: any) { say(e.message, true); } };
  const rerun = async (id: number) => { try { await api("runs/" + id + "/rerun", { method: "POST" }); say(t("rerunOk")); setTimeout(loadRuns, 3000); } catch (e: any) { say(t("err") + ": " + e.message, true); } };

  const pill = (r: any) => {
    const k = r.status !== "completed" ? (r.status === "in_progress" ? "rendering" : "queued") : r.conclusion === "success" ? "done" : r.conclusion === "cancelled" ? "cancelled" : "failed";
    const col: any = { queued: "bg-amber-500/15 text-amber-300", rendering: "bg-sky-500/15 text-sky-300 animate-pulse", done: "bg-emerald-500/15 text-emerald-300", failed: "bg-red-500/15 text-red-300", cancelled: "bg-zinc-700 text-zinc-300" };
    return <span className={"rounded-full px-2 py-0.5 text-xs font-medium " + col[k]}>{t(k)}</span>;
  };
  const dur = (r: any) => {
    const s = Math.max(0, Math.round(((r.status === "completed" ? new Date(r.updated_at) : new Date()).getTime() - new Date(r.run_started_at || r.created_at).getTime()) / 1000));
    return Math.floor(s / 60) + "m " + (s % 60) + "s";
  };
  const chans = useMemo(() => Object.entries<any>(reg?.channels || {}), [reg]);
  const lbl = (s: string) => <span className="mb-1 block text-xs text-zinc-400">{s}</span>;

  return <div className="min-h-screen text-zinc-100">
    <header className="sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-zinc-800 bg-zinc-950/90 px-4 py-3 backdrop-blur">
      <div className="flex items-center gap-2 font-semibold"><span className="grid h-7 w-9 place-items-center rounded-lg bg-red-600 text-xs">▶</span>YouTube Factory</div>
      <span className={"rounded-full border px-2.5 py-0.5 text-xs " + (ok ? "border-emerald-700 text-emerald-300" : ok === false ? "border-red-700 text-red-300" : "border-zinc-700 text-zinc-400")}>{repo} · {ok ? t("connected") : ok === false ? t("offline") : "…"}</span>
      <button onClick={refreshAll} className="rounded-lg border border-zinc-800 px-2.5 py-1 text-xs text-zinc-300 hover:bg-zinc-800">↻ {t("refresh")}</button>
      <div className="ml-auto flex rounded-lg border border-zinc-800 p-0.5">{(["uk","ru","en"] as L[]).map(x => <button key={x} onClick={() => setLang(x)} className={"rounded-md px-2.5 py-1 text-xs " + (lang === x ? "bg-zinc-800 text-white" : "text-zinc-400")}>{x.toUpperCase()}</button>)}</div>
    </header>
    {apiErr && <div className="mx-auto mt-3 max-w-7xl px-4"><div className="flex items-center justify-between rounded-xl border border-red-800 bg-red-950/60 px-4 py-2 text-sm text-red-200"><span>⚠ {apiErr}</span><button onClick={refreshAll} className="rounded bg-red-800/60 px-2 py-0.5 text-xs hover:bg-red-700">↻</button></div></div>}
    <div className="mx-auto grid max-w-7xl gap-5 p-4 lg:grid-cols-[280px_1fr]">
      <aside className={card + " h-fit"}>
        <div className="mb-3 text-xs uppercase tracking-wider text-zinc-500">{t("channels")}</div>
        <div className="flex gap-2 overflow-x-auto lg:flex-col">{chans.map(([id, x]) => <button key={id} onClick={() => setCh(id)} className={"min-w-56 rounded-xl border p-3 text-left lg:min-w-0 " + (ch === id ? "border-red-600 bg-red-600/10" : "border-zinc-800 hover:bg-zinc-800/50")}>
          <div className="flex items-center justify-between gap-2"><span className="truncate font-medium">{x.name}</span><span className="rounded bg-zinc-800 px-1.5 text-[10px] uppercase">{x.language}</span></div>
          <div className="mt-1 text-xs text-zinc-400">{t("episode")} #{x.next_episode} · {x.next_publish_date || "auto"} {x.publish_time} CET</div></button>)}</div>
        <button onClick={() => setModal(true)} className="mt-3 w-full rounded-xl border border-dashed border-zinc-700 py-2 text-sm text-zinc-300 hover:bg-zinc-800/50">{t("addChannel")}</button>
      </aside>
      <main className="space-y-5 min-w-0">
        <section className={card}>
          <h2 className="mb-4 text-lg font-semibold">{t("launch")} {c && <span className="text-zinc-400">· {c.name}</span>}</h2>
          <div className="flex flex-col gap-2 sm:flex-row"><input className={inp} placeholder={t("topic")} value={topic} onChange={e => setTopic(e.target.value)} />
            <button disabled={sBusy || !ch} onClick={suggest} className="whitespace-nowrap rounded-lg border border-zinc-700 px-4 py-2 text-sm hover:bg-zinc-800 disabled:opacity-50">{sBusy ? t("suggesting") : t("suggest")}</button></div>
          {sBusy && <div className="mt-3 flex items-center gap-2 rounded-lg border border-sky-800 bg-sky-500/10 px-3 py-2 text-sm text-sky-300"><span className="h-3 w-3 animate-spin rounded-full border-2 border-sky-300 border-t-transparent" />{t("suggesting")}</div>}
          {sugg.length > 0 && <div className="mt-3 grid gap-2 sm:grid-cols-2">{sugg.map((s, i) => <button key={i} title={s.why || s.title} onClick={() => setTopic(s.title || s.topic)} className={"rounded-xl border px-3 py-2 text-left " + (topic === (s.title || s.topic) ? "border-red-500 bg-red-500/10" : "border-zinc-700 hover:bg-zinc-800")}><div className="text-sm font-medium">{s.title}</div>{s.why && <div className="mt-0.5 line-clamp-2 text-xs text-zinc-400">{s.why}</div>}</button>)}</div>}
          {sGen && sugg.length > 0 && <div className="mt-1.5 flex items-center gap-1.5 text-[11px] text-zinc-500">{sLang && <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] font-medium uppercase text-zinc-300">{sLang}</span>}<span>{new Date(sGen).toLocaleString(lang === "en" ? "en-GB" : lang, { timeZone: "Europe/Berlin" })}</span></div>}
          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <label>{lbl(t("vlang"))}<select className={inp} value={vl} onChange={e => setVl(e.target.value)}>{LANGS.map(([k, n]) => <option key={k} value={k}>{k} · {n}</option>)}</select></label>
            <label>{lbl(t("epno"))}<input className={inp} value={ep} onChange={e => setEp(e.target.value)} /></label>
            <label>{lbl(t("pdate"))}<input className={inp} type="date" value={pd} onChange={e => setPd(e.target.value)} /></label>
            <label>{lbl(t("ptime"))}<input className={inp} type="time" value={pt} onChange={e => setPt(e.target.value)} /></label></div>
          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <label>{lbl(t("vlen"))}<select className={inp} value={vlen} onChange={e => setVlen(e.target.value)}>
              <option value="auto">{t("lenAuto")}</option>
              {lenPresets.map(m => <option key={m} value={String(m)}>{m} {t("minShort")}</option>)}
              <option value="custom">{t("lenCustom")} ({lenRange()[0]}–{lenRange()[1]})</option>
            </select></label>
            {vlen === "custom" && <label>{lbl(t("lenCustom"))}<input className={inp} type="number" min={lenRange()[0]} max={lenRange()[1]} step={0.5} value={vlenCustom} onChange={e => setVlenCustom(e.target.value)} placeholder={`${lenRange()[0]}–${lenRange()[1]}`} /></label>}
            <div className="self-end pb-2 text-xs text-zinc-500 sm:col-span-2">{t("lenHint")} {lenRange()[0]}–{lenRange()[1]} {t("minShort")}.</div>
          </div>
          <div className="mt-4 flex flex-wrap gap-5 text-sm">{[[up, setUp, "upload"], [dry, setDry, "dry"]].map(([v, s, k]: any) => <label key={k} className="flex cursor-pointer items-center gap-2"><button type="button" onClick={() => s(!v)} className={"h-5 w-9 rounded-full p-0.5 transition " + (v ? "bg-red-600" : "bg-zinc-700")}><span className={"block h-4 w-4 rounded-full bg-white transition " + (v ? "translate-x-4" : "")} /></button>{t(k)}</label>)}</div>
          <button disabled={busy || !ch} onClick={launch} className="mt-5 w-full rounded-xl bg-red-600 py-3 font-semibold hover:bg-red-500 disabled:opacity-50 sm:w-auto sm:px-6">{busy ? "…" : t("run")}</button>
        </section>

        <section className={card}>
          <div className="mb-3 flex items-center justify-between"><h2 className="text-lg font-semibold">{t("runs")}</h2><button onClick={refreshAll} className="text-xs text-zinc-400 hover:text-white">↻ {t("refresh")}</button></div>
          <div className="divide-y divide-zinc-800">{runs.length === 0 && <div className="text-sm text-zinc-500">{t("none")}</div>}{runs.map(r => {
            const jbs = jobsMap[r.id];
            const failJob = jbs?.find(j => j.conclusion === "failure");
            const actJobs = jbs?.filter(j => j.status === "in_progress") || [];
            return <div key={r.id} className="py-2.5 text-sm">
              <div className="flex flex-wrap items-center gap-2.5">
                {pill(r)}
                <span className="min-w-0 font-medium truncate max-w-md" title={r.display_title || r.name}>{r.display_title || r.name}</span>
                <span className="text-xs text-zinc-500">#{r.run_number || r.id}</span>
                <span className="text-xs text-zinc-400">{new Date(r.created_at).toLocaleString(lang === "en" ? "en-GB" : lang, { timeZone: "Europe/Berlin" })} · {dur(r)}</span>
                <span className="ml-auto flex items-center gap-3 text-xs">
                  {!jbs && <button onClick={() => loadJobs(r.id)} className="text-zinc-400 hover:text-white">{t("details")}</button>}
                  <a className="text-sky-400 hover:underline" href={r.html_url} target="_blank" rel="noreferrer">{t("logs")} ↗</a>
                  {r.status !== "completed" && <button onClick={() => cancel(r.id)} className="text-red-400 hover:underline">{t("cancel")}</button>}
                  {r.status === "completed" && r.conclusion === "failure" && <button onClick={() => rerun(r.id)} className="rounded border border-amber-700/70 bg-amber-500/10 px-2 py-0.5 text-amber-300 hover:bg-amber-500/20">↻ {t("rerun")}</button>}
                </span>
              </div>
              {failJob && <div className="mt-1.5 rounded-lg border border-red-900/70 bg-red-950/40 px-2.5 py-1 text-xs text-red-300">
                ✖ <strong>{failJob.name}</strong>{failJob.failed_step ? " → " + failJob.failed_step : ""}
              </div>}
              {actJobs.length > 0 && <div className="mt-1.5 flex flex-wrap gap-1.5">{actJobs.map(j => <span key={j.id} className="rounded bg-sky-500/15 px-2 py-0.5 text-[11px] text-sky-300">● {j.name}{j.active_step ? ": " + j.active_step : ""}</span>)}</div>}
            </div>;
          })}</div>
        </section>

        <section className={card}>
          <h2 className="mb-3 text-lg font-semibold">{t("history")}</h2>
          <div className="grid gap-2">{(c?.episodes || []).slice().reverse().map((e: any) => <div key={e.ep} className="flex flex-wrap items-center gap-3 rounded-lg bg-zinc-950/50 px-3 py-2 text-sm">
            <span className="rounded bg-zinc-800 px-1.5 text-xs">#{e.ep}</span><span className="min-w-0 flex-1 truncate">{e.title}</span><span className="text-xs text-zinc-400">{e.publish_date} {e.publish_time}</span>
            <span className="text-xs text-zinc-500">{e.status}</span>{e.url && <a className="text-red-400 hover:underline" href={e.url} target="_blank" rel="noreferrer">YouTube ↗</a>}</div>)}
            {!c?.episodes?.length && <div className="text-sm text-zinc-500">{t("none")}</div>}</div>
          <h3 className="mb-2 mt-5 text-sm font-semibold text-zinc-300">{t("releases")}</h3>
          <div className="grid gap-2">{rels.length === 0 && <div className="text-sm text-zinc-500">{t("none")}</div>}{rels.map(r => <div key={r.id} className="rounded-lg bg-zinc-950/50 px-3 py-2.5 text-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <a href={r.html_url} target="_blank" rel="noreferrer" className="font-medium hover:underline">{r.name || r.tag_name}</a>
              {r.published_at && <span className="text-xs text-zinc-500">{new Date(r.published_at).toLocaleString(lang === "en" ? "en-GB" : lang, { timeZone: "Europe/Berlin" })}</span>}
            </div>
            {r.body && <div className="mt-0.5 text-xs text-zinc-400">{r.body}</div>}
            <div className="mt-2 flex flex-wrap gap-2">{(r.assets || []).map((a: any) => <a key={a.id} href={a.browser_download_url} className={"rounded border px-2.5 py-1 text-xs hover:bg-zinc-800 " + (a.name?.endsWith(".mp4") ? "border-emerald-700/80 bg-emerald-500/10 text-emerald-300 font-medium" : "border-zinc-700 text-sky-300")}>⬇ {a.name}{fmtMB(a.size) ? " (" + fmtMB(a.size) + ")" : ""}</a>)}</div></div>)}</div>
        </section>
      </main>
    </div>
    {modal && <AddModal t={t} onClose={() => setModal(false)} onSaved={() => { setModal(false); say(t("saved")); loadReg(); }} onErr={(m: string) => say(t("err") + ": " + m, true)} />}
    {toast && <div className={"fixed bottom-5 right-5 z-30 rounded-xl px-4 py-3 text-sm shadow-xl " + (toast.e ? "bg-red-600" : "bg-emerald-600")}>{toast.m}</div>}
  </div>;
}

function AddModal({ t, onClose, onSaved, onErr }: any) {
  const [f, setF] = useState<any>({ name: "", id: "", handle: "", language: "de", niche: "", cadence_days: 3, publish_time: "17:00", voice: "", playlist: "", category_id: "2" });
  const [busy, setBusy] = useState(false);
  const fld = (k: string, l: string, type = "text") => <label key={k}><span className="mb-1 block text-xs text-zinc-400">{t(l)}</span><input type={type} className={inp} value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value, ...(k === "name" && !f._slug ? { id: e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 40) } : {}), ...(k === "id" ? { _slug: true } : {}) })} /></label>;
  const save = async () => { setBusy(true); try { await api("channels", { method: "POST", body: JSON.stringify(f) }); onSaved(); } catch (e: any) { onErr(e.message); } setBusy(false); };
  return <div className="fixed inset-0 z-20 grid place-items-center bg-black/70 p-4" onClick={onClose}><div onClick={e => e.stopPropagation()} className={card + " max-h-[90vh] w-full max-w-xl overflow-y-auto bg-zinc-900"}>
    <h2 className="mb-4 text-lg font-semibold">{t("addChannel").replace("+ ", "")}</h2>
    <div className="grid gap-3 sm:grid-cols-2">{fld("name", "name")}{fld("id", "slug")}{fld("handle", "handle")}
      <label><span className="mb-1 block text-xs text-zinc-400">{t("dlang")}</span><select className={inp} value={f.language} onChange={e => setF({ ...f, language: e.target.value })}>{LANGS.map(([k, n]) => <option key={k} value={k}>{k} · {n}</option>)}</select></label>
      <div className="sm:col-span-2"><span className="mb-1 block text-xs text-zinc-400">{t("niche")}</span><textarea className={inp} rows={3} value={f.niche} onChange={e => setF({ ...f, niche: e.target.value })} /></div>
      {fld("cadence_days", "cadence", "number")}{fld("publish_time", "ptime", "time")}{fld("voice", "voice")}{fld("playlist", "playlist")}{fld("category_id", "cat")}</div>
    <div className="mt-5 flex justify-end gap-2"><button onClick={onClose} className="rounded-lg px-4 py-2 text-sm text-zinc-300">{t("close")}</button><button disabled={busy} onClick={save} className="rounded-lg bg-red-600 px-4 py-2 text-sm font-semibold disabled:opacity-50">{busy ? "…" : t("save")}</button></div>
  </div></div>;
}
