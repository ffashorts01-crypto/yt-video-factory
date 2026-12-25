import React from 'react';
import {
  AbsoluteFill, Img, Audio, staticFile, useCurrentFrame,
  interpolate, spring, random,
} from 'remotion';

// Kids Quiz composition (ported from the approved 1-minute sample), generalized for
// any round count and localized UI labels. Everything is driven by input props:
//   {format:'kids_quiz', timeline:{...}, ui:{...}, audio:'audio/master.wav'}
// The master audio (voice + SFX + ducked music, -14 LUFS) is pre-mixed with FFmpeg in prepare.

const FPS = 30;
const F = (s) => Math.round(s * FPS);
const FONT = 'Fredoka, "Baloo 2", "Nunito Kids", "Noto Sans Devanagari Kids", sans-serif';

const Fonts = () => (
  <style>{`
    @font-face { font-family: 'Fredoka'; src: url('${staticFile('fonts/Fredoka.ttf')}') format('truetype'); font-weight: 300 700; }
    @font-face { font-family: 'Baloo 2'; src: url('${staticFile('fonts/Baloo2.ttf')}') format('truetype'); font-weight: 400 800; }
    @font-face { font-family: 'Nunito Kids'; src: url('${staticFile('fonts/Nunito.ttf')}') format('truetype'); font-weight: 200 1000; }
    @font-face { font-family: 'Noto Sans Devanagari Kids'; src: url('${staticFile('fonts/NotoSansDevanagari.ttf')}') format('truetype'); font-weight: 100 900; }
  `}</style>
);

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const asset = (p) => staticFile(p);

const DEFAULT_UI = {
  round: 'ROUND', bonus: 'BONUS', bonus_round: 'BONUS ROUND!', fun_fact: 'FUN FACT',
  awesome: 'AWESOME JOB!', score: 'MY SCORE:', in_seconds: 'IN 5 SECONDS!', kids_quiz: 'KIDS QUIZ',
};

const Background = ({src, t, dur, zoomDir = 1}) => {
  const p = clamp(t / Math.max(dur, 0.1), 0, 1);
  const scale = zoomDir > 0 ? 1.06 + 0.08 * p : 1.14 - 0.08 * p;
  const x = (zoomDir > 0 ? -1 : 1) * 30 * p;
  const y = -10 * p;
  return (
    <AbsoluteFill style={{overflow: 'hidden'}}>
      <Img src={asset(src)} style={{
        width: '100%', height: '100%', objectFit: 'cover',
        transform: `scale(${scale}) translate(${x}px, ${y}px)`,
      }} />
    </AbsoluteFill>
  );
};

const Star = ({size, color = '#FFD93B', opacity = 1, rot = 0, stroke = null}) => {
  const pts = [];
  for (let i = 0; i < 10; i++) {
    const r = i % 2 === 0 ? 50 : 22;
    const a = (Math.PI / 5) * i - Math.PI / 2;
    pts.push(`${50 + r * Math.cos(a)},${50 + r * Math.sin(a)}`);
  }
  return (
    <svg width={size} height={size} viewBox="0 0 100 100" style={{opacity, transform: `rotate(${rot}deg)`, overflow: 'visible'}}>
      <polygon points={pts.join(' ')} fill={color} stroke={stroke || 'rgba(255,255,255,0.9)'} strokeWidth={stroke ? 6 : 4} strokeLinejoin="round" />
    </svg>
  );
};

