"""Ticari belge hesaplamaları: Decimal ve kuruş hassasiyeti."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

KURUS = Decimal("0.01")


def decimal_deger(value: Any, alan_adi: str = "tutar") -> Decimal:
    try:
        return Decimal(str(value if value is not None else 0))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{alan_adi} sayısal bir değer olmalıdır.") from exc


def para_yuvarla(value: Any) -> Decimal:
    return decimal_deger(value).quantize(KURUS, rounding=ROUND_HALF_UP)


def belge_toplamlarini_hesapla(kalemler: list[dict]) -> dict[str, Decimal]:
    ara_toplam = Decimal("0.00")
    kdv_toplam = Decimal("0.00")

    for sira, kalem in enumerate(kalemler, start=1):
        miktar = decimal_deger(kalem.get("miktar"), f"{sira}. satır miktarı")
        fiyat = decimal_deger(
            kalem.get("birim_fiyat"), f"{sira}. satır birim fiyatı"
        )
        oran = decimal_deger(kalem.get("kdv_orani", 0), f"{sira}. satır KDV oranı")

        if miktar < 0 or fiyat < 0 or oran < 0:
            raise ValueError(f"{sira}. satırda negatif değer kullanılamaz.")

        satir_ara = para_yuvarla(miktar * fiyat)
        satir_kdv = para_yuvarla(satir_ara * oran / Decimal("100"))
        ara_toplam += satir_ara
        kdv_toplam += satir_kdv

    ara_toplam = para_yuvarla(ara_toplam)
    kdv_toplam = para_yuvarla(kdv_toplam)
    return {
        "ara_toplam": ara_toplam,
        "kdv_toplam": kdv_toplam,
        "genel_toplam": para_yuvarla(ara_toplam + kdv_toplam),
    }
