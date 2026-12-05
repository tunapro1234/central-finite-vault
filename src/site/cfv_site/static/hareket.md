# Hareket envanteri (Faz 1)

Kural: hareket yalnız **gerçek veri değişince** olur; ara kareler gerçek değerdir (sayaç, sahte yükleme yok).
`prefers-reduced-motion: reduce` → hepsi kapalı (tokens.css süreleri 0'a çeker; JS `animated=false`).
Süreler tokens.css'te (`--d-*`), renk yok.

| Ne | Nerede | Tetik | Süre |
|---|---|---|---|
| Büyük sayı rakam kayması (NumberFlow) | Bugün hero | /api/kokpit yeni odak değeri | `--d-sayi` 300 ms |
| Bullet dolgusu `scaleX` | Bugün hero | yeni odak değeri | `--d-veri` 400 ms |
| Öneri kartı yumuşak giriş | Bugün öneri | öneri metni değişti | `--d-kart` 220 ms |
| "şu an" çipi çapraz geçiş | Bugün hero | /api/simdi kategori değişti | 2 × 90 ms |
| Tazelik noktası tek atım | üst çubuk | yeni son-veri saati (döngü yok) | tek |
| Alt sayfa alttan kayma | mobil dialog | kullanıcı açtı | `--d-panel` 320 ms |
| Sayfa geçişi (View Transitions) | tüm kabuk | gezinme; ust-cubuk / hero-sayi / simdi-cip adlı | 250 ms |
| Özet/gelecek gerçek çizgisi uzaması | eski Özet | /api/ozet/bugun yeni veri | 400 ms |

Yok: şeridin açılışta dolması (5 Ara'da kaldırıldı: yarım kare gerçek veri gibi okunuyordu), açılışta sayma, kaydırınca beliren öğe, sonsuz nabız, iskelet parıltısı.

## Faz 2 eklemeleri

| Öğe | Tetik | Ne olur | Süre | Azaltılmış hareket |
|---|---|---|---|---|
| Sabah çıtası | `Kilitle` / `geç` | Bulanık çıta netleşir (opacity + blur) | 350 ms `--e-out` | Anında |
| Mola çubuğu | Yoklamada dakika değişti | `scaleX`; hedefte amber | 400 ms `--e-out` | Anında |
| 20 nokta | Gidiş değişti (12:00/16:00 güncellemesi) | Dolu/boş renk geçişi | 550 ms `--e-inout` | Anında |
| Öneri/kapanış kartı | İçerik değişti | Faz 1 kart geçişi (8 px) | 220 ms | Solma 0 |
| Günü anlat | Açılış | Alttan sayfa; mobilde yatay kaydırma (scroll-snap), masaüstünde ve azaltılmış harekette liste | 320 ms | Liste |
| Plan bloğu ekleme (/gun/yarin) | `+ blok` | 8 px yukarıdan gelir | 220 ms | Yok |

Bilerek yapılmayan: Günü anlat kartlarında "çizginin çizilmesi" veri hareketi (Faz 3'e bırakıldı).

## Faz 3 eklemeleri (Hafta)

| Öğe | Hareket | Süre / eğri | Azaltılmış hareket |
|---|---|---|---|
| Bütçe bullet dolgusu | geçen haftanın değerinden (`--s0`) bu haftaya (`--s`) kayar; ara kare "geçen hafta → bu hafta" | `--d-gecis` 550 ms, `--e-inout` | yok, son hâl |
| 7 mini şerit | gün gün solarak gelir | `--d-ui`, 30 ms arayla | yok |
| `?hareket=0` | bütün hareketleri kapatır (inceleme ekran görüntüleri için) | — | — |