const Particles = ({kind, t, seed = 'p'}) => {
  const items = [];
  const N = kind === 'ocean' ? 26 : 30;
  for (let i = 0; i < N; i++) {
    const rx = random(seed + 'x' + i);
    const ry = random(seed + 'y' + i);
    const rs = random(seed + 's' + i);
    const rp = random(seed + 'p' + i);
    let x, y, size, el;
    if (kind === 'ocean') {
      size = 14 + rs * 40;
      y = 1120 - ((ry * 1200 + t * (40 + rs * 70)) % 1240);
      x = rx * 1920 + Math.sin(t * 1.5 + rp * 6) * 25;
      el = <div style={{width: size, height: size, borderRadius: '50%',
        border: '3px solid rgba(255,255,255,0.75)',
        background: 'radial-gradient(circle at 30% 30%, rgba(255,255,255,0.9), rgba(255,255,255,0.08) 60%)'}} />;
    } else if (kind === 'arctic') {
      size = 8 + rs * 16;
      y = ((ry * 1200 + t * (50 + rs * 60)) % 1240) - 80;
      x = rx * 1920 + Math.sin(t * 1.2 + rp * 6) * 40;
      el = <div style={{width: size, height: size, borderRadius: '50%', background: 'rgba(255,255,255,0.9)',
        boxShadow: '0 0 10px rgba(255,255,255,0.8)'}} />;
    } else if (kind === 'jungle') {
      size = 10 + rs * 14;
      const tw = 0.4 + 0.6 * Math.abs(Math.sin(t * 2.2 + rp * 6));
      x = rx * 1920 + Math.sin(t * 0.6 + rp * 6) * 60;
      y = ry * 1080 + Math.cos(t * 0.5 + rp * 6) * 40;
      el = <div style={{width: size, height: size, borderRadius: '50%', background: '#FFF59D', opacity: tw,
        boxShadow: `0 0 ${size * 1.6}px ${size * 0.6}px rgba(255,245,120,0.75)`}} />;
    } else if (kind === 'space') {
      size = 4 + rs * 8;
      const tw = 0.3 + 0.7 * Math.abs(Math.sin(t * 1.6 + rp * 6));
      x = rx * 1920; y = ry * 1080;
      el = <div style={{width: size, height: size, borderRadius: '50%', background: '#FFFFFF', opacity: tw,
        boxShadow: `0 0 ${size * 2}px rgba(255,255,255,0.9)`}} />;
    } else {
      size = 18 + rs * 30;
      const tw = 0.35 + 0.65 * Math.abs(Math.sin(t * 2 + rp * 6));
      x = rx * 1920;
      y = ry * 1080 + Math.sin(t * 0.8 + rp * 6) * 18;
      el = <Star size={size} color={i % 3 === 0 ? '#FFFFFF' : '#FFE45C'} opacity={tw} rot={t * 20 + i * 30} />;
    }
    items.push(<div key={i} style={{position: 'absolute', left: x, top: y}}>{el}</div>);
  }
  return <AbsoluteFill style={{pointerEvents: 'none'}}>{items}</AbsoluteFill>;
};

// ---- HUD: pills for short quizzes (<= 6 rounds, like the sample); compact progress bar otherwise.
const HUD = ({TL, UI, t}) => {
  const N = TL.rounds.length;
  if (N <= 6) {
    return (
      <div style={{position: 'absolute', top: 28, left: 0, right: 0, display: 'flex', justifyContent: 'center', gap: 26}}>
        {TL.rounds.map((r, i) => {
          const active = t >= r.start && t < r.end;
          const done = t >= r.reveal + 0.3;
          const appear = spring({frame: F(t) - F(TL.intro.end) + 10 - i * 3, fps: FPS, config: {damping: 11, stiffness: 140}});
          const pulse = active ? 1 + 0.06 * Math.sin(t * 6) : 1;
          const bg = done ? '#3DDC5A' : active ? '#FFD93B' : 'rgba(255,255,255,0.88)';
          const color = done ? '#fff' : active ? '#7A3E00' : '#5B6B8C';
          return (
            <div key={i} style={{
              transform: `scale(${appear * pulse * (active ? 1.12 : 1)})`,
              minWidth: r.bonus ? 190 : 96, height: 84, padding: '0 26px',
              borderRadius: 44, background: bg, border: '6px solid #fff',
              boxShadow: active ? '0 0 0 6px rgba(255,170,0,0.55), 0 10px 24px rgba(0,0,0,0.25)' : '0 8px 20px rgba(0,0,0,0.22)',
              display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 12,
              fontFamily: FONT, fontWeight: 700, fontSize: r.bonus ? 44 : 50, color,
            }}>
              {done ? <Star size={50} color="#FFF176" stroke="#F9A825" /> : null}
              <span>{r.bonus ? UI.bonus : r.index}</span>
            </div>
          );
        })}
      </div>
    );
  }
  const cur = TL.rounds.find((r) => t >= r.start && t < r.end) || (t >= TL.rounds[N - 1].end ? TL.rounds[N - 1] : TL.rounds[0]);
  const revealed = TL.rounds.filter((r) => t >= r.reveal + 0.3).length;
  const appear = spring({frame: F(t) - F(TL.intro.end) + 10, fps: FPS, config: {damping: 11, stiffness: 140}});
  const prog = clamp(revealed / N, 0, 1);
  const label = cur.bonus ? UI.bonus_round.replace(/!+$/, '') : `${UI.round} ${cur.index} / ${N}`;
  return (
    <div style={{position: 'absolute', top: 26, left: 0, right: 0, display: 'flex', justifyContent: 'center',
      transform: `scale(${appear})`}}>
      <div style={{display: 'flex', alignItems: 'center', gap: 22, height: 84, padding: '0 18px 0 14px',
        borderRadius: 44, background: 'rgba(255,255,255,0.92)', border: '6px solid #fff',
        boxShadow: '0 8px 20px rgba(0,0,0,0.22)'}}>
        <div style={{height: 64, padding: '0 28px', borderRadius: 34, background: cur.bonus ? '#B15CFF' : '#FFD93B',
          display: 'flex', alignItems: 'center', fontFamily: FONT, fontWeight: 700, fontSize: 40,
          color: cur.bonus ? '#fff' : '#7A3E00', whiteSpace: 'nowrap'}}>{label}</div>
        <div style={{position: 'relative', width: 520, height: 34, borderRadius: 17, background: '#E3E8F5', overflow: 'hidden',
          border: '3px solid #fff'}}>
          <div style={{position: 'absolute', left: 0, top: 0, bottom: 0, width: `${prog * 100}%`,
            background: 'linear-gradient(90deg, #3DDC5A, #9BE15D)', borderRadius: 17}} />
        </div>
        <div style={{display: 'flex', alignItems: 'center', gap: 10, paddingRight: 14}}>
          <Star size={54} color="#FFD93B" stroke="#F9A825" />
          <span style={{fontFamily: FONT, fontWeight: 700, fontSize: 44, color: '#3A2A6B', minWidth: 50}}>{revealed}</span>
        </div>
      </div>
    </div>
  );
};

