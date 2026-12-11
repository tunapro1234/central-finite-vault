'use strict';
/* cfv-site istemcisi: yatay zaman çizgisi + çevresinde kuvvet yerleşimli ağ (canvas, d3-force). */

const $ = (s, el = document) => el.querySelector(s);
const DAY = 864e5;
const MONTHS = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'];
const toT = d => Date.parse(d + 'T12:00:00Z');
const toD = t => new Date(t).toISOString().slice(0, 10);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtD = d => { const x = new Date(toT(d)); return `${x.getUTCDate()} ${MONTHS[x.getUTCMonth()]} ${x.getUTCFullYear()}`; };
const GUNLER = ['Pzt', 'Sal', 'Çar', 'Per', 'Cum', 'Cmt', 'Paz'];
const fmtDk = m => m >= 60 ? `${Math.floor(m / 60)} sa${m % 60 ? ' ' + (m % 60) + ' dk' : ''}` : `${m} dk`;
const fmtT = t => { const x = new Date(t); return `${String(x.getUTCHours()).padStart(2, '0')}:${String(x.getUTCMinutes()).padStart(2, '0')}`; };
const parseL = s => Date.parse(s + ':00Z');   // sunucunun yerel saati "YYYY-MM-DDTHH:MM" → çizgi zamanı (yerel = UTC gibi)
const nowL = () => Date.now() + 3 * 36e5;    // şimdi, aynı kodlamada (sunucu saati Europe/Istanbul = UTC+3, yaz saati yok)
const SAAT_GUN = 3.2;                          // aralık bundan kısaysa saat düzeyi: şeritler dakika blokları
const fmtN = n => n >= 1000 ? (n / 1000).toFixed(n >= 1e4 ? 0 : 1) + 'b' : String(n);
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

async function api(path, opt) {
  const r = await fetch(path, { credentials: 'same-origin', ...opt });
  if (r.status === 401) { location.href = '/login'; throw new Error('giriş'); }
  if (!r.ok) throw new Error(path + ' ' + r.status);
  return r.json();
}
const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

// Renkler tokens.css'ten: tek vurgu (kişi) + griler; şekil türü ayırır (gökkuşağı yok).
const TYPES = {
  person:   { label: 'Kişi',   color: '--accent',        band: -1.0, r: [5, 18] },
  chat:     { label: 'Grup',   color: '--text-2',        band: -2.0, r: [6, 15] },
  calendar: { label: 'Takvim', color: '--kat-operasyon', band: 1.0,  r: [4, 12] },
  photos:   { label: 'Foto',   color: '--muted',         band: 1.9,  r: [5, 17] },
  note:     { label: 'Not',    color: '--muted',         band: 2.7,  r: [3, 7] },
};
// nabız şeritleri (eksenin altında, her ölçekte aynı yerde): tek renk ısı; odak = vurgu. Öncesi "kayıt yok" taralı.
const LANES = [
  { k: 'mesaj',  ad: 'Mesaj',  color: '--text-2' },
  { k: 'foto',   ad: 'Foto',   color: '--muted' },
  { k: 'takvim', ad: 'Takvim', color: '--kat-operasyon' },
  { k: 'odak',   ad: 'Odak',   color: '--accent' },
  { k: 'video',  ad: 'Video',  color: '--kat-uretim' },
  { k: 'yer',    ad: 'Yer',    color: '--kat-ders' },
  { k: 'kod',    ad: 'Kod',    color: '--kat-uretim', log: true },   // commit sayısı; agent ezici → log ölçek
];
const YER = { okul: '--kat-ders', ev: '--line-2', disari: '--kat-ogrenme' };
const YER_AD = { okul: 'okul', ev: 'ev', disari: 'dışarı' };
const SRC = { contacts: 'Rehber', whatsapp: 'WhatsApp', instagram: 'Instagram', 'iphone-photos': 'Fotoğraflar', email: 'E-posta' };
const KIND_TOT = { whatsapp: 'mesaj', instagram: 'IG mesaj', photo: 'foto', video: 'video', calendar: 'etkinlik', note: 'not', email: 'e-posta' };
const totalsText = t => Object.entries(t || {}).filter(([, n]) => n).sort((a, b) => b[1] - a[1])
  .map(([k, n]) => `${fmtN(n)} ${KIND_TOT[k] || k}`).join(' · ');

// ------------------------------------------------------------------ durum
const S = {
  meta: null, t0: 0, t1: 1, W: 0, H: 0, dpr: 1,
  nodes: new Map(), links: [], lanes: { step: 'day', kaynak: {}, buckets: [] },
  hidden: new Set(), hover: null, selected: null, seq: 0, colors: {}, thumbs: new Map(),
  saat: null, saatKey: '', zincir: null, zincirSabit: null,   // saat düzeyi olayları; üzerindeki / sabitlenen zincir
  pins: [], pinIds: new Set(), izVeri: new Map(), izLab: [],    // iz şeritleri: iğnelenen kişi/grup (en çok 3)
  donemler: [], hoverBand: null, ov: null,                      // dönem bantları (üstte) · kapsam şeridi (altta, aylık)
};
const cv = $('#cv'), ctx = cv.getContext('2d');
const axisY = () => Math.round(S.H * 0.5);
const xOf = t => (t - S.t0) / (S.t1 - S.t0) * S.W;
const tOf = x => S.t0 + x / S.W * (S.t1 - S.t0);
const bandGap = () => Math.max(46, S.H * 0.13);
// şerit geometrisi (tek yerde): eksen · 6 şerit · tarih etiketleri
const saatModu = () => (S.t1 - S.t0) / DAY <= SAAT_GUN;
function laneGeo() {  // izTop: iz şeritleri (eksenin hemen altı) · top: nabız şeritleri
  const m = S.W < 600, hr = saatModu(), h = hr ? (m ? 13 : 14) : (m ? 12 : 13), gap = 3,   // okunur: şerit 12–14 px, yazı 11 px
    izTop = axisY() + 6;
  const np = S.pins.length, top = izTop + np * (h + gap) + (np ? 4 : 0);
  const bottom = top + LANES.length * (h + gap) - gap;
  return { h, gap, izTop, top, bottom, tickY: bottom + 8 };
}
// üst/alt bağlam: dönem bantları (span etiketinin altı, 2 sıra) · kapsam şeridi (en alt, ipucu satırının üstü)
function bandGeo() {
  const m = S.W < 600, row = m ? 14 : 16, top = m ? 44 : 42;
  return { row, top, bottom: S.donemler.length ? top + 2 * row + 2 : 0 };
}
function ovGeo() {
  const m = S.W < 600, h = m ? 18 : 20, x0 = 12, x1 = S.W - 12;
  const a = toT(S.meta.first), b = Math.max(toT(S.meta.last), nowL()) + 30 * DAY;
  return { h, y: S.H - h - (m ? 8 : 30), x0, x1, a, b, X: t => x0 + (t - a) / (b - a) * (x1 - x0), T: x => a + (x - x0) / (x1 - x0) * (b - a) };
}
function bucketStep() {  // kova genişliği ≥ 2,5 px olacak en ince adım (saat düzeyinde gün: "kayıt yok" ve kart için)
  if (saatModu()) return 'day';
  const pxd = S.W / ((S.t1 - S.t0) / DAY);
  return pxd >= 2.5 ? 'day' : pxd * 7 >= 2.5 ? 'week' : 'month';
}
function bucketEnd(d, step) {  // kova başlangıcı (YYYY-MM-DD) → bitiş zamanı (ms, hariç)
  const a = Date.parse(d + 'T00:00:00Z');
  if (step === 'day') return a + DAY;
  if (step === 'week') return a + 7 * DAY;
  const x = new Date(a); return Date.UTC(x.getUTCFullYear(), x.getUTCMonth() + 1, 1);
}

// ------------------------------------------------------------------ kuvvetler
const sim = d3.forceSimulation([])
  .alphaDecay(0.035).velocityDecay(0.38)
  .force('charge', d3.forceManyBody().strength(d => (d.type === 'person' ? -55 : -28) * Math.min(1, S.W / 1200)).distanceMax(260))
  .force('collide', d3.forceCollide(d => d.r + 3).iterations(2))
  .force('link', d3.forceLink([]).id(d => d.id).distance(46).strength(l => l.k === 'member' ? 0.008 : 0.02))
  .force('anchor', alpha => {
    const ay = axisY(), g = bandGap();
    for (const d of sim.nodes()) {
      const tx = xOf(d.tt);
      const kx = d.type === 'person' || d.type === 'chat' ? 0.07 : 0.16;
      d.vx += (tx - d.x) * kx * alpha;
      const ty = ay + d.band * g;
      d.vy += (ty - d.y) * 0.18 * alpha;
      // ekran içinde kal
      const ust = bandGeo().bottom + d.r + 6, alt0 = (S.ov ? ovGeo().y - 6 : S.H - 24) - d.r;   // bantlar ve kapsam boş kalsın
      if (d.y < ust) d.vy += (ust - d.y) * 0.5;
      if (d.y > alt0) d.vy -= (d.y - alt0) * 0.5;
      // çizginin kendi tarafında kal
      const gap = 44 + d.r, alt = laneGeo().tickY + 24 + d.r;  // eksen, şeritler ve tarih etiketleri boş kalsın
      if (d.band < 0 && d.y > ay - gap) d.vy -= (d.y - (ay - gap)) * 0.5;
      if (d.band > 0 && d.y < alt) d.vy += (alt - d.y) * 0.5;
    }
  })
  .on('tick', draw);

// ------------------------------------------------------------------ görünüm
function setView(t0, t1, keepNodes = true) {
  const first = toT(S.meta.first) - 60 * DAY, last = Math.max(toT(S.meta.last), nowL()) + 60 * DAY;
  let span = Math.min(Math.max(t1 - t0, DAY / 4), (last - first) * 1.15);
  const eskiSaat = S.meta && S.t1 > S.t0 + 1 ? saatModu() : null;
  let c = (t0 + t1) / 2;
  c = Math.min(Math.max(c, first + span * 0.2), last - span * 0.2);
  const n0 = c - span / 2, n1 = c + span / 2;
  if (keepNodes) {  // düğümler zamandaki yerlerinde kalsın: ekran x'ini yeni ölçeğe taşı
    for (const d of S.nodes.values()) {
      const t = tOf(d.x);
      d.x = (t - n0) / (n1 - n0) * S.W;
    }
  }
  S.t0 = n0; S.t1 = n1;
  const hr = saatModu();
  if (eskiSaat !== null && eskiSaat !== hr) { S.zincir = S.zincirSabit = null; }
  const iso = t => new Date(t).toISOString().slice(0, 16);
  try { history.replaceState(null, '', '#' + (hr ? `${iso(n0)}..${iso(n1)}` : `${toD(n0)}..${toD(n1)}`)); } catch (e) { /* yok say */ }
  $('#span').textContent = hr ? `${fmtD(toD(n0))} ${fmtT(n0)} – ${toD(n0) === toD(n1) ? '' : fmtD(toD(n1)) + ' '}${fmtT(n1)}`
    : `${fmtD(toD(n0))} – ${fmtD(toD(n1))}`;
  scheduleFetch();
  draw();
}

let fetchTimer = 0;
function scheduleFetch() { clearTimeout(fetchTimer); fetchTimer = setTimeout(fetchWindow, 160); }

