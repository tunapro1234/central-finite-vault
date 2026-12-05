# Hareket envanteri (Faz 1)

Kural: hareket yalnız **gerçek veri değişince** olur; ara kareler gerçek değerdir (sayaç, sahte yükleme yok).
`prefers-reduced-motion: reduce` → hepsi kapalı (tokens.css süreleri 0'a çeker; JS `animated=false`).
Süreler tokens.css'te (`--d-*`), renk yok.

| Ne | Nerede | Tetik | Süre |
|---|---|---|---|
| Büyük sayı rakam kayması (NumberFlow) | Bugün hero | /api/kokpit yeni odak değeri | `--d-sayi` 300 ms |
| Bullet dolgusu `scaleX` | Bugün hero | yeni odak değeri | `--d-veri` 400 ms |
| Şerit soldan dolma (`clip-path`, şu ana kadar) | Bugün şerit | günün ilk açılışı (localStorage `cfv-serit-dolu`) | `--d-dolma` 600 ms |
| Öneri kartı yumuşak giriş | Bugün öneri | öneri metni değişti | `--d-kart` 220 ms |
| "şu an" çipi çapraz geçiş | Bugün hero | /api/simdi kategori değişti | 2 × 90 ms |
| Tazelik noktası tek atım | üst çubuk | yeni son-veri saati (döngü yok) | tek |
| Alt sayfa alttan kayma | mobil dialog | kullanıcı açtı | `--d-panel` 320 ms |
| Sayfa geçişi (View Transitions) | tüm kabuk | gezinme; ust-cubuk / hero-sayi / simdi-cip adlı | 250 ms |
| Özet/gelecek gerçek çizgisi uzaması | eski Özet | /api/ozet/bugun yeni veri | 400 ms |

Yok: açılışta sayma, kaydırınca beliren öğe, sonsuz nabız, iskelet parıltısı.