const cleanText = (s) => String(s || '').replace(/\[[^\]]*\]/g, '').trim();
const splitChunks = (text) => {
  const words = cleanText(text).split(/\s+/).filter(Boolean);
  const chunks = [];
  let cur = [];
  for (const w of words) {
    cur.push(w);
    const endPunct = /[!?.,:;]$/.test(w);
    if (cur.length >= 6 || (endPunct && cur.length >= 3)) { chunks.push(cur); cur = []; }
  }
  if (cur.length) {
    if (chunks.length && cur.length < 2) chunks[chunks.length - 1] = chunks[chunks.length - 1].concat(cur);
    else chunks.push(cur);
  }
  return chunks;
};

const Caption = ({TL, voiceKey, t, bottom = 44, highlight = []}) => {
  const v = TL.voice.find((x) => x.key === voiceKey);
  if (!v) return null;
  const chunks = splitChunks(v.text);
  if (!chunks.length) return null;
  const total = chunks.reduce((a, c) => a + c.join(' ').length, 0) || 1;
  const lead = 0.08;
  const span = Math.max(0.2, v.dur - lead);
  let acc = 0;
  const times = chunks.map((c) => {
    const s = acc / total; acc += c.join(' ').length; const e = acc / total;
    return [v.start + lead + s * span, v.start + lead + e * span];
  });
  if (t < v.start - 0.05 || t > v.start + v.dur + 0.35) return null;
  let idx = times.findIndex(([s, e]) => t >= s && t < e);
  if (idx === -1) idx = t >= times[times.length - 1][1] ? times.length - 1 : 0;
  const cs = times[idx][0];
  const pop = spring({frame: Math.max(0, F(t - cs)), fps: FPS, config: {damping: 12, stiffness: 200}});
  const chunk = chunks[idx];
  const lens = chunk.map((w) => w.length);
  const tot = lens.reduce((a, b) => a + b, 0) || 1;
  let a2 = 0;
  const wt = chunk.map((w, i) => { const s = a2 / tot; a2 += lens[i]; return cs + s * (times[idx][1] - cs); });
  const longest = Math.max(...chunk.map((w) => w.length));
  const fs = longest > 18 ? 50 : 62;
  return (
    <div style={{position: 'absolute', left: 0, right: 0, bottom, display: 'flex', justifyContent: 'center'}}>
      <div style={{
        transform: `scale(${0.85 + 0.15 * pop})`,
        background: 'rgba(28, 22, 70, 0.82)', border: '5px solid rgba(255,255,255,0.95)', borderRadius: 34,
        padding: '12px 40px 16px', maxWidth: 1640, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: '0 18px',
        boxShadow: '0 12px 30px rgba(0,0,0,0.3)',
      }}>
        {chunk.map((w, i) => {
          const on = t >= wt[i];
          const clean = w.replace(/[^\p{L}]/gu, '').toLowerCase();
          const hl = clean && highlight.includes(clean);
          return (
            <span key={i} style={{
              fontFamily: FONT, fontWeight: 700, fontSize: fs, lineHeight: 1.15,
              color: hl ? '#7CFC6B' : on ? '#FFE14D' : '#FFFFFF',
              textShadow: '0 4px 0 rgba(0,0,0,0.35)',
              display: 'inline-block',
            }}>{w}</span>
          );
        })}
      </div>
    </div>
  );
};