async function fetchWindow() {
  const span = S.t1 - S.t0, seq = ++S.seq;
  const d0 = toD(S.t0 - span * 0.12), d1 = toD(S.t1 + span * 0.12);
  const hr = saatModu(), s0 = toD(S.t0 - DAY * 0.3), s1 = toD(S.t1 + DAY * 0.3), sk = `${s0}..${s1}`;
  const kq = `from=${toD(S.t0 - span)}&to=${toD(S.t1 + span)}&step=${bucketStep()}`, pins = [...S.pins];
  const [w, lanes, saat, izler] = await Promise.all([
    api(`/api/window?from=${d0}&to=${d1}`),
    api(`/api/lanes?${kq}`),
    hr && sk !== S.saatKey ? api(`/api/saat?from=${s0}&to=${s1}`) : null,
    Promise.all(pins.map(p => api(`/api/iz?tur=${p.tur}&id=${encodeURIComponent(p.id)}&${kq}`).catch(() => null))),
  ]);
  if (seq !== S.seq) return;  // daha yeni istek var
  S.lanes = lanes;
  pins.forEach((p, i) => {   // bilinmeyen / düğümü olmayan kimlik: iz kalkar
    if (izler[i]) {
      const r = izler[i];
      if (r.dugum) p.nid = r.dugum;
      if (r.uid && r.uid !== p.id) { S.izVeri.delete(izKey(p)); p.id = r.uid; }   // eski tamsayı link → uid
      p.ad = r.ad; S.izVeri.set(izKey(p), r);
    }
    else if (S.pins.includes(p)) togglePin(p);
  });
  if (pins.length) izGuncel();   // düğüm kimliği (nid) ve uid'li URL
  if (saat) { S.saat = saat.olaylar.map(e => ({ ...e, a: parseL(e.a), b: parseL(e.b) })); S.saatKey = sk; }
  if (!hr) { S.saat = null; S.saatKey = ''; }
  mergeData(w);
  $('#yuk').hidden = true;
  $('#bos').hidden = S.nodes.size > 0 || lanes.buckets.some(b => b.mesaj || b.foto);
}

function jitter(id) {  // kimlikten kararlı 0..1: aynı düğüm her yüklemede aynı yükseklikte
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619);
  return ((h >>> 0) % 1000) / 1000;
}

function radius(d, maxW) {
  const [a, b] = TYPES[d.type].r;
  return a + (b - a) * Math.sqrt(Math.min(1, d.w / (maxW || 1)));
}

function saatT(n) {  // saat düzeyinde düğümü günün öğlesine değil olayının saatine koy (yoksa null)
  if (!S.saat || !saatModu()) return null;
  const gun = n.type === 'photos' ? n.tmid : n.t;
  const enBuyuk = l => l.reduce((m, e) => (!m || e.n > m.n ? e : m), null);
  let e = null;
  if (n.type === 'calendar') e = S.saat.find(x => x.s === 'takvim' && x.ad === n.label && toD(x.a) === gun);
  else if (n.type === 'person' || n.type === 'chat') e = enBuyuk(S.saat.filter(x => x.s === 'mesaj' && x.kim === n.label && x.b >= S.t0 && x.a <= S.t1));
  else if (n.type === 'photos') e = enBuyuk(S.saat.filter(x => x.s === 'foto' && toD(x.a) === gun));
  return e ? (e.a + e.b) / 2 : null;
}

function mergeData(w) {
  const ay = axisY(), g = bandGap();
  const maxW = {};
  for (const n of w.nodes) maxW[n.type] = Math.max(maxW[n.type] || 0, n.w);
  const next = new Map();
  for (const n of w.nodes) {
    if (S.hidden.has(n.type)) continue;
    let d = S.nodes.get(n.id);
    const tt = saatT(n) ?? toT(n.type === 'photos' ? n.tmid : n.t);
    if (!d) {
      d = { x: xOf(tt) + (Math.random() - .5) * 20, y: ay + TYPES[n.type].band * g + (Math.random() - .5) * g * 0.8, vx: 0, vy: 0 };
    }
    Object.assign(d, n, { tt, band: TYPES[n.type].band * (1 + 0.55 * jitter(n.id)) });
    d.r = radius(d, maxW[n.type]);
    next.set(n.id, d);
  }
  S.nodes = next;
  S.links = w.links.filter(l => next.has(l.s) && next.has(l.t)).map(l => ({ source: l.s, target: l.t, k: l.k, n: l.n }));
  S.adj = new Map();
  for (const l of S.links) {
    for (const [a, b] of [[l.source, l.target], [l.target, l.source]]) {
      if (!S.adj.has(a)) S.adj.set(a, new Set());
      S.adj.get(a).add(b);
    }
  }
  sim.nodes([...next.values()]);
  sim.force('link').links(S.links);
  sim.alpha(Math.max(sim.alpha(), 0.5)).restart();
}

// ------------------------------------------------------------------ çizim
let drawQueued = false;
function draw() {
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => { drawQueued = false; paint(); });
}

function ticks() {
  const span = (S.t1 - S.t0) / DAY, out = [];
  const d0 = new Date(S.t0), d1 = new Date(S.t1);
  if (span <= SAAT_GUN) {  // saat düzeyi: gece yarısı gün adı (büyük), arada saatler
    const pxh = S.W / (span * 24), adim = [1, 2, 3, 6, 12].find(k => pxh * k >= 46) || 24;
    for (let t = Math.floor(S.t0 / 36e5) * 36e5; t <= S.t1; t += 36e5) {
      const x = new Date(t), h = x.getUTCHours();
      if (h % adim) continue;
      out.push(h === 0 ? { t, label: `${x.getUTCDate()} ${MONTHS[x.getUTCMonth()]} ${GUNLER[(x.getUTCDay() + 6) % 7]}`, major: true }
        : { t, label: `${String(h).padStart(2, '0')}:00` });
    }
  } else if (span > 1500) {
    for (let y = d0.getUTCFullYear(); y <= d1.getUTCFullYear() + 1; y++) out.push({ t: Date.UTC(y, 0, 1), label: String(y), major: true });
  } else if (span > 200) {
    for (let y = d0.getUTCFullYear(), m = d0.getUTCMonth(); Date.UTC(y, m, 1) <= S.t1 + 31 * DAY; m++) {
      if (m > 11) { m = 0; y++; }
      const step = span > 700 ? 3 : 1;
      if (m % step === 0) out.push({ t: Date.UTC(y, m, 1), label: m === 0 ? String(y) : MONTHS[m], major: m === 0 });
    }
  } else if (span > 45) {
    let t = Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth(), d0.getUTCDate());
    t -= ((new Date(t).getUTCDay() + 6) % 7) * DAY;
    for (; t <= S.t1; t += 7 * DAY) {
      const x = new Date(t);
      out.push({ t, label: `${x.getUTCDate()} ${MONTHS[x.getUTCMonth()]}`, major: x.getUTCDate() <= 7 });
    }
  } else {
    const every = span > 20 ? 2 : 1;
    for (let t = Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth(), d0.getUTCDate()); t <= S.t1; t += DAY) {
      const x = new Date(t);
      if ((x.getUTCDate() - 1) % every) continue;
      out.push({ t, label: x.getUTCDate() === 1 ? `1 ${MONTHS[x.getUTCMonth()]}` : String(x.getUTCDate()), major: x.getUTCDate() === 1 });
    }
  }
  return out;
}

function thumb(mid) {
  let img = S.thumbs.get(mid);
  if (!img) {
    img = new Image();
    img.onload = draw;
    img.src = `/api/thumb/${mid}?s=240`;
    S.thumbs.set(mid, img);
    if (S.thumbs.size > 400) S.thumbs.delete(S.thumbs.keys().next().value);
  }
  return img.complete && img.naturalWidth ? img : null;
}

let hatch = null;
function hatchPattern() {  // "kayıt yok": kaynak başlamadan önceki alan
  if (hatch) return hatch;
  const p = document.createElement('canvas'); p.width = p.height = 6;
  const g = p.getContext('2d'); g.strokeStyle = S.colors.line2; g.lineWidth = 1;
  g.beginPath(); g.moveTo(0, 6); g.lineTo(6, 0); g.stroke();
  return (hatch = ctx.createPattern(p, 'repeat'));
}

// gelecek tarafında yalnız takvim (plan) şeridi sürer; diğer şeritler ve izler şimdi çizgisinde biter
const xGelecek = () => Math.max(0, Math.min(S.W, xOf(nowL())));
function paintIz(G) {  // iğnelenen kişi/grup şeritleri: gün/hafta/ay ısı (vurgu rengi); saat düzeyinde mesaj blokları
  const C = S.colors, hr = saatModu() && S.saat, xF = xGelecek();
  S.pins.forEach((p, i) => {
    const y = G.izTop + i * (G.h + G.gap), h = G.h;
    ctx.fillStyle = C.bg2; ctx.fillRect(0, y, xF, h);
    if (hr) {
      for (const e of S.saat) {
        if (e.s !== 'mesaj' || e.kim !== p.ad) continue;
        const x0 = xOf(e.a), x1 = Math.min(xOf(e.b), xF);
        if (x1 <= x0 || x1 < 0 || x0 > S.W) continue;
        ctx.globalAlpha = 0.55 + 0.45 * Math.min(1, (e.n || 1) / 12); ctx.fillStyle = C.accent;
        roundRect(x0, y + 1, Math.max(3, x1 - x0), h - 2, 2); ctx.fill(); ctx.globalAlpha = 1;
      }
      return;
    }
    const r = S.izVeri.get(izKey(p));
    if (!r) return;
    const mx = Math.max(1, ...r.buckets.map(b => b.n));
    for (const b of r.buckets) {
      const x0 = xOf(Date.parse(b.d + 'T00:00:00Z')), x1 = Math.min(xOf(bucketEnd(b.d, r.step)), xF);
      if (x1 <= x0 || x1 < 0 || x0 > S.W) continue;
      ctx.fillStyle = C.accent; ctx.globalAlpha = 0.15 + 0.85 * Math.sqrt(b.n / mx);
      ctx.fillRect(x0, y, Math.max(1, x1 - x0 - (x1 - x0 > 4 ? 1 : 0)), h); ctx.globalAlpha = 1;
    }
  });
}

