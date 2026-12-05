// Bugün canlı katmanı: /api/kokpit (ETag, 60 sn, görünürken) · /api/simdi (30 sn) · NumberFlow · sekme başlığı · favicon halkası.
// Hareket yalnız veri değişince; ara kareler gerçek değer. prefers-reduced-motion'da hiç.
import "./vendor/number-flow-0.6.2.min.js";
import { sure } from "./bicim.js";

const NONCE = document.body.dataset.nonce || "";
const kok = document.getElementById("bugun");
const az = matchMedia("(prefers-reduced-motion: reduce)");
const $ = id => document.getElementById(id);
const G = kok?.dataset.g, BUGUN = kok?.dataset.bugun === "1";
let etag = kok?.dataset.etag || null, onceki = {}, sonVeri = $("tazelik-saat")?.textContent || null;

// ------------------------------------------------------------------ NumberFlow (SSR rakamı → canlı öğe)
function nfKur(kap) {
  kap.querySelectorAll("span.nf").forEach(s => {
    const el = document.createElement("number-flow");
    el.nonce = NONCE;
    el.animated = !az.matches;
    s.replaceWith(el);
    el.update(+s.dataset.v);
  });
}
function parcala(dk) {
  if (dk == null) return null;
  const sa = Math.floor(dk / 60), d = dk % 60;
  return sa ? [[sa, "sa"], [d, "dk"]] : [[d, "dk"]];
}
function sayiGuncelle(dk) {
  const kap = $("sayi-ic");
  if (!kap) return;
  const p = parcala(dk), mevcut = kap.querySelectorAll("number-flow");
  if (p && mevcut.length === p.length) {
    p.forEach(([v], i) => { mevcut[i].animated = !az.matches; mevcut[i].update(v); });
    return;
  }
  kap.innerHTML = p ? p.map(([v, b]) => `<span class="nf" data-v="${v}">${v}</span><span class="birim">${b}</span>`).join(" ")
    : '<span class="sayi-bos">—</span>';
  nfKur(kap);
}

// ------------------------------------------------------------------ çevre: sekme başlığı + favicon halkası
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
function halka(oran) {
  const c = document.createElement("canvas");
  c.width = c.height = 32;
  const x = c.getContext("2d");
  x.lineWidth = 5;
  x.strokeStyle = css("--line-2");
  x.beginPath(); x.arc(16, 16, 12, 0, Math.PI * 2); x.stroke();
  if (oran != null && oran > 0) {
    x.strokeStyle = css("--accent");
    x.lineCap = "round";
    x.beginPath(); x.arc(16, 16, 12, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * Math.min(1, oran)); x.stroke();
  }
  let l = document.querySelector('link[rel="icon"]');
  if (!l) { l = document.createElement("link"); l.rel = "icon"; document.head.append(l); }
  l.type = "image/png"; l.href = c.toDataURL("image/png");
}
function baslik(t) { if (!blokBaslik()) document.title = t; }

// ------------------------------------------------------------------ tazelik noktası
function tazelik(saat, taze, kopuk = false) {
  const el = $("tazelik");
  if (!el) return;
  el.classList.toggle("kopuk", kopuk);
  el.classList.toggle("taze", !!taze && !kopuk);
  if (kopuk) { $("tazelik-saat").textContent = `bağlantı yok · ${sonVeri || "—"}`; return; }
  if (saat && saat !== sonVeri) {
    sonVeri = saat;
    $("tazelik-saat").textContent = saat;
    if (!az.matches) {             // yeni veri: bir kez atar (döngü yok)
      el.classList.remove("atti"); void el.offsetWidth; el.classList.add("atti");
    }
  } else if (saat) $("tazelik-saat").textContent = saat;
}

// ------------------------------------------------------------------ yoklama
function bulletGuncelle(html) {
  const yeni = document.createElement("div");
  yeni.innerHTML = html;
  const kap = $("p-bullet"), eskiD = kap.querySelector(".bullet-dolgu"), yeniD = yeni.querySelector(".bullet-dolgu");
  if (eskiD && yeniD && kap.querySelectorAll(".bullet-iz>span").length === yeni.querySelectorAll(".bullet-iz>span").length) {
    // aynı yapı: yalnız değerleri taşı → dolgu scaleX ile kayar (ara kare gerçek değer)
    kap.querySelectorAll(".bullet-iz>span").forEach((s, i) => s.setAttribute("style", yeni.querySelectorAll(".bullet-iz>span")[i].getAttribute("style")));
    kap.querySelector(".bullet-et").replaceWith(yeni.querySelector(".bullet-et"));
  } else kap.innerHTML = html;
}
function uygula(d) {
  const v = d.v;
  const durum = $("durum");
  durum.querySelector(".nokta").className = `nokta n-${v.durum}`;
  $("durum-ad").textContent = v.durum_ad;
  cip(v.simdi_kat, v.suren);
  sayiGuncelle(v.odak);
  $("kiyas").textContent = v.kiyas;
  if (!secili) $("bilgi").textContent = v.bilgi;
  for (const [ad, html] of Object.entries(d.parca)) {
    if (onceki[ad] === html) continue;
    if (ad === "bullet") bulletGuncelle(html);
    else if (ad === "oneri") { if (!blokAcik()) oneriKoy(html, onceki.oneri !== undefined); }
    else if (ad === "serit") { $("p-serit").innerHTML = html; seritBagla(); }
    else { const k = $(`p-${ad}`); if (k) k.innerHTML = html; }
    onceki[ad] = html;
  }
  tazelik(v.son_veri, v.taze);
  baslik(v.sekme);
  halka(v.halka);
}
async function yokla() {
  if (document.hidden || !BUGUN) return;
  try {
    const r = await fetch(`/api/kokpit?g=${G}`, { headers: etag ? { "If-None-Match": etag } : {}, cache: "no-store" });
    if (r.status === 304) return tazelik(sonVeri, $("tazelik")?.classList.contains("taze"));
    if (r.status === 401) return location.assign("/login");
    if (!r.ok) throw new Error(r.status);
    etag = r.headers.get("ETag");
    uygula(await r.json());
  } catch { tazelik(null, false, true); }
}
function cip(kat, suren) {
  const c = $("simdi-cip"), s = $("suren");
  const metin = kat ? `şu an: ${kat.ad}` : "";
  if (c && c.textContent !== metin) {
    const koy = () => { c.textContent = metin; c.hidden = !kat; };
    if (!az.matches && c.animate && !c.hidden) {
      c.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 90 }).finished.then(() => {
        koy(); c.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 90 });
      });
    } else koy();
  }
  if (s) {
    s.hidden = !suren;
    if (suren) s.innerHTML = `<i></i>+${suren} dk sürüyor`;
  }
}
async function simdiYokla() {
  if (document.hidden || !BUGUN) return;
  try {
    const r = await fetch("/api/simdi", { cache: "no-store" });
    if (!r.ok) return;
    const d = await r.json();
    cip(d.simdi_kat, d.suren);
  } catch { /* kokpit yoklaması bağlantıyı zaten gösterir */ }
}