const Sunburst = ({t, opacity = 1}) => {
  const rays = 18;
  const rot = t * 18;
  return (
    <div style={{position: 'absolute', left: '50%', top: '50%', width: 2200, height: 2200,
      transform: `translate(-50%, -50%) rotate(${rot}deg)`, opacity}}>
      <svg width="2200" height="2200" viewBox="-1100 -1100 2200 2200">
        {Array.from({length: rays}).map((_, i) => {
          const a0 = (i / rays) * Math.PI * 2;
          const a1 = ((i + 0.5) / rays) * Math.PI * 2;
          const R = 1100;
          return <path key={i} d={`M0 0 L${R * Math.cos(a0)} ${R * Math.sin(a0)} L${R * Math.cos(a1)} ${R * Math.sin(a1)} Z`}
            fill="rgba(255, 240, 150, 0.38)" />;
        })}
      </svg>
    </div>
  );
};

const Confetti = ({t0, t, seed = 'c', count = 70, originX = 960, originY = 520, spread = 1}) => {
  if (t < t0) return null;
  const dt = t - t0;
  const colors = ['#FF4D6D', '#FFD93B', '#3DDC5A', '#3FA9FF', '#B15CFF', '#FF8A00', '#FFFFFF'];
  const out = [];
  for (let i = 0; i < count; i++) {
    const a = random(seed + 'a' + i) * Math.PI * 2;
    const sp = (500 + random(seed + 's' + i) * 900) * spread;
    const vx = Math.cos(a) * sp;
    const vy = Math.sin(a) * sp - 350;
    const x = originX + vx * dt * Math.exp(-dt * 0.6);
    const y = originY + vy * dt * Math.exp(-dt * 0.6) + 520 * dt * dt;
    const life = clamp(1 - (dt - 1.8) / 1.0, 0, 1);
    if (life <= 0) continue;
    const w = 16 + random(seed + 'w' + i) * 18;
    const h = 10 + random(seed + 'h' + i) * 12;
    const rot = random(seed + 'r' + i) * 360 + dt * (200 + random(seed + 'q' + i) * 400);
    const flip = Math.cos(dt * 8 + i);
    out.push(<div key={i} style={{position: 'absolute', left: x, top: y, width: w, height: h,
      background: colors[i % colors.length], opacity: life, borderRadius: i % 4 === 0 ? '50%' : 3,
      transform: `rotate(${rot}deg) scaleX(${flip})`}} />);
  }
  return <AbsoluteFill style={{pointerEvents: 'none'}}>{out}</AbsoluteFill>;
};

const FallingConfetti = ({t0, t, seed = 'fc', count = 60}) => {
  if (t < t0) return null;
  const dt = t - t0;
  const colors = ['#FF4D6D', '#FFD93B', '#3DDC5A', '#3FA9FF', '#B15CFF', '#FF8A00', '#FFFFFF'];
  const out = [];
  for (let i = 0; i < count; i++) {
    const x0 = random(seed + 'x' + i) * 1920;
    const delay = random(seed + 'd' + i) * 1.5;
    const tt = dt - delay;
    if (tt < 0) continue;
    const y = -60 + tt * (220 + random(seed + 'v' + i) * 200);
    const x = x0 + Math.sin(tt * 3 + i) * 40;
    const w = 16 + random(seed + 'w' + i) * 18;
    const h = 10 + random(seed + 'h' + i) * 12;
    out.push(<div key={i} style={{position: 'absolute', left: x, top: y, width: w, height: h,
      background: colors[i % colors.length], borderRadius: i % 4 === 0 ? '50%' : 3,
      transform: `rotate(${tt * 300 + i * 40}deg)`}} />);
  }
  return <AbsoluteFill style={{pointerEvents: 'none'}}>{out}</AbsoluteFill>;
};