function paintBands() {  // dönem bantları: hap biçimi, sıra 0 koyu zemin; ad sığarsa
  const C = S.colors, G = bandGeo(), m = S.W < 600;
  ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
  S.donemler.forEach((p, i) => {   // listede sonraki bant üstte çizilir (eklenen okul dönemleri en sonda); alttakinin adı açık aralığa yazılır
    const x0 = Math.max(-2, xOf(toT(p.a) - DAY / 2)), x1 = Math.min(S.W + 2, xOf(toT(p.b) + DAY / 2));
    if (x1 < 0 || x0 > S.W) return;
    const y = G.top + p.sira * G.row, h = G.row - 3, hov = S.hoverBand === p;
    ctx.fillStyle = hov ? C.accentSoft : p.sira === 0 ? C.bg3 : C.bg2;
    roundRect(x0, y, Math.max(2, x1 - x0), h, h / 2); ctx.fill();
    if (hov) { ctx.strokeStyle = C.accent; ctx.lineWidth = 1; ctx.stroke(); }
    ctx.font = `${p.sira === 0 ? 500 : 400} ${m ? 9.5 : 10.5}px ${C.font}`;
    // etiket yeri: üstteki (sonra başlayan, aynı sıradaki) bantların örtmediği ilk geniş aralık; yoksa en genişi
    const ort = S.donemler.slice(i + 1).filter(q => q.sira === p.sira && q.a <= p.b && q.b >= p.a)
      .map(q => [xOf(toT(q.a) - DAY / 2) - 2, xOf(toT(q.b) + DAY / 2)]).sort((u, v) => u[0] - v[0]);
    const bos = []; let c = Math.max(x0, 0);
    for (const [u, v] of ort) { if (u > c) bos.push([c, u]); c = Math.max(c, v); }
    if (c < Math.min(x1, S.W)) bos.push([c, Math.min(x1, S.W)]);
    const gen = ([u, v]) => Math.min(v, S.W) - u - 13;
    const yer = bos.find(g => gen(g) >= 70) || bos.sort((g, k) => gen(k) - gen(g))[0] || [0, 0];
    const lx = yer[0] + 7, room = gen(yer);
    if (room > 18) {
      let t = p.ad;
      while (t.length > 2 && ctx.measureText(t).width > room) t = t.slice(0, -2) + '…';
      if (ctx.measureText(t).width <= room) { ctx.fillStyle = hov ? C.accentInk : C.text2; ctx.fillText(t, lx, y + h / 2 + 0.5); }
    }
    if (S.donemler.slice(0, i).some(q => q.sira === p.sira && q.b >= p.a && q.a <= p.b) && x0 > 0) {   // üstteki bandın sol kenarı ayrı dursun
      ctx.fillStyle = C.bg; ctx.fillRect(x0 - 1.5, y, 1.5, h);
    }
  });
}
function paintOverview() {  // kapsam: ilk kayıttan bugüne aylık yoğunluk + şimdiki pencere
  if (!S.ov) return;
  const C = S.colors, G = ovGeo(), m = S.W < 600;
  ctx.fillStyle = C.bg2; roundRect(G.x0, G.y, G.x1 - G.x0, G.h, 6); ctx.fill();
  const mx = Math.max(1, ...S.ov.map(b => b.v));
  ctx.fillStyle = C.mutedA;
  for (const b of S.ov) {
    if (!b.v) continue;
    const x0 = G.X(Date.parse(b.d + 'T00:00:00Z')), x1 = G.X(bucketEnd(b.d, 'month'));
    const bh = Math.max(1, Math.sqrt(b.v / mx) * (G.h - 6));
    ctx.fillRect(x0, G.y + G.h - 3 - bh, Math.max(1, x1 - x0 - 0.6), bh);
  }
  ctx.font = `500 ${m ? 8.5 : 9.5}px ${C.font}`; ctx.textBaseline = 'top'; ctx.textAlign = 'left'; ctx.fillStyle = C.muted;
  const y0 = new Date(G.a).getUTCFullYear(), y1 = new Date(G.b).getUTCFullYear(), her = m ? (y1 - y0 > 6 ? 3 : 2) : 1;
  for (let y = y0 + 1; y <= y1; y++) {
    const x = G.X(Date.UTC(y, 0, 1));
    ctx.fillStyle = C.line2; ctx.fillRect(x, G.y + 3, 1, G.h - 6);
    if ((y - y0) % her === 0 && x + 30 < G.x1) { ctx.fillStyle = C.muted; ctx.fillText(String(y), x + 3, G.y + 3); }
  }
  const wx0 = Math.max(G.x0, G.X(S.t0)), wx1 = Math.min(G.x1, Math.max(G.X(S.t1), wx0 + 3));
  ctx.fillStyle = C.accentSoft; ctx.fillRect(wx0, G.y, wx1 - wx0, G.h);
  ctx.strokeStyle = C.accent; ctx.lineWidth = 1.5; roundRect(wx0, G.y + 0.75, wx1 - wx0, G.h - 1.5, 3); ctx.stroke();
}
const onOverview = (x, y) => { if (!S.ov) return false; const G = ovGeo(); return y >= G.y - 4 && y <= G.y + G.h + 4 && x >= G.x0 - 4 && x <= G.x1 + 4; };
function ovGit(x) {  // kapsam şeridinde tık/sürükle: pencere oraya kayar (genişlik aynı)
  const G = ovGeo(), tc = G.T(Math.min(G.x1, Math.max(G.x0, x))), span = S.t1 - S.t0;
  setView(tc - span / 2, tc + span / 2);
}
function hitBand(x, y) {
  const G = bandGeo();
  if (!S.donemler.length || y < G.top - 1 || y > G.bottom) return null;
  const sira = y < G.top + G.row ? 0 : 1, t = tOf(x);
  return S.donemler.findLast(p => p.sira === sira && t >= toT(p.a) - DAY / 2 && t <= toT(p.b) + DAY / 2) || null;   // en üstteki
}
const donemGit = p => zoomTo(p.a, p.b, Math.max(3, (toT(p.b) - toT(p.a)) / DAY * 0.04));

function paintLanes() {
  paintIz(laneGeo());
  if (saatModu() && S.saat) return paintHourLanes();
  const C = S.colors, G = laneGeo(), { step, kaynak, buckets } = S.lanes, mx = {}, xF = xGelecek();
  for (const b of buckets) for (const L of LANES) if (L.k !== 'yer') mx[L.k] = Math.max(mx[L.k] || 1, b[L.k] || 0);
  LANES.forEach((L, i) => {
    const y = G.top + i * (G.h + G.gap), h = G.h, xe = L.k === 'takvim' ? S.W : xF;
    ctx.fillStyle = C.bg2; ctx.fillRect(0, y, xe, h);
    const ilk = kaynak && kaynak[L.k];
    const xs = ilk ? Math.min(xe, xOf(Date.parse(ilk + 'T00:00:00Z'))) : xe;
    if (xs > 0) { ctx.fillStyle = hatchPattern(); ctx.fillRect(0, y, xs, h); }
    for (const b of buckets) {
      const v = b[L.k];
      if (!v) continue;
      const x0 = xOf(Date.parse(b.d + 'T00:00:00Z')), x1 = Math.min(xOf(bucketEnd(b.d, step)), xe);
      if (x1 <= x0 || x1 < 0 || x0 > S.W) continue;
      const w = Math.max(1, x1 - x0 - (x1 - x0 > 4 ? 1 : 0));
      if (L.k === 'yer') {  // kovadaki günlerin yer payı: okul · ev · dışarı üst üste
        const n = Object.values(v).reduce((a, c) => a + c, 0);
        let yy = y;
        for (const k of ['okul', 'disari', 'ev']) if (v[k]) { const hh = h * v[k] / n; ctx.fillStyle = C['yer_' + k]; ctx.fillRect(x0, yy, w, hh); yy += hh; }
        continue;
      }
      ctx.fillStyle = C['lane_' + L.k];
      ctx.globalAlpha = 0.12 + 0.88 * (L.log ? Math.log1p(v) / Math.log1p(mx[L.k]) : Math.sqrt(v / mx[L.k]));
      ctx.fillRect(x0, y, w, h);
      ctx.globalAlpha = 1;
    }
  });
  if (S.hoverLane) {  // üzerindeki kova: bütün şeritlerde aynı sütun (çapraz imleç)
    const b = S.hoverLane, x0 = xOf(Date.parse(b.d + 'T00:00:00Z')), x1 = xOf(bucketEnd(b.d, step));
    ctx.strokeStyle = C.text; ctx.lineWidth = 1;
    ctx.strokeRect(Math.round(x0) + .5, G.izTop - 1.5, Math.max(2, Math.round(x1 - x0) - 1), G.bottom - G.izTop + 3);
  }
}

// ------------------------------------------------------------------ saat düzeyi + olay zinciri
const laneIdx = k => LANES.findIndex(L => L.k === k);

const dk = e => Math.max(1, Math.round((e.b - e.a) / 6e4));
function paintHourLanes() {  // her şerit dakika blokları; zincir açıksa zincir dışı bloklar soluk
  const C = S.colors, G = laneGeo(), kaynak = S.lanes.kaynak || {}, xF = xGelecek();
  const zin = S.zincir || S.zincirSabit, inZ = zin ? new Set([zin.kok, ...zin.list]) : null;
  LANES.forEach((L, i) => {
    const y = G.top + i * (G.h + G.gap), xe = L.k === 'takvim' ? S.W : xF;
    ctx.fillStyle = C.bg2; ctx.fillRect(0, y, xe, G.h);
    const ilk = kaynak[L.k], xs = ilk ? Math.min(xe, xOf(Date.parse(ilk + 'T00:00:00Z'))) : xe;
    if (xs > 0) { ctx.fillStyle = hatchPattern(); ctx.fillRect(0, y, xs, G.h); }
  });
  ctx.textBaseline = 'middle'; ctx.textAlign = 'left'; ctx.font = `500 11px ${C.font}`;
  // çakışan takvim blokları: sonra başlayan üstte çizilir; öncekinin etiketi onun başladığı yerde biter
  // (önü dar kalırsa etiket, üstteki blokların bittiği yerden sonraki kuyruğa yazılır)
  const tak = S.saat.filter(e => e.s === 'takvim').sort((p, q) => p.a - q.a || q.b - p.b), kes = new Map(), kuyruk = new Map(), ust = new Set();
  tak.forEach((e, i) => {
    const ns = tak.slice(i + 1).filter(f => f.a < e.b);
    if (!ns.length) return;
    kes.set(e, ns[0].a); ns.forEach(f => ust.add(f));
    const son = Math.max(...ns.map(f => f.b)); if (son < e.b) kuyruk.set(e, son);
  });
  for (const e of [...S.saat.filter(e => e.s !== 'takvim'), ...tak]) {
    const i = laneIdx(e.s); if (i < 0) continue;
    const x0 = xOf(e.a), x1 = e.s === 'takvim' ? xOf(e.b) : Math.min(xOf(e.b), xF);   // gelecekte yalnız takvim
    if (x1 < 0 || x0 > S.W || x1 <= x0 && e.s !== 'takvim') continue;
    const y = G.top + i * (G.h + G.gap), w = Math.max(2, x1 - x0), ince = e.s === 'mesaj' || e.s === 'foto';
    let a = ince ? 0.35 + 0.65 * Math.min(1, (e.n || 1) / 12) : 1;
    if (inZ && !inZ.has(e) && e.s !== 'yer') a *= 0.25;
    ctx.globalAlpha = a;
    ctx.fillStyle = e.s === 'yer' ? C['yer_' + e.k] : C['lane_' + e.s];
    roundRect(x0, y + (ince ? 2 : 0), w, G.h - (ince ? 4 : 0), 2); ctx.fill();
    ctx.globalAlpha = 1;
    if (ust.has(e)) { ctx.fillStyle = C.bg; ctx.fillRect(x0 - 1, y, 1.5, G.h); ctx.fillRect(x0 + w - 0.5, y, 1.5, G.h); }   // üstteki blok ayrı dursun
    const lab = e.s === 'takvim' ? e.ad : e.s === 'yer' ? YER_AD[e.k] : e.s === 'odak' || e.s === 'video' ? fmtDk(dk(e)) : '';
    let lx = x0, wl = kes.has(e) ? Math.min(w, xOf(kes.get(e)) - x0 - 1) : w;     // etiketin görünür aralığı
    const tw = lab ? ctx.measureText(lab).width : 0;
    if (lab && wl <= tw + 8 && kuyruk.has(e)) { lx = xOf(kuyruk.get(e)) + 1; wl = x1 - lx; }
    if (lab && wl > tw + 8) {
      ctx.save(); ctx.beginPath(); ctx.rect(lx, y, wl, G.h); ctx.clip();
      ctx.fillStyle = e.s === 'yer' && e.k === 'ev' ? C.text2 : C.bg;
      ctx.fillText(lab, Math.max(lx + 4, Math.min(64, lx + wl - tw - 4)), y + G.h / 2 + 0.5);
      ctx.restore();
    }
  }
  if (zin) paintZincir(zin, G);
}
function paintZincir(z, G) {  // kök bloktan sonraki 90 dk'daki olaylara yay
  const C = S.colors, ly = e => G.top + laneIdx(e.s) * (G.h + G.gap);
  const k = z.kok, kx = xOf(k.b), ky = ly(k) - 1;
  ctx.strokeStyle = C.text; ctx.lineWidth = 1.5;
  roundRect(xOf(k.a) - 1.5, ly(k) - 1.5, Math.max(3, xOf(k.b) - xOf(k.a)) + 3, G.h + 3, 3); ctx.stroke();
  for (const e of z.list) {
    const ex = xOf(e.a), ey = ly(e) - 1, top = Math.min(ky, ey) - 12 - Math.min(36, Math.abs(ex - kx) * 0.15);
    ctx.strokeStyle = C.accent; ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.moveTo(kx, ky); ctx.bezierCurveTo(kx, top, ex, top, ex, ey); ctx.stroke();
    ctx.fillStyle = C.accent; ctx.beginPath(); ctx.arc(ex, ey, 2.6, 0, 7); ctx.fill();
    ctx.lineWidth = 1.2; roundRect(ex - 1, ly(e) - 1, Math.max(2, xOf(e.b) - ex) + 2, G.h + 2, 2); ctx.stroke();
  }
}
function hitHour(x, y) {  // saat düzeyi: imlecin altındaki blok (en kısası; yoksa e: null)
  const G = laneGeo();
  if (y < G.top - 3 || y > G.bottom + 3) return null;
  const i = Math.min(LANES.length - 1, Math.max(0, Math.floor((y - G.top) / (G.h + G.gap))));
  const t = tOf(x), tol = 4 / S.W * (S.t1 - S.t0), k = LANES[i].k;
  const evs = (S.saat || []).filter(e => e.s === k && t >= e.a - tol && t <= e.b + tol).sort((p, q) => (p.b - p.a) - (q.b - q.a));
  return { hour: true, k, e: evs[0] || null };
}
function zincirOf(e) {  // sonraki 90 dk: her sohbet/şerit bir kez (odak hepsi), en çok 5
  const evs = S.saat.filter(x => x !== e && x.s !== 'yer' && x.a >= e.b - 6e4 && x.a <= e.b + 90 * 6e4).sort((p, q) => p.a - q.a);
  const list = [], gor = new Set();
  for (const x of evs) {
    const key = x.s + (x.kim || x.ad || '');
    if (gor.has(key) && x.s !== 'odak') continue;
    gor.add(key); list.push(x);
    if (list.length >= 5) break;
  }
  return { kok: e, list };
}
function olayAd(e) {  // ipucu satırı: yalnız sayı, sohbet/etkinlik adı (sunucuda süzülmüş), sabit sözcük
  if (e.s === 'mesaj') return `${e.kim ? esc(e.kim) : 'bir sohbet'} · ${e.n} mesaj`;
  if (e.s === 'foto') return `${e.n} foto`;
  if (e.s === 'takvim') return esc(e.ad);
  if (e.s === 'odak') return `${e.k === 'workmode' ? 'planlı odak' : 'odak'} ${fmtDk(dk(e))}`;   // workmode = kendi başlattığı odak
  if (e.s === 'video') return `video ${fmtDk(dk(e))}`;
  return YER_AD[e.k] || '?';
}
function zincirTip(z) {
  const bas = `<b>${fmtT(z.kok.a)}–${fmtT(z.kok.b)} · ${olayAd(z.kok)}</b>`;
  if (z.kok.s === 'yer') return bas;
  const sat = z.list.map(e => `<span class="muted">+${Math.max(0, Math.round((e.a - z.kok.b) / 6e4))} dk</span> ${olayAd(e)}`);
  return bas + (sat.length ? `<small>sonraki 90 dk</small><br>${sat.join('<br>')}` : '<small>sonraki 90 dk boş</small>') +
    `<br><small>${S.zincirSabit && S.zincirSabit.kok === z.kok ? 'Esc: bırak' : 'tıkla: sabitle'}</small>`;
}
function tipZincir(z) {  // ipucu zinciri örtmesin: eksenin üstüne, zincirin soluna (yer yoksa sağına)
  tip.innerHTML = zincirTip(z); tip.hidden = false;
  const r = tip.getBoundingClientRect(), x0 = xOf(z.kok.a), x1 = Math.max(xOf(z.kok.b), ...z.list.map(e => xOf(e.b)));
  let left = x0 - r.width - 16;
  if (left < 8) left = Math.min(S.W - r.width - 8, x1 + 16);
  tip.style.left = Math.max(8, left) + 'px';
  tip.style.top = Math.max(8, axisY() - r.height - 30) + 'px';
}

