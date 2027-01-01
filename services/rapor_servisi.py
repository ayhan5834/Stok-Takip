# -*- coding: utf-8 -*-
"""AyhanMobil ortak raporlama ve özet servisi."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from database.db_baglanti import get_connection

KURUS = Decimal("0.01")


class RaporHatasi(ValueError):
    """Rapor parametreleri veya sorgu katmanı hatalarında yükseltilir."""


def _para(deger: Any) -> Decimal:
    if isinstance(deger, bool):
        return Decimal("0.00")
    try:
        tutar = Decimal(str(deger or 0))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")
    if not tutar.is_finite():
        return Decimal("0.00")
    return tutar.quantize(KURUS, rounding=ROUND_HALF_UP)


def _miktar(deger: Any) -> Decimal:
    if isinstance(deger, bool):
        return Decimal("0")
    try:
        miktar = Decimal(str(deger or 0))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")
    return miktar if miktar.is_finite() else Decimal("0")


def _like_escape(metin: str) -> str:
    return (
        (metin or "")
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def _donem_araligi(yil: int, ay: int | None = None) -> tuple[date, date]:
    if isinstance(yil, bool):
        raise RaporHatasi("Yıl değeri geçersizdir.")
    yil = int(yil)
    if ay is None:
        return date(yil, 1, 1), date(yil, 12, 31)
    if isinstance(ay, bool):
        raise RaporHatasi("Ay değeri geçersizdir.")
    ay = int(ay)
    if not 1 <= ay <= 12:
        raise RaporHatasi("Ay değeri 1 ile 12 arasında olmalıdır.")
    baslangic = date(yil, ay, 1)
    if ay == 12:
        bitis = date(yil, 12, 31)
    else:
        bitis = date.fromordinal(date(yil, ay + 1, 1).toordinal() - 1)
    return baslangic, bitis


def cari_bakiye_ozeti(arama: str = "", limit: int = 200) -> dict[str, Any]:
    """Cari raporları ve finansal özet ekranları için bakiye özeti."""
    limit = max(1, min(int(limit), 1000))
    desen = f"%{_like_escape(arama)}%"
    with get_connection() as conn:
        satirlar = conn.execute(
            """
            SELECT id, cari_kodu, unvan, grup, COALESCE(bakiye, 0) AS bakiye
            FROM cariler
            WHERE unvan ILIKE %s ESCAPE '\\' OR COALESCE(cari_kodu, '') ILIKE %s ESCAPE '\\'
            ORDER BY unvan
            LIMIT %s
            """,
            (desen, desen, limit),
        ).fetchall()

    kayitlar = [dict(r) for r in satirlar]
    alacak_toplami = sum((_para(k["bakiye"]) for k in kayitlar if _para(k["bakiye"]) > 0), Decimal("0.00"))
    borc_toplami = sum((abs(_para(k["bakiye"])) for k in kayitlar if _para(k["bakiye"]) < 0), Decimal("0.00"))

    return {
        "kayitlar": kayitlar,
        "kayit_sayisi": len(kayitlar),
        "alacak_toplami": alacak_toplami,
        "borc_toplami": borc_toplami,
        "net_bakiye": alacak_toplami - borc_toplami,
    }


def stok_durum_ozeti(arama: str = "", limit: int = 500) -> dict[str, Any]:
    """Stok raporları ve birim bazlı özetler için kart listesi ve toplamlar."""
    limit = max(1, min(int(limit), 2000))
    desen = f"%{_like_escape(arama)}%"
    with get_connection() as conn:
        satirlar = conn.execute(
            """
            SELECT id, stok_kodu, stok_adi, birim,
                   COALESCE(miktar, 0) AS miktar,
                   COALESCE(alis_fiyati, 0) AS alis_fiyati,
                   COALESCE(satis_fiyati, 0) AS satis_fiyati
            FROM stok_kartlari
            WHERE stok_adi ILIKE %s ESCAPE '\\' OR COALESCE(stok_kodu, '') ILIKE %s ESCAPE '\\'
            ORDER BY stok_adi
            LIMIT %s
            """,
            (desen, desen, limit),
        ).fetchall()

    kayitlar = [dict(r) for r in satirlar]
    birim_ozeti: dict[str, Decimal] = {}
    toplam_maliyet = Decimal("0.00")

    for k in kayitlar:
        birim = str(k.get("birim") or "adet").strip().lower()
        miktar = _miktar(k.get("miktar"))
        alis = _para(k.get("alis_fiyati"))
        birim_ozeti[birim] = birim_ozeti.get(birim, Decimal("0")) + miktar
        toplam_maliyet += (miktar * alis).quantize(KURUS, rounding=ROUND_HALF_UP)

    return {
        "kayitlar": kayitlar,
        "kayit_sayisi": len(kayitlar),
        "birim_ozeti": birim_ozeti,
        "toplam_maliyet": toplam_maliyet,
    }


def donem_ozeti(yil: int, ay: int | None = None) -> dict[str, Any]:
    """Ay sonu ve yıl sonu raporları için dönem sınırları ve fiş/cari/stok özetleri."""
    baslangic, bitis = _donem_araligi(yil, ay)
    cari = cari_bakiye_ozeti(limit=1000)
    stok = stok_durum_ozeti(limit=2000)

    fis_sayisi = 0
    fis_borc = Decimal("0.00")
    fis_alacak = Decimal("0.00")
    fis_tablosu_aktif = True

    try:
        with get_connection() as conn:
            satir = conn.execute(
                """
                SELECT COUNT(*) AS adet,
                       COALESCE(SUM(s.borc), 0) AS toplam_borc,
                       COALESCE(SUM(s.alacak), 0) AS toplam_alacak
                FROM public.muhasebe_fisleri f
                LEFT JOIN public.muhasebe_fis_satirlari s ON s.fis_id = f.id
                WHERE f.fis_tarihi BETWEEN %s AND %s
                  AND f.durum = 'ONAYLI'
                """,
                (baslangic, bitis),
            ).fetchone()
            if satir:
                fis_sayisi = int(satir["adet"] or 0)
                fis_borc = _para(satir["toplam_borc"])
                fis_alacak = _para(satir["toplam_alacak"])
    except Exception:
        fis_tablosu_aktif = False

    return {
        "yil": int(yil),
        "ay": int(ay) if ay is not None else None,
        "baslangic": baslangic,
        "bitis": bitis,
        "fis_tablosu_aktif": fis_tablosu_aktif,
        "fis_sayisi": fis_sayisi,
        "fis_borc": fis_borc,
        "fis_alacak": fis_alacak,
        "cari_ozet": cari,
        "stok_ozet": stok,
    }