const Countdown = ({r, t}) => {
  const cd = r.count_start;
  const k = clamp(Math.floor(t - cd), 0, 4);
  const local = t - cd - k;
  const num = 5 - k;
  const progress = clamp((t - cd) / 5, 0, 1);
  const R = 92; const C = 2 * Math.PI * R;
  const pulse = 1 + 0.18 * Math.exp(-local * 7);
  const appear = spring({frame: F(t - cd) + 2, fps: FPS, config: {damping: 10, stiffness: 160}});
  const colors = ['#3DDC5A', '#A0DC3D', '#FFD93B', '#FF9F1C', '#FF4D6D'];
  return (
    <div style={{position: 'absolute', right: 120, top: 190, width: 230, height: 230,
      transform: `scale(${appear * pulse})`}}>
      <svg width="230" height="230" viewBox="0 0 230 230">
        <circle cx="115" cy="115" r="106" fill="#ffffff" stroke="#ffffff" strokeWidth="4" opacity="0.95" />
        <circle cx="115" cy="115" r={R} fill="none" stroke="#E6E9F5" strokeWidth="20" />
        <circle cx="115" cy="115" r={R} fill="none" stroke={colors[k]} strokeWidth="20" strokeLinecap="round"
          strokeDasharray={C} strokeDashoffset={C * progress} transform="rotate(-90 115 115)" />
      </svg>
      <div style={{position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center',
        fontFamily: FONT, fontWeight: 700, fontSize: 120, color: colors[k],
        textShadow: '0 5px 0 rgba(0,0,0,0.12)'}}>{num}</div>
    </div>
  );
};

// Fit any cutout (tall or wide) into a box.
const fitStyle = (r, maxH, maxW) => {
  const ar = r.img_w && r.img_h ? r.img_w / r.img_h : 1;
  let h = maxH; let w = h * ar;
  if (w > maxW) { w = maxW; h = w / ar; }
  return {height: h, width: w};
};

const Item = ({r, t}) => {
  const revealed = t >= r.reveal;
  const bob = Math.sin(t * 2.2) * 12;
  const size = fitStyle(r, 560, 820);
  if (!revealed) {
    const enter = spring({frame: F(t - r.start), fps: FPS, config: {damping: 12, stiffness: 120}});
    return (
      <div style={{position: 'absolute', left: '50%', top: 520, transform: `translate(-50%, -50%) translateY(${bob}px) scale(${enter})`}}>
        <div style={{position: 'absolute', left: '50%', top: '50%', width: 900, height: 900, transform: 'translate(-50%,-50%)',
          background: 'radial-gradient(circle, rgba(255,255,255,0.85) 0%, rgba(255,255,255,0.45) 35%, rgba(255,255,255,0) 68%)'}} />
        <Img src={asset(r.image)} style={{
          position: 'relative', ...size,
          filter: 'brightness(0) drop-shadow(0 0 3px #fff) drop-shadow(0 0 3px #fff) drop-shadow(0 18px 30px rgba(0,0,0,0.35))',
          opacity: 0.92,
        }} />
      </div>
    );
  }
  const pop = spring({frame: F(t - r.reveal), fps: FPS, config: {damping: 9, stiffness: 150, mass: 0.9}});
  const wob = 1 + 0.015 * Math.sin((t - r.reveal) * 5);
  return (
    <div style={{position: 'absolute', left: '50%', top: 560, transform: `translate(-50%, -50%) translateY(${bob * 0.6}px) scale(${pop * wob})`}}>
      <Sunburst t={t - r.reveal} opacity={interpolate(t - r.reveal, [0, 0.2, 4], [0, 1, 0.85], {extrapolateRight: 'clamp'})} />
      <Img src={asset(r.image)} style={{
        position: 'relative', ...size,
        filter: 'drop-shadow(0 0 6px #fff) drop-shadow(0 0 6px #fff) drop-shadow(0 22px 30px rgba(0,0,0,0.35))',
      }} />
    </div>
  );
};

const QuestionBadge = ({r, t}) => {
  if (t >= r.reveal) return null;
  const s = spring({frame: F(t - r.clue_start) - 4, fps: FPS, config: {damping: 8, stiffness: 160}});
  const wob = Math.sin(t * 4) * 8;
  const glow = 0.6 + 0.4 * Math.sin(t * 5);
  return (
    <div style={{position: 'absolute', left: 1300, top: 210, width: 170, height: 170,
      transform: `scale(${s}) rotate(${wob}deg)`, borderRadius: '50%',
      background: 'radial-gradient(circle at 35% 30%, #FFF59D, #FFC107)',
      border: '8px solid #fff', display: 'flex', alignItems: 'center', justifyContent: 'center',
      boxShadow: `0 0 ${30 + 30 * glow}px ${10 * glow}px rgba(255, 220, 60, 0.9), 0 10px 24px rgba(0,0,0,0.25)`,
      fontFamily: FONT, fontWeight: 700, fontSize: 120, color: '#E65100', textShadow: '0 4px 0 rgba(255,255,255,0.6)'}}>?</div>
  );
};

const titleSize = (txt, base, mid, small) => {
  const n = String(txt || '').length;
  return n > 16 ? small : n > 10 ? mid : base;
};