// ------------------------------------------------------------------ öneri düğmeleri (Faz 2'ye kadar yalnız bu cihazda)
const BLOK = "cfv-blok";
const blokAcik = () => { try { const b = JSON.parse(localStorage.getItem(BLOK)); return b && Date.now() < b.bit ? b : null; } catch { return null; } };
function blokBaslik() {
  const b = blokAcik();
  if (!b) return false;
  document.title = `● blok ${Math.ceil((b.bit - Date.now()) / 60000)} · CFV`;
  return true;
}
function blokGoster() {
  const b = blokAcik(), d = document.querySelector(".oneri-durum");
  if (!d) return;
  if (b) { d.hidden = false; d.textContent = `Blok sürüyor · ${sure(Math.ceil((b.bit - Date.now()) / 60000))} kaldı`; }
  blokBaslik();
}
function oneriKoy(html, hareket) {
  const k = $("p-oneri");
  k.innerHTML = html;
  if (hareket && !az.matches) { k.classList.remove("degisti"); void k.offsetWidth; k.classList.add("degisti"); }
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-eylem]");
  if (!b) return;
  const d = document.querySelector(".oneri-durum");
  const ey = b.dataset.eylem, dk = +b.dataset.dk || 25;
  if (ey === "blok") {
    localStorage.setItem(BLOK, JSON.stringify({ bas: Date.now(), bit: Date.now() + dk * 60000 }));
    blokGoster();
  } else if (ey === "sayilir") { d.hidden = false; d.textContent = "Bu cihazda not edildi; kayıt Faz 2’de gelir."; }
  else if (ey === "pencere") { d.hidden = false; d.textContent = "Pencere başlayınca sekme başlığı haber verir."; }
});

// ------------------------------------------------------------------ şerit: ilk açılışta dolma, dokunuş
let secili = null;
function seritBagla() {
  document.querySelectorAll(".s-blok").forEach(b => b.addEventListener("click", () => {
    if (secili === b) { $("sayfa-dakika")?.showModal(); return; }
    secili?.classList.remove("secili");
    secili = b; b.classList.add("secili");
    $("bilgi").textContent = b.dataset.bilgi;
  }));
}
function seritDol() {
  const s = document.querySelector(".serit-gecmis");
  if (!s || !BUGUN || az.matches) return;
  const k = "cfv-serit-dolu";
  if (localStorage.getItem(k) === G) return;
  localStorage.setItem(k, G);
  s.classList.add("dolma");      // clip-path: soldan şu ana kadar; ara kare o saatin gerçek hâli
}

// ------------------------------------------------------------------ alttan sayfalar, klavye
document.addEventListener("click", e => {
  const a = e.target.closest("[data-ac]");
  if (a) { $(a.dataset.ac)?.showModal(); return; }
  if (e.target.tagName === "DIALOG") e.target.close();     // arka plana dokununca kapanır
});
document.querySelectorAll("dialog.alt-sayfa").forEach(dl => {
  let y0 = null;
  dl.addEventListener("touchstart", e => { y0 = dl.scrollTop <= 0 ? e.touches[0].clientY : null; }, { passive: true });
  dl.addEventListener("touchmove", e => { if (y0 != null && e.touches[0].clientY - y0 > 80) { dl.close(); y0 = null; } }, { passive: true });
});
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || document.querySelector("dialog[open]")) return;
  const git = s => { const a = document.querySelector(`[data-kisayol="${s}"]`); if (a?.href) location.assign(a.href); };
  if (e.key === "ArrowLeft") git("onceki");
  else if (e.key === "ArrowRight") git("sonraki");
  else if (e.key === "t") location.assign("/");
  else if ("1234".includes(e.key)) git(e.key);
  else if (e.key === "b") document.querySelector(".dugme.birincil")?.click();
});

// ------------------------------------------------------------------ başlat
if (kok) {
  nfKur(kok);
  seritBagla();
  seritDol();
  const h = kok.dataset.halka;
  halka(h === "" ? null : +h);
  blokGoster();
  if (BUGUN) {
    setInterval(yokla, 60000);
    setInterval(simdiYokla, 30000);
    setInterval(blokGoster, 30000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { yokla(); simdiYokla(); } });
  }
}
