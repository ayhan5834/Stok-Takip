# -*- coding: utf-8 -*-
"""AyhanMobil cari servisi. Mevcut cariler tablosunu kullanır.
Bakiye güncelleme çağrıları belge işlemiyle AYNI transaction içinde yapılmalıdır.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from database.db_baglanti import get_connection

KURUS = Decimal("0.01")


class CariHatasi(ValueError):
    pass


def _cari_id(deger) -> int:
    if isinstance(deger, bool):
        raise CariHatasi("Geçersiz cari ID")
    try:
        cari_id = int(deger)
    except (TypeError, ValueError) as exc:
        raise CariHatasi("Geçersiz cari ID") from exc
    if cari_id <= 0:
        raise CariHatasi("Cari ID pozitif olmalıdır")
    return cari_id


def _tutar(deger) -> Decimal:
    try:
        tutar = Decimal(str(deger))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise CariHatasi("Geçersiz tutar") from exc
    if not tutar.is_finite() or tutar <= 0:
        raise CariHatasi("Tutar sıfırdan büyük olmalıdır")
    return tutar.quantize(KURUS, rounding=ROUND_HALF_UP)


def _like_escape(metin: str) -> str:
    return (
        (metin or "")
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def cari_getir(cari_id):
    cid = _cari_id(cari_id)
    with get_connection() as conn:
        satir = conn.execute(
            "SELECT id, cari_kodu, unvan, grup, bakiye FROM cariler WHERE id = %s",
            (cid,),
        ).fetchone()
        return dict(satir) if satir else None


def carileri_listele(arama="", limit=100):
    limit = max(1, min(int(limit), 500))
    desen = f"%{_like_escape(arama)}%"
    with get_connection() as conn:
        satirlar = conn.execute(
            """
            SELECT id, cari_kodu, unvan, grup, bakiye
            FROM cariler
            WHERE unvan ILIKE %s ESCAPE '\\' OR COALESCE(cari_kodu, '') ILIKE %s ESCAPE '\\'
            ORDER BY unvan
            LIMIT %s
            """,
            (desen, desen, limit),
        ).fetchall()
        return [dict(s) for s in satirlar]


def bakiye_hareketi_uygula(conn, cari_id, tutar, yon):
    """Var olan transaction içindeki bakiye düzeltmesi. Tek başına çağırmayın.
    yon: +1 artırır, -1 azaltır. Ödeme/tahsilat yönü üst katmanda belirlenir.
    """
    if isinstance(yon, bool) or yon not in (1, -1):
        raise CariHatasi("Yön +1 veya -1 olmalıdır")
    cid = _cari_id(cari_id)
    fark = _tutar(tutar) * yon
    sonuc = conn.execute(
        """
        UPDATE cariler
        SET bakiye = COALESCE(bakiye, 0) + %s
        WHERE id = %s
        RETURNING id, bakiye
        """,
        (fark, cid),
    ).fetchone()
    if not sonuc:
        raise CariHatasi("Cari bulunamadı")
    return dict(sonuc)