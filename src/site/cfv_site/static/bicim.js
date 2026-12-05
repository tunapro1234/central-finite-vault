// Türkçe biçim — cfv_site/bicim.py ile birebir (tests/fixtures/bicim-ornek.json ikisini de denetler).
export const NB = " ", EKSI = "−";
const GUN = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"];
const AY = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"];
// Python round() bankacı yuvarlaması yapar; aynı sonuç için yarımları çifte yuvarla
const rnd = x => { const f = Math.floor(x), d = x - f; return Math.abs(d - 0.5) < 1e-9 ? (f % 2 === 0 ? f : f + 1) : Math.round(x); };

export function sure(dk) {
  if (dk == null) return "—";
  const n = Math.max(0, rnd(dk)), sa = Math.floor(n / 60), d = n % 60;
  if (!sa) return `${d}${NB}dk`;
  if (!d) return `${sa}${NB}sa`;
  return `${sa}${NB}sa ${d}${NB}dk`;
}
export function fark(dk) {
  if (dk == null) return "—";
  if (Math.abs(dk) < 5) return "aynı";
  return (dk > 0 ? "+" : EKSI) + sure(Math.abs(dk));
}
export const yuvarla5 = dk => 5 * rnd(dk / 5);
export const tahmin = dk => dk == null ? "—" : `≈${NB}${sure(yuvarla5(dk))}`;
export function aralik(lo, hi) {
  if (lo == null || hi == null) return "—";
  const a = yuvarla5(lo), b = yuvarla5(hi);
  return a === b ? sure(a) : `${sure(a)} – ${sure(b)}`;
}
export function saat(t) {
  if (t == null) return "—";
  if (t instanceof Date) return `${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}`;
  const n = Math.min(rnd(t * 60), 1440);
  return `${String(Math.floor(n / 60)).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}`;
}
export function tarih(g) {
  const d = typeof g === "string" ? new Date(g + "T12:00:00") : g;
  return `${GUN[(d.getDay() + 6) % 7]} ${d.getDate()} ${AY[d.getMonth()]}`;
}
export const yuzde = x => x == null ? "—" : `%${rnd(x * 100)}`;
export function sayi(n) {
  if (n == null) return "—";
  const s = String(rnd(Math.abs(n))).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return (n < 0 ? EKSI : "") + s;
}
const SON = ["sıfır", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"];
const ONLAR = { 10: "on", 20: "yirmi", 30: "otuz", 40: "kırk", 50: "elli", 60: "altmış", 70: "yetmiş", 80: "seksen", 90: "doksan" };
function okunusSonu(n) {
  n = Math.abs(n);
  if (n === 0) return "sıfır";
  if (n % 10) return SON[n % 10];
  if (n % 100) return ONLAR[n % 100];
  if (n % 1000) return "yüz";
  if (n % 1000000) return "bin";
  return "milyon";
}
export function ek(n) {
  n = Math.trunc(n);
  const w = okunusSonu(n), U = "aeıioöuü";
  const sonUnlu = [...w].reverse().find(c => U.includes(c));
  const kalin = "aıou".includes(sonUnlu), unluSon = U.includes(w.at(-1));
  return `${n}'${unluSon ? "y" : ""}${kalin ? "a" : "e"}`;
}
export function kesinlik(p) {
  const k = rnd(p * 100);
  const s = k >= 80 ? "büyük ihtimalle" : k >= 60 ? "muhtemelen" : k >= 40 ? "belki" : "pek olası değil";
  return `${s} (100'de ${k})`;
}
