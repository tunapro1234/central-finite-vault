// Yarını kur (PLAN §4.4): yerel düzenleme → POST /api/plan. Veri data-* özniteliklerinden (CSP: satır içi script yok).
// Masaüstünde şerit blokları sürüklenir (kenardan boyu değişir), 15 dk'ya yapışır; mobilde ±15 düğmeleri.
// Klavye: şerit bloğu seçiliyken ← → kaydırır, Shift+← → bitişi değiştirir, Delete kaldırır.
import { sure, saat } from "./bicim.js";

const kok = document.getElementById("plan");
const $ = id => document.getElementById(id);
const KATLAR = ["Ders", "Üretim", "Operasyon", "Öğrenme", "Diğer"];
const SINIF = { "Ders": "ders", "Üretim": "uretim", "Operasyon": "operasyon", "Öğrenme": "ogrenme", "Diğer": "diger" };
const EN_COK = 12, CEYREK = 0.25;
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const sayiYa = v => (v === "" || v == null ? null : +v);

if (kok) kur();

function kur() {
  const d = kok.dataset;
  const S = {
    g: d.g, bloklar: JSON.parse(d.bloklar || "[]"), takvim: JSON.parse(d.takvim || "[]"),
    lo: sayiYa(d.lo), hi: sayiYa(d.hi), bit: +d.eksen.split(",")[1], kaydedildi: d.kaydedildi === "1",
    surum: +d.surum || 0, kat: d.kat || "Üretim", ilk: +d.ilk, t: sayiYa(d.t), kirli: false, sayac: 0,
  };
  const CARPI = $("p-liste").querySelector(".b-sil svg")?.outerHTML
    || '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>';

  // ---------------------------------------------------------------- hesap
  const toplam = () => Math.round(S.bloklar.reduce((s, b) => s + (b.b - b.a) * 60, 0));
  const olcek = tp => 60 * Math.ceil(Math.max(360, (S.hi ?? 0) + 60, tp + 30) / 60);
  const eksenBas = () => Math.max(0, Math.min(6, Math.floor(Math.min(6, ...S.bloklar.map(b => b.a), ...S.takvim.map(e => e.a)))));
  function kisaltSayisi() {
    if (S.hi == null) return 0;
    let asim = toplam() - S.hi, k = 0;
    if (asim <= 0) return 0;
    for (const b of [...S.bloklar].sort((x, y) => (y.b - y.a) - (x.b - x.a))) {
      k++; asim -= (b.b - b.a) * 60 - 15;
      if (asim <= 0) break;
    }
    return k;
  }
  const sirala = () => S.bloklar.sort((x, y) => x.a - y.a);
  function komsu(id) {
    const i = S.bloklar.findIndex(b => b.id === id);
    return { b: S.bloklar[i], min: i > 0 ? S.bloklar[i - 1].b : 0, max: i < S.bloklar.length - 1 ? S.bloklar[i + 1].a : 24 };
  }
  const kis = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const q = x => Math.round(x * 4) / 4;

  // ---------------------------------------------------------------- çizim (yarin.py ile aynı biçim)
  let A0 = eksenBas();
  const yz = (x, a0, a1) => `${Math.max(0, Math.min(100, 100 * (x - a0) / (a1 - a0))).toFixed(3)}%`;
  const gn = (a, b, a0, a1) => `${Math.max(0, Math.min(100, 100 * (b - a) / (a1 - a0))).toFixed(3)}%`;
  const etiket = b => `${b.kat} ${saat(b.a)}–${saat(b.b)}, oklarla 15 dk kaydır`;

  function seritCiz(yeni) {
    A0 = eksenBas();
    const a0 = A0, a1 = S.bit;
    const plan = $("p-plan");
    plan.style.setProperty("--n", a1 - a0);
    plan.innerHTML = S.bloklar.map(b =>
      `<button type="button" class="p-blok k-${SINIF[b.kat] || "diger"}${S.kaydedildi ? "" : " oneri"}${b.id === yeni ? " yeni" : ""}" `
      + `data-id="${esc(b.id)}" style="left:${yz(b.a, a0, a1)};width:${gn(b.a, b.b, a0, a1)}" aria-label="${esc(etiket(b))}">`
      + `<span>${esc(b.kat)}</span></button>`).join("");
    kok.querySelector(".p-takvim").innerHTML = S.takvim.filter(e => e.b > a0).map(e =>
      `<span class="t-blok" style="left:${yz(e.a, a0, a1)};width:${gn(e.a, e.b, a0, a1)}"><em>${esc(e.ad)}</em></span>`).join("");
    const ilkEt = a0 + ((3 - (a0 % 3)) % 3), et = [];
    for (let h = ilkEt; h <= a1; h += 3) et.push(`<span style="left:${yz(h, a0, a1)}">${String(h).padStart(2, "0")}</span>`);
    kok.querySelector(".p-eksen").innerHTML = et.join("");
    const sm = kok.querySelector(".p-simdi");
    if (sm && S.t != null) sm.style.left = yz(S.t, a0, a1);
  }
  function satir(b, yeni) {
    const i = esc(b.id), dk = Math.round((b.b - b.a) * 60);
    const sec = KATLAR.map(k => `<option${k === b.kat ? " selected" : ""}>${esc(k)}</option>`).join("");
    const dg = (uc, dd, et, ad) => `<button type="button" class="b-dugme" data-id="${i}" data-uc="${uc}" data-d="${dd}" aria-label="${ad}">${et}</button>`;
    return `<li class="blok${yeni ? " yeni" : ""}" data-id="${i}"><span class="b-saat">${saat(b.a)}–${saat(b.b)}</span>`
      + `<span class="b-dk">${sure(dk)}</span>`
      + `<select class="b-kat k-${SINIF[b.kat] || "diger"}" data-id="${i}" aria-label="Kategori">${sec}</select>`
      + `<span class="b-ayar b-ayar-a" role="group" aria-label="Başlangıç"><span class="b-et">başla</span>`
      + dg("a", -1, "−15", "Başlangıcı 15 dk erkene al") + dg("a", 1, "+15", "Başlangıcı 15 dk geciktir") + `</span>`
      + `<span class="b-ayar b-ayar-b" role="group" aria-label="Bitiş"><span class="b-et">bitir</span>`
      + dg("b", -1, "−15", "Bitişi 15 dk erkene al") + dg("b", 1, "+15", "Bitişi 15 dk uzat") + `</span>`
      + `<button type="button" class="b-sil" data-id="${i}" aria-label="Bloğu kaldır">${CARPI}</button></li>`;
  }
  function listeCiz(yeni) {
    $("p-liste").innerHTML = S.bloklar.map(b => satir(b, b.id === yeni)).join("");
    $("p-bos").hidden = S.bloklar.length > 0;
    $("p-ekle").disabled = S.bloklar.length >= EN_COK;
  }
  function satirGuncelle(b) {        // sürüklerken: liste satırını yeniden kurmadan saat/süre yazısı
    const li = $("p-liste").querySelector(`li[data-id="${CSS.escape(b.id)}"]`);
    if (!li) return;
    li.querySelector(".b-saat").textContent = `${saat(b.a)}–${saat(b.b)}`;
    li.querySelector(".b-dk").textContent = sure(Math.round((b.b - b.a) * 60));
  }
  function ozetCiz() {
    const tp = toplam(), o = olcek(tp), k = kisaltSayisi();
    $("p-toplam").textContent = sure(tp);
    const dl = $("pb-dolgu");
    dl.style.setProperty("--s", Math.min(1, tp / o).toFixed(4));
    dl.classList.toggle("asti", k > 0);
    const bant = $("pb-bant"), et = $("pb-et-aralik");
    if (bant && S.lo != null) {
      bant.style.setProperty("--x", `${(100 * S.lo / o).toFixed(2)}%`);
      bant.style.setProperty("--w", `${(100 * (S.hi - S.lo) / o).toFixed(2)}%`);
      if (et) et.style.setProperty("--x", `${(100 * (S.lo + S.hi) / 2 / o).toFixed(2)}%`);
    }
    $("pb-son").textContent = `${o / 60} sa`;
    const as = $("p-asim");
    as.hidden = !k;
    as.textContent = k ? `Planladığın ${sure(tp)} · aralığın üstünde: ${k} bloğu kısalt` : "";
  }
  function durumYaz(metin, tur = "") {
    const p = $("p-durum");
    p.textContent = metin;
    p.className = "p-durum" + (tur ? " " + tur : "");
  }
  function notCiz() {
    const n = $("p-oneri-not");
    n.hidden = S.kaydedildi;
    if (S.kirli && S.kaydedildi) durumYaz("Kaydedilmemiş değişiklik");
  }
  function odakKoru(fn) {
    const a = document.activeElement, id = a?.dataset?.id;
    const sec = !id ? null : a.classList.contains("p-blok") ? `.p-blok[data-id="${CSS.escape(id)}"]`
      : a.classList.contains("b-kat") ? `.b-kat[data-id="${CSS.escape(id)}"]`
      : a.classList.contains("b-dugme") ? `.b-dugme[data-id="${CSS.escape(id)}"][data-uc="${a.dataset.uc}"][data-d="${a.dataset.d}"]`
      : null;
    fn();
    if (sec) kok.querySelector(sec)?.focus({ preventScroll: true });
  }
  function ciz(yeni) {
    odakKoru(() => { seritCiz(yeni); listeCiz(yeni); });
    ozetCiz(); notCiz();
  }
  function degisti(yeni) { S.kirli = true; sirala(); ciz(yeni); }

  // ---------------------------------------------------------------- düzenleme
  function tasi(id, dq) {
    const { b, min, max } = komsu(id), dur = b.b - b.a;
    const a = kis(q(b.a + dq * CEYREK), Math.max(min, 0), max - dur);
    if (a === b.a) return false;
    b.a = a; b.b = a + dur;
    return true;
  }
  function uc(id, u, dq) {
    const { b, min, max } = komsu(id);
    if (u === "a") {
      const a = kis(q(b.a + dq * CEYREK), min, b.b - CEYREK);
      if (a === b.a) return false;
      b.a = a;
    } else {
      const s = kis(q(b.b + dq * CEYREK), b.a + CEYREK, max);
      if (s === b.b) return false;
      b.b = s;
    }
    return true;
  }
  function bosluk(bas, uzun) {     // [bas, 24) içinde ilk ≥ uzun boşluk (plan + takvim dolu)
    const dolu = [...S.bloklar, ...S.takvim].map(x => [x.a, x.b]).sort((x, y) => x[0] - y[0]);
    let im = bas;
    for (const [a, b] of dolu) {
      if (b <= im) continue;
      if (a - im >= uzun - 1e-9) return im;
      im = Math.max(im, b);
    }
    return 24 - im >= uzun - 1e-9 ? im : null;
  }
  function ekle() {
    if (S.bloklar.length >= EN_COK) return;
    const bas = Math.ceil(S.ilk * 4 - 1e-9) / 4;
    for (const uzun of [1, 0.5, CEYREK]) {
      const a = bosluk(bas, uzun) ?? bosluk(A0, uzun);
      if (a == null) continue;
      const id = ("n" + Date.now().toString(36).slice(-7) + (S.sayac++).toString(36)).slice(0, 12);
      S.bloklar.push({ id, a, b: a + uzun, kat: S.kat });
      degisti(id);
      return;
    }
    durumYaz("Boş yer yok: önce bir bloğu kısalt");
  }

  kok.addEventListener("click", e => {
    const dg = e.target.closest(".b-dugme");
    if (dg) { if (uc(dg.dataset.id, dg.dataset.uc, +dg.dataset.d)) degisti(); return; }
    const sl = e.target.closest(".b-sil");
    if (sl) {
      const i = S.bloklar.findIndex(b => b.id === sl.dataset.id);
      if (i >= 0) {
        S.bloklar.splice(i, 1);
        degisti();
        const kalan = $("p-liste").querySelectorAll(".b-sil");
        (kalan[Math.min(i, kalan.length - 1)] || $("p-ekle")).focus({ preventScroll: true });
      }
    }
  });
  kok.addEventListener("change", e => {
    const s = e.target.closest(".b-kat");
    if (!s) return;
    const b = S.bloklar.find(x => x.id === s.dataset.id);
    if (b && KATLAR.includes(s.value)) { b.kat = s.value; degisti(); }
  });
  $("p-ekle").addEventListener("click", ekle);
  $("p-kaydet").addEventListener("click", kaydet);

  // klavye: şerit bloğu
  $("p-plan").addEventListener("keydown", e => {
    const el = e.target.closest(".p-blok");
    if (!el) return;
    const id = el.dataset.id;
    let ok = false;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const d = e.key === "ArrowLeft" ? -1 : 1;
      ok = e.shiftKey ? uc(id, "b", d) : tasi(id, d);
      e.preventDefault();
    } else if (e.key === "Delete" || e.key === "Backspace") {
      S.bloklar = S.bloklar.filter(b => b.id !== id); ok = true; e.preventDefault();
    }
    if (ok) degisti();
  });

  // sürükleme (fare/kalem; dokunmada ±15 düğmeleri)
  let sur = null;
  $("p-plan").addEventListener("pointerdown", e => {
    const el = e.target.closest(".p-blok");
    if (!el || e.pointerType === "touch" || e.button !== 0) return;
    const r = el.getBoundingClientRect(), alan = $("p-alan").getBoundingClientRect();
    const b = S.bloklar.find(x => x.id === el.dataset.id);
    if (!b) return;
    const x = e.clientX - r.left;
    const kip = x <= 8 ? "a" : x >= r.width - 8 ? "b" : "tasi";
    sur = { el, b, kip, x0: e.clientX, a: b.a, s: b.b, hpp: (S.bit - A0) / alan.width, oynadi: false };
    el.setPointerCapture(e.pointerId);
    el.classList.add("surukle");
    e.preventDefault();
    el.focus({ preventScroll: true });
  });
  $("p-plan").addEventListener("pointermove", e => {
    if (!sur) return;
    const dx = e.clientX - sur.x0;
    if (Math.abs(dx) > 3) sur.oynadi = true;
    const dq = Math.round(dx * sur.hpp * 4);
    const { b } = sur;
    const { min, max } = komsu(b.id);
    if (sur.kip === "tasi") {
      const dur = sur.s - sur.a, a = kis(sur.a + dq * CEYREK, Math.max(min, A0), Math.min(max, S.bit) - dur);
      b.a = a; b.b = a + dur;
    } else if (sur.kip === "a") {
      b.a = kis(sur.a + dq * CEYREK, Math.max(min, A0), b.b - CEYREK);
    } else {
      b.b = kis(sur.s + dq * CEYREK, b.a + CEYREK, Math.min(max, S.bit));
    }
    sur.el.style.left = yz(b.a, A0, S.bit);
    sur.el.style.width = gn(b.a, b.b, A0, S.bit);
    sur.el.setAttribute("aria-label", etiket(b));
    satirGuncelle(b);
    ozetCiz();
  });
  const birak = () => {
    if (!sur) return;
    const { b, a, s } = sur;
    sur.el.classList.remove("surukle");
    sur = null;
    if (b.a !== a || b.b !== s) degisti();
  };
  $("p-plan").addEventListener("pointerup", birak);
  $("p-plan").addEventListener("pointercancel", birak);

  // ---------------------------------------------------------------- kayıt
  async function kaydet() {
    const btn = $("p-kaydet");
    btn.disabled = true;
    durumYaz("Kaydediliyor…");
    try {
      const r = await fetch("/api/plan", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ g: S.g, bloklar: S.bloklar.map(({ id, a, b, kat }) => ({ id, a, b, kat })) }),
      });
      if (r.status === 401) return location.assign("/login");
      if (!r.ok) {
        let neden = "";
        try { neden = (await r.json()).hata || ""; } catch { /* gövde yok */ }
        durumYaz(`Kaydedilemedi${neden ? ": " + neden : ""}`, "hata");
        return;
      }
      const j = await r.json();
      S.bloklar = j.bloklar; S.kaydedildi = true; S.kirli = false; S.surum = j.surum || S.surum + 1;
      sirala(); ciz();
      durumYaz(`Kaydedildi · ${S.surum}. sürüm`, "ok");
    } catch {
      durumYaz("Bağlantı yok · kaydedilemedi", "hata");
    } finally {
      btn.disabled = false;
    }
  }
  addEventListener("beforeunload", e => { if (S.kirli) e.preventDefault(); });

  ciz();
}
