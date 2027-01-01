# -*- coding: utf-8 -*-
"""AyhanMobil stok servisi. Mevcut stok_kartlari tablosunu kullanır.
Stok değişimleri ilgili belgeyle AYNI transaction içinde yapılmalıdır.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from database.db_baglanti import get_connection


class StokHatasi(ValueError):
    pass


def _stok_id(deger) -> int:
    if isinstance(deger, bool):
        raise StokHatasi("Geçersiz stok ID")
    try:
        stok_id = int(deger)
    except (TypeError, ValueError) as exc:
        raise StokHatasi("Geçersiz stok ID") from exc
    if stok_id <= 0:
        raise StokHatasi("Stok ID pozitif olmalıdır")
    return stok_id


def _miktar(deger) -> Decimal:
    if isinstance(deger, bool):
        raise StokHatasi("Geçersiz miktar")
    try:
        miktar = Decimal(str(deger))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise StokHatasi("Geçersiz miktar") from exc
    if not miktar.is_finite() or miktar <= 0:
        raise StokHatasi("Miktar sıfırdan büyük olmalıdır")
    return miktar


def _like_escape(metin: str) -> str:
    return (
        (metin or "")
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def stok_getir(stok_id):
    sid = _stok_id(stok_id)
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, stok_kodu, stok_adi, birim, miktar,
                   alis_fiyati, satis_fiyati
            FROM stok_kartlari
            WHERE id = %s
            """,
            (sid,),
        ).fetchone()
        return dict(row) if row else None


def stoklari_listele(arama="", limit=100):
    limit = max(1, min(int(limit), 500))
    desen = f"%{_like_escape(arama)}%"
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, stok_kodu, stok_adi, birim, miktar,
                   alis_fiyati, satis_fiyati
            FROM stok_kartlari
            WHERE stok_adi ILIKE %s ESCAPE '\\' OR COALESCE(stok_kodu, '') ILIKE %s ESCAPE '\\'
            ORDER BY stok_adi
            LIMIT %s
            """,
            (desen, desen, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def stok_hareketi_uygula(conn, stok_id, miktar, yon):
    """yon +1: giriş, -1: çıkış. Tek transaction içinde kullanılmalıdır."""
    if isinstance(yon, bool) or yon not in (1, -1):
        raise StokHatasi("Yön +1 veya -1 olmalıdır")
    sid = _stok_id(stok_id)
    miktar_dec = _miktar(miktar)
    degisim = miktar_dec * yon
    row = conn.execute(
        """
        UPDATE stok_kartlari
        SET miktar = COALESCE(miktar, 0) + %s
        WHERE id = %s AND COALESCE(miktar, 0) + %s >= 0
        RETURNING id, miktar
        """,
        (degisim, sid, degisim),
    ).fetchone()
    if not row:
        raise StokHatasi("Stok bulunamadı veya miktar yetersiz")
    return dict(row)