function hitLane(x, y) {  // şerit alanında imlecin altındaki kova (yoksa boş kova)
  if (saatModu() && S.saat) return hitHour(x, y);
  const G = laneGeo();
  if (y < G.top - 3 || y > G.bottom + 3) return null;
  const t = tOf(x), { step, buckets } = S.lanes;
  const b = buckets.find(b => Date.parse(b.d + 'T00:00:00Z') <= t && t < bucketEnd(b.d, step));
  if (b) return b;
  const d = new Date(t), gun = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
  const a = step === 'day' ? gun : step === 'week' ? gun - ((d.getUTCDay() + 6) % 7) * DAY : Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1);
  return { d: toD(a) };
}

function laneTip(b) {  // yerinde gün/hafta/ay kartı: yalnız sayı
  const step = S.lanes.step, a = Date.parse(b.d + 'T00:00:00Z'), son = bucketEnd(b.d, step) - DAY, tek = step === 'day';
  const gun = Math.max(1, Math.round((son + DAY - a) / DAY));
  const bas = tek ? `${fmtD(b.d)} · ${GUNLER[(new Date(a).getUTCDay() + 6) % 7]}` : `${fmtD(b.d)} – ${fmtD(toD(son))}`;
  const sat = [], ort = v => fmtDk(Math.round(tek ? v : v / gun)) + (tek ? '' : '/gün');
  const s1 = [b.mesaj && `${fmtN(b.mesaj)} mesaj`, b.foto && `${fmtN(b.foto)} foto`, b.takvim && `${fmtN(b.takvim)} etkinlik`].filter(Boolean);
  const nb = a => a.map(x => x.replace(/ /g, '\u00a0')).join(' · ');   // satır değerin ortasından değil aralarından kırılır
  if (s1.length) sat.push(nb(s1));
  const s2 = [b.odak != null && `odak ${ort(b.odak)}`, b.ders && `ders ${ort(b.ders)}`, b.video != null && `video ${ort(b.video)}`].filter(Boolean);
  if (s2.length) sat.push(nb(s2));
  if (b.kota) sat.push(`<span class="muted">${tek ? 'YT kotası' : `YT kotası ${b.kota} gün`}</span>`);   // video düşüşü kullanım düşüşü değil
  if (b.kod) {
    const a = b.kod_ayrim || {};
    sat.push(nb([`${fmtN(b.kod)} commit`, a.insan && `insan ${fmtN(a.insan)}`, a.agent && `agent ${fmtN(a.agent)}`].filter(Boolean)));
  }
  if (b.yer) sat.push('yer: ' + Object.entries(b.yer).sort((p, q) => q[1] - p[1]).map(([k, n]) => tek ? YER_AD[k] || '?' : `${YER_AD[k] || '?'} ${+n}`).join(' · '));
  for (const p of S.pins) {   // iz: ad (sunucudan, kaçışlı) + sayı
    const r = S.izVeri.get(izKey(p)), x = r && r.step === step && r.buckets.find(q => q.d === b.d);
    if (x) sat.push(`<span class="odak">${esc(p.ad)}: ${fmtN(x.n)}</span>`);
  }
  if (!sat.length) sat.push('<span class="muted">kayıt yok</span>');
  // satırlarda yalnız sayı ve sabit sözcük var (sunucudan metin gelmez); yer adı YER_AD'dan
  return `<b>${esc(bas)}</b>${sat.join('<br>')}` +
    `<br><small>çift tık: ${tek ? 'güne in (saat saat)' : 'bu ' + (step === 'week' ? 'haftaya' : 'aya') + ' in'}</small>`;
}

function paintLaneLabels() {  // düğümlerin üstünde kalsın: en son çizilir
  const C = S.colors, G = laneGeo(), m = S.W < 600;
  ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
  ctx.font = `500 11px ${C.font}`;
  LANES.forEach((L, i) => {
    const y = G.top + i * (G.h + G.gap) + G.h / 2, w = ctx.measureText(L.ad).width;
    ctx.fillStyle = C.bg; ctx.globalAlpha = 0.85; ctx.fillRect(4, y - G.h / 2, w + 8, G.h); ctx.globalAlpha = 1;
    ctx.fillStyle = C.muted; ctx.fillText(L.ad, 8, y + 0.5);
  });
  S.izLab = [];
  ctx.font = `600 11px ${C.font}`;
  S.pins.forEach((p, i) => {   // ad: tıkla → ayrıntı paneli · × → izi kaldır
    const y = G.izTop + i * (G.h + G.gap) + G.h / 2, k = kisaAd(p.ad), ad = k.length > 24 ? k.slice(0, 23) + '…' : k;
    const w = ctx.measureText(ad).width, xa = 8 + w + 6, xb = xa + ctx.measureText('×').width + 8;
    ctx.fillStyle = C.bg; ctx.globalAlpha = 0.9; ctx.fillRect(4, y - G.h / 2, xb - 4, G.h); ctx.globalAlpha = 1;
    ctx.fillStyle = C.text; ctx.fillText(ad, 8, y + 0.5);
    ctx.fillStyle = C.muted; ctx.fillText('×', xa + 2, y + 0.5);
    S.izLab.push({ x0: xa - 2, x1: xb + 4 });
  });
}

// ------------------------------------------------------------------ iz (iğnelenen şerit)
const izKey = p => p.tur + ':' + p.id;
// adı olmayan e-posta kişisi: ilk katmanda yalnız '@' öncesi (tam adres ipucunda/panelde)
const kisaAd = s => /^[^\s@]+@[^\s@]+$/.test(s || '') ? s.split('@')[0] : s;
// kişi izi kalıcı uid taşır (URL'de ?iz=kisi:k…); nid = ekrandaki düğüm (p:<cid>, geçici)
const nodePin = n => n.type === 'person' ? { tur: 'kisi', id: n.uid || n.id.slice(2), nid: n.id, ad: n.label }
  : { tur: 'grup', id: n.id.slice(2), ad: n.label };
function izGuncel() {
  S.pinIds = new Set(S.pins.map(p => p.nid || (p.tur === 'kisi' ? 'p:' : 'g:') + p.id));
  const q = S.pins.map(izKey).join(',');
  try { history.replaceState(null, '', location.pathname + (q ? '?iz=' + q : '') + location.hash); } catch (e) { /* yok say */ }
}
function togglePin(p) {
  const k = S.pins.findIndex(x => izKey(x) === izKey(p));
  if (k >= 0) { S.izVeri.delete(izKey(S.pins[k])); S.pins.splice(k, 1); }
  else {
    S.pins.unshift({ tur: p.tur, id: String(p.id), nid: p.nid, ad: p.ad || '…' });
    if (S.pins.length > 3) S.izVeri.delete(izKey(S.pins.pop()));
  }
  izGuncel(); showTip(null); scheduleFetch(); sim.alpha(Math.max(sim.alpha(), 0.2)).restart(); draw();
}
function hitIz(x, y) {  // iz şeridi: ad/× etiketi ya da imlecin altındaki kova (saat düzeyinde mesaj bloğu)
  const G = laneGeo(), np = S.pins.length;
  if (!np || y < G.izTop - 3 || y >= G.top - 1) return null;
  const i = Math.min(np - 1, Math.max(0, Math.floor((y - G.izTop) / (G.h + G.gap)))), p = S.pins[i], lab = S.izLab[i];
  if (lab && x <= lab.x1) return { p, lab: x >= lab.x0 ? 'x' : 'ad' };
  const t = tOf(x);
  if (saatModu() && S.saat) {
    const tol = 4 / S.W * (S.t1 - S.t0);
    return { p, hour: true, e: S.saat.find(e => e.s === 'mesaj' && e.kim === p.ad && t >= e.a - tol && t <= e.b + tol) || null };
  }
  const r = S.izVeri.get(izKey(p));
  return { p, step: r?.step, b: r?.buckets.find(b => Date.parse(b.d + 'T00:00:00Z') <= t && t < bucketEnd(b.d, r.step)) || null };
}
function izTip(h) {
  const bas = `<b>${esc(h.p.ad)}</b>`;
  if (h.lab) return bas + `<br><small>${h.lab === 'x' ? 'tıkla: izi kaldır' : 'tıkla: ayrıntı · ×: izi kaldır'}</small>`;
  if (h.hour) return bas + (h.e ? `${fmtT(h.e.a)}–${fmtT(h.e.b)} · ${h.e.n} mesaj` : '<span class="muted">bu saatte mesaj yok</span>') +
    '<br><small>saat düzeyinde yalnız mesajlar</small>';
  if (!h.b) return bas + '<span class="muted">kayıt yok</span>';
  const b = h.b, son = toD(bucketEnd(b.d, h.step) - DAY);
  const sat = [b.mesaj && `${fmtN(b.mesaj)} mesaj`, b.foto && `${fmtN(b.foto)} foto`, b.diger && `${fmtN(b.diger)} diğer`].filter(Boolean);
  return bas + `${fmtD(b.d)}${h.step === 'day' ? '' : ' – ' + fmtD(son)}<br>${sat.join(' · ')}`;
}
function izAyrinti(p) {
  if (p.tur === 'kisi') return openPerson(p.nid ? +p.nid.slice(2) : +p.id);
  const n = S.nodes.get('g:' + p.id);
  if (n) return openChat(n);
  openPanel(`<div class="kind">WhatsApp grubu</div><h2>${esc(p.ad)}</h2><div class="empty">Bu aralıkta görünmüyor.</div>`);
}

