"""cfv.uyanis + src/gsync/gog-uyanis — sentetik veriyle (gerçek takvim/WhatsApp yok)."""

import datetime as dt
import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from cfv import uyanis
from cfv.timeutil import DEFAULT_TZ as TZ

GSYNC = Path(__file__).resolve().parents[1] / "src" / "gsync"
_loader = importlib.machinery.SourceFileLoader("gog_uyanis", str(GSYNC / "gog-uyanis"))
gog_uyanis = importlib.util.module_from_spec(importlib.util.spec_from_loader("gog_uyanis", _loader))
_loader.exec_module(gog_uyanis)

D1, D2 = dt.date(2025, 3, 10), dt.date(2025, 3, 11)


def msg(ts, text="x", me=True, name="Ben", mid="m"):
    return json.dumps({"id": mid, "ts": ts, "fromMe": me, "senderName": name, "text": text, "chatJid": "c"})


@pytest.fixture
def store(tmp_path):
    p = tmp_path / "messages.jsonl"
    p.write_text("\n".join([
        msg("2025-03-09T23:30:00Z"),                          # 10 Mart 02:30 yerel → 04:00 öncesi, sayılmaz
        msg("2025-03-10T03:00:00Z", me=False, name="Biri"),   # 06:00, başkası
        msg("2025-03-10T03:10:00Z", name="cfv-main"),         # 06:10, ajan (ad)
        msg("2025-03-10T03:20:00Z", text="[cfv-main] rapor"),  # 06:20, 'Ben' ama ajan önekli
        msg("2025-03-10T04:41:37Z", text="[not] günaydın"),   # 07:41 → ilk (önek ajan adı değil)
        msg("2025-03-10T09:00:00Z"),
        "bozuk satır",
        msg("2025-03-11T05:05:59Z"),                          # 11 Mart 08:05
    ]) + "\n")
    return p


def test_ilk_mesajlar(store):
    got = uyanis.ilk_mesajlar({D1, D2, dt.date(2025, 3, 12)}, store)
    assert {g: t.strftime("%H:%M") for g, t in got.items()} == {D1: "07:41", D2: "08:05"}
    assert got[D1].tzinfo is not None and got[D1].second == 0


class FakeCal:
    def __init__(self, events=()):
        self.events = list(events)
        self.calls = []

    def __call__(self, *args, **kw):
        self.calls.append(args)
        if args[0] == "events":
            return {"events": self.events}
        return {}

    def writes(self):
        return [c for c in self.calls if c[0] in ("create", "update")]


def ev(eid, start, prop=True):
    e = {"id": eid, "status": "confirmed", "start": {"dateTime": start}, "end": {"dateTime": start}}
    if prop:
        e["extendedProperties"] = {"private": {"cfv": "uyanis"}}
    return e


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CFV_GCAL_ACCOUNT", "me@example.com")


def _arg(call, flag):
    return call[call.index(flag) + 1]


def test_run_creates_then_state_skips(env, store, monkeypatch):
    cal = FakeCal()
    monkeypatch.setattr(uyanis, "gog", cal)
    assert uyanis.run([D1, D2], store=store) == [(D1, "olustur", "07:41"), (D2, "olustur", "08:05")]
    c = cal.writes()[0]
    assert c[:2] == ("create", "primary") and _arg(c, "--summary") == "Uyandı"
    assert _arg(c, "--from") == "2025-03-10T07:41:00+03:00" and _arg(c, "--to") == "2025-03-10T07:56:00+03:00"
    assert _arg(c, "--transparency") == "transparent" and _arg(c, "--visibility") == "private"
    assert _arg(c, "--private-prop") == "cfv=uyanis" and _arg(c, "--send-updates") == "none"
    assert "--attendees" not in c
    cal.calls.clear()
    assert uyanis.run([D1, D2], store=store) == [(D1, "yazildi", "07:41"), (D2, "yazildi", "08:05")]
    assert cal.calls == []                                     # o gün yazıldı → takvime hiç sorulmaz


def test_run_existing_later_updates_earlier_keeps(env, store, monkeypatch):
    cal = FakeCal([ev("a", "2025-03-10T08:00:00+03:00"), ev("b", "2025-03-11T07:00:00+03:00"),
                   ev("x", "2025-03-11T05:00:00+03:00", prop=False)])   # süzgeç dışı olay sayılmaz
    monkeypatch.setattr(uyanis, "gog", cal)
    assert uyanis.run([D1, D2], store=store) == [(D1, "guncelle", "07:41"), (D2, "var", "07:00")]
    (u,) = cal.writes()
    assert u[:3] == ("update", "primary", "a") and _arg(u, "--from") == "2025-03-10T07:41:00+03:00"
    assert json.loads(uyanis.state_path().read_text()) == {"2025-03-10": "07:41", "2025-03-11": "07:00"}