const RevealTitle = ({r, t}) => {
  if (t < r.reveal) return null;
  const s = spring({frame: F(t - r.reveal) - 2, fps: FPS, config: {damping: 8, stiffness: 170}});
  const rot = -4 + Math.sin((t - r.reveal) * 3) * 1.5;
  const fs = titleSize(r.name, 150, 118, 92);
  return (
    <div style={{position: 'absolute', left: 0, right: 0, top: 128, display: 'flex', justifyContent: 'center'}}>
      <div style={{transform: `scale(${s}) rotate(${rot}deg)`, position: 'relative', maxWidth: 1800}}>
        <div style={{
          fontFamily: FONT, fontWeight: 700, fontSize: fs, lineHeight: 1.05, whiteSpace: 'nowrap',
          color: '#FFE14D', WebkitTextStroke: `${fs > 120 ? 16 : 12}px #ffffff`, paintOrder: 'stroke fill',
          textShadow: `0 10px 0 ${r.accent}, 0 18px 30px rgba(0,0,0,0.35)`,
          letterSpacing: 4, padding: '0 30px',
        }}>{r.name}</div>
      </div>
    </div>
  );
};

const FactBadge = ({UI, r, t}) => {
  const t0 = r.reveal_voice_start + 0.9;
  if (t < t0 || !r.fact) return null;
  const s = spring({frame: F(t - t0), fps: FPS, config: {damping: 10, stiffness: 150}});
  const txt = r.fact;
  const fs = txt.length > 70 ? 36 : txt.length > 48 ? 42 : 50;
  return (
    <div style={{position: 'absolute', left: 0, right: 0, bottom: 70, display: 'flex', justifyContent: 'center'}}>
      <div style={{transform: `translateY(${(1 - s) * 80}px) scale(${s})`, display: 'flex', alignItems: 'center', gap: 18,
        background: 'linear-gradient(180deg, #FFFFFF, #FFF4C2)', border: '7px solid #FFB300', borderRadius: 40,
        padding: '12px 40px 14px 22px', boxShadow: '0 12px 28px rgba(0,0,0,0.28)', maxWidth: 1760}}>
        <div style={{background: '#FFB300', borderRadius: 28, padding: '6px 22px', fontFamily: FONT, fontWeight: 700,
          fontSize: 40, color: '#fff', textShadow: '0 3px 0 rgba(0,0,0,0.2)', whiteSpace: 'nowrap'}}>{UI.fun_fact}</div>
        <div style={{fontFamily: FONT, fontWeight: 700, fontSize: fs, color: '#3A2A6B', lineHeight: 1.15}}>{txt}</div>
      </div>
    </div>
  );
};

const RoundLabel = ({UI, r, t}) => {
  if (t >= r.reveal) return null;
  const s = spring({frame: F(t - r.start), fps: FPS, config: {damping: 11, stiffness: 140}});
  const label = r.bonus ? UI.bonus_round : `${UI.round} ${r.index}`;
  return (
    <div style={{position: 'absolute', left: 70, top: 170, transform: `scale(${s}) rotate(-6deg)`,
      background: r.accent, border: '7px solid #fff', borderRadius: 30, padding: '8px 34px 12px',
      fontFamily: FONT, fontWeight: 700, fontSize: label.length > 14 ? 46 : 58, color: '#fff', textShadow: '0 4px 0 rgba(0,0,0,0.25)',
      boxShadow: '0 10px 24px rgba(0,0,0,0.25)', whiteSpace: 'nowrap'}}>{label}</div>
  );
};

const Row = ({items, t, top, height, t0, jump = false, silhouette = false}) => {
  const n = Math.max(1, items.length);
  const slot = Math.min(420, 1760 / n);
  const left0 = (1920 - slot * n) / 2;
  return items.map((r, i) => {
    const s = spring({frame: F(t) - t0 - i * 4, fps: FPS, config: {damping: 9, stiffness: 140}});
    const bob = jump ? Math.abs(Math.sin(t * 4 + i * 0.8)) * 26 : Math.sin(t * 3 + i) * 10;
    const size = fitStyle(r, height, slot - 30);
    return (
      <div key={r.image + i} style={{position: 'absolute', left: left0 + i * slot, top: top - bob, width: slot, height,
        display: 'flex', alignItems: 'flex-end', justifyContent: 'center', transform: `scale(${s})`}}>
        <Img src={asset(r.image)} style={{...size,
          filter: silhouette
            ? 'brightness(0) drop-shadow(0 0 3px #fff) drop-shadow(0 0 3px #fff) drop-shadow(0 14px 20px rgba(0,0,0,0.3))'
            : 'drop-shadow(0 0 5px #fff) drop-shadow(0 0 5px #fff) drop-shadow(0 16px 22px rgba(0,0,0,0.3))',
          opacity: silhouette ? 0.9 : 1}} />
      </div>
    );
  });
};

