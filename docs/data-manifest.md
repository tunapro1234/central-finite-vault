# Veri manifestosu

Her kaynak için: nerede durur, formatı, ne çıkarılacak, durumu. Yollar `data/` köküne
göredir (aksi belirtilmedikçe). Bu belge **kişisel içerik barındırmaz** — yalnızca
yapı ve sayımlar.

Durum anahtarı: ⬜ bekleniyor · 🟨 kısmi/sürüyor · 🟩 ham veri hazır · ✅ import edildi

| # | Kaynak | Yer | Format | Çıkacak olan | Durum |
|---|--------|-----|--------|--------------|-------|
| 1 | iPhone Photos kütüphanesi DB | `raw/iphone/photos-db-2026-11-01/Photos.sqlite` | SQLite (Core Data), 1.1 GB | asset zamanı/konumu, orijinal dosya adı, yüz → kişi, albüm, moment (yer adı) | ✅ `cfv ingest photos` — 28.596 event, 108 kişi |
| 2 | Foto/video dosyaları | `~/Pictures/icloud-sync/YYYY/AA/` (data/ dışında) | HEIC/JPG/MOV + XMP sidecar | `media` satırları (yol, rol) | ✅ 18.253 asset dosyasına bağlı (+adjusted/live/alt); 🟨 icloudpd hâlâ iniyor (2022/09 öncesi + videolar) |
| 3 | iPhone tam yedeği (şifresiz) | `raw/iphone/backup/<UDID>/` | idevicebackup2 (Manifest.db + hash'li dosyalar), 22 GB, 78.195 dosya | aşağıdaki 3a–3d (+ mesajlar, arama geçmişi, uygulama verileri) | 🟩 |
| 3a | ↳ iCloud Notlar | `raw/iphone/extract-2026-11-01/AppDomainGroup-group.com.apple.notes/NoteStore.sqlite` | SQLite; gövde `ZICNOTEDATA.ZDATA` gzip'li protobuf | 54 not (2018-12 → 2026-10); başlık, metin, zamanlar, klasör | ✅ 35 dolu not; 5 "Ödevler" notundan 4.884 `todo` (2023-W44 →) — sayı az görünüyor → privacy exportuyla karşılaştır |
| 3b | ↳ Takvim | `raw/iphone/extract-2026-11-01/HomeDomain/Library/Calendar/Calendar.sqlitedb` | SQLite | iCloud takvimleri, Found in Mail, anımsatıcılar (doğum günü + tatiller atlanır). **Ana takvim Google** → #8 | ✅ 91 event |
| 3c | ↳ Müzik kütüphanesi | `raw/iphone/afc-2026-11-01/iTunes_Control/iTunes/MediaLibrary.sqlitedb` | SQLite | 4.019 parça (2.614 çalınmış): `item_stats` çalma/skip sayısı, son çalma, beğeni (geçmiş YOK) | 🟩 |
| 3d | ↳ Kişiler (Contacts) | `raw/iphone/extract-2026-11-01/HomeDomain/Library/AddressBook/AddressBook.sqlitedb` | SQLite | 826 kişi → `person_alias` eşleşmesine yardım | 🟩 |
| 3f | ↳ SMS/iMessage | `raw/iphone/extract-2026-11-01/HomeDomain/Library/SMS/sms.db` | SQLite | 8.284 mesaj (2021-02'den), karşı taraf | 🟩 |
| 3g | ↳ WhatsApp (Business) | `raw/iphone/extract-2026-11-01/AppDomainGroup-group.net.whatsapp.WhatsAppSMB.shared/ChatStorage.sqlite` | SQLite + `Message/Media/` | 317.692 mesaj (2018-06'dan) | ✅ 313.172 mesaj (sistem mesajları + durumlar hariç), 9.456 ek dosya bağlı |
| 3h | ↳ Zepp/Amazfit saat | `raw/iphone/extract-2026-11-01/AppDomain-com.huami.watch/Documents/*/` | SQLite (`HMCorePersistanceDatabaseV1`, `healthMatrix`, `HMDBFirstBeatDataBaseV2`) | günlük adım/PAI/nabız, uyku, egzersiz | ✅ 520 gün, 359 gece, 42 egzersiz |
| 3j | ↳ Instagram ekran süresi | `raw/iphone/extract-2026-11-01/AppDomain-com.burbn.instagram/Documents/time_in_app_*.db` | SQLite | uygulamada geçen süre | 🟩 |
| 3e | Cihaz içi foto indeksleri (AFC dökümü) | `raw/iphone/afc-2026-11-01/PhotoData/Caches/…`, `MediaAnalysis/mediaanalysis.db` | SQLite | `psi.sqlite`: sahne etiketi, OCR, yer adı; `CLSLocationCache`: konum → yer adı; estetik skorları | 🟩 |
| 10 | **Instagram DM** (dışa aktarım) | `raw/instagram-<tarih>/_zips/*.zip` (zip açılmadan okunur; yalnız `your_instagram_activity/messages/**/message_N.json`, giriş/güvenlik bölümleri okunmaz) | Meta JSON; metin latin-1 mojibake → onarılır | her DM: zaman, sohbet, yön, tür (metin/link/foto/ses/arama), tepkiler | ✅ `cfv ingest instagram` — 29.730 mesaj, 203 sohbet (2020-02 → 2026-11-14) |
| 10a | ↳ Instagram DM (canlı) | `raw/instagram-canli/<YYYY-MM-DD>.jsonl` ← server-instagram `/srv/instagram/veri/{dm,unsend,edits}.jsonl` (gece turu `topla`, yalnız ekler) | JSONL | dışa aktarım tarihinden sonraki DM'ler; geri alınan (`geri_alindi`) ve düzenlenen (`ilk_metin`) dahil | ✅ `cfv ingest instagram-canli` |
| 10b | ↳ Instagram izleme/kaydetme | aynı zip: `ads_information/ads_and_topics/{videos_watched,posts_viewed}.json`, `story_interactions/stories_viewed.json`, `saved/saved_posts.json` | Meta JSON | yalnız zaman + içeriğin sahibi hesap → `izleme` (video/gonderi/hikaye), `kaydetme`; Meta izlemeyi yalnız son birkaç hafta veriyor | ✅ `cfv ingest instagram-izleme` — 2.955 izleme, 594 kaydetme |
| 11 | **HackerTune izleme** (ht.tunapro.xyz, sahibi bp agentı `youtube`) | `raw/hackertune/<YYYY-MM-DD>/izleme-<sha12>.json.gz` ← `/srv/youtube/var/yt.db` `watch` (+`videos`), yalnız `?mode=ro`, yalnız `config/hackertune.json` uid'leri — **cfv.hackertune_cek** (timer 00:40) | gz JSON, oturum listesi; append-only | oturum başına başlık, kanal, oynayan sn (ölçüm), ekran kapalı sn, kip (video/ses), cihaz → `video-izleme` olayı + ders/video sınıfı (worktrack video-ders kuralı + öğrenme listesi); türev `processed/hackertune/{gunluk,oturumlar}.tsv` (başlıksız) | ✅ `cfv ingest hackertune` |
| 4 | Apple Music Play Activity | privacy.apple.com export → `raw/apple-privacy/` | CSV (`Apple Music - Play History Daily Tracks` / `Play Activity`) | her dinleme: zaman, parça, süre | ⬜ Tuna talep edecek |
| 5 | Snapchat My Data | `raw/snapchat/` | ZIP → JSON/HTML (memories_history, chat_history, ...) | memory'ler, snap/sohbet zamanları, karşı taraf | ⬜ Tuna talep edecek |
| 6 | BeReal GDPR | `raw/bereal/` | ZIP → JSON + görseller | her BeReal: zaman, ön/arka foto, konum | ⬜ Tuna talep edecek |
| 8 | **Google Calendar** (ana takvim) | `raw/google-calendar/events.json` (+ `changes.jsonl`, `state.json`) — **cfv yazar** (photos değil) | Google Calendar API JSON (gog, salt-okur) | tüm takvimler, tekrarlar açılmış, 2010 → bugün+400 gün; silinen olaylar `changes.jsonl`'da arşivlenir; tatil takvimi import'ta atlanır | ✅ sürekli senkron: `cfv-gcal-sync.timer` (30 dk), ~4.100 event |
| 7 | Google Takeout — YouTube | `raw/google-takeout/` | `watch-history.json` (JSON seç, HTML değil) | izleme zamanı, video başlığı, kanal | ⬜ Tuna talep edecek |
| 9 | **Android telefon** (Redmi Note 8, CFV Köprü) | `raw/phone-usage/`, `raw/phone-konum/`, `raw/phone-adim/`, `raw/phone-bildirim/` → `<YYYY-MM-DD>/<batch>.jsonl` — **phoned yazar** | JSONL, satır başına bir kayıt; gün kapanınca `SHA256SUMS` + `.tamam`; geç paket `_gec/` | hangi saatte hangi uygulama ön planda + ekran/kilit; konum noktaları; adım artışı; bildirim geldi/kaldırıldı | ⬜ kurulum günü başlar (emülatörde sentetik veriyle denendi) |

### Google Takvim senkronu
- `systemd --user` timer `cfv-gcal-sync.timer` her 30 dakikada `cfv sync gcal` çalıştırır
  (birimler: `src/systemd/`, kurulum `src/systemd/install.sh`).
- Tur: takvim başına `gog calendar changed --since <son kontrol>`; değişiklik varsa ya da son tam
  çekimden 24 sa geçtiyse tam çekim → fark `changes.jsonl`'a, `events.json` atomik yenilenir →
  `calendar-google` import + `timeline/` yeniden üretilir.
- gog yalnızca `--readonly --enable-commands=calendar` ile çağrılır; hesap `tunagul54@gmail.com`
  (gog: `~/.local/share/cfv-gog/gog`, sunucu girişinin kopyası). tunagul29 yalnız Gmail yetkili.
- Ağ yok / token düştü: log'a yazar, dosyalara dokunmaz, 0 ile çıkar. Olayların %20'sinden
  fazlası birden silinmiş görünürse yazmaz (yarım çekime karşı koruma).
- Log: `data/logs/gcal-sync.log` · durum: `uv run cfv sync gcal --status`.

### Android telefon (`data/raw/phone-*/`)

- Kalıp ve alanlar: `/srv/cfv-phone/SEMA.md` (kaynak repo cfv-phone). Yazan: telefondaki CFV Köprü → sunucudaki `phoned`;
  dosya O_EXCL, yalnız ekleme, silme yok. Gün = telefonun yerel günü.
- Okuyucular yalnız `.tamam`'lı günleri kesin sayar; `_gec/`'teki paketler kapanmış güne sonradan gelenlerdir, zaman damgasıyla güne eklenir.
- Kullanım özeti (yalnız okur): `python3 /srv/cfv-phone/setup/kullanim-ozet.py data/raw/phone-usage --gun <YYYY-MM-DD>`.

### Gmail (`data/raw/gmail/<hesap>/`)

- `uv run cfv sync gmail` (elle; timer yok). Hesaplar `data/config/gmail-accounts` (git dışı).
- gog `--readonly --enable-commands=gmail`; yalnız başlıklar + snippet (`--format metadata`, gövde yok).
- `messages.jsonl` (mesaj başına bir satır) + `state.json`. İlk çekim ay ay, sonra son çekimin
  2 gün öncesinden `after:` ile yalnız yeniler. Kota dolunca 65 sn bekler.
- Import: `email` event'leri; SPAM/TRASH/DRAFT atlanır; kişiler gönderen/alıcı adresinden.
- Sınır: eski mesajlardaki etiket değişiklikleri (çöpe atma vb.) geri yansımaz.
- Log: `data/logs/gmail-sync.log`.

### GitHub + yerel git (`data/raw/github/`)

- `cfv-github-sync.timer` saatlik (:12, nice 19 / ionice idle) → `cfv sync github` (`cfv.github_sync`). Ayar
  `data/config/github.json` (git dışı): login, Tuna'nın e-postaları, agent kimlikleri, taranan kökler.
- `api/commits.jsonl`: GitHub (`gh`, yalnız GET + GraphQL query). Repo kümesi `user/repos` (sahip/collaborator/org,
  ETag'li sayfalar) ∪ commit aramasıyla bulunan dış public repolar. `pushed_at` değişmeyen repo sorgulanmaz;
  ucu değişen dalda `history(author:)` sayfalanır, tamamı görülmüş sayfada durur. Kota < 300 → kalanı sonraki saat.
- `local/commits.jsonl`: `scan_roots` altındaki git repoları (worktree tekil), ref'i değişmeyen atlanır;
  yalnız Tuna'nın / agentların adresleriyle atılan commit'ler.
- İkisi de **yalnız ekleme**, sha başına bir satır. `state.json` (ETag, dal uçları, son koşu) + `.lock`.
- Agent: mesajda `Co-Authored-By: Claude|Codex|Copilot…`, agent kimliği ya da Tuna adresiyle insan dışı ad.
- Import: `commit` event'leri (sha'ya göre birleşik; başlık `repo: mesaj başlığı`, payload dal/satır/agent),
  etiket `kod` + `agent`/`insan`. Private repo adları yalnız data altında (DB, ham). 03:25–04:05 arası DB'ye yazmaz.
- Log: `data/logs/github-sync.log`; tazelik: `cfv status` (`github` satırı, 6 saat sınırı).

## Kapsam dışı

- Sesli notlar (Tuna, 2026-11-01: "kaldır") — ham veride durur, import edilmez.

## Notlar / bilinen kısıtlar

- **Şifresiz yedek** Sağlık, Anahtar Zinciri, Safari geçmişi ve bazı konum verilerini
  içermez. Bunlar istenirse şifreli yedek gerekir (şimdilik kapsam dışı).
- **Müzik geçmişi** yalnızca Apple'ın privacy exportunda var; telefon DB'si sadece toplam
  çalma sayısı ve son çalma zamanı verir. Dönem bazlı "o yaz ne dinledim" için #4 şart.
- **Google Takeout**'ta YouTube geçmişi için format olarak **JSON** seçilmeli
  (varsayılan HTML).
- **Foto eşleme:** Photos.sqlite asset'i ↔ diskteki dosya: `ZADDITIONALASSETATTRIBUTES.ZORIGINALFILENAME`
  + çekim zamanı (aynı dosya adı birden çok kez geçebilir: IMG_0001 tekrarları).
  icloudpd XMP sidecar'ı ek ipucu.
- Ham dosyaların sahibi photos ajanıdır; bu repo yalnızca okur.
- **`extract-*/` yedekteki dosyalara HARDLINK'tir.** Bir dosyaya yazmak yedeği de bozar →
  SQLite'lar yalnızca `file:...?mode=ro&immutable=1` URI'si ile açılır; WAL/journal oluşturulmaz.
- YouTube ve BeReal uygulama önbellekleri yedekte var ama tam geçmiş değil → Takeout / GDPR şart.
- **Zepp saat dilimi:** saatin dakikaları saatin yerel gününe göre; varsayılan Europe/Istanbul. Yurt dışı dönemleri
  `data/config/zepp-tz.json` (git dışı, 600; `[{"from","to","tz"}]`, uçlar dahil, uyanılan güne göre) ile verilir; `cfv.sources.zepp@2`.

## Güncelleme kaydı

- 2026-11-01 — manifest oluşturuldu (Photos.sqlite hazır, yedek sürüyor).
- 2026-11-01 — yedek tamamlandı (22 GB), AFC dökümleri eklendi. Ayrıntılı ham envanter: `data/raw/README.md` (photos ajanı). Takvim kaynağı (yedek mi, iCloud/Google + vdirsyncer mi) henüz kararlaştırılmadı.
- 2026-11-01 — yedekten çıkarılan ağaç (`extract-2026-11-01/`) eklendi: notlar, takvim, kişiler, SMS, WhatsApp, Zepp, sesli notlar.
- 2026-11-01 — ilk importlar: fotolar, notlar+ödevler, iOS takvim, WhatsApp, Zepp. Takvimin ana kaynağı Google (Takeout/vdirsyncer bekleniyor). Sesli notlar kapsam dışı.
- 2026-11-01 — Google Calendar: gog ile salt-okur sürekli senkron (`data/raw/google-calendar/`, timer 30 dk). İlk çekim 4.257 olay (5 takvim).
- 2026-12-03 — Android telefon kaynağı (#9) eklendi: `raw/phone-usage|konum|adim|bildirim/<gün>/`, kalıp `/srv/cfv-phone/SEMA.md` (server-cfv kararı). Gerçek telefondan henüz veri yok.
- 2026-12-11 — HackerTune izleme kaynağı (#11) eklendi (`cfv.hackertune_cek` + `cfv.sources.hackertune`). Pencere başlığı tahmini yerine ölçülen ders videosu süresi.
- 2026-12-11 — **REJİM (iki girdi, `cfv.sources.hackertune.REJIM`):** (1) `yt-kota`: ev DNS kotası (cfv-worktrack, `/srv/worktrack/kota`) googlevideo (YouTube) trafiğini günde ≈15 dk ile sınırlar (Instagram 15 dk, X 30 dk); kısmi gün, 11:37'den itibaren (kota.log); ilk tam gün 12 Ara; telefon+laptop ortak sayaç. (2) `ht-vekil`: HackerTune tamamen sunucu vekiline geçti (54547f1); DNS/worktrack'teki YouTube süresi artık ders izlemeyi içermiyor. Video düşüşünün iki sebebi var, kullanım düşüşü diye okunmaz. Kodda: hackertune olayları ve telefon-dns gün özeti payload'ında `rejim`, `processed/hackertune/gunluk.tsv` `rejim` sütunu.
