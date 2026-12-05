"""Mola bildirimi (PLAN §4.12, Deney 2): öğle molası kural 2 koşulu sürerken 45. dakikada laptop-notify.

Sınırlar: mola başına 1 · günde en çok 3 · sessiz saatler 23:30–06:30 · "1 sa sessiz" açıkken yok.
Yalnız gerçek veri modunda ve şifre ayarlıyken çalışır (sentetik önizleme bildirim göndermez).
Metinde isim, mesaj, pencere başlığı ya da sağlık değeri yok: yalnız mola dakikası, hedef ve bugünkü odak dakikası.
Gönderilen her bildirim elle kaydına {"tur": "bildirim", "neden": "mola"} olarak yazılır (sayaç oradan okunur).
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import threading
import time

from cfv.timeutil import DEFAULT_TZ
from cfv_site import bicim, kayit, oneri

ESIK_DK = 45
GUNLUK_EN_COK = 3
SESSIZ_SAAT = (23.5, 6.5)
ARALIK_SN = 60


def karar(K: dict, D: dict, simdi: dt.datetime) -> str | None:
    """Gönderilecek metin ya da None (saf; birim testli)."""
    mola = K.get("mola")
    if not mola or not K.get("bugun"):
        return None
    t = simdi.hour + simdi.minute / 60
    if t >= SESSIZ_SAAT[0] or t < SESSIZ_SAAT[1] or D.get("sessiz_bit"):
        return None
    if mola["mola"] < ESIK_DK + int(D.get("mola_uzat") or 0):
        return None
    gecmis = D.get("bildirimler") or []
    if len(gecmis) >= GUNLUK_EN_COK:
        return None
    bas = simdi.timestamp() - mola["mola"] * 60
    if any(b["ts"] >= bas - 60 for b in gecmis):          # bu mola için zaten gitti
        return None
    return (f"Öğle molası {bicim.sure(mola['mola'])} · hedef {bicim.sure(mola['hedef'])}"
            f" · bugün {bicim.sure(K.get('odak') or 0)}").replace(" ", " ")


def gonder(metin: str) -> bool:
    try:
        r = subprocess.run(["laptop-notify", "Mola", metin, "normal"], timeout=10, capture_output=True,
                           env={**os.environ, "BP_AGENT": "cfv-site"})
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def bir_tur(topla_fn, simdi: dt.datetime | None = None, gonder_fn=gonder) -> str | None:
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    t = simdi.hour + simdi.minute / 60
    if not (oneri.MOLA_PENCERE[0] <= t <= oneri.MOLA_PENCERE[1] + 0.25):    # öğle penceresi dışında hiç hesaplama
        return None
    D = kayit.durum(simdi.date(), False, simdi.timestamp())
    if D["sessiz_bit"] or len(D["bildirimler"]) >= GUNLUK_EN_COK:
        return None
    K = topla_fn(simdi)
    metin = karar(K, D, simdi)
    if metin and gonder_fn(metin):
        kayit.olay(simdi.date(), {"tur": "bildirim", "neden": "mola"}, False, ts=simdi.timestamp())
        return metin
    return None


def baslat(etkin_fn, topla_fn) -> threading.Thread | None:
    """Arka plan iş parçacığı (60 sn). etkin_fn: gerçek mod + şifre ayarlı mı. CFV_SITE_BILDIRIM=0 kapatır."""
    if os.environ.get("CFV_SITE_BILDIRIM", "1") == "0":
        return None

    def dongu():
        while True:
            try:
                if etkin_fn():
                    bir_tur(topla_fn)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"bildirim atlandı: {type(e).__name__}\n")
            time.sleep(ARALIK_SN)

    th = threading.Thread(target=dongu, name="cfv-bildirim", daemon=True)
    th.start()
    return th