const Intro = ({TL, UI, t}) => {
  const titleS = spring({frame: F(t) - 3, fps: FPS, config: {damping: 8, stiffness: 120}});
  const subS = spring({frame: F(t) - 14, fps: FPS, config: {damping: 9, stiffness: 140}});
  const bounce = Math.sin(t * 3) * 6;
  const title = TL.intro.title || '';
  const fs = titleSize(title, 180, 140, 104);
  const items = TL.showcase || [];
  return (
    <AbsoluteFill>
      <Background src={TL.intro.bg} t={t} dur={TL.intro.end} />
      <Particles kind="sparkle" t={t} seed="intro" />
      <div style={{position: 'absolute', left: 0, right: 0, top: 150 + bounce, display: 'flex', justifyContent: 'center'}}>
        <div style={{transform: `scale(${titleS}) rotate(${-2 + Math.sin(t * 2) * 1.2}deg)`, textAlign: 'center', maxWidth: 1840}}>
          <div style={{fontFamily: FONT, fontWeight: 700, fontSize: fs, lineHeight: 1.05, color: '#FFE14D', whiteSpace: 'nowrap',
            WebkitTextStroke: '20px #ffffff', paintOrder: 'stroke fill',
            textShadow: '0 14px 0 #FF6B00, 0 24px 40px rgba(0,0,0,0.3)', letterSpacing: 4}}>{title}</div>
        </div>
      </div>
      <div style={{position: 'absolute', left: 0, right: 0, top: 400, display: 'flex', justifyContent: 'center'}}>
        <div style={{transform: `scale(${subS}) rotate(2deg)`, background: '#FF4D6D', border: '8px solid #fff', borderRadius: 40,
          padding: '6px 50px 12px', fontFamily: FONT, fontWeight: 700, fontSize: 70, color: '#fff', whiteSpace: 'nowrap',
          boxShadow: '0 12px 26px rgba(0,0,0,0.25)', textShadow: '0 4px 0 rgba(0,0,0,0.2)'}}>{TL.intro.subtitle || `${UI.in_seconds} • ${UI.kids_quiz}`}</div>
      </div>
      <Row items={items} t={t} top={560} height={330} t0={18} silhouette />
      <Caption TL={TL} voiceKey="intro" t={t} bottom={30} />
    </AbsoluteFill>
  );
};

const Round = ({TL, UI, r, t}) => {
  const dur = r.end - r.start;
  const showRevealCaption = t >= r.reveal && t < r.reveal_voice_start + 0.9;
  return (
    <AbsoluteFill>
      <Background src={r.bg} t={t - r.start} dur={dur} zoomDir={r.index % 2 === 0 ? -1 : 1} />
      <Particles kind={r.biome} t={t} seed={r.image} />
      <Item r={r} t={t} />
      <RoundLabel UI={UI} r={r} t={t} />
      <QuestionBadge r={r} t={t} />
      {t >= r.count_start - 0.05 && t < r.reveal ? <Countdown r={r} t={t} /> : null}
      {t < r.reveal ? <Caption TL={TL} voiceKey={`r${r.index}_clue`} t={t} bottom={44} /> : null}
      <RevealTitle r={r} t={t} />
      {showRevealCaption ? <Caption TL={TL} voiceKey={`r${r.index}_reveal`} t={t} bottom={40} highlight={r.highlight || []} /> : null}
      <FactBadge UI={UI} r={r} t={t} />
      <Confetti t0={r.reveal} t={t} seed={r.image + 'cf'} originY={560} />
    </AbsoluteFill>
  );
};

