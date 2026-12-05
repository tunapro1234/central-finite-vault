// Bugün canlı katmanı: /api/kokpit (ETag, 60 sn, görünürken) · /api/simdi (30 sn) · NumberFlow · sekme başlığı · favicon halkası.
// Faz 2: öneri/kapanış düğmeleri POST /api/eylem (sunucuda ekle-yalnız kayıt) · sabah tahmini · üç soru · ölçüm (/api/olay).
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
let amber = false;
function halka(oran) {
  const c = document.createElement("canvas");
  c.width = c.height = 32;
  const x = c.getContext("2d");
  x.lineWidth = 5;
  x.strokeStyle = css("--line-2");
  x.beginPath(); x.arc(16, 16, 12, 0, Math.PI * 2); x.stroke();
  if (amber) {                       // mola: amber halka (dolu), kırmızı yok
    x.strokeStyle = css("--warn");
    x.beginPath(); x.arc(16, 16, 12, 0, Math.PI * 2); x.stroke();
  } else if (oran != null && oran > 0) {
    x.strokeStyle = css("--accent");
    x.lineCap = "round";
    x.beginPath(); x.arc(16, 16, 12, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * Math.min(1, oran)); x.stroke();
  }
  let l = document.querySelector('link[rel="icon"]');
  if (!l) { l = document.createElement("link"); l.rel = "icon"; document.head.append(l); }
  l.type = "image/png"; l.href = c.toDataURL("image/png");
}
function baslik(t) { document.title = t; }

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
  simdiYaz(v.simdi_metin);
  sayiGuncelle(v.odak);
  if (v.mod !== "sabah") $("kiyas").textContent = v.kiyas;
  for (const [ad, html] of Object.entries(d.parca)) {
    if (onceki[ad] === html) continue;
    if (ad === "sonra" && secili) continue;            // seçili bloğun bilgisi okunurken üstüne yazma
    if (ad === "bullet") bulletGuncelle(html);
    else if (ad === "oneri") oneriKoy(html, onceki.oneri !== undefined);
    else if (ad === "serit") { $("p-serit").innerHTML = html; seritBagla(); }
    else { const k = $(`p-${ad}`); if (k) k.innerHTML = html; }
    onceki[ad] = html;
  }
  tazelik(v.son_veri, v.taze);
  baslik(v.sekme);
  amber = !!v.mola;
  halka(v.halka);
}
async function yokla(zorla = false) {
  if ((document.hidden && !zorla) || !BUGUN) return;
  try {
    const r = await fetch(`/api/kokpit?g=${G}`, { headers: etag && !zorla ? { "If-None-Match": etag } : {}, cache: "no-store" });
    if (r.status === 304) return tazelik(sonVeri, $("tazelik")?.classList.contains("taze"));
    if (r.status === 401) return location.assign("/login");
    if (!r.ok) throw new Error(r.status);
    etag = r.headers.get("ETag");
    uygula(await r.json());
  } catch { tazelik(null, false, true); }
}
function simdiYaz(metin) {
  // durum satırının devamı: "· şu an Terminal, 15:07'den beri" (çip ve "sürüyor" kopyası yok)
  const el = $("simdi");
  if (!el) return;
  const yeni = metin || "";
  if (el.textContent === yeni) return;
  const koy = () => { el.textContent = yeni; el.hidden = !metin; };
  if (!az.matches && el.animate && !el.hidden) {
    el.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 90 }).finished.then(() => {
      koy(); el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 90 });
    });
  } else koy();
}
async function simdiYokla() {
  if (document.hidden || !BUGUN) return;
  try {
    const r = await fetch("/api/simdi", { cache: "no-store" });
    if (!r.ok) return;
    const d = await r.json();
    simdiYaz(d.metin);
  } catch { /* kokpit yoklaması bağlantıyı zaten gösterir */ }
}