def test_run_earlier_message_after_state_rechecks(env, store, monkeypatch):
    uyanis.state_path().parent.mkdir(parents=True)
    uyanis.state_path().write_text(json.dumps({"2025-03-10": "08:30"}))
    cal = FakeCal([ev("a", "2025-03-10T08:30:00+03:00")])
    monkeypatch.setattr(uyanis, "gog", cal)
    assert uyanis.run([D1], store=store) == [(D1, "guncelle", "07:41")]


def test_run_dry_run_writes_nothing(env, store, monkeypatch):
    cal = FakeCal()
    monkeypatch.setattr(uyanis, "gog", cal)
    assert uyanis.run([D1, dt.date(2025, 3, 12)], dry_run=True, store=store) == [
        (D1, "olustur", "07:41"), (dt.date(2025, 3, 12), "mesaj-yok", None)]
    assert cal.writes() == [] and not uyanis.state_path().exists()


# --- gog-uyanis izin listesi ---

CREATE = ["--account", "me@example.com", "calendar", "create", "primary", "--summary", "Uyandı",
          "--from", "2025-03-10T07:41:00+03:00", "--to", "2025-03-10T07:56:00+03:00",
          "--transparency", "transparent", "--visibility", "private", "--private-prop", "cfv=uyanis",
          "--send-updates", "none", "--json"]


@pytest.fixture
def fake_gog(tmp_path):
    """calendar event primary <id> → id 'u' ise cfv=uyanis, değilse özelliksiz olay."""
    p = tmp_path / "gog"
    p.write_text(f"#!{sys.executable}\nimport json,sys\nprop={{'private':{{'cfv':'uyanis'}}}} if 'u' in sys.argv else {{}}\n"
                 "print(json.dumps({'event':{'id':'z','extendedProperties':prop}}))\n")
    p.chmod(0o755)
    return str(p)


def test_gog_uyanis_allows(fake_gog):
    assert gog_uyanis.check(CREATE, fake_gog) is None
    assert gog_uyanis.check(["--account", "a", "calendar", "events", "primary", "--private-prop-filter",
                             "cfv=uyanis", "--all-pages", "--json"], fake_gog) is None
    assert gog_uyanis.check(["--enable-commands=calendar", "calendar", "update", "primary", "u", "--from", "x",
                             "--to", "y", "--send-updates", "none", "--json"], fake_gog) is None


@pytest.mark.parametrize("args,why", [
    ([a for a in CREATE if a not in ("--private-prop", "cfv=uyanis")], "zorunlu"),
    (CREATE + ["--attendees", "x@example.com"], "izinsiz bayrak"),
    (CREATE + ["--rrule", "RRULE:FREQ=DAILY"], "izinsiz bayrak"),
    ([*CREATE[:-3], "--send-updates", "all"], "yalnız none"),
    (["calendar", "create", "other@example.com", "--private-prop", "cfv=uyanis"], "primary"),
    (["calendar", "delete", "primary", "u"], "izin listesinde değil"),
    (["calendar", "update", "primary", "n", "--from", "x"], "cfv=uyanis değil"),
    (["calendar", "update", "primary", "u", "--private-prop", "cfv=baska"], "yalnız --private-prop"),
    (["gmail", "send", "--to", "x"], "izin listesinde değil"),
    (["--enable-commands=gmail", "calendar", "events"], "izinli değil"),
    (["calendar", "events", "-y"], "yasak"),
])
def test_gog_uyanis_rejects(args, why, fake_gog):
    r = gog_uyanis.check(args, fake_gog)
    assert r and why in r


def test_calendar_ingest_skips_own_events(tmp_path, monkeypatch):
    from cfv import db
    from cfv.sources import calendar_gcal
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    conn = db.connect(db.init_db(tmp_path / "t.sqlite"))
    C = "me@example.com"
    e = {"CalendarID": C, "id": "n", "summary": "olay", "start": {"dateTime": "2025-03-10T10:00:00+03:00"}}
    own = {**e, "id": "u", "summary": "Uyandı", "extendedProperties": {"private": {"cfv": "uyanis"}}}
    p = tmp_path / "events.json"
    p.write_text(json.dumps({"fetched_at": "2025-03-20T00:00:00Z", "calendars": [{"id": C}], "events": [e, own]}))
    assert calendar_gcal.ingest(conn, p)["events"] == 1
    assert [r[0] for r in conn.execute("SELECT external_id FROM event")] == [f"{C}/n"]