function paint() {
  const { W, H } = S, ay = axisY(), C = S.colors;
  if (!S.meta || !W || !H) return;  // ölçü/veri yokken çizme (soğuk açılışta dev bulanık etiket olmasın)
  ctx.setTransform(S.dpr, 0, 0, S.dpr, 0, 0);
  ctx.fillStyle = C.bg; ctx.fillRect(0, 0, W, H);

  paintBands();
  paintLanes();

  // eksen + işaretler
  ctx.strokeStyle = C.line2; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(0, ay); ctx.lineTo(W, ay); ctx.stroke();
  ctx.font = `12px ${C.font}`; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
  // etiketler çakışmasın (dar ekranda ay adları): önce büyük işaretler yer ayırır, küçükler yer varsa yazılır
  const tks = ticks().map(tk => ({ ...tk, x: xOf(tk.t) })).filter(tk => tk.x >= -40 && tk.x <= W + 40), yer = [];
  for (const tk of tks) {
    ctx.strokeStyle = tk.major ? C.line2 : C.line; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(tk.x + .5, ay - (tk.major ? 7 : 4)); ctx.lineTo(tk.x + .5, ay + (tk.major ? 7 : 4)); ctx.stroke();
  }
  for (const tk of [...tks.filter(t => t.major), ...tks.filter(t => !t.major)]) {
    const w = ctx.measureText(tk.label).width, a = tk.x - w / 2 - 6, b = tk.x + w / 2 + 6;
    if (yer.some(([p, q]) => a < q && b > p)) continue;
    yer.push([a, b]);
    ctx.fillStyle = tk.major ? C.text : C.muted;
    ctx.fillText(tk.label, tk.x, laneGeo().tickY);
  }

  // şimdi: ince vurgu çizgisi
  const xn = xOf(nowL());
  if (xn >= 0 && xn <= W) {
    ctx.strokeStyle = C.accentA; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(Math.round(xn) + .5, 0); ctx.lineTo(Math.round(xn) + .5, H); ctx.stroke();
    ctx.fillStyle = C.accent; ctx.textAlign = 'left'; ctx.font = `500 12px ${C.font}`;
    ctx.fillText('şimdi', xn + 5, ay - 18);   // eksenin üstü: altta şeritler var
  }

  const focus = S.hover || S.selected;
  const near = focus ? (S.adj?.get(focus.id) || new Set()) : null;
  const zin = saatModu() && (S.zincir || S.zincirSabit);
  const zinAd = zin ? new Set(zin.list.concat(zin.kok).map(e => e.kim || e.ad).filter(Boolean)) : null;
  const lit = d => zinAd ? zinAd.has(d.label) : !focus || d === focus || near.has(d.id);

  // seçili/üzerindeki düğümün zamanı: çizgiye ince sap
  if (focus) {
    for (const d of [focus, ...[...near].map(id => S.nodes.get(id)).filter(Boolean)]) {
      ctx.strokeStyle = C[d.type + 'A']; ctx.lineWidth = 1; ctx.setLineDash([2, 3]);
      ctx.beginPath(); ctx.moveTo(d.x, d.y); ctx.lineTo(xOf(d.tt), ay); ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  // bağlar
  // her ölçekte yalnız üzerindeki/seçili düğümün ve iğnelenen düğümlerin bağları (yoksa yumak okunmayı bozar)
  for (const l of S.links) {
    const a = l.source, b = l.target;
    if (typeof a !== 'object') continue;
    const on = focus && (a === focus || b === focus), pin = S.pinIds.has(a.id) || S.pinIds.has(b.id);
    if (!on && !pin) continue;
    ctx.strokeStyle = on ? C.linkOn : C.link; ctx.lineWidth = on ? 1.4 : 1;
    ctx.globalAlpha = focus && !on ? 0.35 : 1;
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
  }
  ctx.globalAlpha = 1;

  // düğümler
  for (const d of S.nodes.values()) {
    const on = lit(d), r = zinAd && !on ? Math.max(2.5, d.r * 0.4) : d.r;   // zincir açıkken soluk düğüm küçülür
    ctx.globalAlpha = on ? 1 : zinAd ? 0.12 : 0.28;
    const col = C[d.type];
    if (d.type === 'calendar') {
      const s = r * 1.6;
      ctx.fillStyle = col; roundRect(d.x - s / 2, d.y - s / 2, s, s, 3); ctx.fill();
    } else if (d.type === 'photos') {
      const img = r >= 9 ? thumb(d.media) : null;
      ctx.save(); ctx.beginPath(); ctx.arc(d.x, d.y, r, 0, Math.PI * 2);
      if (img) { ctx.clip(); const s = r * 2; ctx.drawImage(img, d.x - r, d.y - r, s, s); }
      else { ctx.fillStyle = col; ctx.fill(); }
      ctx.restore();
      ctx.strokeStyle = col; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(d.x, d.y, r, 0, Math.PI * 2); ctx.stroke();
    } else if (d.type === 'note') {
      ctx.fillStyle = col; ctx.beginPath();
      ctx.moveTo(d.x, d.y - r * 1.3); ctx.lineTo(d.x + r * 1.1, d.y); ctx.lineTo(d.x, d.y + r * 1.3); ctx.lineTo(d.x - r * 1.1, d.y);
      ctx.closePath(); ctx.fill();
    } else {
      ctx.fillStyle = col; ctx.beginPath(); ctx.arc(d.x, d.y, r, 0, Math.PI * 2); ctx.fill();
      if (d.type === 'chat') { ctx.fillStyle = C.bg; ctx.beginPath(); ctx.arc(d.x, d.y, r * 0.45, 0, Math.PI * 2); ctx.fill(); }
    }
    if (d === S.selected || S.pinIds.has(d.id)) {
      ctx.strokeStyle = C.text; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(d.x, d.y, r + 4, 0, Math.PI * 2); ctx.stroke();
    }
  }
  ctx.globalAlpha = 1;

  // etiketler: önce odak ve komşular, sonra büyükten küçüğe; çakışan etiket çizilmez
  ctx.textAlign = 'center'; ctx.textBaseline = 'top'; ctx.lineJoin = 'round';
  const spanDays = (S.t1 - S.t0) / DAY;
  const prio = d => d === focus ? 1e9 : (near && near.has(d.id)) ? 1e8 + d.r :
    focus ? -1 : d.type === 'person' ? 100 + d.r : d.type === 'chat' ? 90 + d.r :
    d.type === 'calendar' ? (spanDays < 60 || d.r >= 9 ? 50 + d.r : -1) :
    d.type === 'photos' ? (spanDays < 40 ? 20 + d.r : -1) : d.type === 'note' && spanDays < 25 ? 10 : -1;
  const cand = [...S.nodes.values()].filter(d => !zinAd || lit(d)).map(d => [prio(d), d]).filter(x => x[0] >= 0).sort((a, b) => b[0] - a[0]);
  const boxes = [];
  for (const [, d] of cand) {
    ctx.font = `${d.type === 'person' ? 600 : 400} 12px ${C.font}`;
    const ad = kisaAd(d.label), label = ad.length > 28 ? ad.slice(0, 27) + '…' : ad;
    const y = d.y + d.r * (d.type === 'note' ? 1.3 : d.type === 'calendar' ? 0.8 : 1) + 4;
    const w = ctx.measureText(label).width + 6, box = [d.x - w / 2, y, d.x + w / 2, y + 14];
    if (d !== focus && boxes.some(o => box[0] < o[2] && box[2] > o[0] && box[1] < o[3] && box[3] > o[1])) continue;
    boxes.push(box);
    ctx.strokeStyle = C.bg; ctx.lineWidth = 4; ctx.strokeText(label, d.x, y);
    ctx.fillStyle = lit(d) ? C.text : C.muted; ctx.fillText(label, d.x, y);
  }
  paintLaneLabels();
  paintOverview();
}

function roundRect(x, y, w, h, r) {
  ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}

function resize() {
  const r = cv.getBoundingClientRect();
  S.dpr = window.devicePixelRatio || 1;
  const oldW = S.W || r.width;
  S.W = r.width; S.H = r.height;
  cv.width = Math.round(r.width * S.dpr); cv.height = Math.round(r.height * S.dpr);
  for (const d of S.nodes.values()) d.x *= S.W / oldW;
  sim.force('charge').strength(sim.force('charge').strength());  // genişliğe göre yeniden hesapla
  sim.alpha(Math.max(sim.alpha(), 0.3)).restart();
  draw();
}

function loadColors() {  // canvas renkleri tokens.css değişkenlerinden okunur
  const C = S.colors;
  C.bg2 = css('--bg-2'); C.text2 = css('--text-2'); hatch = null;
  for (const L of LANES) C['lane_' + L.k] = css(L.color);
  for (const [k, v] of Object.entries(YER)) C['yer_' + k] = css(v);
  for (const k of ['bg', 'line', 'text', 'muted']) C[k] = css('--' + k);
  C.line2 = css('--line-2'); C.accent = css('--accent'); C.accentA = alpha(C.accent, 0.45);
  C.bg3 = css('--bg-3'); C.mutedA = alpha(C.muted, 0.4); C.accentSoft = css('--accent-soft'); C.accentInk = css('--accent-ink');
  C.font = css('--font') || 'system-ui, sans-serif';
  for (const [k, t] of Object.entries(TYPES)) { C[k] = css(t.color); C[k + 'A'] = alpha(C[k], 0.5); }
  C.link = alpha(C.muted, 0.2); C.linkOn = alpha(C.text, 0.6);
}
const probe = document.createElement('canvas').getContext('2d');
function alpha(color, a) {  // herhangi bir CSS rengini saydamlıklı rgba'ya çevir (tarayıcı ayrıştırır)
  probe.fillStyle = 'black'; probe.fillStyle = color;
  const s = probe.fillStyle;
  if (s[0] === '#') { const n = parseInt(s.slice(1), 16); return `rgba(${n >> 16 & 255},${n >> 8 & 255},${n & 255},${a})`; }
  const m = s.match(/[\d.]+/g) || [0, 0, 0];
  return `rgba(${m[0]},${m[1]},${m[2]},${a * (m[3] ?? 1)})`;
}

// ------------------------------------------------------------------ etkileşim
function hit(x, y) {
  let best = null, bd = Infinity;
  for (const d of S.nodes.values()) {
    const dd = Math.hypot(d.x - x, d.y - y);
    if (dd < d.r + 5 && dd < bd) { best = d; bd = dd; }
  }
  return best;
}

const ptrs = new Map();
let drag = null, pinch = null;
cv.addEventListener('pointerdown', e => {
  cv.setPointerCapture(e.pointerId);
  ptrs.set(e.pointerId, { x: e.offsetX, y: e.offsetY });
  if (ptrs.size === 2) {
    const [a, b] = [...ptrs.values()];
    pinch = { dist: Math.hypot(a.x - b.x, a.y - b.y), t0: S.t0, t1: S.t1, cx: (a.x + b.x) / 2 };
    drag = null; return;
  }
  if (onOverview(e.offsetX, e.offsetY)) {   // kapsam şeridi: pencereyi oraya taşı, sürükledikçe izlesin
    drag = { ov: true, moved: true }; ovGit(e.offsetX); cv.classList.add('dragging'); return;
  }
  const n = hit(e.offsetX, e.offsetY);
  drag = { node: n, x: e.offsetX, y: e.offsetY, t0: S.t0, t1: S.t1, moved: false };
  if (n) { n.fx = n.x; n.fy = n.y; sim.alphaTarget(0.25).restart(); }
  cv.classList.add('dragging');
});
cv.addEventListener('pointermove', e => {
  if (ptrs.has(e.pointerId)) ptrs.set(e.pointerId, { x: e.offsetX, y: e.offsetY });
  if (pinch && ptrs.size === 2) {
    const [a, b] = [...ptrs.values()];
    const f = pinch.dist / Math.max(20, Math.hypot(a.x - b.x, a.y - b.y));
    const tc = pinch.t0 + pinch.cx / S.W * (pinch.t1 - pinch.t0);
    setView(tc - (tc - pinch.t0) * f, tc + (pinch.t1 - tc) * f);
    return;
  }
  if (drag?.ov) return ovGit(e.offsetX);
  if (drag) {
    const dx = e.offsetX - drag.x, dy = e.offsetY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    if (drag.node) { drag.node.fx = e.offsetX; drag.node.fy = e.offsetY; draw(); }
    else if (drag.moved) {
      const dt = dx / S.W * (drag.t1 - drag.t0);
      setView(drag.t0 - dt, drag.t1 - dt);
    }
    return;
  }
  const band = hitBand(e.offsetX, e.offsetY), ov = !band && onOverview(e.offsetX, e.offsetY);
  if (band !== S.hoverBand) { S.hoverBand = band; draw(); }
  if (band || ov) {
    if (S.hover || S.hoverLane) { S.hover = null; S.hoverLane = null; draw(); }
    cv.classList.add('hover');
    return tipHtml(band ? `<b>${esc(band.ad)}</b>${fmtD(band.a)} – ${fmtD(band.b)}<br><small>tıkla: bu döneme in</small>`
      : '<b>Kapsam</b>ilk kayıttan bugüne<br><small>tıkla ya da sürükle: pencere oraya kayar</small>', e.offsetX, e.offsetY);
  }
  const iz = hitIz(e.offsetX, e.offsetY);
  if (iz) {
    if (S.hover || S.hoverLane || S.zincir) { S.hover = null; S.hoverLane = null; S.zincir = null; draw(); }
    cv.classList.toggle('hover', !!iz.lab); tipHtml(izTip(iz), e.offsetX, e.offsetY);
    return;
  }
  const n = hit(e.offsetX, e.offsetY), lane = n ? null : hitLane(e.offsetX, e.offsetY);
  if (lane?.hour) {   // saat düzeyi: bloğun zinciri
    const z = lane.e ? (S.zincirSabit && S.zincirSabit.kok === lane.e ? S.zincirSabit : zincirOf(lane.e)) : null;
    if (z?.kok !== S.zincir?.kok || S.hover) { S.zincir = z; S.hover = null; S.hoverLane = null; cv.classList.remove('hover'); draw(); }
    if (z) tipZincir(z); else if (S.zincirSabit) tipZincir(S.zincirSabit); else showTip(null);
    return;
  }
  if (S.zincir) { S.zincir = null; draw(); }
  if (n !== S.hover || lane?.d !== S.hoverLane?.d) { S.hover = n; S.hoverLane = lane; cv.classList.toggle('hover', !!n); draw(); }
  if (lane) tipHtml(laneTip(lane), e.offsetX, e.offsetY);
  else if (!n && S.zincirSabit && saatModu()) tipZincir(S.zincirSabit);
  else showTip(n, e.offsetX, e.offsetY);
});
const endPtr = e => {
  ptrs.delete(e.pointerId);
  if (ptrs.size < 2) pinch = null;
  cv.classList.remove('dragging');
  if (!drag) return;
  const d = drag; drag = null;
  if (d.node) { d.node.fx = d.node.fy = null; sim.alphaTarget(0); }
  if (!d.moved && e.type === 'pointerup') {
    const band = d.node ? null : hitBand(e.offsetX, e.offsetY);
    if (band) { S.hoverBand = null; showTip(null); return donemGit(band); }
    const iz = d.node ? null : hitIz(e.offsetX, e.offsetY);
    const lane = d.node || iz ? null : hitLane(e.offsetX, e.offsetY);   // dokunmatikte hover yok: dokununca gün kartı
    if (iz?.lab === 'x') togglePin(iz.p);
    else if (iz?.lab) izAyrinti(iz.p);
    else if (iz) tipHtml(izTip(iz), e.offsetX, e.offsetY);
    else if (d.node && (d.node.type === 'person' || d.node.type === 'chat')) {   // panel değil: iz şeridi iğnelenir
      togglePin(nodePin(d.node));
      if (S.pinIds.has(d.node.id)) tipHtml(`<b>${esc(d.node.label)}</b><br><small>çizgide izleniyor · şerit adına tıkla: ayrıntı</small>`, e.offsetX, e.offsetY);
    }
    else if (d.node) select(d.node);
    else if (lane?.hour && lane.e) {   // blok: zinciri sabitle (aynı bloğa yine dokununca bırak)
      S.zincirSabit = S.zincirSabit && S.zincirSabit.kok === lane.e ? null : zincirOf(lane.e);
      S.zincir = S.zincirSabit; if (S.zincirSabit) tipZincir(S.zincirSabit); else showTip(null); draw();
    } else if (lane && !lane.hour) { S.hoverLane = lane; tipHtml(laneTip(lane), e.offsetX, e.offsetY); draw(); }
    else { S.selected = null; S.hoverLane = null; S.zincir = S.zincirSabit = null; showTip(null); closePanel(); draw(); }
  }
};
cv.addEventListener('pointerup', endPtr);
cv.addEventListener('pointercancel', endPtr);
cv.addEventListener('pointerleave', e => { if (!drag && e.pointerType !== 'touch') {   // dokunuş bitince de leave gelir: kart kalsın
  S.hover = null; S.hoverLane = null; S.zincir = null; S.hoverBand = null; showTip(null); draw(); } });
cv.addEventListener('wheel', e => {
  e.preventDefault();
  if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {  // yatay kaydırma
    const dt = (e.deltaX || e.deltaY) / S.W * (S.t1 - S.t0);
    return setView(S.t0 + dt, S.t1 + dt);
  }
  const f = Math.exp(e.deltaY * (e.deltaMode ? 0.05 : 0.0015));
  const tc = tOf(e.offsetX);
  setView(tc - (tc - S.t0) * f, tc + (S.t1 - tc) * f);
}, { passive: false });
cv.addEventListener('dblclick', e => {
  if (hitBand(e.offsetX, e.offsetY) || onOverview(e.offsetX, e.offsetY)) return;
  const n = hit(e.offsetX, e.offsetY);
  if (n && n.type === 'photos') return zoomTo(n.from, n.to, 2);
  if (n && n.t0) return zoomTo(n.t0, n.t1, 10);
  const iz = n ? null : hitIz(e.offsetX, e.offsetY);
  if (iz?.lab) return;
  const lane = n ? null : iz?.b ? { d: iz.b.d } : iz ? null : hitLane(e.offsetX, e.offsetY);
  if (lane && !lane.hour && S.lanes.step !== 'day') return zoomTo(lane.d, toD(bucketEnd(lane.d, S.lanes.step) - DAY), 1);
  if (lane && !lane.hour) { const a = Date.parse(lane.d + 'T00:00:00Z'); return setView(a + 6 * 36e5, a + 24 * 36e5); }  // güne in: 06–24
  const tc = tOf(e.offsetX), span = (S.t1 - S.t0) / 3;
  setView(tc - span / 2, tc + span / 2);
});
window.addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT' || $('#tl').hidden) return;
  const span = S.t1 - S.t0;
  if (e.key === 'ArrowLeft') setView(S.t0 - span * 0.15, S.t1 - span * 0.15);
  else if (e.key === 'ArrowRight') setView(S.t0 + span * 0.15, S.t1 + span * 0.15);
  else if (e.key === '+' || e.key === '=') setView(S.t0 + span * 0.2, S.t1 - span * 0.2);
  else if (e.key === '-') setView(S.t0 - span * 0.25, S.t1 + span * 0.25);
  else if (e.key === 'Escape') { closePanel(); $('#lightbox').hidden = true; if (S.zincirSabit) { S.zincirSabit = S.zincir = null; showTip(null); draw(); } }
});