const Outro = ({TL, UI, t}) => {
  const o = TL.outro;
  const lt = t - o.start;
  const s1 = spring({frame: F(lt) - 2, fps: FPS, config: {damping: 8, stiffness: 130}});
  const items = TL.showcase || [];
  const scoreS = spring({frame: F(lt) - 16, fps: FPS, config: {damping: 10, stiffness: 140}});
  const N = TL.rounds.length;
  const stars = Math.min(N, 5);
  const title = UI.awesome;
  return (
    <AbsoluteFill>
      <Background src={TL.intro.bg} t={lt} dur={TL.duration - o.start} zoomDir={-1} />
      <Particles kind="sparkle" t={t} seed="outro" />
      <div style={{position: 'absolute', left: 0, right: 0, top: 90, display: 'flex', justifyContent: 'center'}}>
        <div style={{transform: `scale(${s1}) rotate(${Math.sin(lt * 3) * 2}deg)`, fontFamily: FONT, fontWeight: 700,
          fontSize: titleSize(title, 170, 130, 100), whiteSpace: 'nowrap',
          color: '#FFE14D', WebkitTextStroke: '18px #ffffff', paintOrder: 'stroke fill',
          textShadow: '0 12px 0 #FF6B00, 0 22px 36px rgba(0,0,0,0.3)'}}>{title}</div>
      </div>
      <Row items={items} t={lt} top={330} height={340} t0={8} jump />
      <div style={{position: 'absolute', left: 0, right: 0, top: 700, display: 'flex', justifyContent: 'center'}}>
        <div style={{transform: `scale(${scoreS})`, display: 'flex', alignItems: 'center', gap: 26,
          background: 'rgba(255,255,255,0.94)', border: '8px solid #FFB300', borderRadius: 50, padding: '10px 44px 14px',
          boxShadow: '0 12px 28px rgba(0,0,0,0.25)'}}>
          <span style={{fontFamily: FONT, fontWeight: 700, fontSize: 60, color: '#3A2A6B', marginRight: 10, whiteSpace: 'nowrap'}}>{UI.score}</span>
          {N > 5 ? <span style={{fontFamily: FONT, fontWeight: 700, fontSize: 76, color: '#FF8A00'}}>{N} / {N}</span> : null}
          {Array.from({length: stars}).map((_, i) => {
            const ss = spring({frame: F(lt) - 22 - i * 5, fps: FPS, config: {damping: 7, stiffness: 170}});
            return <div key={i} style={{transform: `scale(${ss}) rotate(${(1 - ss) * 90}deg)`}}><Star size={92} color="#FFD93B" stroke="#F59E0B" /></div>;
          })}
        </div>
      </div>
      <Caption TL={TL} voiceKey="outro" t={t} bottom={36} />
      <FallingConfetti t0={o.start} t={t} />
      <Confetti t0={o.start + 0.1} t={t} seed="outroburst" originY={400} count={80} />
    </AbsoluteFill>
  );
};

const Wipe = ({TL, t}) => {
  const points = TL.rounds.map((r) => ({t: r.start, c: r.accent})).concat([{t: TL.outro.start, c: '#FF4D6D'}]);
  const els = [];
  points.forEach((p, i) => {
    const d = t - p.t;
    if (d < 0 || d > 0.5) return;
    const k = d / 0.5;
    const radius = k < 0.5 ? interpolate(k, [0, 0.5], [0, 2400]) : interpolate(k, [0.5, 1], [2400, 0]);
    els.push(<div key={i} style={{position: 'absolute', left: 960 - radius / 2, top: 540 - radius / 2, width: radius, height: radius,
      borderRadius: '50%', background: p.c, border: `${Math.min(30, radius / 10)}px solid #fff`, boxSizing: 'border-box'}} />);
  });
  return <AbsoluteFill style={{pointerEvents: 'none'}}>{els}</AbsoluteFill>;
};

export const kidsQuizMeta = (props) => ({
  durationInFrames: Math.max(1, (props && props.timeline && props.timeline.frames) || 300),
});

export const KidsQuiz = (props) => {
  const TL = props.timeline;
  const UI = {...DEFAULT_UI, ...(props.ui || {})};
  const frame = useCurrentFrame();
  const t = frame / FPS;
  if (!TL || !TL.rounds || !TL.rounds.length) {
    return <AbsoluteFill style={{background: '#7ED0FF'}}><Fonts /></AbsoluteFill>;
  }
  let scene = null;
  if (t < TL.intro.end) scene = <Intro TL={TL} UI={UI} t={t} />;
  else if (t >= TL.outro.start) scene = <Outro TL={TL} UI={UI} t={t} />;
  else {
    const r = TL.rounds.find((rr) => t >= rr.start && t < rr.end) || TL.rounds[TL.rounds.length - 1];
    scene = <Round TL={TL} UI={UI} r={r} t={t} />;
  }
  const showHud = t >= TL.intro.end - 0.1 && t < TL.outro.start;
  return (
    <AbsoluteFill style={{background: '#7ED0FF'}}>
      <Fonts />
      {scene}
      {showHud ? <HUD TL={TL} UI={UI} t={t} /> : null}
      <Wipe TL={TL} t={t} />
      {props.audio ? <Audio src={asset(props.audio)} /> : null}
    </AbsoluteFill>
  );
};
