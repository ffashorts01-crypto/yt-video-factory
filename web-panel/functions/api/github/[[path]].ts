interface Env { GITHUB_TOKEN: string; GITHUB_REPO?: string }
const LANGS = ["de","en","ru","es","pt","uk","hi","fr","pl"];
const WORKFLOWS = ["build-episode.yml","suggest-topics.yml"];
const j = (d: unknown, s = 200) => new Response(JSON.stringify(d), { status: s, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store, max-age=0" } });
const b64dec = (s: string) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/\n/g, "")), c => c.charCodeAt(0)));
const b64enc = (s: string) => { const b = new TextEncoder().encode(s); let r = ""; for (const x of b) r += String.fromCharCode(x); return btoa(r); };

export const onRequest: PagesFunction<Env> = async ({ request, env, params }) => {
  const repo = env.GITHUB_REPO || "ffashorts01-crypto/yt-video-factory";
  if (!env.GITHUB_TOKEN) return j({ error: "server not configured" }, 500);
  const gh = (p: string, init: RequestInit = {}) => fetch("https://api.github.com/repos/" + repo + p, {
    ...init,
    headers: {
      authorization: "Bearer " + env.GITHUB_TOKEN,
      accept: "application/vnd.github+json",
      "user-agent": "yt-factory-panel",
      "x-github-api-version": "2022-11-28",
      ...(init.body ? { "content-type": "application/json" } : {}),
    },
  });
  const ghErr = async (r: Response) => {
    const t = await r.text();
    try { const d = JSON.parse(t); return d.message || t.slice(0, 200); } catch { return t.slice(0, 200) || ("HTTP " + r.status); }
  };
  const getFile = async (path: string) => {
    const r = await gh("/contents/" + path);
    if (!r.ok) return { status: r.status, error: await ghErr(r) };
    const d: any = await r.json();
    return { status: 200, sha: d.sha as string, text: b64dec(d.content) };
  };
  const path = ((params.path as string[] | undefined) || []).join("/");
  const m = request.method;
  const url = new URL(request.url);
  try {
    if (m === "GET" && path === "registry") {
      const f = await getFile("channels/registry.json");
      if (f.status !== 200) return j({ error: f.error || "registry not found" }, 502);
      const reg = JSON.parse(f.text!);
      await Promise.all(Object.entries<any>(reg.channels || {}).map(async ([id, c]) => {
        const cf = await getFile("channels/" + (c.config || id + ".json"));
        if (cf.status === 200) { try { const cj = JSON.parse(cf.text!); c.name = c.name || cj.name; c.handle = c.handle ?? cj.handle; c.niche = cj.niche; } catch {} }
        c.name = c.name || id;
      }));
      return j({ repo, sha: f.sha, registry: reg });
    }
    if (m === "GET" && path === "suggestions") {
      const ch = url.searchParams.get("channel") || "";
      if (!/^[a-z0-9_-]{2,40}$/.test(ch)) return j({ error: "bad channel" }, 400);
      const reqLang = url.searchParams.get("language") || "";
      const f = await getFile("channels/suggested_" + ch + ".json");
      if (f.status !== 200) return j({ generated_at: null, language: reqLang || null, topics: [], available_languages: [] });
      let d: any = {}; try { d = JSON.parse(f.text!); } catch {}
      const normList = (arr: any) => (Array.isArray(arr) ? arr : [])
        .map((x: any) => typeof x === "string" ? { title: x, topic: x } : { title: x.title || x.topic || "", topic: x.topic || x.title || "", why: x.why || "", example_items: x.example_items || "" })
        .filter((x: any) => x.title);
      const byLang: Record<string, any> = {};
      if (Array.isArray(d?.history)) {
        for (const h of d.history) {
          if (h?.language && Array.isArray(h.topics) && h.topics.length) byLang[h.language] = h;
        }
      }
      if (d?.latest?.language && Array.isArray(d.latest.topics) && d.latest.topics.length) {
        byLang[d.latest.language] = d.latest;
      }
      if (d?.by_language && typeof d.by_language === "object") {
        for (const [k, v] of Object.entries<any>(d.by_language)) {
          if (v && Array.isArray(v.topics) && v.topics.length) byLang[k] = v;
        }
      }
      const avail = Object.keys(byLang);
      if (reqLang && LANGS.includes(reqLang)) {
        const ent = byLang[reqLang] || null;
        return j({
          generated_at: ent?.generated_at || null,
          language: reqLang,
          topics: ent ? normList(ent.topics) : [],
          available_languages: avail,
        });
      }
      const src = Array.isArray(d) ? d : d?.latest?.topics || d?.topics || d?.suggestions || [];
      return j({
        generated_at: d?.latest?.generated_at || d?.generated_at || null,
        language: d?.latest?.language || d?.language || null,
        topics: normList(src),
        available_languages: avail,
      });
    }
    if (m === "GET" && path === "runs") {
      const r = await gh("/actions/runs?per_page=15");
      if (!r.ok) return j({ error: await ghErr(r) }, r.status);
      return j(await r.json(), r.status);
    }
    const jm = path.match(/^runs\/(\d+)\/jobs$/);
    if (m === "GET" && jm) {
      const r = await gh("/actions/runs/" + jm[1] + "/jobs?per_page=30");
      if (!r.ok) return j({ error: await ghErr(r) }, r.status);
      const data: any = await r.json();
      const jobs = (data.jobs || []).map((jb: any) => {
        const steps = jb.steps || [];
        const failedStep = steps.find((s: any) => s.conclusion === "failure");
        const activeStep = steps.find((s: any) => s.status === "in_progress");
        return {
          id: jb.id,
          name: jb.name,
          status: jb.status,
          conclusion: jb.conclusion,
          failed_step: failedStep?.name || null,
          active_step: activeStep?.name || null,
          html_url: jb.html_url,
        };
      });
      return j({ jobs });
    }
    const cm = path.match(/^runs\/(\d+)\/cancel$/);
    if (m === "POST" && cm) {
      const r = await gh("/actions/runs/" + cm[1] + "/cancel", { method: "POST" });
      return r.ok ? j({ ok: true }) : j({ error: await ghErr(r) }, r.status);
    }
    const rm = path.match(/^runs\/(\d+)\/rerun$/);
    if (m === "POST" && rm) {
      let r = await gh("/actions/runs/" + rm[1] + "/rerun-failed-jobs", { method: "POST" });
      if (!r.ok && (r.status === 403 || r.status === 422)) {
        r = await gh("/actions/runs/" + rm[1] + "/rerun", { method: "POST" });
      }
      return r.ok ? j({ ok: true }) : j({ error: await ghErr(r) }, r.status);
    }
    if (m === "GET" && path === "releases") {
      const r = await gh("/releases?per_page=15");
      if (!r.ok) return j({ error: await ghErr(r) }, r.status);
      return j(await r.json(), r.status);
    }
    if (m === "POST" && path === "dispatch") {
      const b: any = await request.json();
      if (!WORKFLOWS.includes(b.workflow)) return j({ error: "workflow not allowed" }, 403);
      const inp: Record<string, any> = {};
      for (const [k, v] of Object.entries(b.inputs || {})) if (/^[a-z_]{1,30}$/.test(k)) inp[k] = typeof v === "boolean" ? v : String(v).slice(0, 300);
      if (inp.language && inp.language !== "auto" && !LANGS.includes(inp.language)) return j({ error: "bad language" }, 400);
      if (b.workflow === "build-episode.yml") {
        const raw = inp.length_minutes === undefined || inp.length_minutes === null ? "auto" : String(inp.length_minutes).trim().toLowerCase().replace(",", ".");
        if (raw === "" || raw === "auto") inp.length_minutes = "auto";
        else {
          const m = Number(raw);
          const kids = String(inp.channel || "") === "kids_quiz";
          const lo = kids ? 3 : 5, hi = kids ? 14 : 15;
          if (!Number.isFinite(m) || m < lo || m > hi) return j({ error: `length_minutes must be auto or ${lo}-${hi} minutes` }, 400);
          inp.length_minutes = String(Math.round(m * 10) / 10);
        }
      }
      const r = await gh("/actions/workflows/" + b.workflow + "/dispatches", { method: "POST", body: JSON.stringify({ ref: "main", inputs: inp }) });
      return r.ok ? j({ ok: true }) : j({ error: await ghErr(r) }, r.status);
    }
    if (m === "POST" && path === "channels") {
      const b: any = await request.json();
      const id = String(b.id || "");
      if (!/^[a-z0-9_]{2,40}$/.test(id)) return j({ error: "bad id" }, 400);
      if (!b.name || !LANGS.includes(b.language)) return j({ error: "bad name/language" }, 400);
      const time = /^\d{2}:\d{2}$/.test(b.publish_time) ? b.publish_time : "17:00";
      const cadence = Math.max(1, Math.min(30, Number(b.cadence_days) || 3));
      const reg = await getFile("channels/registry.json");
      if (reg.status !== 200) return j({ error: reg.error || "registry" }, 502);
      const rj = JSON.parse(reg.text!);
      if (rj.channels?.[id]) return j({ error: "channel exists" }, 409);
      const cfg = { name: String(b.name).slice(0, 80), handle: b.handle || null, youtube_channel_id: null, format: "top10_list", niche: String(b.niche || "").slice(0, 500), languages: LANGS, items_per_episode: 10, min_photos_per_item: 6, playlist: b.playlist || "", youtube_category_id: String(b.category_id || "22"), resolution: "2560x1440", tts: { provider: "lunean", model: "eleven_v3", template_name: b.voice || "" } };
      const put = await gh("/contents/channels/" + id + ".json", { method: "PUT", body: JSON.stringify({ message: "panel: add channel " + id, content: b64enc(JSON.stringify(cfg, null, 2) + "\n") }) });
      if (!put.ok) return j({ error: await ghErr(put) }, put.status);
      const today = new Date().toISOString().slice(0, 10);
      rj.channels = rj.channels || {};
      rj.channels[id] = { config: id + ".json", language: b.language, publish_time: time, timezone: "Europe/Berlin", cadence_days: cadence, next_episode: 1, next_publish_date: today, episodes: [] };
      const r2 = await gh("/contents/channels/registry.json", { method: "PUT", body: JSON.stringify({ message: "panel: register channel " + id, sha: reg.sha, content: b64enc(JSON.stringify(rj, null, 2) + "\n") }) });
      return r2.ok ? j({ ok: true }) : j({ error: await ghErr(r2) }, r2.status);
    }
    return j({ error: "forbidden" }, 403);
  } catch (e: any) { return j({ error: e?.message || "proxy error" }, 500); }
};