function zoomTo(d0, d1, padDays = 0) {
  setView(toT(d0) - padDays * DAY - DAY / 2, toT(d1) + padDays * DAY + DAY / 2);
}

const tip = $('#tip');
function showTip(d, x, y) {
  if (!d) { tip.hidden = true; return; }
  let sub = '';
  if (d.type === 'person') sub = `${totalsText(d.counts)}<br><small>${fmtD(d.t0)} – ${fmtD(d.t1)}</small>`;
  else if (d.type === 'calendar') sub = `${fmtD(d.t)}${d.allday ? ' · tüm gün' : ''}${d.photos ? ` · ${d.photos} foto` : ''}`;
  else if (d.type === 'photos') sub = d.from === d.to ? fmtD(d.from) : `${fmtD(d.from)} – ${fmtD(d.to)}`;
  else if (d.type === 'chat') sub = `${fmtN(d.n)} mesaj (bu aralıkta)`;
  else if (d.type === 'note') sub = fmtD(d.t);
  tipHtml(`<b>${esc(d.label)}</b><span class="muted">${TYPES[d.type].label}</span> · ${sub}`, x, y);
}
function tipHtml(html, x, y) {
  tip.innerHTML = html;
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.min(x + 14, S.W - r.width - 8) + 'px';
  tip.style.top = Math.max(8, y - r.height - 10) + 'px';
}

// ------------------------------------------------------------------ panel
const panel = $('#panel'), pbody = $('#pbody');
function closePanel() { panel.hidden = true; pbody.innerHTML = ''; }
$('#pclose').onclick = () => { S.selected = null; closePanel(); draw(); };
function openPanel(html) { pbody.innerHTML = html; panel.hidden = false; panel.scrollTop = 0; }

function select(d) {
  S.selected = d; draw();
  const id = d.id.split(':')[1];
  if (d.type === 'person') openPerson(+id);
  else if (d.type === 'calendar' || d.type === 'note') openEvent(+id, d.type);
  else if (d.type === 'photos') openPhotos(d);
  else if (d.type === 'chat') openChat(d);
}

function photoGrid(photos) {
  if (!photos.length) return '<div class="empty">Foto yok.</div>';
  return `<div class="grid">${photos.map(p => `<button data-photo="${p.id}" title="${esc(fmtD(p.d))}">` +
    `<img loading="lazy" src="/api/thumb/${p.id}?s=240" alt=""><span class="d">${esc(p.d.slice(2))}</span></button>`).join('')}</div>`;
}

async function openPerson(cid) {
  openPanel('<div class="empty">Yükleniyor…</div>');
  const p = await api(`/api/person/${cid}`);
  const w = p.weeks;
  openPanel(`
    <div class="kind">Kişi</div>
    <h2>${esc(p.name)}</h2>
    <div class="muted">${totalsText(p.totals) || 'kayıt yok'}</div>
    ${w.length ? `<div class="row"><span class="muted grow">${fmtD(w[0].d)} – ${fmtD(w[w.length - 1].d)}</span>
      <button class="link" data-act="show">Zaman çizgisinde göster</button></div>` : ''}
    <h3>Zaman içinde (haftalık)</h3><canvas class="spark" id="spark"></canvas>
    <div class="muted"><small>üst: mesaj · alt: foto · tıkla: o haftaya git</small></div>
    <h3>Kaynaklar (${p.aliases.length})</h3>
    ${p.aliases.map(a => `<div class="row"><span class="src">${esc(SRC[a.kind] || a.kind)}</span>
      <span class="grow">${esc(a.name)}</span><small>${esc(a.shown)}</small></div>`).join('')}
    <h3>Bağlar</h3>
    ${p.edges.length ? p.edges.map(edgeHtml).join('') : '<div class="empty">Tek kaynak; bağ yok.</div>'}
    ${p.candidates.length ? `<h3>Olası eşleşmeler (${p.candidates.length})</h3>${p.candidates.map(c => candMini(c, cid)).join('')}` : ''}
    <h3>Elle bağla</h3>
    <div class="linkbox"><input id="linkq" placeholder="Aynı kişi olan kaydı ara…" autocomplete="off"><div id="linkr" class="dropdown" hidden></div></div>
    <h3>Fotoğraflar (${p.photos.length}${p.photos.length >= 240 ? '+' : ''})</h3>${photoGrid(p.photos)}
    <h3>Ortak etkinlikler ve notlar</h3>
    <div class="list">${p.events.length ? p.events.map(e => `<button class="item" data-event="${e.id}" data-kind="${e.kind}" data-d="${e.d}">
      <span class="d">${esc(e.d)}</span><span>${esc(e.title || '(adsız)')}</span></button>`).join('') : '<div class="empty">Yok.</div>'}</div>
    ${p.groups.length ? `<h3>Ortak gruplar</h3>${p.groups.map(g => `<div class="row"><span class="grow">${esc(g.name)}</span><small>${fmtN(g.n)} mesaj</small></div>`).join('')}` : ''}
  `);
  $('.kind', pbody).style.color = S.colors.person;
  drawSpark($('#spark'), w);
  pbody.querySelector('[data-act=show]')?.addEventListener('click', () => {
    zoomTo(w[0].d, w[w.length - 1].d, 14);
  });
  wirePanel(cid);
  const lq = $('#linkq'), lr = $('#linkr');
  lq.addEventListener('input', debounce(async () => {
    const q = lq.value.trim();
    if (q.length < 2) { lr.hidden = true; return; }
    const res = (await api(`/api/search?q=${encodeURIComponent(q)}`)).filter(r => r.id !== cid);
    lr.innerHTML = res.length ? res.map(r => `<button data-link="${r.id}"><span>${esc(r.name)}</span><small>${fmtN(r.total)} kayıt</small></button>`).join('')
      : '<div class="empty">&nbsp;Bulunamadı</div>';
    lr.hidden = false;
  }, 150));
  lr.addEventListener('click', async e => {
    const b = e.target.closest('[data-link]');
    if (!b) return;
    if (!confirm(`"${p.name}" ile "${b.querySelector('span').textContent}" aynı kişi olarak bağlansın mı? (Geri alınabilir.)`)) return;
    await post('/api/link', { a: cid, b: +b.dataset.link });
    await afterDecision(cid);
  });
}

