# Çapalar (anchors) — sistemi başka birine kurarken önce belirlenmesi gerekenler

Bir kişinin günlerini anlamlandırmak için önce birkaç sabit nokta bulunur; analizlerin çoğu bunlara göre hizalanır.
Her çapa için: soru · nereden bulunur (sinyal) · doğrulama · bilinen tuzaklar. Kişisel değer bu dosyaya yazılmaz.

## 1. Gün sınırları
| Çapa | Sinyal (öncelik sırasıyla) | Tuzak |
|---|---|---|
| Uyanma | telefondan ilk mesaj/istek, ilk fotoğraf, saat (uyku verisi), ilk PC | takvimdeki "uyan" planı ≠ gerçek; PC'den yazılan mesaj telefon sayılmamalı |
| Uyuma | son prompt / son mesaj / son PC / son telefon isteği → gecenin en uzun sessizliği | gece yarısını geçen çalışma; bölük uyku; "son PC" tek başına zayıf |
| Gün dönümü | uyanma–uyuma arası (takvim günü değil) | 02:00'de biten gün bir önceki güne aittir |

## 2. Yerler
| Çapa | Sinyal | Tuzak |
|---|---|---|
| Ev | gece fotoğraf GPS kümesi; cihazların ev ağı IP'si | sunucu evdeyse sunucudaki araçlar da "ev" görünür |
| Okul/iş | kurum IP bloğu; kampüs foto GPS; "okuldayım" kalıbı | cihaz evde kalıp kişi gidebilir; hotspot = mobil |
| Yol | mobil IP; takvim "yol" kaydı; adım | "yol" ≠ okul (akşam dışarı çıkma) |
Not: sshd/nginx logları ~2 haftada döner → günlük IP-sınıfı kopyası şart (ham IP yazmadan).

## 3. Rutinler
| Çapa | Sinyal |
|---|---|
| Uyanınca ilk ne yapıyor | ilk 60 dk'daki sinyal türleri (mesaj, sosyal, PC, takvim) |
| Yatmadan önce | son 60 dk (video, mesaj, agent) |
| Öğle/akşam molası | PC'de ≥10 dk boşluk + telefon izi var/yok |
| Masaya geçiş süresi | ilk telefon sinyali → ilk PC |

## 4. Çalışma ve odak
| Çapa | Sinyal |
|---|---|
| Aktif süre, odak blokları, dağılma | pencere odağı (worktrack benzeri), kategori kuralları |
| Konu dağınıklığı | konuşulan agentların kök hiyerarşisi (30 dk penceresi) |
| Ne düşünüyordu | kişinin agentlara yazdığı promptlar (en ham veri) → tema, öğrenme / review / bürokrasi payı |
| Ruh hali | prompt ve giden mesajlarda ton (sinir skoru, küfür/büyük harf oranı) — agent ve insan ayrı |

## 5. Ortamın etkisi
- Yer × saat profili: hangi ortamda hangi saatler verimli (ev vs okul vs dışarı).
- Takvim yükü ve insanla buluşma: el işi / buluşma blokları PC ölçüsünde "verimsiz" görünür, ayrı etiketlenmeli.
- Önceki gece uykusu → ertesi gün odak (gerçek uyku verisi olmadan vekil zayıf kalır).

## 6. Kurulum sırası (en az emekle)
1. Cihaz ağ IP'leri (sunucu logu) → ev/okul/yol.
2. PC pencere odağı → aktif/odak/dağılma.
3. Giden mesaj ve prompt zamanları → uyanma/uyuma, ton.
4. Takvim (okuma) → plan vs gerçek.
5. Telefon kullanımı (Android UsageStats) ve saat (uyku, adım).
6. Fotoğraf GPS → geçmişe dönük yer.
Her adımda: ham veri append-only, türev yeniden üretilebilir, kişiye özel eşikler repo dışında (data/config).
