"""Tuna'nın WhatsApp hesabından giden mesajı kim yazdı: 'tuna' | 'agent:<ad>' | 'bilinmiyor'.

Sunucudaki agentlar (bp wa / wa send → /srv/whatsapp köprüsü) Tuna'nın hesabıyla yazar; telefonda ve iPhone yedeğinde
bu mesajlar da 'from_me' görünür. Ayırıcı sinyal köprü store'unun (raw/whatsapp-kopru, köprünün messages.jsonl'inin
salt-eklenen kopyası) İKİ ayrı yazıcısıdır:
  - telefon/WA Web yolu (Baileys messages.upsert): fromMe kaydında senderName = 'Ben' → Tuna;
  - outbox yolu (agent gönderimi): senderName = job.agent ('server-necati', 'declared?:x', 'cron?:y', ...) → agent.
Kayıttaki id = WhatsApp stanza id'si = iPhone ChatStorage ZSTANZAID; iPhone yedeğindeki giden mesaj da aynı id ile
eşlenir. Köprünün ilk kaydından önce agent gönderim yolu yoktu → 'tuna'. Köprü döneminde store'da olmayan giden
(köprü kapalıyken telefondan, metinsiz tür, yok sayılan sohbet): metin '[<bilinen agent>] ' önekiyle başlıyorsa agent,
yoksa 'bilinmiyor' (büyük olasılıkla Tuna; köprü kendi gönderimini her zaman store'a yazar).

Olay payload'ı (from_me olaylarda): yazan=<etiket>; agent ise ayrıca agent=<ad> ve sender=<ad>.
Tüketiciler "Tuna yazdı" için: from_me AND json_extract(payload,'$.agent') IS NULL  (bkz. TUNA_SQL).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

TUNA = "tuna"
UNKNOWN = "bilinmiyor"
TUNA_NAMES = {"Ben", "Tuna", "Tuna Gül", ""}       # telefon yolunun yazdığı ad ('Ben'); eski/elle sürümler
AGENT_PREFIX = re.compile(r"\[([a-z0-9]+(?:-[a-z0-9]+)*)\]")
_DECLARED = re.compile(r"(?:declared|agent)\?:(.+)")   # wa send kimlik tahmini: 'declared?:x', 'agent?:x'
# SQL: Tuna'nın kendi yazdığı giden mesaj (agent işaretli olanlar hariç). 'e' takma adı gerekmez.
TUNA_SQL = "json_extract(payload,'$.from_me') AND json_extract(payload,'$.agent') IS NULL"


def agent_name(sender_name: str) -> str:
    """Köprü giden kaydındaki job.agent → agent adı ('declared?:x' → 'x', 'cron?:y' → 'cron:y')."""
    s = (sender_name or "").strip()
    m = _DECLARED.fullmatch(s)
    if m:
        return m.group(1)
    return s.replace("?:", ":").rstrip("?") or "agent"


def store_agent(rec: dict) -> str | None:
    """Köprü store kaydı agent'ın outbox gönderimi mi? Ad ya da None."""
    if not rec.get("fromMe"):
        return None
    sn = rec.get("senderName")
    if sn is None or sn in TUNA_NAMES:
        return None
    return agent_name(sn)


@dataclass
class Index:
    agents: dict[str, str] = field(default_factory=dict)   # stanza id → agent adı
    tuna: set[str] = field(default_factory=set)            # telefon yolundan gelen giden id'ler
    start: dt.datetime | None = None                        # köprünün ilk kaydı
    known: set[str] = field(default_factory=set)            # görülmüş agent adları (önek denetimi için)

    def add(self, rec: dict) -> None:
        try:
            t = dt.datetime.fromisoformat(rec["ts"].replace("Z", "+00:00"))
        except (KeyError, AttributeError, ValueError):
            t = None
        if t and (self.start is None or t < self.start):
            self.start = t
        if not rec.get("fromMe") or not rec.get("id"):
            return
        ag = store_agent(rec)
        if ag:
            self.agents[rec["id"]] = ag
            self.known.add(ag)
        else:
            self.tuna.add(rec["id"])

    def prefixed_agent(self, text: str | None) -> str | None:
        m = AGENT_PREFIX.match(text or "")
        return m.group(1) if m and m.group(1) in self.known else None

    def yazan(self, msg_id: str | None, t: dt.datetime, text: str | None) -> str:
        """Giden (from_me) mesajın yazanı. msg_id: stanza id; t: UTC zaman."""
        if msg_id and msg_id in self.agents:
            return "agent:" + self.agents[msg_id]
        if msg_id and msg_id in self.tuna:
            ag = self.prefixed_agent(text)             # telefon yolundan ama bilinen agent önekiyle: yankı/kopya
            return "agent:" + ag if ag else TUNA
        if self.start is not None and t < self.start:
            return TUNA
        ag = self.prefixed_agent(text)
        return "agent:" + ag if ag else UNKNOWN


def load(raw: Path) -> Index:
    """raw/whatsapp-kopru/*.jsonl → Index (yalnız okur). Dizin yoksa boş Index (her giden 'bilinmiyor')."""
    idx = Index()
    if not raw.is_dir():
        return idx
    for f in sorted(raw.glob("*.jsonl")):
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    idx.add(json.loads(line))
                except ValueError:
                    continue
    return idx


def mark(payload: dict, yazan: str) -> str | None:
    """payload'a yazan (+ agent ise agent/sender) yaz; agent adını döndür."""
    payload["yazan"] = yazan
    if yazan.startswith("agent:"):
        ag = yazan[6:]
        payload["agent"] = ag
        payload["sender"] = ag
        return ag
    return None