function edgeHtml(e) {
  const auto = e.via === 'auto';
  return `<div class="edge"><div><span class="src">${esc(SRC[e.a.kind] || e.a.kind)}</span> ${esc(e.a.name)}
    ↔ <span class="src">${esc(SRC[e.b.kind] || e.b.kind)}</span> ${esc(e.b.name)}</div>
    <div class="how"><span class="${auto ? 'via-auto' : 'via-tuna'}">${auto ? 'otomatik' : 'Tuna onayı'}</span>
    <span>${esc(e.method_label)}${e.method !== 'manual' ? ` · %${Math.round(e.confidence * 100)}` : ''}</span>
    ${auto ? `<button class="bad" data-split='${esc(JSON.stringify({ a: e.a, b: e.b }))}'>Ayır</button>`
      : `<button data-undo="${e.decision_id}">Geri al</button>`}</div></div>`;
}

function candMini(c, cid) {
  const other = c.a.person === cid ? c.b : c.a;
  return `<div class="edge"><div><span class="src">${esc(SRC[other.kind] || other.kind)}</span> ${esc(other.name)}
    <small>· ${totalsText(other.totals) || '—'}</small></div>
    <div class="how"><span>${esc(c.method_label)} · %${Math.round(c.confidence * 100)}</span>
    <button class="ok" data-decide="same" data-pair='${esc(JSON.stringify({ a: c.a, b: c.b }))}'>Aynı kişi</button>
    <button class="bad" data-decide="different" data-pair='${esc(JSON.stringify({ a: c.a, b: c.b }))}'>Farklı</button></div></div>`;
}

function wirePanel(cid) {
  pbody.onclick = async e => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.photo) return openLightbox(t.dataset.photo);
    if (t.dataset.event) { zoomTo(t.dataset.d, t.dataset.d, 10); return openEvent(+t.dataset.event, t.dataset.kind); }
    if (t.dataset.person) { S.selected = S.nodes.get('p:' + t.dataset.person) || null; draw(); return openPerson(+t.dataset.person); }
    if (t.dataset.undo) { await post(`/api/decision/${t.dataset.undo}/undo`, {}); return afterDecision(cid); }
    if (t.dataset.split) {
      const p = JSON.parse(t.dataset.split);
      if (!confirm(`${p.a.name} ↔ ${p.b.name} bağı ayrılsın mı? ("Farklı kişi" kararı yazılır, geri alınabilir.)`)) return;
      await post('/api/decision', { a: p.a, b: p.b, verdict: 'different' }); return afterDecision(cid);
    }
    if (t.dataset.decide) {
      const p = JSON.parse(t.dataset.pair);
      await post('/api/decision', { a: p.a, b: p.b, verdict: t.dataset.decide }); return afterDecision(cid);
    }
  };
}

async function afterDecision(cid) {
  await refreshMeta();
  fetchWindow();
  if (!$('#mx').hidden) loadMatches();
  if (cid != null) {
    // kişi kimliği birleşmeyle değişebilir: aynı adı taşıyan grubu bul
    try { await openPerson(cid); } catch (e) { closePanel(); }
  }
}

function drawSpark(c, weeks) {
  const r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  c.width = r.width * dpr; c.height = r.height * dpr;
  const g = c.getContext('2d'); g.scale(dpr, dpr);
  if (!weeks.length) return;
  const t0 = Math.min(toT(S.meta.first), toT(weeks[0].d));
  const t1 = Math.max(toT(weeks[weeks.length - 1].d) + 7 * DAY, nowL());
  const X = t => (t - t0) / (t1 - t0) * r.width, mid = r.height * 0.55;
  let mw = 1, mp = 1;
  for (const w of weeks) { mw = Math.max(mw, w.whatsapp || 0); mp = Math.max(mp, w.photo || 0); }
  g.fillStyle = alpha(S.colors.muted, 0.12);
  g.fillRect(X(S.t0), 0, Math.max(2, X(S.t1) - X(S.t0)), r.height);
  const bw = Math.max(1, X(t0 + 7 * DAY) - X(t0));
  for (const w of weeks) {
    const x = X(toT(w.d));
    if (w.whatsapp) { g.fillStyle = S.colors.accent; const h = (w.whatsapp / mw) * (mid - 4); g.fillRect(x, mid - 1 - h, bw, h); }
    if (w.photo) { g.fillStyle = S.colors.photos; const h = (w.photo / mp) * (r.height - mid - 4); g.fillRect(x, mid + 1, bw, h); }
  }
  g.fillStyle = S.colors.line2; g.fillRect(0, mid - .5, r.width, 1);
  c.onclick = e => {
    const t = t0 + e.offsetX / r.width * (t1 - t0);
    zoomTo(toD(t - 3 * DAY), toD(t + 3 * DAY), 10);
  };
}

