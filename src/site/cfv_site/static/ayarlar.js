// Ayarlar: her dokunuş anında POST /api/ayarlar. Sunucunun döndürdüğü tam sürüm denetimlere geri yazılır
// (sunucu ne kabul ettiyse o görünür). Hata → önceki hâle dön + "kaydedilemedi".
const durum = document.getElementById("ay-durum");
const son = document.getElementById("ay-son");
const saat = h => { const d = Math.round(h * 60); return `${String(Math.floor(d / 60)).padStart(2, "0")}:${String(d % 60).padStart(2, "0")}`; };
const virgul = v => (Math.round(v * 10) / 10).toString().replace(".", ",");
const BICIM = {
  saat, dk: v => `${v} dk`, sa: v => `${virgul(v)} sa`, pay: v => `%${Math.round(v * 100)}`,
  gun: v => `${Math.round(v)} gün`, dkgun: v => `${Math.round(v)} dk/gün`, adet: v => `${Math.round(v)}`,
};
let VARS = {};

async function post(govde) {
  const r = await fetch("/api/ayarlar", {
    method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", body: JSON.stringify(govde),
  });
  if (r.status === 401) { location.assign("/login"); throw new Error("giris"); }
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

function bildir(satir, hata) {
  durum.className = "ay-durum " + (hata ? "hata" : "ok");
  durum.textContent = hata ? "Kaydedilemedi, tekrar dene." : "Kaydedildi.";
  if (satir && !hata) {
    satir.classList.add("kayit");
    clearTimeout(satir._t);
    satir._t = setTimeout(() => satir.classList.remove("kayit"), 1600);
  }
}

// --------------------------------------------------------------- denetim ↔ değer
function oku(el) {
  const t = el.dataset.tur;
  if (t === "secim") return el.querySelector('[aria-checked="true"]')?.dataset.v;
  if (t === "anahtar") return el.getAttribute("aria-checked") === "true";
  if (t === "coklu") {
    const b = [...el.querySelectorAll('[aria-pressed="true"]')];
    if (el.dataset.enCok) b.sort((x, y) => +x.querySelector(".sira").textContent - +y.querySelector(".sira").textContent);
    return b.map(x => x.dataset.v);
  }
  return +el.dataset.v;
}

function yaz(el, v) {
  const t = el.dataset.tur;
  if (t === "secim") el.querySelectorAll("button").forEach(b => b.setAttribute("aria-checked", b.dataset.v === v));
  else if (t === "anahtar") el.setAttribute("aria-checked", !!v);
  else if (t === "coklu") {
    el.querySelectorAll("button").forEach(b => {
      const i = v.indexOf(b.dataset.v);
      b.setAttribute("aria-pressed", i >= 0);
      b.querySelector(".sira")?.remove();
      if (el.dataset.enCok && i >= 0) b.insertAdjacentHTML("afterbegin", `<b class="sira">${i + 1}</b>`);
    });
  } else {
    el.dataset.v = v;
    el.querySelector("output").textContent = BICIM[t](v);
    const [alt, ust] = [+el.dataset.alt, +el.dataset.ust];
    const [eks, art] = el.querySelectorAll(".adim");
    eks.disabled = v <= alt + 1e-9;
    art.disabled = v >= ust - 1e-9;
  }
}

function hepsiniYaz(A) {
  for (const el of document.querySelectorAll("[data-ayar]")) if (el.dataset.ayar in A) yaz(el, A[el.dataset.ayar]);
  for (const b of document.querySelectorAll("[data-varsayilan]")) {
    b.hidden = b.dataset.varsayilan.split(",").every(k => JSON.stringify(A[k]) === JSON.stringify(VARS[k]));
  }
  document.body.classList.toggle("siki", A.yogunluk === "siki");
  for (const id of ["mola_bildirim_dk", "bildirim_gunluk"]) document.querySelector("#" + id)?.classList.toggle("kapali", !A.mola_bildirim);
  document.querySelectorAll('.sekme[href="/saglik"], .alt-sekme[href="/saglik"]').forEach(a => { a.hidden = !A.saglik_sekme; });
}

async function kaydet(govde, satir, geriAl) {
  try {
    const r = await post(govde);
    VARS = r.varsayilan;
    hepsiniYaz(r.ayarlar);
    if (son && r.son) son.textContent = r.son;
    bildir(satir, false);
  } catch (err) {
    if (err.message !== "giris") { geriAl?.(); bildir(satir, true); }
  }
}

// --------------------------------------------------------------- olaylar
const bekleyen = new Map();     // değer kutusu: art arda dokunuşları tek POST'ta topla
document.addEventListener("click", e => {
  const vb = e.target.closest("[data-varsayilan]");
  if (vb) return kaydet({ varsayilan: vb.dataset.varsayilan.split(",") }, vb.closest(".ay-satir"));

  const kutuBtn = e.target.closest(".kutu .adim");
  if (kutuBtn) return adimla(kutuBtn);

  const el = e.target.closest("[data-ayar]");
  if (!el) return;
  const t = el.dataset.tur, once = oku(el);
  if (t === "secim") {
    const b = e.target.closest("button");
    if (!b || b.dataset.v === once) return;
    yaz(el, b.dataset.v);
  } else if (t === "anahtar") yaz(el, !once);
  else if (t === "coklu") {
    const b = e.target.closest("button");
    if (!b) return;
    let v = [...once];
    if (v.includes(b.dataset.v)) v = v.filter(x => x !== b.dataset.v);
    else if (el.dataset.enCok && v.length >= +el.dataset.enCok) {
      durum.className = "ay-durum hata"; durum.textContent = `En çok ${el.dataset.enCok} seçilebilir.`; return;
    } else v.push(b.dataset.v);
    yaz(el, v);
  } else return;
  const k = el.dataset.ayar;
  kaydet({ ayar: { [k]: oku(el) } }, el.closest(".ay-satir"), () => yaz(el, once));
});

function adimla(btn) {
  const el = btn.closest(".kutu");
  const adim = +el.dataset.adim, yon = +btn.dataset.yon;
  let v = Math.round((+el.dataset.v + yon * adim) / adim) * adim;
  v = Math.min(+el.dataset.ust, Math.max(+el.dataset.alt, +v.toFixed(4)));
  // öğle penceresi: başlangıç bitişi geçemez
  const kardes = { ogle_bas: "ogle_bit", ogle_bit: "ogle_bas" }[el.dataset.ayar];
  if (kardes) {
    const o = +document.querySelector(`[data-ayar="${kardes}"]`).dataset.v;
    if (el.dataset.ayar === "ogle_bas" ? v >= o : v <= o) return;
  }
  if (!bekleyen.has(el)) bekleyen.set(el, { once: +el.dataset.v });
  yaz(el, v);
  const kayit = bekleyen.get(el);
  clearTimeout(kayit.t);
  kayit.t = setTimeout(() => {
    bekleyen.delete(el);
    const satir = el.closest(".ay-satir");
    if (el.dataset.hedef) return hedefKaydet(el, kayit.once, satir);
    kaydet({ ayar: { [el.dataset.ayar]: +el.dataset.v } }, satir, () => yaz(el, kayit.once));
  }, 500);
}

async function hedefKaydet(el, once, satir) {
  const not = satir.querySelector("[data-hedef-not]");
  try {
    const r = await post({ hedef: el.dataset.hedef, deger: +el.dataset.v });
    yaz(el, r.istek.deger);
    not.textContent = `yarın sabah ${BICIM[el.dataset.tur](r.istek.deger)} olur (şimdi ${not.dataset.simdi})`;
    bildir(satir, false);
  } catch (err) {
    if (err.message !== "giris") { yaz(el, once); bildir(satir, true); }
  }
}

// ilk durum: varsayılanları sunucudan almadan − / + sınırlarını kur
document.querySelectorAll(".kutu").forEach(el => yaz(el, +el.dataset.v));
const ilk = document.getElementById("ay-vars");
if (ilk) VARS = JSON.parse(ilk.textContent);
