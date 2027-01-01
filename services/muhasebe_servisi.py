# -*- coding: utf-8 -*-
"""Dengeli muhasebe fişi oluşturma servisi."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from uuid import UUID

from database.db_baglanti import transaction

KURUS = Decimal("0.01")


class MuhasebeHatasi(ValueError):
    """Muhasebe fişi iş kuralları ihlal edildiğinde yükseltilir."""


def _para(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise MuhasebeHatasi(f"Geçersiz tutar: {value!r}")
    try:
        tutar = Decimal(str(value or 0)).quantize(KURUS, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise MuhasebeHatasi(f"Geçersiz tutar: {value!r}") from exc
    if not tutar.is_finite():
        raise MuhasebeHatasi(f"Geçersiz tutar: {value!r}")
    return tutar


def _tarih_dogrula(fis_tarihi: Any) -> date:
    if isinstance(fis_tarihi, datetime):
        return fis_tarihi.date()
    if isinstance(fis_tarihi, date):
        return fis_tarihi
    raise MuhasebeHatasi("Fiş tarihi geçerli bir tarih olmalıdır.")


def fis_satirlarini_dogrula(satirlar: list[dict]) -> tuple[list[dict], Decimal, Decimal]:
    if not isinstance(satirlar, list) or len(satirlar) < 2:
        raise MuhasebeHatasi("Muhasebe fişi en az iki satır içermelidir.")

    temiz: list[dict] = []
    toplam_borc = Decimal("0.00")
    toplam_alacak = Decimal("0.00")

    for sira, satir in enumerate(satirlar, start=1):
        if not isinstance(satir, dict):
            raise MuhasebeHatasi(f"{sira}. satır geçerli bir kayıt olmalıdır.")

        hesap_kodu = str(satir.get("hesap_kodu") or "").strip()
        if not hesap_kodu:
            raise MuhasebeHatasi(f"{sira}. satırda hesap kodu eksik.")

        borc = _para(satir.get("borc", 0))
        alacak = _para(satir.get("alacak", 0))
        if borc < 0 or alacak < 0:
            raise MuhasebeHatasi(f"{sira}. satırda tutar negatif olamaz.")
        if (borc > 0) == (alacak > 0):
            raise MuhasebeHatasi(
                f"{sira}. satırda yalnızca borç veya alacak girilmelidir."
            )

        toplam_borc += borc
        toplam_alacak += alacak
        temiz.append({
            "satir_no": sira,
            "hesap_kodu": hesap_kodu,
            "hesap_adi": str(satir.get("hesap_adi") or "").strip(),
            "cari_id": satir.get("cari_id"),
            "aciklama": str(satir.get("aciklama") or "").strip(),
            "borc": borc,
            "alacak": alacak,
        })

    if toplam_borc != toplam_alacak:
        fark = abs(toplam_borc - toplam_alacak)
        raise MuhasebeHatasi(
            f"Fiş dengede değil. Borç: {toplam_borc:.2f}, "
            f"Alacak: {toplam_alacak:.2f}, Fark: {fark:.2f}"
        )

    return temiz, toplam_borc, toplam_alacak


def fis_kaydet(
    *,
    fis_no: str,
    fis_tarihi,
    fis_turu: str,
    kaynak_modul: str,
    satirlar: list[dict],
    aciklama: str = "",
    belge_no: str | None = None,
    kaynak_kayit_id: str | None = None,
    idempotency_key: str | None = None,
    sirket_id: UUID | str | None = None,
) -> str:
    """Dengeli fişi ve satırlarını tek transaction içinde kaydeder.

    Aynı idempotency_key tekrar gönderilirse ikinci fiş oluşturulmaz.
    Hesap planı ve migration henüz uygulanmamışsa işlem açık hata verir.
    """
    fis_no = str(fis_no or "").strip()
    fis_turu = str(fis_turu or "").strip()
    kaynak_modul = str(kaynak_modul or "").strip()
    if not fis_no or not fis_turu or not kaynak_modul:
        raise MuhasebeHatasi("Fiş no, fiş türü ve kaynak modül zorunludur.")

    tarih_degeri = _tarih_dogrula(fis_tarihi)
    temiz_satirlar, _, _ = fis_satirlarini_dogrula(satirlar)
    sirket = str(sirket_id) if sirket_id else None

    with transaction() as conn:
        if idempotency_key:
            mevcut = conn.execute(
                """
                SELECT id FROM public.muhasebe_fisleri
                WHERE idempotency_key = %s
                  AND sirket_id IS NOT DISTINCT FROM %s::uuid
                """,
                (idempotency_key, sirket),
            ).fetchone()
            if mevcut:
                return str(mevcut["id"])

        for satir in temiz_satirlar:
            hesap = conn.execute(
                """
                SELECT 1
                FROM public.hesap_plani
                WHERE hesap_kodu = %s
                  AND aktif = TRUE
                  AND (sirket_id IS NULL OR sirket_id = %s::uuid)
                LIMIT 1
                """,
                (satir["hesap_kodu"], sirket),
            ).fetchone()
            if not hesap:
                raise MuhasebeHatasi(
                    f"{satir['hesap_kodu']} hesap kodu hesap planında bulunamadı "
                    "veya pasif."
                )

        fis = conn.execute(
            """
            INSERT INTO public.muhasebe_fisleri (
                sirket_id, fis_no, fis_tarihi, fis_turu, belge_no,
                kaynak_modul, kaynak_kayit_id, aciklama, durum, idempotency_key
            )
            VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, 'ONAYLI', %s)
            RETURNING id
            """,
            (
                sirket, fis_no, tarih_degeri, fis_turu, belge_no,
                kaynak_modul, kaynak_kayit_id, aciklama, idempotency_key,
            ),
        ).fetchone()
        fis_id = fis["id"]

        for satir in temiz_satirlar:
            conn.execute(
                """
                INSERT INTO public.muhasebe_fis_satirlari (
                    fis_id, satir_no, hesap_kodu, hesap_adi, cari_id,
                    aciklama, borc, alacak
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    fis_id, satir["satir_no"], satir["hesap_kodu"],
                    satir["hesap_adi"], satir["cari_id"], satir["aciklama"],
                    satir["borc"], satir["alacak"],
                ),
            )

        conn.execute(
            """
            INSERT INTO public.muhasebe_fis_loglari
                (fis_id, olay, yeni_durum, aciklama)
            VALUES (%s, 'OLUSTURULDU', 'ONAYLI', %s)
            """,
            (fis_id, aciklama),
        )

    return str(fis_id)