"""Kişi eşleşmeleri — hesap ingest'te (cfv.kimlik); site yalnız okur ve kararları anında yansıtır.

cfv.sqlite `person_match` (öneriler) ve `person_uid` (kalıcı kimlik) cfv.kimlik'in ürünüdür. Site, ingest yeniden
koşana kadar Tuna'nın yeni kararlarını aynı union-find'la (cfv.kimlik.build) okuma anında uygular.
person_match boşsa (eski DB) öneriler burada cfv.kimlik.compute_candidates ile hesaplanır.
"""

from __future__ import annotations

from cfv.kimlik import (  # noqa: F401  (site modülleri buradan alır)
    AUTO_MIN,
    METHOD_LABEL,
    NAME_RANK,
    Alias,
    Candidate,
    Edge,
    Groups,
    Key,
    _pair,
    build,
    compute_candidates,
    email_local_name,
    group_name,
    load_aliases,
    norm_name,
    phone_digits,
    read_candidates,
)
