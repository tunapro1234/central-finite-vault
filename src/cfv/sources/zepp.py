"""Zepp / Amazfit saat (uygulama yedeği) → günlük aktivite, uyku ve egzersiz event'leri.

SAAT DİLİMİ: uygulamanın gün damgaları (activitySummary.dayTimestamp, sleepStage.currentDate) telefondaki
uygulamanın saat dilimine göre gece yarısıdır ve bu dilim kullanıcının bulunduğu yeri izlemez (ör. İstanbul'dayken
America/Chicago gece yarısı = 05:00Z/06:00Z; sonra 21:00Z). Saatin kaydettiği dakikalar (uyku startTime/endTime) ise
saatin yerel gününe, yani ZEPP_TZ gece yarısına göredir. Bu yüzden damgadan yalnız TAKVİM GÜNÜ alınır, gün başı
ZEPP_TZ'de açıkça kurulur (makinenin ve uygulamanın saat dilimine bağlı değil). @1 damgayı doğrudan gün başı
sayıyordu → uyku 8–9 sa ileride, gün olayı ve egzersizler yanlış ofsetle yazılıyordu.
Yurt dışında saat oranın yerel saatine geçer ama Zepp verisinde konum yok: isteğe bağlı dönem tablosu
`<CFV_DATA>/config/zepp-tz.json` ([{"from": "YYYY-MM-DD", "to": "YYYY-MM-DD", "tz": "<IANA>"}, ...], uçlar dahil,
kişisel veri → repo dışı) uyanılan güne (uyku), güne (zepp_day) ya da ana (egzersiz) göre ZEPP_TZ'nin yerine geçer.
Dosya yoksa her şey ZEPP_TZ. Egzersizde GPS boylamı kaynağın saat dilimiyle uyuşuyorsa o dilim önceliklidir.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from cfv import db
from cfv.ingest import Batch, drop_other_snapshots, iphone_extract, open_ro, snapshot_of
from cfv.timeutil import DEFAULT_TZ, UTC, from_unix, offset_of

IMPORTER = "cfv.sources.zepp@2"
DOCS = ("AppDomain-com.huami.watch", "Documents")  # en yeni extract-<tarih>/ altında
ZEPP_TZ: ZoneInfo = DEFAULT_TZ  # saatin yerel günü (Europe/Istanbul)
TZ_TABLE = ("config", "zepp-tz.json")  # CFV_DATA altında, isteğe bağlı

# sleepStage.sleepType: 4 = tüm uyku zarfı; diğerleri evreler (zarf toplamıyla doğrulandı)
SLEEP_STAGE = {1: "awake", 2: "light", 3: "rem", 5: "deep"}
# Huami spor kodları (kısmi; bilinmeyenler 'egzersiz <kod>' olarak kalır)
SPORT = {1: "koşu", 6: "yürüyüş", 8: "koşu bandı", 9: "bisiklet", 10: "kapalı bisiklet",
         12: "eliptik", 14: "havuz yüzme", 15: "açık su yüzme", 16: "serbest antrenman",
         21: "ip atlama", 23: "kürek", 60: "yoga"}


def _user_dir(docs: Path) -> Path:
    for p in sorted(docs.iterdir()):
        if p.is_dir() and p.name.isdigit() and (p / "HMCorePersistanceDatabaseV1.sqlite").exists() \
                and p.name != "0":
            return p
    raise FileNotFoundError(docs / "<kullanıcı-id>/HMCorePersistanceDatabaseV1.sqlite")

def stamp_date(day_ts: int) -> dt.date:
    """Uygulamanın gün damgası (herhangi bir UTC−11…UTC+12 dilimindeki gece yarısı) → takvim günü.
    Gece yarısı +12 sa her zaman aynı UTC gününe düşer: 05:00Z (Chicago) → aynı gün, 21:00Z (İstanbul) → ertesi gün."""
    return (from_unix(day_ts) + dt.timedelta(hours=12)).date()


def day_start(day: dt.date, tz: dt.tzinfo = ZEPP_TZ) -> dt.datetime:
    """`day` gününün `tz`'deki gece yarısı (aware); ofset o güne göre (yaz saati dahil) ZoneInfo'dan."""
    return dt.datetime(day.year, day.month, day.day, tzinfo=tz)


def offset_min(t: dt.datetime, tz: dt.tzinfo = ZEPP_TZ) -> int:
    return int(t.astimezone(tz).utcoffset().total_seconds() // 60)


def workout_offset(start: dt.datetime, src_tz: str | None, mean_lon: float | None,
                   fallback: dt.tzinfo = ZEPP_TZ) -> int:
    """Egzersiz ofseti (dk). Kaynağın dilimi (DataSource.timeZone) uygulamanın ayarıdır, yeri izlemez: yalnız GPS
    boylamı o dilimle uyuşuyorsa (|boylam/15 − ofset_sa| ≤ 2) kullanılır; yoksa `fallback` (tablo ya da ZEPP_TZ)."""
    off = offset_of(start, src_tz)
    if off is not None and mean_lon is not None and abs(mean_lon / 15 - off / 60) <= 2:
        return off
    return offset_min(start, fallback)


class TzTable:
    """Dönem → saat dilimi (zepp-tz.json). Kapsanmayan gün/an ZEPP_TZ."""

    def __init__(self, periods: list[tuple[dt.date, dt.date, ZoneInfo]] = ()):
        self.periods = sorted(periods, key=lambda p: p[0])
        for (a1, b1, _), (a2, _, _) in zip(self.periods, self.periods[1:]):
            if a2 <= b1:
                raise ValueError(f"zepp-tz: dönemler çakışıyor ({a1}..{b1} / {a2}..)")

    @classmethod
    def load(cls, path: Path | None = None) -> "TzTable":
        path = path or db.data_dir().joinpath(*TZ_TABLE)
        if not path.exists():
            return cls()
        periods = []
        for i, r in enumerate(json.loads(path.read_text())):
            a, b = dt.date.fromisoformat(r["from"]), dt.date.fromisoformat(r["to"])
            if b < a:
                raise ValueError(f"{path.name}[{i}]: to < from")
            periods.append((a, b, ZoneInfo(r["tz"])))  # bilinmeyen ad → ZoneInfoNotFoundError (sessiz geçmez)
        return cls(periods)

    def day(self, d: dt.date) -> ZoneInfo:
        for a, b, tz in self.periods:
            if a <= d <= b:
                return tz
        return ZEPP_TZ

    def at(self, t: dt.datetime) -> ZoneInfo:
        for a, b, tz in self.periods:
            if day_start(a, tz) <= t < day_start(b + dt.timedelta(days=1), tz):
                return tz
        return ZEPP_TZ


def ingest(conn, docs: Path | None = None, tz_table: TzTable | None = None) -> dict:
    docs = docs or iphone_extract().joinpath(*DOCS)
    udir = _user_dir(docs)
    tzt = tz_table if tz_table is not None else TzTable.load()
    core = open_ro(udir / "HMCorePersistanceDatabaseV1.sqlite")
    batch = Batch(conn, "zepp", udir, IMPORTER, snapshot=snapshot_of(udir))
    drop_other_snapshots(conn, "zepp", batch.source_id)
    stats = {"days": 0, "sleeps": 0, "workouts": 0, "tz_periods": len(tzt.periods), "sleeps_other_tz": 0}

    pai = {}
    fb_path = udir / "HMDBFirstBeatDataBaseV2.sqlite"
    if fb_path.exists():
        for r in open_ro(fb_path).execute(
                "SELECT timestamp, timeZone, dailyPAI, totalPAI, restHR, maxHR FROM device_pai_v2"):
            day = (from_unix(r["timestamp"]) + dt.timedelta(seconds=int(r["timeZone"] or 0) * 900
                   if abs(int(r["timeZone"] or 0)) < 60 else dt.timedelta(0))).date().isoformat()
            pai[day] = dict(r)

    # --- günlük aktivite ---
    for r in core.execute("""SELECT dateStr, dayTimestamp, timeZone, stepCount, stepDistance,
                                    stepCalories, walkTime, runTime, restHeartRate, todayMaxHR, stepGoal
                             FROM activitySummary WHERE dateStr IS NOT NULL ORDER BY dateStr"""):
        d = dt.date.fromisoformat(r["dateStr"])
        tz = tzt.day(d)
        start, day_end = day_start(d, tz), day_start(d + dt.timedelta(days=1), tz)  # yaz saati günü 23/25 sa
        off = offset_min(start, tz)
        p = pai.get(r["dateStr"], {})
        steps = r["stepCount"] or 0
        payload = {"steps": steps, "distance_m": r["stepDistance"], "calories": r["stepCalories"],
                   "walk_min": r["walkTime"], "run_min": r["runTime"], "step_goal": r["stepGoal"],
                   "rest_hr": r["restHeartRate"] or p.get("restHR") or None,
                   "max_hr": r["todayMaxHR"] or p.get("maxHR") or None,
                   "pai_daily": round(p["dailyPAI"], 1) if p.get("dailyPAI") else None,
                   "pai_total": p.get("totalPAI")}
        if not steps and not payload["pai_daily"]:
            continue
        batch.event(f"day/{r['dateStr']}", "zepp_day", start, end=day_end,
                    tz_offset_min=off, time_quality="day", day=r["dateStr"],
                    title=f"{steps:,} adım".replace(",", "."), payload=payload)
        stats["days"] += 1

    # --- uyku (gece başına zarf + evre toplamları; dakikalar gün başına göre, negatif = önceki akşam)
    nights: dict[int, dict] = {}
    for r in core.execute("SELECT currentDate, sleepType, startTime, endTime FROM sleepStage"):
        n = nights.setdefault(r["currentDate"], {"env": None, "stages": {}, "span": None})
        sp = n["span"]
        n["span"] = (r["startTime"], r["endTime"]) if sp is None else (
            min(sp[0], r["startTime"]), max(sp[1], r["endTime"]))
        if r["sleepType"] == 4:
            s, e = r["startTime"], r["endTime"]
            env = n["env"]
            n["env"] = (s, e) if env is None else (min(env[0], s), max(env[1], e))
        else:
            k = SLEEP_STAGE.get(r["sleepType"], f"t{r['sleepType']}")
            n["stages"][k] = n["stages"].get(k, 0) + (r["endTime"] - r["startTime"] + 1)
    for day_ts, n in sorted(nights.items()):
        env = n["env"] or n["span"]  # zarf yoksa evrelerin kapsadığı aralık
        wake_day = stamp_date(day_ts)  # damganın günü = uyanılan gün; dakikalar o günün yerel gece yarısına göre
        tz = tzt.day(wake_day)
        base = day_start(wake_day, tz).astimezone(UTC)  # dakikalar geçen gerçek süre (UTC'de toplanır)
        start = base + dt.timedelta(minutes=env[0])
        end = base + dt.timedelta(minutes=env[1] + 1)
        total = int((end - start).total_seconds() // 60)
        if total < 20:
            continue
        local_day = wake_day.isoformat()
        asleep = sum(n["stages"].get(k, 0) for k in ("light", "deep", "rem"))
        h, m = divmod(asleep or total, 60)  # başlık: uyunan süre (uyanıklık hariç)
        other = tz is not ZEPP_TZ
        batch.event(f"sleep/{day_ts}", "sleep", start, end=end, tz_offset_min=offset_min(end, tz), day=local_day,
                    title=f"uyku {h}s {m:02d}dk",
                    payload={"total_min": total, "asleep_min": asleep or None, "envelope": n["env"] is not None,
                             **{f"{k}_min": v for k, v in n["stages"].items()},
                             **({"tz": tz.key} if other else {})})
        stats["sleeps"] += 1
        stats["sleeps_other_tz"] += other

    # --- egzersizler ---
    hm_path = udir / "healthMatrix.sqlite"
    if hm_path.exists():
        hm = open_ro(hm_path)
        for r in hm.execute("""SELECT w.dataId, w.activityType, w.duration, s.startDate, s.endDate,
                                      d.timeZone
                               FROM Workout w JOIN Samples s ON s.dataId = w.dataId
                               LEFT JOIN DataSource d ON d.sourceId = s.dataSourceId"""):
            start, end = from_unix(r["startDate"], ms=True), from_unix(r["endDate"], ms=True)
            name = SPORT.get(r["activityType"], f"egzersiz {r['activityType']}")
            mins = round((r["duration"] or (end - start).total_seconds()) / 60)
            pts, lon = hm.execute("SELECT count(*), avg(longitude) FROM WorkoutLocation WHERE activityId=?",
                                  (r["dataId"],)).fetchone()
            off = workout_offset(start, r["timeZone"], lon, fallback=tzt.at(start))
            batch.event(f"workout/{r['dataId']}", "workout", start, end=end, tz_offset_min=off,
                        title=f"{name} {mins} dk",
                        payload={"activity_type": r["activityType"], "duration_min": mins,
                                 "tz": r["timeZone"], "gps_points": pts or None})
            stats["workouts"] += 1
    return stats
