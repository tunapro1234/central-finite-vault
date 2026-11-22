"""cfv-iphone tur: eşleştirme yokken sessiz atlar (0), birden fazla eşleştirmede hata (2). Sentetik."""

import argparse

import pytest

from cfv_iphone import ayar, cli, mux


@pytest.fixture(autouse=True)
def ortam(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(cli.goruntu, "bekleyenler", list)


def _tur():
    return cli.k_tur(argparse.Namespace(zorla=False))


def test_eslesme_yoksa_sessiz_atlar(monkeypatch, capsys):
    monkeypatch.setattr(mux, "eslesmis", dict)
    monkeypatch.setattr(mux, "telefonu_bul", lambda u: pytest.fail("telefon aranmamalı"))
    assert _tur() == 0
    assert "atlandı" in capsys.readouterr().err
    assert "eşleştirme kaydı yok, atlandı" in (ayar.logs() / ayar.LOG).read_text()
    assert cli.durum_oku()["son_hata"] == "eşleştirme yok"


def test_birden_fazla_eslesme_hata(monkeypatch):
    monkeypatch.setattr(mux, "eslesmis", lambda: {"a": "UDID-1", "b": "UDID-2"})
    monkeypatch.setattr(mux, "telefonu_bul", lambda u: pytest.fail("telefon aranmamalı"))
    assert _tur() == 2
    assert cli.durum_oku()["son_hata"] == "birden fazla eşleştirme"