// ------------------------------------------------------------------ eylemler (sunucuya yazılır; sayfa yalnız yansıtır)
function oneriKoy(html, hareket) {
  const k = $("p-oneri");
  k.innerHTML = html;
  if (hareket && !az.matches) { k.classList.remove("degisti"); void k.offsetWidth; k.classList.add("degisti"); }
}
const OLUMLU = {
  blok_bas: "Blok başladı", blok_bitti: "Blok bitti", sayilir: "Bugün için odak sayılacak",
  mola_don: "Hoş geldin", mola_uzat: "10 dk eklendi", plan_basladim: "Not edildi", plan_atla: "Bugün atlandı",
  plan_kaydir: "30 dk kaydırıldı", pencere_al: "Plana yazıldı", pencereleri_al: "Pencereler plana yazıldı",
  yarina_ekle: "Yarının planına eklendi", tahmin_gec: "Geçildi",
};
const durumYaz = (b, metin) => {
  const d = b.closest(".kart, section, footer")?.querySelector(".oneri-durum");
  if (d) { d.hidden = false; d.textContent = metin; }
};
async function gonder(tur, veri = {}) {
  const r = await fetch("/api/eylem", {
    method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store",
    body: JSON.stringify({ tur, ...veri }),
  });
  if (r.status === 401) { location.assign("/login"); throw new Error("giris"); }
  if (!r.ok) throw new Error(r.status);
  return r.json();
}
let ilkEylem = null;
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-eylem]");
  if (!b || b.disabled) return;
  const tur = b.dataset.eylem;
  ilkEylem ??= { ad: tur, ms: Math.round(performance.now()) };
  if (tur === "plan_duzenle") return location.assign(`/plan/${G}`);
  const v = {};
  for (const k of ["dk", "id", "a", "b", "cevap"]) if (b.dataset[k] !== undefined) v[k] = isNaN(+b.dataset[k]) ? b.dataset[k] : +b.dataset[k];
  if (b.dataset.acik !== undefined) v.acik = b.dataset.acik === "1";
  if (tur === "soru") v.id = b.dataset.id;            // sayısal görünse de kimlik metindir
  if (tur === "soru") v.cevap = b.dataset.cevap;
  if (tur === "tahmin") v.dk = +$("tahmin-k").value;
  b.disabled = true;
  try {
    await gonder(tur, v);
    if (tur === "soru") {
      b.parentElement.querySelectorAll(".secenek").forEach(x => { x.classList.toggle("secili", x === b); x.setAttribute("aria-pressed", x === b); });
    } else if (tur === "tahmin" || tur === "tahmin_gec") {
      const f = $("tahmin");
      if (tur === "tahmin") f.outerHTML = `<p class="tahmin-not">Senin tahminin ${sure(v.dk)}</p>`; else f.remove();
      $("cita")?.classList.remove("gizli");           // önce tahmin, sonra çıta (350 ms)
    } else if (tur === "askiya" || tur === "sessiz") {
      return location.reload();
    } else durumYaz(b, OLUMLU[tur] || "Kaydedildi");
    if (tur === "yarina_ekle") b.outerHTML = '<span class="ekli">eklendi</span>';
    setTimeout(() => yokla(true), tur === "soru" ? 0 : 600);
  } catch (err) {
    if (String(err.message) !== "giris") durumYaz(b, "Kaydedilemedi · tekrar dene");
  } finally { b.disabled = false; }
});
const tk = $("tahmin-k");
tk?.addEventListener("input", () => {
  $("tahmin-o").textContent = sure(+tk.value);
  tk.setAttribute("aria-valuetext", sure(+tk.value));
});

// ------------------------------------------------------------------ ölçüm (PLAN §10: yalnız süre/katman/eylem adı)
let gorunurBas = document.hidden ? null : performance.now(), gorunur = 0, katman = 1;
document.addEventListener("toggle", e => { if (e.target.tagName === "DIALOG" && e.target.open) katman = 2; }, true);
new MutationObserver(() => { if (document.querySelector("dialog[open]")) katman = Math.max(katman, 2); })
  .observe(document.body, { subtree: true, attributes: true, attributeFilter: ["open"] });
function olcumGonder() {
  if (gorunurBas != null) { gorunur += performance.now() - gorunurBas; gorunurBas = null; }
  if (gorunur < 300) return;
  const d = { yol: location.pathname, mod: kok?.className.match(/mod-(\w+)/)?.[1], gorunur_ms: Math.round(gorunur), katman };
  if (ilkEylem) { d.eylem = ilkEylem.ad; d.ilk_eylem_ms = ilkEylem.ms; }
  navigator.sendBeacon?.("/api/olay", new Blob([JSON.stringify(d)], { type: "application/json" }));
  gorunur = 0; ilkEylem = null; katman = 1;
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) olcumGonder(); else gorunurBas = performance.now();
});
addEventListener("pagehide", olcumGonder);

// ------------------------------------------------------------------ şerit: dokunuş
let secili = null;
function seritBagla() {
  document.querySelectorAll(".s-blok").forEach(b => b.addEventListener("click", () => {
    if (secili === b) { $("sayfa-dakika")?.showModal(); return; }
    secili?.classList.remove("secili");
    secili = b; b.classList.add("secili");
    $("p-sonra").textContent = b.dataset.bilgi;
  }));
}

// ------------------------------------------------------------------ alttan sayfalar, klavye
document.addEventListener("click", e => {
  const m = document.querySelector(".tarih-menu[open]");   // tarih menüsü: dışarı ya da bir öğeye dokununca kapanır
  if (m && (!m.contains(e.target) || e.target.closest(".menu-oge"))) m.open = false;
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
  const h = kok.dataset.halka;
  amber = kok.dataset.mola === "1";
  halka(h === "" ? null : +h);
  if (BUGUN) {
    setInterval(yokla, 60000);
    setInterval(simdiYokla, 30000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { yokla(); simdiYokla(); } });
  }
}
