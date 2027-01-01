# -*- coding: utf-8 -*-
"""Belge katmanının ortak doğrulama ve hesaplama kuralları."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from utils.hesaplamalar import belge_toplamlarini_hesapla


class BelgeHatasi(ValueError):
    pass


def _decimal_dogrula(deger: Any, alan_adi: str, sira: int) -> Decimal:
    try:
        tutar = Decimal(str(deger))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise BelgeHatasi(f"{sira}. satırda {alan_adi} geçersiz.") from exc
    if not tutar.is_finite():
        raise BelgeHatasi(f"{sira}. satırda {alan_adi} sonlu bir sayı olmalıdır.")
    return tutar


def belge_verisini_dogrula(
    *,
    belge_no: str,
    belge_tarihi: date,
    cari_id: int | None,
    kalemler: list[dict[str, Any]],
) -> None:
    if not str(belge_no or "").strip():
        raise BelgeHatasi("Belge numarası zorunludur.")
    if not isinstance(belge_tarihi, date):
        raise BelgeHatasi("Belge tarihi geçerli bir tarih olmalıdır.")
    if cari_id is not None and (isinstance(cari_id, bool) or int(cari_id) <= 0):
        raise BelgeHatasi("Cari ID geçerli bir pozitif tam sayı olmalıdır.")
    if not isinstance(kalemler, list) or not kalemler:
        raise BelgeHatasi("Belgede en az bir ürün/hizmet satırı bulunmalıdır.")

    for sira, kalem in enumerate(kalemler, start=1):
        if not isinstance(kalem, dict):
            raise BelgeHatasi(f"{sira}. satır geçerli bir kayıt olmalıdır.")
        if not str(kalem.get("stok_adi") or "").strip():
            raise BelgeHatasi(f"{sira}. satırda ürün/hizmet adı eksik.")

        miktar = _decimal_dogrula(kalem.get("miktar", 0), "miktar", sira)
        birim_fiyat = _decimal_dogrula(kalem.get("birim_fiyat", 0), "birim fiyatı", sira)

        if miktar <= 0:
            raise BelgeHatasi(f"{sira}. satır miktarı sıfırdan büyük olmalıdır.")
        if birim_fiyat < 0:
            raise BelgeHatasi(f"{sira}. satır birim fiyatı negatif olamaz.")


def belge_toplami_hesapla(kalemler: list[dict[str, Any]]) -> dict[str, Decimal]:
    return belge_toplamlarini_hesapla(kalemler)