async function openEvent(id, kind) {
  openPanel('<div class="empty">Yükleniyor…</div>');
  const e = await api(`/api/event/${id}`);
  const time = e.time_quality === 'day' ? 'tüm gün' :
    new Date(e.start_utc).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' }) +
    (e.end_utc ? '–' + new Date(e.end_utc).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' }) : '');
  openPanel(`<div class="kind">${kind === 'note' ? 'Not' : 'Takvim'}</div><h2>${esc(e.title || '(adsız)')}</h2>
    <div class="muted">${fmtD(e.local_date)} · ${esc(time)}</div>
    ${e.body ? `<h3>İçerik</h3><div>${esc(e.body).replace(/\n/g, '<br>')}</div>` : ''}
    <h3>Kişiler</h3>${e.people.length ? `<div class="people">${e.people.map(p => `<button data-person="${p.id}">${esc(p.name)}</button>`).join('')}</div>` : '<div class="empty">Yok.</div>'}
    ${kind === 'note' ? '' : `<h3>Bu sırada çekilen fotolar (${e.photos.length})</h3>${photoGrid(e.photos)}`}`);
  $('.kind', pbody).style.color = S.colors[kind === 'note' ? 'note' : 'calendar'];
  wirePanel(null);
}

async function openPhotos(d) {
  openPanel('<div class="empty">Yükleniyor…</div>');
  const ph = await api(`/api/photos?from=${d.from}&to=${d.to}`);
  const ppl = [...(S.adj.get(d.id) || [])].map(id => S.nodes.get(id)).filter(n => n && n.type === 'person');
  openPanel(`<div class="kind">Fotoğraflar</div><h2>${d.n} foto</h2>
    <div class="row"><span class="muted grow">${d.from === d.to ? fmtD(d.from) : `${fmtD(d.from)} – ${fmtD(d.to)}`}</span>
    <button class="link" data-zoom="1">Bu aralığa in</button></div>
    ${ppl.length ? `<h3>Fotolarda</h3><div class="people">${ppl.map(p => `<button data-person="${p.id.slice(2)}">${esc(p.label)}</button>`).join('')}</div>` : ''}
    <h3>Fotolar${ph.length >= 300 ? ' (ilk 300)' : ''}</h3>${photoGrid(ph)}`);
  $('.kind', pbody).style.color = S.colors.photos;
  wirePanel(null);
  pbody.querySelector('[data-zoom]').addEventListener('click', () => zoomTo(d.from, d.to, 1));
}

function openChat(d) {
  const ppl = [...(S.adj.get(d.id) || [])].map(id => S.nodes.get(id)).filter(Boolean);
  openPanel(`<div class="kind">WhatsApp grubu</div><h2>${esc(d.label)}</h2>
    <div class="muted">${fmtN(d.n)} mesaj (görünen aralıkta)</div>
    <h3>Bu aralıkta görünen üyeler</h3>
    ${ppl.length ? `<div class="people">${ppl.map(p => `<button data-person="${p.id.slice(2)}">${esc(p.label)}</button>`).join('')}</div>` : '<div class="empty">Yok.</div>'}`);
  $('.kind', pbody).style.color = S.colors.chat;
  wirePanel(null);
}

function openLightbox(mid) {
  const lb = $('#lightbox');
  $('img', lb).src = `/api/thumb/${mid}?s=720`;
  lb.hidden = false;
}
$('#lightbox').onclick = () => { $('#lightbox').hidden = true; };

// ------------------------------------------------------------------ eşleşmeler sekmesi
let mxStatus = 'kuyruk', kTur = 'hepsi';
const MX_SEG = [['kuyruk', 'Kuyruk'], ['pending', 'Bekleyen'], ['auto', 'Otomatik'], ['same', 'Onaylanan'], ['different', 'Reddedilen'], ['all', 'Hepsi']];
const ST_LABEL = { pending: 'bekliyor', auto: 'otomatik', same: 'aynı (Tuna)', different: 'farklı (Tuna)', blocked: 'engellendi' };

async function loadMatches() {
  const kq = mxStatus === 'kuyruk';
  const [m, K] = await Promise.all([api(`/api/matches?status=${kq ? 'pending' : mxStatus}`),
    kq ? api(`/api/kuyruk?tur=${kTur}`) : null]);
  const kn = K ? Object.values(K.sayilar).reduce((a, b) => a + b, 0) : null;
  $('#mx-seg').innerHTML = MX_SEG.map(([k, l]) => {
    const n = k === 'kuyruk' ? (kn ?? '') : k === 'all' ? Object.values(m.counts).reduce((a, b) => a + b, 0) : (m.counts[k] || 0);
    return `<button data-st="${k}" class="${k === mxStatus ? 'on' : ''}">${l} ${n}</button>`;
  }).join('');
  $('#mx-hist').hidden = $('.mx-h3').hidden = kq;
  if (kq) return kuyrukCiz(K);
  $('#mx-list').innerHTML = m.items.length ? m.items.map(matchCard).join('') : '<div class="empty">Burada bir şey yok.</div>';
  for (const el of document.querySelectorAll('#mx-list .conf i')) el.style.width = el.dataset.w + '%';
  $('#mx-hist').innerHTML = m.history.length ? m.history.map(h => `<div class="hist ${h.undone_at ? 'undone' : ''}">
    <span class="d">${esc(h.at.slice(0, 16).replace('T', ' '))}</span>
    <span class="st st-${h.verdict}">${h.verdict === 'same' ? 'aynı' : 'farklı'}</span>
    <span class="grow">${esc(h.a.name)} <small>${esc(SRC[h.a.kind] || h.a.kind)}</small> ↔ ${esc(h.b.name)} <small>${esc(SRC[h.b.kind] || h.b.kind)}</small></span>
    ${h.undone_at ? '<small>geri alındı</small>' : `<button data-undo="${h.id}">Geri al</button>`}</div>`).join('')
    : '<div class="empty">Henüz karar yok.</div>';
}

// ---- kuyruk: yüz kümesi / Instagram / takma ad, etkiye göre; tek tık aynı/farklı, geri al
const K_TUR = [['hepsi', 'Hepsi'], ['yuz', 'Yüz'], ['instagram', 'Instagram'], ['alias', 'Ad']];
const kSrc = s => SRC[s.kind] || s.kind;
function kuyrukCiz(K) {
  const top = Object.values(K.sayilar).reduce((a, b) => a + b, 0);
  const sec = `<div class="seg kseg">${K_TUR.map(([k, l]) =>
    `<button data-kt="${k}" class="${k === kTur ? 'on' : ''}">${l} ${k === 'hepsi' ? top : (K.sayilar[k] || 0)}</button>`).join('')}</div>`;
  const son = K.son.length ? `<div class="kson">${K.son.map(x => `<div class="hist">
    <span class="st st-${x.karar}">${x.karar === 'same' ? 'aynı' : 'farklı'}</span>
    <span class="grow">${esc(kBaslik(x))} → ${esc(x.a.group || x.a.name)}</span>
    <button data-undo="${x.karar_id}">Geri al</button></div>`).join('')}</div>` : '';
  $('#mx-list').innerHTML = sec + son + (K.items.length ? K.items.map(kKart).join('') : '<div class="empty">Kuyruk boş.</div>');
}
function kBaslik(x) {
  if (x.tur === 'yuz') return `Yüz kümesi${x.ozet ? ` · ${fmtN(x.ozet.yuz_sayisi || 0)} yüz` : ''}`;
  if (x.tur === 'instagram') return `@${(x.ozet && x.ozet.kullanici) || x.b.alias}`;
  return `${kSrc(x.a)} ${x.a.name} ↔ ${kSrc(x.b)} ${x.b.name}`;
}
function kKart(x) {
  const o = x.ozet || {};
  let gor;
  if (x.tur === 'yuz') gor = `<div class="kyuz">${(o.kirpik || []).slice(0, 6).map(k =>
    `<img src="/api/kirpik/${esc(k)}" alt="" loading="lazy" width="48" height="48">`).join('')}</div>`;
  else if (x.tur === 'instagram') gor = `<div class="kig" aria-hidden="true">@</div>`;
  else gor = `<div class="kig" aria-hidden="true">↔</div>`;
  const ay = o.ilk_ay ? ` · ${esc(o.ilk_ay)} → ${esc(o.son_ay || '')}` : '';
  const kn = o.kanit || {};
  const ks = [kn.ortak_grup && `ortak ${fmtN(kn.ortak_grup)} grup`, kn.ayni_gun && `aynı gün ${fmtN(kn.ayni_gun)} kez`,
    kn.ortak_kisi && `${fmtN(kn.ortak_kisi)} ortak kişi`].filter(Boolean);
  const alt = x.tur === 'alias' ? `${ks.length ? `<b>${ks.join(' · ')}</b> · ` : ''}${esc(x.yontem)} · %${Math.round(x.guven * 100)}`
    : `aday <b>${esc(x.a.group || x.a.name)}</b>${x.tur === 'instagram' && o.gorunen_ad ? ` · ${esc(o.gorunen_ad)}` : ''}${x.tur === 'instagram' && o.dm ? ` · ${fmtN(o.dm)} DM` : ''}${ks.length ? ` · <b>${ks.join(' · ')}</b>` : ''}${ay}`;
  const pair = esc(JSON.stringify({ a: { kind: x.a.kind, alias: x.a.alias }, b: { kind: x.b.kind, alias: x.b.alias } }));
  return `<div class="kcard k-${x.tur}"><div class="ketki">${x.tur === 'yuz' && o.yuz_sayisi ? `<b>${fmtN(o.yuz_sayisi)}</b><small>yüz</small>` : `<b>${fmtN(Math.round(x.etki))}</b><small>olay</small>`}</div>${gor}
    <div class="kbil"><div class="nm">${esc(kBaslik(x))}</div><div class="meta">${alt}</div></div>
    <div class="acts"><button class="ok" data-decide="same" data-pair='${pair}'>Aynı</button>
    <button class="bad" data-decide="different" data-pair='${pair}'>Farklı</button></div></div>`;
}

function matchCard(c) {
  const side = s => `<div class="side"><div class="nm"><span class="src">${esc(SRC[s.kind] || s.kind)}</span> ${esc(s.name)}</div>
    <div class="meta">${totalsText(s.totals) || 'kayıt yok'}${s.first ? ` · ${s.first.slice(0, 7)} → ${s.last.slice(0, 7)}` : ''}</div>
    ${s.group_size > 1 ? `<div class="meta">grup: ${esc(s.group)} (${s.group_size} kaynak)</div>` : ''}
    <button class="link" data-person="${s.person}">aç</button></div>`;
  const pair = esc(JSON.stringify({ a: c.a, b: c.b }));
  let acts;
  if (c.status === 'pending') acts = `<button class="ok" data-decide="same" data-pair='${pair}'>Aynı kişi</button>
    <button class="bad" data-decide="different" data-pair='${pair}'>Farklı</button>`;
  else if (c.status === 'auto' || c.status === 'blocked') acts = c.status === 'auto' ? `<button class="bad" data-decide="different" data-pair='${pair}'>Ayır</button>` : '';
  else acts = `<button data-undo="${c.decision_id}">Geri al</button>`;
  return `<div class="mcard">${side(c.a)}
    <div class="mid"><div class="st st-${c.status}">${ST_LABEL[c.status] || c.status}</div>
      <div>${esc(c.method_label)}</div><div class="conf"><i data-w="${Math.round(c.confidence * 100)}"></i></div>
      <small>güven %${Math.round(c.confidence * 100)}${c.also.length ? ` · +${c.also.length} benzer öneri` : ''}</small></div>
    ${side(c.b)}<div class="acts">${acts}</div></div>`;
}

$('#mx').addEventListener('click', async e => {
  const t = e.target.closest('button');
  if (!t) return;
  if (t.dataset.st) { mxStatus = t.dataset.st; return loadMatches(); }
  if (t.dataset.kt) { kTur = t.dataset.kt; return loadMatches(); }
  if (t.dataset.person) { return openPerson(+t.dataset.person); }
  if (t.dataset.undo) { await post(`/api/decision/${t.dataset.undo}/undo`, {}); return afterDecision(null); }
  if (t.dataset.decide) {
    const p = JSON.parse(t.dataset.pair);
    t.disabled = true;
    await post('/api/decision', { a: p.a, b: p.b, verdict: t.dataset.decide });
    return afterDecision(null);
  }
});

// ------------------------------------------------------------------ üst çubuk
function setTab(tab) {
  for (const b of document.querySelectorAll('.tabs button')) b.classList.toggle('on', b.dataset.tab === tab);
  $('#tl').hidden = tab !== 'tl'; $('#mx').hidden = tab !== 'mx';
  closePanel(); S.selected = null;
  if (tab === 'mx') loadMatches(); else { resize(); }
}
for (const b of document.querySelectorAll('.tabs button')) b.onclick = () => setTab(b.dataset.tab);

function buildFilters() {
  $('#filters').innerHTML = Object.entries(TYPES).map(([k, t]) =>
    `<button class="chip on" data-type="${k}"><i data-c="${t.color}"></i>${t.label}</button>`).join('');
  for (const i of document.querySelectorAll('#filters i')) i.style.background = css(i.dataset.c);
  $('#filters').onclick = e => {
    const b = e.target.closest('[data-type]');
    if (!b) return;
    const k = b.dataset.type;
    if (S.hidden.has(k)) S.hidden.delete(k); else S.hidden.add(k);
    b.classList.toggle('on', !S.hidden.has(k));
    fetchWindow();
  };
}

function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

const qi = $('#q'), sr = $('#sr');
let srItems = [];
qi.addEventListener('input', debounce(async () => {
  const q = qi.value.trim();
  srItems = [];
  const m = q.match(/^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?$/);
  if (m) {
    const y = +m[1], mo = m[2] ? +m[2] - 1 : null, d = m[3] ? +m[3] : null;
    let a, b;
    if (d) { a = b = toD(Date.UTC(y, mo, d)); }
    else if (mo != null) { a = toD(Date.UTC(y, mo, 1)); b = toD(Date.UTC(y, mo + 1, 0)); }
    else { a = `${y}-01-01`; b = `${y}-12-31`; }
    srItems.push({ label: `Tarihe git: ${d ? fmtD(a) : mo != null ? MONTHS[mo] + ' ' + y : y}`, go: () => zoomTo(a, b, d ? 3 : 0) });
  }
  if (q.length >= 2 && !m) {
    const ql = q.toLocaleLowerCase('tr');
    for (const p of S.donemler.filter(p => p.ad.toLocaleLowerCase('tr').includes(ql)).slice(0, 3))
      srItems.push({ label: p.ad, sub: `dönem · ${fmtD(p.a)} – ${fmtD(p.b)}`, go: () => { setTab('tl'); donemGit(p); } });
    for (const r of await api(`/api/search?q=${encodeURIComponent(q)}`)) {
      srItems.push({ label: r.name, sub: `çizgide izle · ${fmtN(r.total)} kayıt`, go: () => { setTab('tl'); togglePin({ tur: 'kisi', id: r.id, ad: r.name }); } });
    }
  }
  sr.innerHTML = srItems.map((it, i) => `<button data-i="${i}" class="${i ? '' : 'on'}"><span>${esc(it.label)}</span><small>${esc(it.sub || '')}</small></button>`).join('');
  sr.hidden = !srItems.length;
  if (!sr.hidden) placeSr();
}, 140));
qi.addEventListener('keydown', e => {
  if (e.key === 'Enter' && srItems[0]) { srItems[0].go(); sr.hidden = true; qi.blur(); }
  if (e.key === 'Escape') { sr.hidden = true; qi.blur(); }
});
sr.addEventListener('click', e => {
  const b = e.target.closest('[data-i]');
  if (b) { srItems[+b.dataset.i].go(); sr.hidden = true; }
});
document.addEventListener('click', e => { if (!e.target.closest('.search, .sr')) sr.hidden = true; });
function placeSr() {
  const r = qi.getBoundingClientRect(), w = Math.min(Math.max(r.width, 280), innerWidth - 16);
  sr.style.top = (r.bottom + 4) + 'px';
  sr.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + 'px';
  sr.style.width = w + 'px';
}
$('.top').addEventListener('scroll', () => { if (!sr.hidden) placeSr(); }, { passive: true });

async function refreshMeta() {
  S.meta = await api('/api/meta');
  const badge = $('#badge');
  badge.textContent = S.meta.pending_matches ? S.meta.pending_matches.toLocaleString('tr-TR') : '';
  badge.hidden = !S.meta.pending_matches;
  $('#synth').hidden = !S.meta.synthetic;
}

// ------------------------------------------------------------------ başlangıç
(async function init() {
  loadColors();
  buildFilters();
  document.fonts?.ready.then(draw);  // Hanken yüklenince canvas yazıları yeniden çizilsin
  try { await refreshMeta(); }
  catch (e) { $('#yuk').textContent = 'Yüklenemedi. Sayfayı yenileyin.'; return; }
  if (!S.meta.first) { $('#yuk').textContent = 'Henüz veri yok.'; return; }
  resize();
  window.addEventListener('resize', resize);
  for (const x of (new URLSearchParams(location.search).get('iz') || '').split(',').slice(0, 3)) {   // ?iz=kisi:12,grup:ab12…
    const m = x.match(/^(kisi|grup):(\d{1,9}|k[0-9a-f]{10}|[0-9a-f]{12})$/);
    if (m) S.pins.push({ tur: m[1], id: m[2], ad: '…' });
  }
  izGuncel();
  api('/api/donemler').then(r => { S.donemler = r.donemler || []; draw(); }).catch(() => {});
  api(`/api/lanes?from=${S.meta.first}&to=${toD(nowL())}&step=month`)
    .then(r => { S.ov = r.buckets.map(b => ({ d: b.d, v: (b.mesaj || 0) + (b.foto || 0) + (b.takvim || 0) })); draw(); }).catch(() => {});
  const h = location.hash.match(/^#(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?)\.\.(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?)$/);
  const hT = x => x.includes('T') ? parseL(x) : toT(x);
  if (h) setView(hT(h[1]), hT(h[2]), false);
  else { const now = nowL(); setView(now - 7 * DAY, now + DAY, false); }  // şimdi−7g … şimdi+1g (meta.last kullanılmaz)
})();
