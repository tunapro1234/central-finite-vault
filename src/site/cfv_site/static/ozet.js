/* Özet (/) — canlı ve etkileşimli katman. Kütüphane yok; veri sayfaya gömülü JSON (#ozet-veri), canlı yenileme
   /api/ozet/bugun, gün şeridi /api/ozet/gun?g=…  Stil yalnız sınıflarla (CSP style-src 'self'); konum/boyut SVG
   öznitelikleri ya da CSSOM (el.style.x) ile. prefers-reduced-motion: tüm geçişler anında. */
(() => {
  'use strict';
  const kaynak = document.getElementById('ozet-veri');
  if (!kaynak) return;
  const V = JSON.parse(kaynak.textContent);
  const AZ = window.matchMedia('(prefers-reduced-motion: reduce)');
  const az = () => AZ.matches;
  const NS = 'http://www.w3.org/2000/svg';
  const AY = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara'];
  const AY_UZUN = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
  const GUN = ['Pzt', 'Sal', 'Çar', 'Per', 'Cum', 'Cmt', 'Paz'];
  const GUN_UZUN = ['Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar'];
  const TIP_AD = { yok: 'PC yok', dusuk: 'düşük gün', normal: 'normal gün', iyi: 'iyi gün', bugun: 'bugün (sürüyor)' };

  // ------------------------------------------------------------------ yardımcılar
  function s(tag, at, ana) {
    const e = document.createElementNS(NS, tag);
    if (at) for (const k in at) if (at[k] !== null && at[k] !== undefined) e.setAttribute(k, at[k]);
    if (ana) ana.appendChild(e);
    return e;
  }
  function h(tag, cls, ana, metin) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (metin !== undefined) e.textContent = metin;
    if (ana) ana.appendChild(e);
    return e;
  }
  const ease = t => 1 - Math.pow(1 - t, 3);
  const easeIO = t => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
  const lerp = (a, b, k) => a + (b - a) * k;
  function tween(sure, fn, bitti, gecikme, e) {
    if (az() || sure <= 0) { fn(1); if (bitti) bitti(); return () => {}; }
    let dur = false;
    const bas = () => {
      const t0 = performance.now();
      const adim = n => {
        if (dur) return;
        const k = Math.max(0, Math.min(1, (n - t0) / sure));
        fn((e || ease)(k));
        if (k < 1) requestAnimationFrame(adim); else if (bitti) bitti();
      };
      requestAnimationFrame(adim);
    };
    if (gecikme) setTimeout(bas, gecikme); else bas();
    return () => { dur = true; };
  }
  function sadk(dk) {
    dk = Math.round(Math.max(0, dk));
    if (dk < 60) return dk + ' dk';
    const sa = Math.floor(dk / 60), m = dk % 60;
    return m ? `${sa} sa ${String(m).padStart(2, '0')} dk` : `${sa} sa`;
  }
  const tarih = iso => { const [y, m, d] = iso.split('-').map(Number); return new Date(y, m - 1, d); };
  const isoYap = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const haftaGunu = d => (d.getDay() + 6) % 7;
  const kisaTarih = iso => { const d = tarih(iso); return `${GUN[haftaGunu(d)]} ${d.getDate()} ${AY[d.getMonth()]}`; };
  const gunEkle = (iso, n) => { const d = tarih(iso); d.setDate(d.getDate() + n); return isoYap(d); };
  const saatYaz = t => { const m = Math.round(t * 60); return `${String(Math.floor(m / 60) % 24).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`; };
  const genislik = el => Math.max(280, Math.round(el.getBoundingClientRect().width));
  const dar = W => W < 560;

  // ------------------------------------------------------------------ sayarak gelen sayılar
  const SAYI_RE = /(\d+) sa (\d+) dk|(\d+) sa\b|(\d+) dk|%(\d+(?:,\d+)?)|(\d+,\d+)|(\d+)/g;
  function parcala(metin) {
    const out = [];
    let son = 0, m;
    SAYI_RE.lastIndex = 0;
    while ((m = SAYI_RE.exec(metin))) {
      if (m.index > son) out.push(metin.slice(son, m.index));
      let tur, v, ond = 0;
      if (m[1] !== undefined) { tur = 'sadk'; v = +m[1] * 60 + +m[2]; }
      else if (m[3] !== undefined) { tur = 'sadk'; v = +m[3] * 60; }
      else if (m[4] !== undefined) { tur = 'sadk'; v = +m[4]; }
      else if (m[5] !== undefined) { tur = 'yuzde'; ond = (m[5].split(',')[1] || '').length; v = parseFloat(m[5].replace(',', '.')); }
      else if (m[6] !== undefined) { tur = 'ondalik'; ond = m[6].split(',')[1].length; v = parseFloat(m[6].replace(',', '.')); }
      else { tur = 'tam'; v = +m[7]; }
      out.push({ tur, v, ond, ham: m[0] });
      son = SAYI_RE.lastIndex;
    }
    if (son < metin.length) out.push(metin.slice(son));
    return out;
  }
  function bicimle(p, v) {
    if (p.tur === 'sadk') return sadk(v);
    const sayi = p.ond ? v.toFixed(p.ond).replace('.', ',') : String(Math.round(v));
    return p.tur === 'yuzde' ? '%' + sayi : sayi;
  }
  /* el içeriğini metinle değiştirir; sayılar önceki değerden (yoksa 0'dan) sayarak gelir. */
  function sayarakYaz(el, metin, sure = 1000) {
    const yeni = parcala(metin);
    const eski = el._parca || [];
    const ayni = eski.length === yeni.length && eski.every((p, i) => typeof p === typeof yeni[i]);
    el.textContent = '';
    const dugum = yeni.map(p => {
      if (typeof p === 'string') { el.appendChild(document.createTextNode(p)); return null; }
      const ilk = p.tur === 'sadk' ? sadk(0) : bicimle(p, 0);
      if (el.namespaceURI === NS) { const t = s('tspan', { class: 'sayi' }, el); t.textContent = ilk; return t; }
      return h('span', 'sayi', el, ilk);
    });
    el._parca = yeni;
    tween(sure, k => {
      yeni.forEach((p, i) => {
        if (typeof p === 'string') return;
        const bas = ayni && typeof eski[i] === 'object' ? eski[i].v : 0;
        dugum[i].textContent = k >= 1 ? p.ham : bicimle(p, lerp(bas, p.v, k));
      });
    });
  }

  // ------------------------------------------------------------------ ipucu (üstüne gel / dokun)
  const ip = document.querySelector('.ipucu');
  let ipSahip = null, ipZaman = 0;
  function ipGoster(satirlar, x, y) {
    ip.textContent = '';
    satirlar.forEach((sat, i) => {
      if (!sat) return;
      const [metin, cls] = Array.isArray(sat) ? sat : [sat, i === 0 ? 'ip-bas' : ''];
      h('div', cls, ip, metin);
    });
    ip.hidden = false;
    const r = ip.getBoundingClientRect();
    let px = x + 14, py = y + 14;
    if (px + r.width > window.innerWidth - 8) px = x - r.width - 14;
    if (py + r.height > window.innerHeight - 8) py = y - r.height - 14;
    ip.style.transform = `translate(${Math.max(8, px)}px, ${Math.max(8, py)}px)`;
    ip.classList.add('gorunur');
  }
  function ipGizle() { ip.classList.remove('gorunur'); ip.hidden = true; ipSahip = null; }
  /* düğüme ipucu bağla: fn(olay) → satırlar (null → gösterme) */
  function ipBagla(dugum, fn) {
    dugum.addEventListener('pointermove', ev => {
      if (ev.pointerType === 'touch') return;
      const sat = fn(ev);
      if (sat) { ipSahip = dugum; ipGoster(sat, ev.clientX, ev.clientY); } else if (ipSahip === dugum) ipGizle();
    });
    dugum.addEventListener('pointerleave', ev => { if (ev.pointerType !== 'touch' && ipSahip === dugum) ipGizle(); });
    dugum.addEventListener('pointerdown', ev => {
      if (ev.pointerType !== 'touch') return;
      const sat = fn(ev);
      if (sat) { ipSahip = dugum; ipZaman = Date.now(); ipGoster(sat, ev.clientX, ev.clientY - 40); }
    });
  }
  document.addEventListener('pointerdown', ev => {
    if (ev.pointerType === 'touch' && ipSahip && !ipSahip.contains(ev.target) && Date.now() - ipZaman > 50) ipGizle();
  });
  window.addEventListener('scroll', () => { if (ipSahip) ipGizle(); }, { passive: true });

  // ------------------------------------------------------------------ ekrana girince başlat
  const gozcu = 'IntersectionObserver' in window ? new IntersectionObserver(girisler => {
    girisler.forEach(g => {
      if (g.isIntersecting && g.target._giris) { const f = g.target._giris; g.target._giris = null; f(); gozcu.unobserve(g.target); }
    });
  }, { threshold: 0.25 }) : null;
  function girince(el, fn) { if (!gozcu) { fn(); return; } el._giris = fn; gozcu.observe(el); }

  // ------------------------------------------------------------------ ortak veri
  const GUNLER = V.gunler.slice();                           // eski → yeni, bugün hariç
  const GUN_MAP = new Map(GUNLER.map(g => [g.g, g]));
  const KUME = (V.harita && V.harita.kumeler) || [];
  const BUGUN = V.bugun;
  function gunTipi(o) {
    if (o === null || o === undefined) return 'yok';
    if (!V.normal) return 'normal';
    return o < V.esik.dusuk * V.normal ? 'dusuk' : (o >= V.esik.iyi * V.normal ? 'iyi' : 'normal');
  }
  function gunBilgi(iso) {
    if (iso === BUGUN) return { g: iso, o: (V.canli && V.canli.odak) || 0, tip: 'bugun', c: null };
    return GUN_MAP.get(iso) || { g: iso, o: null, tip: 'yok', c: null };
  }
  function gunSatirlari(iso) {
    const b = gunBilgi(iso);
    const sat = [kisaTarih(iso) + (iso === BUGUN ? ' · bugün' : '')];
    sat.push(b.o === null ? 'PC verisi yok' : `${sadk(b.o)} odak · ${TIP_AD[b.tip] || ''}`);
    if (b.c !== null && b.c !== undefined && KUME[b.c]) sat.push([`tip: ${KUME[b.c]}`, 'ip-alt']);
    return sat;
  }

  // ================================================================== 1. BUGÜN (canlı)
  const bBugun = document.getElementById('b-bugun');
  const bugun = { C: V.canli, kutu: bBugun && bBugun.querySelector('.kutu'), cizildi: false, gercekPt: null };

  function gercekNoktalar(C, x0) {
    const tg = C.son !== null && C.son !== undefined ? Math.min(C.t, C.son) : C.t;
    const pts = [];
    const g = C.gercek;
    for (let i = 0; i < g.length; i++) {
      const t = i / 4;
      if (g[i] === null || t > tg) break;
      if (t >= x0) pts.push([t, g[i]]);
    }
    const k = Math.floor(tg * 4);
    if (g[k] !== null && g[k] !== undefined && tg > x0) {
      const s1 = g[Math.min(k + 1, g.length - 1)];
      const v = s1 === null || s1 === undefined ? g[k] : lerp(g[k], s1, tg * 4 - k);
      pts.push([tg, v]);
    }
    return pts;
  }
  function yeniOrnek(pts, M) {
    if (!pts.length) return [];
    const out = [];
    const a = pts[0][0], b = pts[pts.length - 1][0];
    let j = 0;
    for (let i = 0; i < M; i++) {
      const t = M === 1 ? b : a + (b - a) * i / (M - 1);
      while (j < pts.length - 2 && pts[j + 1][0] < t) j++;
      const p = pts[j], q = pts[Math.min(j + 1, pts.length - 1)];
      const k = q[0] === p[0] ? 0 : (t - p[0]) / (q[0] - p[0]);
      out.push([t, lerp(p[1], q[1], Math.max(0, Math.min(1, k)))]);
    }
    return out;
  }
  const egriDegeri = (dizi, t) => {
    if (!dizi) return null;
    const u = Math.max(0, Math.min(24, t)) * 4, k = Math.min(Math.floor(u), dizi.length - 2);
    if (dizi[k] === null || dizi[k + 1] === null) return dizi[k];
    return lerp(dizi[k], dizi[k + 1], u - k);
  };

  function bugunCiz(animasyon) {
    const C = bugun.C, kutu = bugun.kutu;
    if (!kutu || !C) return;
    const W = genislik(kutu), D = dar(W);
    const H = D ? 230 : 280, SOL = 34, SAG = D ? 12 : 104, UST = 26, ALT = 26;
    let x0 = 6;
    if ((C.gercek[24] || 0) > 0) x0 = 0;
    const ta = C.tahmin;
    let ymax = Math.max(60, C.odak || 0, ta ? ta.hi[96] || 0 : 0, C.normal ? C.normal[96] || 0 : 0,
      ...(C.guncel || []).map(g => g.tahmin));
    ymax = 60 * Math.ceil(ymax / 60 + 0.05);
    const X = t => SOL + (t - x0) / (24 - x0) * (W - SOL - SAG);
    const Y = v => UST + (1 - v / ymax) * (H - UST - ALT);
    const yol = pts => pts.length ? 'M' + pts.map(p => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join('L') : '';
    const diziPts = dizi => { const p = []; for (let i = x0 * 4; i <= 96; i++) if (dizi[i] !== null) p.push([i / 4, dizi[i]]); return p; };
    kutu.textContent = '';
    const svg = s('svg', { class: 'grafik canli', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img',
      'aria-label': 'Bugün: birikimli odak, tahmin ve normal gün' }, kutu);
    const adimY = ymax <= 240 ? 60 : 120;
    for (let v = 0; v <= ymax; v += adimY) {
      s('line', { class: 'izgara', x1: SOL, x2: W - SAG, y1: Y(v), y2: Y(v) }, svg);
      s('text', { class: 'eksen', x: SOL - 6, y: Y(v) + 4, 'text-anchor': 'end' }, svg).textContent = v / 60 + 's';
    }
    for (let t = Math.ceil(x0 / 3) * 3; t <= 24; t += D ? 6 : 3) {
      s('text', { class: 'eksen', x: X(t), y: H - 6, 'text-anchor': 'middle' }, svg).textContent = t === 24 ? '24' : String(t).padStart(2, '0');
    }
    const klipId = 'klip-bugun';
    const klip = s('clipPath', { id: klipId }, s('defs', null, svg));
    const klipR = s('rect', { x: 0, y: 0, width: W, height: H }, klip);
    const katman = s('g', { 'clip-path': `url(#${klipId})` }, svg);
    let bant = null, tYol = null, nYol = null;
    if (ta) {
      const lo = diziPts(ta.lo), hi = diziPts(ta.hi);
      bant = s('path', { class: 'bant', d: yol(hi) + 'L' + lo.reverse().map(p => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join('L') + 'Z' }, katman);
    }
    if (C.normal) nYol = s('path', { class: 'egri-normal', d: yol(diziPts(C.normal)) }, katman);
    if (ta) tYol = s('path', { class: 'egri-tahmin', d: yol(diziPts(ta.egri)) }, katman);
    const alan = s('path', { class: 'alan-gercek' }, katman);
    const gYol = s('path', { class: 'egri-gercek' }, katman);
    // uç etiketleri
    const uclar = [];
    if (!D && ta) uclar.push([ta.egri[96], `tahmin ${sadk(ta.nokta)}`, 'uc-tahmin']);
    if (!D && C.normal) uclar.push([C.normal[96], `normal ${sadk(C.normal[96])}`, 'uc-normal']);
    const guncel = (C.guncel || []).slice(-1)[0];
    if (!D && guncel) uclar.push([guncel.tahmin, `${guncel.saat}:00 güncel ${sadk(guncel.tahmin)}`, 'uc-guncel']);
    uclar.sort((a, b) => b[0] - a[0]);
    let sonY = -1e9;
    uclar.forEach(([v, metin, cls]) => {
      let y = Y(v) + 4;
      if (y - sonY < 15) y = sonY + 15;
      sonY = y;
      s('text', { class: 'uc ' + cls, x: W - SAG + 8, y }, svg).textContent = metin;
    });
    if (guncel) s('circle', { class: 'nokta-guncel', cx: X(24), cy: Y(guncel.tahmin), r: 4 }, svg);
    // şu an çizgisi + yarış
    const simdi = s('g', { class: 'simdi-g' }, svg);
    s('line', { class: 'simdi', x1: 0, x2: 0, y1: UST - 8, y2: H - ALT }, simdi);
    const simdiYazi = s('text', { class: 'simdi-yazi', x: 0, y: UST - 12, 'text-anchor': 'middle' }, simdi);
    const fark = s('line', { class: 'fark' }, svg);
    const farkYazi = s('text', { class: 'fark-yazi' }, svg);
    const tNokta = ta ? s('circle', { class: 'nokta-tahmin', r: 4.5 }, svg) : null;
    const gNokta = s('circle', { class: 'nokta-gercek', r: 5.5 }, svg);
    // hover katmanı
    const hedef = s('rect', { class: 'vurus', x: SOL, y: UST, width: W - SOL - SAG, height: H - UST - ALT }, svg);
    const imlec = s('line', { class: 'imlec', y1: UST, y2: H - ALT }, svg);
    imlec.style.opacity = 0;
    ipBagla(hedef, ev => {
      const r = svg.getBoundingClientRect();
      const px = (ev.clientX - r.left) * W / r.width;
      const t = Math.max(x0, Math.min(24, x0 + (px - SOL) / (W - SOL - SAG) * (24 - x0)));
      imlec.setAttribute('x1', X(t)); imlec.setAttribute('x2', X(t)); imlec.style.opacity = 1;
      const tg = Math.min(bugun.C.t, bugun.C.son ?? bugun.C.t);
      const sat = [saatYaz(t)];
      if (t <= tg + 1e-6) sat.push([`sen ${sadk(egriDegeri(bugun.C.gercek, t) || 0)}`, 'ip-gercek']);
      if (bugun.C.tahmin) sat.push([`tahmin ${sadk(egriDegeri(bugun.C.tahmin.egri, t))}`, 'ip-tahmin']);
      if (bugun.C.normal) sat.push([`normal gün ${sadk(egriDegeri(bugun.C.normal, t))}`, 'ip-normal']);
      return sat;
    });
    hedef.addEventListener('pointerleave', () => { imlec.style.opacity = 0; });

    const M = 160;
    function gercekKoy(pts, tSimdi) {
      gYol.setAttribute('d', yol(pts));
      alan.setAttribute('d', pts.length > 1 ? yol(pts) + `L${X(pts[pts.length - 1][0]).toFixed(1)},${Y(0)}L${X(pts[0][0]).toFixed(1)},${Y(0)}Z` : '');
      const xs = X(Math.max(x0, tSimdi));
      simdi.setAttribute('transform', `translate(${xs.toFixed(1)},0)`);
      simdiYazi.textContent = 'şu an ' + saatYaz(tSimdi);
      const son = pts[pts.length - 1];
      if (son) { gNokta.setAttribute('cx', X(son[0])); gNokta.setAttribute('cy', Y(son[1])); gNokta.style.opacity = 1; }
      else gNokta.style.opacity = 0;
      const yaris = pts.length > 1 ? 1 : 0;
      [fark, farkYazi, tNokta].forEach(e => { if (e) e.style.opacity = yaris; });
      if (tNokta && son) {
        const tv = egriDegeri(bugun.C.tahmin.egri, son[0]);
        tNokta.setAttribute('cx', X(son[0])); tNokta.setAttribute('cy', Y(tv));
        const f = son[1] - tv;
        farkYazi.style.opacity = Math.max(son[1], tv) < 10 ? 0 : yaris;
        fark.setAttribute('x1', X(son[0])); fark.setAttribute('x2', X(son[0]));
        fark.setAttribute('y1', Y(son[1])); fark.setAttribute('y2', Y(tv));
        const sagda = X(son[0]) + 90 < W - SAG || D === false;
        farkYazi.setAttribute('x', X(son[0]) + (sagda ? 10 : -10));
        farkYazi.setAttribute('text-anchor', sagda ? 'start' : 'end');
        farkYazi.setAttribute('y', (Y(son[1]) + Y(tv)) / 2 + 4);
        farkYazi.textContent = Math.abs(f) < 5 ? 'başa baş' : `${f > 0 ? '+' : '−'}${sadk(Math.abs(f))} ${f > 0 ? 'önde' : 'geride'}`;
        farkYazi.setAttribute('class', 'fark-yazi ' + (Math.abs(f) < 5 ? '' : f > 0 ? 'onde' : 'geride'));
      }
    }
    const hedefPts = yeniOrnek(gercekNoktalar(C, x0), M);
    const tHedef = C.t;
    if (animasyon === 'giris') {
      klipR.setAttribute('width', SOL);
      tween(1300, k => klipR.setAttribute('width', lerp(SOL, W, k)), null, 100, easeIO);
      const bosPts = hedefPts.map(p => [p[0], 0]);
      const t0 = hedefPts.length ? hedefPts[0][0] : x0;
      gercekKoy([], x0);
      tween(1500, k => {
        const n = Math.max(2, Math.round(k * hedefPts.length));
        gercekKoy(hedefPts.slice(0, n).map((p, i) => [p[0], lerp(bosPts[i][1], p[1], Math.min(1, k * 1.2))]), lerp(t0, tHedef, k));
      }, null, 200, easeIO);
    } else if (animasyon === 'gecis' && bugun.gercekPt) {
      const eski = bugun.gercekPt, eskiT = bugun.tSimdi;
      tween(900, k => {
        gercekKoy(hedefPts.map((p, i) => [lerp(eski[i] ? eski[i][0] : p[0], p[0], k), lerp(eski[i] ? eski[i][1] : p[1], p[1], k)]),
          lerp(eskiT, tHedef, k));
      }, null, 0, easeIO);
    } else if (animasyon === 'giris-bekle') gercekKoy([], x0);
    else gercekKoy(hedefPts, tHedef);
    bugun.gercekPt = hedefPts;
    bugun.tSimdi = tHedef;
    bugun.cizildi = true;
  }
  function bugunMetin(ilk) {
    const C = bugun.C;
    const h2 = bBugun.querySelector('h2'), not = bBugun.querySelector('.not');
    sayarakYaz(h2, C.baslik, ilk ? 1200 : 700);
    const parca = [];
    if (C.tahmin) parca.push(`tahmin (${C.tahmin.ad}) günü ${sadk(C.tahmin.nokta)} ile bitirir`);
    if (C.normal) parca.push(`normal gün ${sadk(C.normal[96])}`);
    parca.push(C.son !== null && C.son !== undefined ? `son veri ${saatYaz(C.son)}` : 'bugün için veri yok');
    not.textContent = parca.join(' · ');
  }
  function bugunGosterge() {
    const g = h('div', 'gosterge', null);
    [['i-gercek', 'sen (gerçekleşen)'], ['i-tahmin', 'tahmin'], ['i-bant', 'tahmin aralığı'], ['i-normal-egri', 'normal gün']]
      .forEach(([c, m]) => { if ((c === 'i-tahmin' || c === 'i-bant') && !bugun.C.tahmin) return; const sp = h('span', '', g); h('i', c, sp); sp.appendChild(document.createTextNode(m)); });
    return g;
  }
  async function bugunYenile() {
    if (document.hidden) return;
    try {
      const r = await fetch('/api/ozet/bugun', { credentials: 'same-origin', cache: 'no-store' });
      if (r.status === 401 || r.status === 303) { clearInterval(bugun.zam); return; }
      if (!r.ok) return;
      const C = await r.json();
      bugun.C = C;
      bugunMetin(false);
      bugunCiz('gecis');
    } catch (e) { /* ağ hatası: bir sonraki dakika */ }
  }
  if (bBugun && bugun.C) {
    bBugun.querySelector('.canli-nokta').hidden = false;
    bBugun.insertBefore(bugunGosterge(), bBugun.querySelector('.kutu').nextSibling);
    bugunMetin(true);
    bugunCiz(az() ? null : 'giris-bekle');
    girince(bBugun, () => bugunCiz('giris'));
    bugun.zam = setInterval(bugunYenile, 60000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) bugunYenile(); });
  }

  // ================================================================== gün paneli (şerit)
  const GRUP = V.gruplar || [];
  async function gunAc(panel, iso, kaynakEl) {
    panel.hidden = false;
    panel._iso = iso;
    panel.classList.add('yukleniyor');
    if (!panel._ic) {
      panel._ic = h('div', 'gp-ic', panel);
    }
    if (!panel.classList.contains('acik')) {
      requestAnimationFrame(() => panel.classList.add('acik'));
    }
    let d;
    try {
      const r = await fetch('/api/ozet/gun?g=' + encodeURIComponent(iso), { credentials: 'same-origin' });
      if (!r.ok) throw new Error(r.status);
      d = await r.json();
    } catch (e) {
      panel._ic.textContent = 'Bu günün şeridi alınamadı.';
      panel.classList.remove('yukleniyor');
      return;
    }
    if (panel._iso !== iso) return;
    panel.classList.remove('yukleniyor');
    gunPanelCiz(panel, d);
    if (kaynakEl && panel.getBoundingClientRect().bottom > window.innerHeight) {
      panel.scrollIntoView({ behavior: az() ? 'auto' : 'smooth', block: 'nearest' });
    }
  }
  function gunKapat(panel) {
    panel.classList.remove('acik');
    panel._iso = null;
    document.querySelectorAll('.secili').forEach(e => e.classList.remove('secili'));
    setTimeout(() => { if (!panel.classList.contains('acik')) panel.hidden = true; }, az() ? 0 : 320);
  }
  function gunPanelCiz(panel, d) {
    const ic = panel._ic;
    ic.textContent = '';
    const b = gunBilgi(d.g);
    const tr = tarih(d.g);
    const bas = h('div', 'gp-bas', ic);
    const once = h('button', 'gp-ok', bas, '‹'); once.type = 'button'; once.setAttribute('aria-label', 'önceki gün');
    const bt = h('div', 'gp-baslik', bas);
    h('b', '', bt, `${GUN_UZUN[haftaGunu(tr)]}, ${tr.getDate()} ${AY_UZUN[tr.getMonth()]}`);
    const sonra = h('button', 'gp-ok', bas, '›'); sonra.type = 'button'; sonra.setAttribute('aria-label', 'sonraki gün');
    sonra.disabled = d.g >= BUGUN;
    const kapat = h('button', 'gp-kapat', bas, '×'); kapat.type = 'button'; kapat.setAttribute('aria-label', 'kapat');
    once.onclick = () => { secimTasi(panel, gunEkle(d.g, -1)); };
    sonra.onclick = () => { secimTasi(panel, gunEkle(d.g, 1)); };
    kapat.onclick = () => gunKapat(panel);
    const toplam = d.odak || b.o || 0;
    const turTop = {};
    d.bloklar.forEach(x => { turTop[x.ad] = (turTop[x.ad] || 0) + x.dk; });
    const enTur = Object.keys(turTop).sort((a, c) => turTop[c] - turTop[a])[0];
    const cumle = h('p', 'gp-cumle', ic);
    const tipMetin = d.g === BUGUN ? 'gün sürüyor' : (TIP_AD[b.tip] || '');
    sayarakYaz(cumle, (d.bloklar.length ? `${d.bloklar.length} odak bloğu, toplam ${sadk(toplam)}` : 'Odak bloğu yok')
      + (tipMetin ? ` · ${tipMetin}` : '') + (enTur ? ` · en çok ${enTur}` : '')
      + (b.c !== null && b.c !== undefined && KUME[b.c] ? ` · tip: ${KUME[b.c]}` : ''), 700);
    // 24 saat şeridi
    const W = genislik(ic), D = dar(W);
    const H = 64, SOL = 0, SAGP = 0;
    const X = t => SOL + t / 24 * (W - SOL - SAGP);
    const svg = s('svg', { class: 'grafik serit', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img',
      'aria-label': 'Günün odak blokları, 24 saat' }, ic);
    s('rect', { class: 'serit-zemin', x: X(0), y: 8, width: X(24) - X(0), height: 30, rx: 6 }, svg);
    for (let t = 0; t <= 24; t += D ? 6 : 3) {
      s('line', { class: 'serit-cizgi', x1: X(t), x2: X(t), y1: 40, y2: 46 }, svg);
      s('text', { class: 'eksen', x: X(t), y: 60, 'text-anchor': t === 0 ? 'start' : t === 24 ? 'end' : 'middle' }, svg)
        .textContent = String(t % 24 === 0 && t ? 24 : t).padStart(2, '0') + ':00';
    }
    d.bloklar.forEach((x, i) => {
      const r = s('rect', { class: 'blok', x: X(x.a), y: 8, width: Math.max(2, X(x.b) - X(x.a)), height: 30, rx: 3 }, svg);
      const yog = Math.min(1, x.dk / Math.max(1, (x.b - x.a) * 60));
      r.style.opacity = 0.45 + 0.55 * yog;
      const tamW = Math.max(2, X(x.b) - X(x.a));
      if (!az()) { r.setAttribute('width', 0); tween(500, k => r.setAttribute('width', tamW * k), null, 60 * i); }
      ipBagla(r, () => [`${saatYaz(x.a)}–${saatYaz(x.b)}`, `${sadk(x.dk)} odak`, [`baskın: ${x.ad}`, 'ip-alt']]);
    });
    if (d.g === BUGUN && bugun.C) {
      s('line', { class: 'simdi', x1: X(bugun.C.t), x2: X(bugun.C.t), y1: 2, y2: 44 }, svg);
    }
    // kova çubuğu
    if (d.kova) {
      const top = GRUP.reduce((a, g) => a + (d.kova[g.k] || 0), 0);
      if (top > 0) {
        h('p', 'gp-alt', ic, `Agent dikkati: ${sadk(top)}`);
        const kv = s('svg', { class: 'grafik kova-serit', viewBox: `0 0 ${W} 22`, width: W, height: 22 }, ic);
        let x = 0;
        GRUP.forEach((g, j) => {
          const w = (d.kova[g.k] || 0) / top * W;
          if (w <= 0) return;
          const r = s('rect', { class: 'k' + (j + 1), x, y: 0, width: Math.max(0, w - 2), height: 22, rx: 3 }, kv);
          const xx = x, ww = Math.max(0, w - 2);
          if (!az()) { r.setAttribute('width', 0); r.setAttribute('x', xx); tween(600, k => r.setAttribute('width', ww * k), null, 200 + 70 * j); }
          ipBagla(r, () => [g.ad, `${sadk(d.kova[g.k])} · %${Math.round(d.kova[g.k] / top * 100)}`]);
          x += w;
        });
      }
    }
  }
  function secimTasi(panel, iso) {
    if (iso > BUGUN) return;
    const sec = panel._secici;
    if (sec) sec(iso);
    gunAc(panel, iso);
  }

  // ================================================================== 2. GÜNLER (çubuklar, hafta/ay, kaydırma)
  const bGunler = document.getElementById('b-gunler');
  const gunler = { mod: 'ay', son: BUGUN, onceki: new Map() };
  const MOD = { hafta: 7, ay: 30, ceyrek: 91 };
  function pencereGunleri() {
    const n = MOD[gunler.mod], out = [];
    for (let i = n - 1; i >= 0; i--) out.push(gunEkle(gunler.son, -i));
    return out;
  }
  function gunlerBaslik(isoler, ilk) {
    const vals = isoler.map(gunBilgi).filter(b => b.g !== BUGUN && b.o !== null);
    const h2 = bGunler.querySelector('h2');
    const pencere = gunler.son === BUGUN ? `Son ${isoler.length} gün` : `${kisaTarih(isoler[0])} – ${kisaTarih(isoler[isoler.length - 1])}`;
    if (!vals.length) { h2.textContent = `${pencere}: PC verisi yok.`; return; }
    const ort = vals.reduce((a, b) => a + b.o, 0) / vals.length;
    const iyi = vals.filter(b => b.tip === 'iyi').length, dus = vals.filter(b => b.tip === 'dusuk').length;
    let m = `${pencere}: ortalama ${sadk(ort)} odak`;
    if (V.normal) {
      const f = ort / V.normal - 1;
      m += Math.abs(f) < 0.05 ? ', normal civarı' : `, normalin %${Math.round(Math.abs(f) * 100)} ${f > 0 ? 'üstü' : 'altı'}`;
    }
    m += `; ${iyi} iyi, ${dus} düşük gün.`;
    sayarakYaz(h2, m, ilk ? 1000 : 600);
  }
  function gunlerCiz(animasyon) {
    const kutu = bGunler.querySelector('.kutu');
    const W = genislik(kutu), D = dar(W);
    const isoler = pencereGunleri();
    const H = D ? 200 : 230, SOL = 34, ALT = 26, UST = 12;
    const deg = isoler.map(gunBilgi);
    let ymax = Math.max(60, V.normal || 0, ...deg.map(b => b.o || 0));
    ymax = 60 * Math.ceil(ymax / 60);
    const n = isoler.length, adim = (W - SOL - 4) / n;
    const bw = Math.max(2, Math.min(adim * (n > 40 ? 0.8 : 0.66), 44));
    const Y = v => UST + (1 - v / ymax) * (H - UST - ALT);
    kutu.textContent = '';
    const svg = s('svg', { class: 'grafik', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-label': 'Günlük odak' }, kutu);
    for (let v = 0; v <= ymax; v += ymax <= 300 ? 60 : 120) {
      s('line', { class: 'izgara', x1: SOL, x2: W, y1: Y(v), y2: Y(v) }, svg);
      s('text', { class: 'eksen', x: SOL - 6, y: Y(v) + 4, 'text-anchor': 'end' }, svg).textContent = v / 60 + 's';
    }
    const yeni = new Map();
    const etiketAdim = n <= 7 ? 1 : n <= 30 ? (D ? 7 : 3) : (D ? 21 : 7);
    deg.forEach((b, i) => {
      const x = SOL + adim * i + (adim - bw) / 2;
      const v = b.o, bugunMu = b.g === BUGUN;
      const hy = v === null ? 2 : Math.max(1.5, Y(0) - Y(v));
      const y = v === null ? Y(0) - 2 : Y(v);
      const cls = v === null ? 'cubuk t-yok-cubuk' : 'cubuk t-' + (bugunMu ? 'bugun-cubuk' : b.tip);
      const r = s('rect', { class: cls, x, y, width: bw, height: hy, rx: Math.min(3, bw / 3) }, svg);
      r.dataset.g = b.g;
      if (gunPanelGunler && gunPanelGunler._iso === b.g) r.classList.add('secili');
      yeni.set(b.g, { x, y, h: hy });
      const eski = gunler.onceki.get(b.g);
      if (animasyon === 'bekle' && !az()) { r.setAttribute('y', Y(0)); r.setAttribute('height', 0); }
      else if (animasyon && !az()) {
        const sx = eski ? eski.x : x, sy = eski ? eski.y : Y(0), sh = eski ? eski.h : 0;
        r.setAttribute('x', sx); r.setAttribute('y', sy); r.setAttribute('height', sh);
        tween(animasyon === 'giris' ? 700 : 500, k => {
          r.setAttribute('x', lerp(sx, x, k)); r.setAttribute('y', lerp(sy, y, k)); r.setAttribute('height', lerp(sh, hy, k));
        }, null, animasyon === 'giris' ? 18 * i : (eski ? 0 : 8 * i));
      }
      // geniş vuruş alanı
      const vur = s('rect', { class: 'vurus-cubuk', x: SOL + adim * i, y: UST, width: adim, height: H - UST - ALT + 4 }, svg);
      vur.dataset.g = b.g;
      ipBagla(vur, () => gunSatirlari(b.g));
      vur.addEventListener('click', () => { gunlerSec(b.g); gunAc(gunPanelGunler, b.g, vur); });
      const td = tarih(b.g);
      const etiketle = n <= 7 || bugunMu || (n <= 30 ? (n - 1 - i) % etiketAdim === 0 : haftaGunu(td) === 0 && Math.floor((n - 1 - i) / 7) % (etiketAdim / 7) === 0);
      if (etiketle && !(bugunMu === false && n > 7 && i === n - 1)) {
        s('text', { class: 'eksen' + (bugunMu ? ' guclu' : ''), x: x + bw / 2, y: H - 8, 'text-anchor': 'middle' }, svg)
          .textContent = bugunMu ? 'bugün' : n <= 7 ? GUN[haftaGunu(td)] : `${td.getDate()} ${AY[td.getMonth()]}`;
      }
    });
    if (V.normal) {
      const nl = s('line', { class: 'normal', x1: SOL, x2: W, y1: Y(V.normal), y2: Y(V.normal) }, svg);
      if (animasyon === 'giris' && !az()) { nl.style.opacity = 0; tween(600, k => { nl.style.opacity = k; }, null, 500); }
    }
    gunler.onceki = yeni;
    gunlerBaslik(isoler, animasyon === 'giris');
    const ileri = bGunler.querySelector('.kd-ileri');
    if (ileri) ileri.disabled = gunler.son >= BUGUN;
    const geri = bGunler.querySelector('.kd-geri');
    if (geri) geri.disabled = gunEkle(gunler.son, -MOD[gunler.mod]) < GUNLER[0].g;
    const etk = bGunler.querySelector('.kd-etiket');
    if (etk) etk.textContent = `${kisaTarih(isoler[0])} – ${isoler[n - 1] === BUGUN ? 'bugün' : kisaTarih(isoler[n - 1])}`;
  }
  function gunlerSec(iso) {
    bGunler.querySelectorAll('rect.cubuk').forEach(r => r.classList.toggle('secili', r.dataset.g === iso));
  }
  function kontrolSatiri(ana, secenekler, aktif, degisti) {
    const k = h('div', 'segmentli', ana);
    k.setAttribute('role', 'group');
    secenekler.forEach(([deger, ad]) => {
      const b = h('button', deger === aktif ? 'on' : '', k, ad);
      b.type = 'button';
      b.setAttribute('aria-pressed', deger === aktif);
      b.onclick = () => {
        k.querySelectorAll('button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b); });
        degisti(deger);
      };
    });
    return k;
  }
  let gunPanelGunler = null;
  if (bGunler) {
    gunPanelGunler = bGunler.querySelector('.gun-panel');
    gunPanelGunler._secici = iso => {
      // seçilen gün pencere dışındaysa pencereyi kaydır
      const isoler = pencereGunleri();
      if (iso < isoler[0] || iso > isoler[isoler.length - 1]) {
        gunler.son = iso > gunEkle(BUGUN, -MOD[gunler.mod] + 1) ? BUGUN : gunEkle(iso, Math.floor(MOD[gunler.mod] / 2));
        if (gunler.son > BUGUN) gunler.son = BUGUN;
        gunlerCiz('gecis');
      }
      gunlerSec(iso);
    };
    const kd = h('div', 'kontrol', null);
    bGunler.insertBefore(kd, bGunler.querySelector('.kutu'));
    kontrolSatiri(kd, [['hafta', 'Hafta'], ['ay', 'Ay'], ['ceyrek', '3 ay']], gunler.mod, m => { gunler.mod = m; gunler.son = BUGUN; gunlerCiz('gecis'); });
    const sag = h('div', 'kaydir', kd);
    const geri = h('button', 'kd-geri', sag, '‹'); geri.type = 'button'; geri.setAttribute('aria-label', 'geri');
    h('span', 'kd-etiket', sag);
    const ileri = h('button', 'kd-ileri', sag, '›'); ileri.type = 'button'; ileri.setAttribute('aria-label', 'ileri');
    geri.onclick = () => { gunler.son = gunEkle(gunler.son, -MOD[gunler.mod]); gunlerCiz('gecis'); };
    ileri.onclick = () => { const y = gunEkle(gunler.son, MOD[gunler.mod]); gunler.son = y > BUGUN ? BUGUN : y; gunlerCiz('gecis'); };
    // kaydırma jesti (mobil)
    let x0 = null;
    const kutuG = bGunler.querySelector('.kutu');
    kutuG.addEventListener('touchstart', e => { x0 = e.touches[0].clientX; }, { passive: true });
    kutuG.addEventListener('touchend', e => {
      if (x0 === null) return;
      const dx = e.changedTouches[0].clientX - x0; x0 = null;
      if (Math.abs(dx) > 60) (dx > 0 ? geri : ileri).click();
    }, { passive: true });
    const nt = bGunler.querySelector('.not');
    nt.textContent = 'Her çubuk bir günün PC odağı; renk gün tipi, kesik çizgi normal gün. Bir güne dokun: o günün şeridi açılır.';
    const gs = h('div', 'gosterge', null);
    [['t-dusuk', 'düşük'], ['t-normal', 'normal'], ['t-iyi', 'iyi'], ['t-bugun-i', 'bugün (sürüyor)'],
      ['i-normal', V.normal ? 'normal gün ' + sadk(V.normal) : 'normal gün']].forEach(([c, m]) => { const sp = h('span', '', gs); h('i', c, sp); sp.appendChild(document.createTextNode(m)); });
    bGunler.insertBefore(gs, gunPanelGunler);
    gunlerCiz(az() ? null : 'bekle');
    gunler.onceki = new Map();
    girince(bGunler, () => gunlerCiz('giris'));
  }

  // ================================================================== 3. HEDEFLER
  const bHedef = document.getElementById('b-hedef');
  function hedefCiz(animasyon) {
    const kutu = bHedef.querySelector('.kutu');
    const hd = (V.hedefler || []).slice(0, 6);
    if (!hd.length) return;
    const W = genislik(kutu), D = dar(W);
    const satir = D ? 56 : 46, SOL = D ? 0 : 220, SAG = D ? 78 : 170;
    const ek = x => (D && x.aralik ? 18 : 0);          // mobilde aralık satırı çubuğun altına: o satır uzar
    const ust = []; let acc = 0;
    hd.forEach(x => { ust.push(acc); acc += satir + ek(x); });
    const H = acc + 4;
    kutu.textContent = '';
    const svg = s('svg', { class: 'grafik', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-label': 'Haftalık hedefler' }, kutu);
    hd.forEach((x, i) => {
      const y0 = ust[i], yb = y0 + (D ? 36 : satir / 2);
      const vals = [x.taban, x.hedef, x.deger].filter(v => v !== null && v !== undefined);
      const vmax = (Math.max(...vals) * 1.15) || 1;
      const x0 = SOL, x1 = W - SAG;
      const X = v => x0 + v / vmax * (x1 - x0);
      const g = s('g', { class: 'h-satir' }, svg);
      const ty = D ? y0 + 14 : yb + 4;
      s('text', { class: 'h-ad', x: 0, y: ty }, g).textContent = x.ad;
      if (x.aralik) s('text', { class: 'h-aralik', x: 0, y: yb + (D ? 22 : 17) }, g).textContent = x.aralik;
      s('line', { class: 'h-iz', x1: x0, x2: x1, y1: yb, y2: yb }, g);
      if (x.taban !== null) s('line', { class: 'h-taban', x1: X(x.taban), x2: X(x.taban), y1: yb - 6, y2: yb + 6 }, g);
      s('line', { class: 'h-hedef', x1: X(x.hedef), x2: X(x.hedef), y1: yb - 8, y2: yb + 8 }, g);
      const deger = s('text', { class: 'h-deger', x: W, y: D ? ty : yb - 1, 'text-anchor': 'end' }, g);
      const alt = s('text', { class: 'h-alt', x: W, y: D ? yb + 4 : yb + 13, 'text-anchor': 'end' }, g);
      alt.textContent = D ? x.durum : `${x.durum} · hedef ${x.hedef_metin}`;
      if (x.deger !== null && x.deger !== undefined) {
        const bas = x.taban !== null ? x.taban : 0;
        const yolc = s('line', { class: 'h-yol ' + x.sinif, x1: X(bas), x2: X(bas), y1: yb, y2: yb }, g);
        const nokta = s('circle', { class: 'h-nokta ' + x.sinif, cx: X(bas), cy: yb, r: 6 }, g);
        const son = () => { yolc.setAttribute('x2', X(x.deger)); nokta.setAttribute('cx', X(x.deger)); };
        if (animasyon === 'giris' && !az()) {
          tween(1000, k => { yolc.setAttribute('x2', lerp(X(bas), X(x.deger), k)); nokta.setAttribute('cx', lerp(X(bas), X(x.deger), k)); }, null, 120 * i, easeIO);
          sayarakYaz(deger, x.metin, 1000 + 120 * i);
        } else if (animasyon === 'bekle') { deger.textContent = ''; }
        else { son(); deger.textContent = x.metin; }
      } else deger.textContent = '—';
      const vur = s('rect', { class: 'vurus', x: 0, y: y0, width: W, height: satir + ek(x) }, g);
      ipBagla(vur, () => [x.ad, `bu hafta ${x.metin}`].concat(x.aralik ? [x.aralik] : [],
        [`taban ${x.taban_metin} → hedef ${x.hedef_metin}`, [x.durum, 'ip-' + x.sinif]]));
    });
  }
  if (bHedef && (V.hedefler || []).length) {
    hedefCiz(az() ? null : 'bekle');
    girince(bHedef, () => hedefCiz('giris'));
  }

  // ================================================================== 4. ZAMAN
  const bZaman = document.getElementById('b-zaman');
  function zamanCiz(animasyon) {
    const kutu = bZaman.querySelector('.kutu');
    const Z = V.zaman;
    const W = genislik(kutu), D = dar(W);
    const SOL = D ? 0 : 156, satir = D ? 58 : 48, bh = 28;
    const H = satir * 2 + 4;
    kutu.textContent = '';
    const svg = s('svg', { class: 'grafik', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-label': 'Agent dikkati kovalara göre' }, kutu);
    [['Bu hafta', Z.bu, Z.bu_n], ['Önceki 4 hafta', Z.onceki, Z.onceki_n]].forEach(([ad, k, n], i) => {
      const y = i * satir + (D ? 20 : 8);
      const ty = D ? y - 6 : y + bh / 2 + 4;
      const t = s('text', { class: 'z-ad', x: 0, y: ty }, svg);
      t.textContent = ad;
      const ts = s('tspan', { class: 'z-n' }, t); ts.textContent = ` · ${n} gün`;
      const top = GRUP.reduce((a, g) => a + (k[g.k] || 0), 0);
      if (!top) return;
      let x = SOL, gecikme = 0;
      const gen = W - SOL;
      GRUP.forEach((g, j) => {
        const pay = (k[g.k] || 0) / top, w = pay * gen;
        if (w <= 0) return;
        const ww = Math.max(0, w - 2), xx = x;
        const r = s('rect', { class: 'k' + (j + 1), x: xx, y, width: ww, height: bh, rx: 3 }, svg);
        let etk = null;
        if (ww >= 34) {
          etk = s('text', { class: 'z-etk' + (j === 2 || j === 3 ? ' koyu' : ''), x: xx + ww / 2, y: y + bh / 2 + 4, 'text-anchor': 'middle' }, svg);
          etk.textContent = '%' + Math.round(pay * 100);
        }
        if (animasyon && !az()) {
          r.setAttribute('width', 0);
          if (etk) etk.style.opacity = 0;
          if (animasyon === 'giris') {
            tween(450, q => r.setAttribute('width', ww * q), () => { if (etk) tween(250, q => { etk.style.opacity = q; }); }, 250 * i + gecikme, t => t);
            gecikme += 450 * pay + 40;
          }
        }
        ipBagla(r, () => [g.ad, `%${Math.round(pay * 100)} · günde ${sadk((k[g.k] || 0) / Math.max(1, n))}`, [ad.toLowerCase(), 'ip-alt']]);
        x += w;
      });
    });
  }
  if (bZaman && V.zaman) {
    zamanCiz(az() ? null : 'bekle');
    girince(bZaman, () => zamanCiz('giris'));
  }

  // ================================================================== 5. TAKVİM + OYNAT
  const bTakvim = document.getElementById('b-takvim');
  const takvim = { kareler: new Map(), oynuyor: null };
  const HAFTA = 13;
  function takvimGunleri() {
    const b = tarih(BUGUN);
    const pzt = new Date(b); pzt.setDate(b.getDate() - haftaGunu(b) - 7 * (HAFTA - 1));
    const out = [];
    for (let w = 0; w < HAFTA; w++) {
      const hafta = [];
      for (let i = 0; i < 7; i++) { const d = new Date(pzt); d.setDate(pzt.getDate() + w * 7 + i); hafta.push(isoYap(d)); }
      out.push(hafta);
    }
    return out;
  }
  const kareTipi = iso => (iso > BUGUN ? 'gelecek' : iso === BUGUN ? 'bugun' : gunBilgi(iso).tip);
  function takvimSayac(say) {
    const el = bTakvim.querySelector('.oy-sayac');
    if (!el) return;
    el.textContent = '';
    [['iyi', 't-iyi'], ['normal', 't-normal'], ['dusuk', 't-dusuk'], ['yok', 't-yok']].forEach(([k, c]) => {
      const sp = h('span', '', el); h('i', c, sp);
      h('b', '', sp, String(say[k] || 0));
      sp.appendChild(document.createTextNode(' ' + ({ iyi: 'iyi', normal: 'normal', dusuk: 'düşük', yok: 'PC yok' })[k]));
    });
  }
  function takvimBaslik(ilk) {
    const say = {};
    let bu = 0;
    const hafta = takvimGunleri();
    hafta.forEach((hf, w) => hf.forEach(iso => {
      const t = kareTipi(iso); say[t] = (say[t] || 0) + 1;
      if (w === HAFTA - 1 && t === 'iyi') bu++;
    }));
    let m = `Son ${HAFTA} haftada ${say.iyi || 0} iyi, ${say.dusuk || 0} düşük gün`;
    if (say.yok) m += ` ve ${say.yok} PC'siz gün`;
    m += `; bu hafta ${bu} iyi gün.`;
    sayarakYaz(bTakvim.querySelector('h2'), m, ilk ? 1100 : 0);
    return say;
  }
  function takvimCiz(mod) {
    const kutu = bTakvim.querySelector('.kutu');
    const W = genislik(kutu), D = dar(W);
    const SOL = 30, UST = 18, ara = D ? 3 : 4;
    const kare = Math.min(30, (W - SOL) / HAFTA - ara);
    const H = UST + 7 * (kare + ara);
    kutu.textContent = '';
    const svg = s('svg', { class: 'grafik takvim', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-label': 'Gün tipi takvimi' }, kutu);
    for (let i = 0; i < 7; i += 2) s('text', { class: 'eksen', x: 0, y: UST + i * (kare + ara) + kare / 2 + 4 }, svg).textContent = GUN[i];
    takvim.kareler = new Map();
    const hafta = takvimGunleri();
    hafta.forEach((hf, w) => {
      const x = SOL + w * (kare + ara);
      const d0 = tarih(hf[0]);
      if (w === 0 || d0.getDate() <= 7) s('text', { class: 'eksen', x, y: 11 }, svg).textContent = AY[d0.getMonth()];
      hf.forEach((iso, i) => {
        const y = UST + i * (kare + ara);
        const tip = kareTipi(iso);
        const r = s('rect', { class: 'kare t-' + (mod === 'bos' && tip !== 'gelecek' ? 'bos' : tip), x, y, width: kare, height: kare, rx: 4 }, svg);
        r.dataset.g = iso;
        takvim.kareler.set(iso, r);
        if (tip !== 'gelecek') {
          ipBagla(r, () => gunSatirlari(iso));
          r.addEventListener('click', () => { takvimSec(iso); gunAc(gunPanelTakvim, iso, r); });
        }
        if (gunPanelTakvim && gunPanelTakvim._iso === iso) r.classList.add('secili');
      });
    });
  }
  function takvimSec(iso) { takvim.kareler.forEach((r, g) => r.classList.toggle('secili', g === iso)); }
  function takvimGiris() {
    // sütun sütun beliren kareler (oynatın kısa hâli)
    const sira = takvimGunleri().flat().filter(iso => iso <= BUGUN);
    sira.forEach((iso, i) => {
      const r = takvim.kareler.get(iso);
      setTimeout(() => { r.setAttribute('class', 'kare pop t-' + kareTipi(iso)); }, az() ? 0 : 8 * i);
    });
  }
  function oynat() {
    const btn = bTakvim.querySelector('.oy-dugme');
    if (takvim.oynuyor) { clearInterval(takvim.oynuyor); takvim.oynuyor = null; btn.textContent = '▶ Devam'; btn.classList.remove('oynuyor'); return; }
    const sira = takvimGunleri().flat().filter(iso => iso <= BUGUN);
    if (!takvim.indeks || takvim.indeks >= sira.length) {
      takvim.indeks = 0; takvim.say = {};
      takvim.kareler.forEach((r, iso) => { if (iso <= BUGUN) r.setAttribute('class', 'kare t-bos'); });
      takvimSayac({});
    }
    btn.textContent = '❚❚ Durdur'; btn.classList.add('oynuyor');
    const tarihEl = bTakvim.querySelector('.oy-tarih');
    takvim.oynuyor = setInterval(() => {
      const iso = sira[takvim.indeks];
      const tip = kareTipi(iso);
      const r = takvim.kareler.get(iso);
      r.setAttribute('class', 'kare pop t-' + tip);
      if (tip !== 'bugun') takvim.say[tip] = (takvim.say[tip] || 0) + 1;
      takvimSayac(takvim.say);
      const d = tarih(iso);
      tarihEl.textContent = `${d.getDate()} ${AY_UZUN[d.getMonth()]}`;
      takvim.indeks++;
      if (takvim.indeks >= sira.length) {
        clearInterval(takvim.oynuyor); takvim.oynuyor = null;
        btn.textContent = '▶ Tekrar oynat'; btn.classList.remove('oynuyor');
        tarihEl.textContent = 'bugün';
      }
    }, 60);
  }
  let gunPanelTakvim = null;
  if (bTakvim) {
    gunPanelTakvim = bTakvim.querySelector('.gun-panel');
    gunPanelTakvim._secici = iso => takvimSec(iso);
    const oy = h('div', 'oynat', null);
    bTakvim.insertBefore(oy, bTakvim.querySelector('.kutu'));
    const btn = h('button', 'oy-dugme', oy, '▶ Son 3 ayı oynat'); btn.type = 'button';
    btn.onclick = oynat;
    h('span', 'oy-tarih', oy, '');
    h('div', 'oy-sayac', oy);
    bTakvim.querySelector('.not').textContent = `Her kare bir gün; renk günün odağına göre (normal gün = son 28 PC gününün medyanı${V.normal ? ', ' + sadk(V.normal) : ''}). Bir kareye dokun: o günün şeridi açılır.`;
    const say = takvimBaslik(false);
    takvimSayac(say);
    takvimCiz(az() ? null : 'bos');
    girince(bTakvim, () => { takvimBaslik(true); takvimGiris(); });
  }

  // ================================================================== 6. HARİTA (gün gömmesi)
  const bHarita = document.getElementById('b-harita');
  const harita = { renk: 'tip', i: 0, oynuyor: null };
  const NOK = (V.harita && V.harita.noktalar) || [];
  function haritaTip(p) { return p.g === BUGUN ? 'bugun' : gunBilgi(p.g).tip; }
  function haritaCiz() {
    const kutu = bHarita.querySelector('.kutu');
    const W = genislik(kutu), D = dar(W);
    const P = 18;
    const xs = NOK.map(p => p.x), ys = NOK.map(p => p.y);
    const [ax, bx, ay, by] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const oran = (by - ay || 1) / (bx - ax || 1);
    const H = Math.round(Math.max(220, Math.min(D ? W * 1.1 : 460, (W - 2 * P) * oran + 2 * P)));
    const k = Math.min((W - 2 * P) / (bx - ax || 1), (H - 2 * P) / (by - ay || 1));
    const ox = (W - (bx - ax) * k) / 2, oy = (H - (by - ay) * k) / 2;
    const X = v => ox + (v - ax) * k, Y = v => H - (oy + (v - ay) * k);
    kutu.textContent = '';
    const svg = s('svg', { class: 'grafik harita', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-label': 'Gün haritası' }, kutu);
    harita.iz = s('path', { class: 'iz' }, svg);
    harita.dots = NOK.map(p => {
      const c = s('circle', { class: 'nokta', cx: X(p.x), cy: Y(p.y), r: D ? 4.5 : 5.5 }, svg);
      ipBagla(c, () => {
        const sat = gunSatirlari(p.g);
        return sat;
      });
      c.addEventListener('click', () => { harita.i = NOK.indexOf(p); haritaGuncelle(true); });
      return c;
    });
    harita.secHalka = s('circle', { class: 'halka', r: 11 }, svg);
    harita.secYazi = s('text', { class: 'halka-yazi' }, svg);
    harita.X = X; harita.Y = Y; harita.W = W;
    haritaGuncelle(false);
  }
  function haritaRenk(p) {
    if (harita.renk === 'kume') return 'c' + ((p.c % 7) + 1);
    return 't-' + haritaTip(p);
  }
  function haritaGuncelle(kaydir) {
    const i = harita.i;
    NOK.forEach((p, j) => {
      const c = harita.dots[j];
      let cls = 'nokta ' + haritaRenk(p);
      if (j > i) cls += ' gizli';
      else if (j < i - 30) cls += ' soluk';
      c.setAttribute('class', cls);
    });
    const izN = NOK.slice(Math.max(0, i - 4), i + 1);
    harita.iz.setAttribute('d', izN.length > 1 ? 'M' + izN.map(p => `${harita.X(p.x).toFixed(1)},${harita.Y(p.y).toFixed(1)}`).join('L') : '');
    const p = NOK[i];
    if (p) {
      const cx = harita.X(p.x), cy = harita.Y(p.y);
      harita.secHalka.setAttribute('cx', cx); harita.secHalka.setAttribute('cy', cy);
      const sag = cx < harita.W - 120;
      harita.secYazi.setAttribute('x', cx + (sag ? 16 : -16));
      harita.secYazi.setAttribute('y', cy + 4);
      harita.secYazi.setAttribute('text-anchor', sag ? 'start' : 'end');
      harita.secYazi.textContent = kisaTarih(p.g);
    }
    const sl = bHarita.querySelector('.h-kaydirici');
    if (sl && kaydir) sl.value = i;
    // alt cümle: son 30 günde baskın tip
    const pencere = NOK.slice(Math.max(0, i - 29), i + 1);
    const say = {};
    pencere.forEach(q => { say[q.c] = (say[q.c] || 0) + 1; });
    const enC = Object.keys(say).sort((a, b) => say[b] - say[a])[0];
    const cap = bHarita.querySelector('.h-cumle');
    if (cap && p) cap.textContent = `${kisaTarih(pencere[0].g)} – ${kisaTarih(p.g)}: en sık “${KUME[enC] || '—'}” (${say[enC]} gün)`;
  }
  function haritaGosterge() {
    const g = bHarita.querySelector('.h-gosterge');
    g.textContent = '';
    const liste = harita.renk === 'kume'
      ? KUME.map((ad, j) => ['c' + ((j % 7) + 1), ad])
      : [['t-dusuk', 'düşük'], ['t-normal', 'normal'], ['t-iyi', 'iyi'], ['t-yok', 'PC yok']];
    liste.forEach(([c, m]) => { const sp = h('span', '', g); h('i', c, sp); sp.appendChild(document.createTextNode(m)); });
  }
  function haritaOynat(btn) {
    if (harita.oynuyor) { clearInterval(harita.oynuyor); harita.oynuyor = null; btn.textContent = '▶'; btn.classList.remove('oynuyor'); return; }
    if (harita.i >= NOK.length - 1) harita.i = 0;
    btn.textContent = '❚❚'; btn.classList.add('oynuyor');
    harita.oynuyor = setInterval(() => {
      harita.i = Math.min(NOK.length - 1, harita.i + 1);
      haritaGuncelle(true);
      if (harita.i >= NOK.length - 1) { clearInterval(harita.oynuyor); harita.oynuyor = null; btn.textContent = '▶'; btn.classList.remove('oynuyor'); }
    }, 70);
  }
  if (bHarita && NOK.length > 3) {
    const kd = h('div', 'kontrol', null);
    bHarita.insertBefore(kd, bHarita.querySelector('.kutu'));
    kontrolSatiri(kd, [['tip', 'Renk: gün tipi'], ['kume', 'Renk: küme']], harita.renk, m => { harita.renk = m; haritaGuncelle(false); haritaGosterge(); });
    harita.i = NOK.length - 1;
    haritaCiz();
    const alt = h('div', 'h-alt-satir', null);
    bHarita.appendChild(alt);
    const btn = h('button', 'oy-dugme kucuk', alt, '▶'); btn.type = 'button'; btn.setAttribute('aria-label', 'haritayı oynat');
    btn.onclick = () => haritaOynat(btn);
    const sl = h('input', 'h-kaydirici', alt);
    sl.type = 'range'; sl.min = 0; sl.max = NOK.length - 1; sl.value = harita.i; sl.setAttribute('aria-label', 'tarih');
    sl.addEventListener('input', () => { harita.i = +sl.value; haritaGuncelle(false); });
    h('p', 'h-cumle', bHarita);
    h('div', 'gosterge h-gosterge', bHarita);
    haritaGosterge();
    haritaGuncelle(false);
    girince(bHarita, () => {
      if (az()) return;
      harita.i = 0; haritaGuncelle(true);
      const hedefI = NOK.length - 1;
      tween(1800, k => { harita.i = Math.round(k * hedefI); haritaGuncelle(true); }, null, 100, easeIO);
    });
  } else if (bHarita) {
    bHarita.querySelector('.kutu').textContent = 'Gün haritası için veri yok.';
  }

  // ------------------------------------------------------------------ yeniden boyut
  let sonW = window.innerWidth, zam = null;
  window.addEventListener('resize', () => {
    clearTimeout(zam);
    zam = setTimeout(() => {
      if (Math.abs(window.innerWidth - sonW) < 24) return;
      sonW = window.innerWidth;
      if (bugun.cizildi) bugunCiz(null);
      if (bGunler) { gunler.onceki = new Map(); gunlerCiz(null); }
      if (bHedef && (V.hedefler || []).length) hedefCiz(null);
      if (bZaman && V.zaman) zamanCiz(null);
      if (bTakvim && !takvim.oynuyor) takvimCiz(null);
      if (bHarita && NOK.length > 3) haritaCiz();
    }, 180);
  });
})();
