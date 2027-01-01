# -*- coding: utf-8 -*-
"""AyhanMobil finans servisi: şemadan bağımsız hesaplama ve doğrulama.
Tahsilat/ödeme/kasa/banka tabloları doğrulanana kadar veritabanına yazmaz.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

KURUS = Decimal("0.01")
IZINLI_HAREKET_TURLERI = frozenset({
    "tahsilat",
    "odeme",
    "kasa_giris",
    "kasa_cikis",
    "banka_giris",
    "banka_cikis",
})


class FinansHatasi(ValueError):
    pass


def para_dogrula(deger) -> Decimal:
    if isinstance(deger, bool):
        raise FinansHatasi("Geçersiz para tutarı")
    try:
        tutar = Decimal(str(deger)).quantize(KURUS, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise FinansHatasi("Geçersiz para tutarı") from exc
    if not tutar.is_finite() or tutar <= 0:
        raise FinansHatasi("Tutar sıfırdan büyük olmalıdır")
    return tutar


def hareket_dogrula(tur, tutar) -> dict:
    tur_temiz = str(tur or "").strip().lower()
    if tur_temiz not in IZINLI_HAREKET_TURLERI:
        raise FinansHatasi("Bilinmeyen finans hareketi")
    return {"tur": tur_temiz, "tutar": para_dogrula(tutar)}


def kalan_bakiye(mevcut, odeme) -> Decimal:
    if isinstance(mevcut, bool):
        raise FinansHatasi("Geçersiz bakiye")
    try:
        mevcut_dec = Decimal(str(mevcut)).quantize(KURUS, rounding=ROUND_HALF_UP)
        odeme_dec = para_dogrula(odeme)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise FinansHatasi("Geçersiz bakiye") from exc
    if not mevcut_dec.is_finite():
        raise FinansHatasi("Geçersiz bakiye")
    return (mevcut_dec - odeme_dec).quantize(KURUS, rounding=ROUND_HALF_UP)