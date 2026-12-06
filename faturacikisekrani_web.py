# -*- coding: utf-8 -*-
"""
FaturaCikisEkrani.py mantığını temel alan Streamlit uyumlu Fatura Çıkış (Satış) modülü.
faturagirisekrani_web_3.py yapısına birebir uyarlanmıştır.
Musteriler, StokKarti, FaturaBaslik, FaturaDetay ve StokGirisOdemesi tablolarıyla çalışır.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape as html_escape
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    REPORTLAB_AKTIF = True
except Exception:
    REPORTLAB_AKTIF = False

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "Veritabani.db"
SATICI_BILGI_FILE = BASE_DIR / "satici_bilgi.json"

VARSAYILAN_SATICI_BILGI = {
    "firma_adi": "AYHAN TİCARET / GRANİTAŞ",
    "adres_satir1": "Hürriyet 1. OSB Mah. 4. Cad. No:1",
    "adres_satir2": "Bilecik / Türkiye",
    "vergi_dairesi": "Merkez Vergi Dairesi",
    "vergi_no": "1234567890",
}

PARA_KURU = Decimal("0.01")

ARSIV_TABLO_KOLONLARI = (
    "Fatura ID",
    "Cari Unvanı",
    "Fatura No",
    "İşlem Tarihi",
    "Vade Tarihi",
    "İşlem Türü",
    "Genel Toplam",
)

ARSIV_SAYISAL_KOLONLAR = {
    "Genel Toplam",
}


def satici_bilgisi_yukle(dosya_yolu: Path = SATICI_BILGI_FILE) -> dict[str, str]:
    bilgi = dict(VARSAYILAN_SATICI_BILGI)
    try:
        if not dosya_yolu.is_file():
            with open(dosya_yolu, "w", encoding="utf-8") as f:
                json.dump(bilgi, f, ensure_ascii=False, indent=4)
            return bilgi

        with open(dosya_yolu, "r", encoding="utf-8") as f:
            okunan = json.load(f)

        if isinstance(okunan, dict):
            for anahtar, varsayilan_deger in VARSAYILAN_SATICI_BILGI.items():
                deger = okunan.get(anahtar)
                if deger is not None and str(deger).strip():
                    bilgi[anahtar] = str(deger).strip()
    except Exception:
        pass
    return bilgi


def sayiya_cevir(deger: Any) -> Decimal:
    """Türkçe/uluslararası sayı girişini Decimal'e çevirir."""
    if deger is None:
        return Decimal("0")
    if isinstance(deger, Decimal):
        return deger if deger.is_finite() else Decimal("0")
    if isinstance(deger, (int, float)):
        try:
            d = Decimal(str(deger))
            return d if d.is_finite() else Decimal("0")
        except InvalidOperation:
            return Decimal("0")

    metin = str(deger).strip().replace("₺", "").replace("TL", "").replace(" ", "")
    if not metin:
        return Decimal("0")

    if "," in metin:
        metin = metin.replace(".", "").replace(",", ".")
    elif "." in metin:
        parcalar = metin.split(".")
        if len(parcalar) > 2:
            metin = "".join(parcalar)
        elif len(parcalar) == 2 and len(parcalar[1]) == 3 and parcalar[0].lstrip("-").isdigit():
            metin = parcalar[0] + parcalar[1]

    try:
        sonuc = Decimal(metin)
    except InvalidOperation as hata:
        raise ValueError(f"Geçersiz sayı: {deger}") from hata

    if not sonuc.is_finite():
        raise ValueError(f"Geçersiz sayı: {deger}")

    return sonuc


def para_yuvarla(deger: Decimal) -> Decimal:
    return deger.quantize(PARA_KURU, rounding=ROUND_HALF_UP)


def tl_format(deger: Any) -> str:
    """Sayıyı 1.234,56 biçiminde Türkçe formatlar."""
    d = para_yuvarla(sayiya_cevir(deger))
    metin = f"{d:,.2f}"
    return metin.replace(",", "X").replace(".", ",").replace("X", ".")


def miktar_format(deger: Any) -> str:
    """Miktar 0 veya boşsa boş string döndürür (placeholder görünür), doluysa binlik noktalı gösterir."""
    if deger is None or str(deger).strip() == "":
        return ""
    try:
        sayi = sayiya_cevir(deger)
        if sayi == Decimal("0"):
            return ""
        if sayi == sayi.to_integral_value():
            return f"{int(sayi):,}".replace(",", ".")

        ondalik_parca = f"{sayi.normalize():f}"
        if "." in ondalik_parca:
            tam, ondalik = ondalik_parca.split(".", 1)
            ondalik = ondalik.rstrip("0") or "0"
            tam_fmt = f"{int(tam):,}".replace(",", ".")
            return f"{tam_fmt},{ondalik}"
        return f"{int(sayi):,}".replace(",", ".")
    except (InvalidOperation, ValueError, TypeError):
        return ""


def fiyat_baslangic_format(deger: Any) -> str:
    """Birim fiyat 0 veya boşsa boş string döndürür (placeholder görünür), doluysa 1.234,56 gösterir."""
    if deger is None or str(deger).strip() == "":
        return ""
    try:
        sayi = sayiya_cevir(deger)
        if sayi == Decimal("0"):
            return ""
        return tl_format(sayi)
    except (InvalidOperation, ValueError, TypeError):
        return ""


def tr_tarih(tarih_degeri: str | date | datetime | None) -> str:
    """YYYY-MM-DD tarihini DD.MM.YYYY biçimine çevirir."""
    if not tarih_degeri:
        return ""
    if isinstance(tarih_degeri, datetime):
        return tarih_degeri.strftime("%d.%m.%Y")
    if isinstance(tarih_degeri, date):
        return tarih_degeri.strftime("%d.%m.%Y")
    s = str(tarih_degeri).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, kalip).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return s


def _iso_tarih_parse(tarih_degeri: str | date | None) -> date:
    if isinstance(tarih_degeri, date):
        return tarih_degeri
    s = str(tarih_degeri or "").strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, kalip).date()
        except ValueError:
            continue
    return date.today()


@contextmanager
def _db_baglan():
    if not DB_FILE.is_file():
        raise FileNotFoundError(f"Veritabanı bulunamadı: {DB_FILE}")
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {row["name"] for row in conn.execute(f'PRAGMA table_info("{tablo_adi}")').fetchall()}


def _mevcut_tablolar(conn: sqlite3.Connection) -> set[str]:
    return {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }


def _cari_id_kolonu(conn: sqlite3.Connection) -> str:
    cols = _tablo_kolonlari(conn, "Musteriler")
    return "Id" if "Id" in cols else "CariID"


def _stok_id_kolonu(conn: sqlite3.Connection) -> str:
    cols = _tablo_kolonlari(conn, "StokKarti")
    return "Id" if "Id" in cols else "StokID"


def _stok_ad_kolonu(conn: sqlite3.Connection) -> str:
    cols = _tablo_kolonlari(conn, "StokKarti")
    return "StokAd" if "StokAd" in cols else "StokAdi"


def _fatura_baslik_meta(conn: sqlite3.Connection) -> dict[str, str]:
    cols = _tablo_kolonlari(conn, "FaturaBaslik")
    return {
        "id": "Id" if "Id" in cols else "FaturaID",
        "no": "FaturaNo" if "FaturaNo" in cols else "FaturaFisNo",
        "tur": "FaturaTipi" if "FaturaTipi" in cols else "IslemTuru",
        "tarih": "Tarih" if "Tarih" in cols else "IslemTarihi",
        "vade": "VadeTarihi" if "VadeTarihi" in cols else "",
        "mkod": "MKod" if "MKod" in cols else "",
        "unvan": "TicariUnvan" if "TicariUnvan" in cols else "",
        "ara": "AraToplam" if "AraToplam" in cols else "",
        "kdv": "KdvToplam" if "KdvToplam" in cols else "",
        "genel": "GenelToplam" if "GenelToplam" in cols else "",
    }


def _fatura_detay_meta(conn: sqlite3.Connection) -> dict[str, str]:
    cols = _tablo_kolonlari(conn, "FaturaDetay")
    return {
        "id": "Id" if "Id" in cols else "DetayID",
        "fatura_no": "FaturaNo" if "FaturaNo" in cols else "",
        "fatura_id": "FaturaID" if "FaturaID" in cols else "",
        "stok_kod": "StokKod" if "StokKod" in cols else "",
        "stok_ad": "StokAd" if "StokAd" in cols else "",
        "stok_id": "StokID" if "StokID" in cols else "",
        "miktar": "Miktar",
        "birim": "Birim" if "Birim" in cols else "",
        "fiyat": "BirimFiyat" if "BirimFiyat" in cols else "BirimFiyati",
        "kdv_oran": "KdvOrani" if "KdvOrani" in cols else "KDVOrani",
        "kdv_tutar": "KDVTutari" if "KDVTutari" in cols else "",
        "tutar": "Tutar" if "Tutar" in cols else "SatirToplami",
    }


def _stok_miktari_kolonu_bul(conn: sqlite3.Connection) -> str | None:
    kolonlar = _tablo_kolonlari(conn, "StokKarti")
    for aday in ("StokMiktari", "MevcutStok", "Miktar", "KalanMiktar", "Bakiye", "Adet"):
        if aday in kolonlar:
            return aday
    return None


def _stok_miktar_guncelle_kod_ile(conn: sqlite3.Connection, stok_kod: str, degisim: Decimal) -> None:
    if not stok_kod:
        return
    miktar_kolonu = _stok_miktari_kolonu_bul(conn)
    if not miktar_kolonu:
        return
    conn.execute(
        f"UPDATE StokKarti SET {miktar_kolonu} = COALESCE({miktar_kolonu}, 0) + ? "
        "WHERE TRIM(StokKod) = TRIM(?) COLLATE NOCASE",
        (float(degisim), stok_kod),
    )


def siradaki_fatura_no_uret(conn: sqlite3.Connection, faturasiz_mi: bool = False) -> str:
    """Veritabanındaki mevcut kayıtlara göre çakışmayan sıradaki satış fatura/fiş numarasını üretir."""
    b_meta = _fatura_baslik_meta(conn)
    oneki = "FGS-" if faturasiz_mi else "STS-"
    yil = date.today().strftime("%Y")
    taban = f"{oneki}{yil}-"

    rows = conn.execute(
        f"SELECT {b_meta['no']} FROM FaturaBaslik WHERE {b_meta['no']} LIKE ?",
        (f"{taban}%",),
    ).fetchall()

    en_buyuk = 0
    for r in rows:
        no_str = str(r[0] or "").strip()
        if no_str.startswith(taban):
            kalan = no_str[len(taban):]
            if kalan.isdigit():
                en_buyuk = max(en_buyuk, int(kalan))

    while True:
        en_buyuk += 1
        aday = f"{taban}{en_buyuk:04d}"
        var_mi = conn.execute(
            f"SELECT 1 FROM FaturaBaslik WHERE TRIM({b_meta['no']}) = TRIM(?) COLLATE NOCASE LIMIT 1",
            (aday,),
        ).fetchone()
        if not var_mi:
            return aday


def _tahsilat_id_kolonu(conn: sqlite3.Connection) -> str:
    cols = _tablo_kolonlari(conn, "StokGirisOdemesi")
    return "Id" if "Id" in cols else "KayitID"


def _tahsilat_kayitlarini_dogrula(conn: sqlite3.Connection) -> None:
    if "StokGirisOdemesi" not in _mevcut_tablolar(conn):
        raise RuntimeError("Cari aktarımı için StokGirisOdemesi tablosu bulunamadı.")
    kolonlar = _tablo_kolonlari(conn, "StokGirisOdemesi")
    gerekli = {
        "MKod", "TicariUnvan", "FaturaFis", "IslemTarihi",
        "IslemTuru", "FaturaTutar", "OdemeTutar", "Aciklama", "VadeTarihi",
    }
    eksik = gerekli - kolonlar
    if eksik:
        raise RuntimeError(
            "StokGirisOdemesi tablosunda eksik alan(lar): " + ", ".join(sorted(eksik))
        )


def _tahsilata_aktar(
    conn: sqlite3.Connection,
    cari_kod: str,
    unvan: str,
    fatura_no: str,
    islem_tarihi: str,
    vade_tarihi: str,
    toplam_tutar: Decimal,
    eski_fatura_no: str | None = None,
) -> None:
    _tahsilat_kayitlarini_dogrula(conn)
    id_col = _tahsilat_id_kolonu(conn)
    tutar_val = float(para_yuvarla(toplam_tutar))

    if eski_fatura_no and eski_fatura_no.casefold() != fatura_no.casefold():
        conn.execute(
            """DELETE FROM StokGirisOdemesi
               WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
                 AND IslemTuru = 'Satış Faturası'
                 AND COALESCE(OdemeTutar, 0) = 0""",
            (eski_fatura_no,),
        )

    mevcut = conn.execute(
        f"""SELECT {id_col}
            FROM StokGirisOdemesi
            WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
              AND IslemTuru = ?
              AND COALESCE(FaturaTutar, 0) > 0
              AND COALESCE(OdemeTutar, 0) = 0
            ORDER BY {id_col}
            LIMIT 1""",
        (fatura_no, "Satış Faturası"),
    ).fetchone()

    if mevcut:
        conn.execute(
            f"""UPDATE StokGirisOdemesi
                SET MKod = ?, TicariUnvan = ?, FaturaFis = ?, IslemTarihi = ?,
                    IslemTuru = ?, FaturaTutar = ?, OdemeTutar = 0,
                    Aciklama = ?, VadeTarihi = ?
                WHERE {id_col} = ?""",
            (
                cari_kod,
                unvan,
                fatura_no,
                islem_tarihi,
                "Satış Faturası",
                tutar_val,
                f"{fatura_no} Nolu Fatura / Fiş",
                vade_tarihi,
                mevcut[0],
            ),
        )
    else:
        conn.execute(
            """INSERT INTO StokGirisOdemesi
               (MKod, TicariUnvan, FaturaFis, IslemTarihi, IslemTuru,
                FaturaTutar, OdemeTutar, Aciklama, VadeTarihi)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (
                cari_kod,
                unvan,
                fatura_no,
                islem_tarihi,
                "Satış Faturası",
                tutar_val,
                f"{fatura_no} Nolu Fatura / Fiş",
                vade_tarihi,
            ),
        )


def carileri_getir() -> list[dict[str, Any]]:
    with _db_baglan() as conn:
        if "Musteriler" not in _mevcut_tablolar(conn):
            return []
        c_id_col = _cari_id_kolonu(conn)
        rows = conn.execute(
            f"SELECT {c_id_col} AS CariID, CariKod, Unvan FROM Musteriler ORDER BY Unvan COLLATE NOCASE"
        ).fetchall()
        return [dict(r) for r in rows]


def stoklari_ve_birimleri_getir(
    zorunlu_stok_kodlari: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    'Kayıtlı Stok Listesinden Seç' kutusu için yalnızca stok girişi geçmişi bulunan
    ve mevcut stoğu sıfırdan büyük olan stok kartlarını getirir.
    Düzenleme modunda mevcut faturadaki stok kodları da korunur.
    """
    korunan_kodlar = {str(k).strip().casefold() for k in (zorunlu_stok_kodlari or set()) if str(k).strip()}

    with _db_baglan() as conn:
        tablolar = _mevcut_tablolar(conn)
        stoklar: list[dict[str, Any]] = []
        giris_yapilmis_kodlar: set[str] = set()

        if "FaturaDetay" in tablolar:
            d_meta = _fatura_detay_meta(conn)
            b_meta = _fatura_baslik_meta(conn) if "FaturaBaslik" in tablolar else {}

            if d_meta["stok_kod"]:
                if b_meta and d_meta["fatura_no"]:
                    giris_rows = conn.execute(
                        f"""SELECT DISTINCT UPPER(TRIM(d.{d_meta['stok_kod']})) AS Kod
                            FROM FaturaDetay d
                            LEFT JOIN FaturaBaslik fb
                                ON TRIM(fb.{b_meta['no']}) = TRIM(d.{d_meta['fatura_no']}) COLLATE NOCASE
                            WHERE d.{d_meta['stok_kod']} IS NOT NULL
                              AND TRIM(d.{d_meta['stok_kod']}) <> ''
                              AND (
                                  fb.{b_meta['tur']} IS NULL
                                  OR LOWER(COALESCE(fb.{b_meta['tur']}, '')) NOT LIKE '%satış%'
                                  OR LOWER(COALESCE(fb.{b_meta['tur']}, '')) LIKE '%alış%'
                                  OR LOWER(COALESCE(fb.{b_meta['tur']}, '')) LIKE '%giriş%'
                              )"""
                    ).fetchall()
                else:
                    giris_rows = conn.execute(
                        f"""SELECT DISTINCT UPPER(TRIM({d_meta['stok_kod']})) AS Kod
                            FROM FaturaDetay
                            WHERE {d_meta['stok_kod']} IS NOT NULL
                              AND TRIM({d_meta['stok_kod']}) <> ''"""
                    ).fetchall()
                giris_yapilmis_kodlar = {str(r["Kod"] or "").strip().casefold() for r in giris_rows if r["Kod"]}

        if "StokKarti" in tablolar:
            s_id_col = _stok_id_kolonu(conn)
            s_ad_col = _stok_ad_kolonu(conn)
            s_cols = _tablo_kolonlari(conn, "StokKarti")
            miktar_col = _stok_miktari_kolonu_bul(conn)
            birim_sec = "COALESCE(Birim, 'Adet') AS Birim" if "Birim" in s_cols else "'Adet' AS Birim"
            fiyat_sec = (
                "COALESCE(SatisFiyati, AlisFiyati, 0) AS SatisFiyati"
                if ("SatisFiyati" in s_cols or "AlisFiyati" in s_cols)
                else "0 AS SatisFiyati"
            )
            kdv_sec = "COALESCE(KdvOrani, 0) AS KdvOrani" if "KdvOrani" in s_cols else "0 AS KdvOrani"
            stok_sec = f"COALESCE({miktar_col}, 0) AS MevcutStok" if miktar_col else "0 AS MevcutStok"

            rows = conn.execute(
                f"""SELECT {s_id_col} AS StokID, StokKod, {s_ad_col} AS StokAd,
                           {birim_sec}, {fiyat_sec}, {kdv_sec}, {stok_sec}
                    FROM StokKarti
                    WHERE {s_ad_col} IS NOT NULL AND TRIM({s_ad_col}) <> ''
                    ORDER BY {s_ad_col} COLLATE NOCASE"""
            ).fetchall()

            for r in rows:
                kayit = dict(r)
                kod_norm = str(kayit.get("StokKod") or "").strip().casefold()
                mevcut_stok = sayiya_cevir(kayit.get("MevcutStok") or 0)
                if kod_norm in korunan_kodlar or (kod_norm in giris_yapilmis_kodlar and mevcut_stok > Decimal("0")):
                    stoklar.append(kayit)

        birimler = ["Adet", "m2", "mtül", "Kg", "Lt", "Paket"]
        if "FaturaDetay" in tablolar:
            d_meta = _fatura_detay_meta(conn)
            if d_meta["birim"]:
                for r in conn.execute(
                    f"SELECT DISTINCT {d_meta['birim']} FROM FaturaDetay "
                    f"WHERE {d_meta['birim']} IS NOT NULL AND TRIM(CAST({d_meta['birim']} AS TEXT)) <> ''"
                ).fetchall():
                    if r[0] not in birimler:
                        birimler.append(str(r[0]))
        return stoklar, sorted(set(birimler))


def satis_faturalarini_getir(arama: str = "") -> list[dict[str, Any]]:
    aranan = str(arama or "").strip().casefold()
    with _db_baglan() as conn:
        if "FaturaBaslik" not in _mevcut_tablolar(conn):
            return []
        b_meta = _fatura_baslik_meta(conn)
        vade_expr = f"COALESCE(fb.{b_meta['vade']}, fb.{b_meta['tarih']})" if b_meta["vade"] else f"fb.{b_meta['tarih']}"
        unvan_expr = f"COALESCE(fb.{b_meta['unvan']}, m.Unvan, '')" if b_meta["unvan"] else "COALESCE(m.Unvan, '')"
        mkod_expr = f"COALESCE(fb.{b_meta['mkod']}, m.CariKod, '')" if b_meta["mkod"] else "COALESCE(m.CariKod, '')"
        genel_expr = f"COALESCE(fb.{b_meta['genel']}, 0)" if b_meta["genel"] else "0"
        mkod_join = f"TRIM(m.CariKod) = TRIM(fb.{b_meta['mkod']})" if b_meta["mkod"] else "1=0"

        rows = conn.execute(
            f"""SELECT fb.{b_meta['id']} AS FaturaID,
                       {mkod_expr} AS CariKod,
                       {unvan_expr} AS CariUnvan,
                       fb.{b_meta['no']} AS FaturaNo,
                       fb.{b_meta['tarih']} AS IslemTarihi,
                       {vade_expr} AS VadeTarihi,
                       fb.{b_meta['tur']} AS IslemTuru,
                       {genel_expr} AS GenelToplam
                FROM FaturaBaslik fb
                LEFT JOIN Musteriler m ON {mkod_join}
                WHERE LOWER(TRIM(COALESCE(fb.{b_meta['tur']}, ''))) IN (
                    'satış faturası', 'satis faturasi',
                    'faturasız satış', 'faturasiz satis',
                    'çıkış', 'cikis'
                )
                   OR LOWER(COALESCE(fb.{b_meta['tur']}, '')) LIKE '%satış%'
                   OR LOWER(COALESCE(fb.{b_meta['tur']}, '')) LIKE '%satis%'
                ORDER BY DATE(fb.{b_meta['tarih']}) DESC, fb.{b_meta['id']} DESC"""
        ).fetchall()

    sonuc = []
    for r in rows:
        kayit = dict(r)
        if aranan:
            metin = " ".join(
                str(kayit.get(k) or "")
                for k in ("FaturaID", "CariKod", "CariUnvan", "FaturaNo", "IslemTarihi", "VadeTarihi", "IslemTuru")
            ).casefold()
            if aranan not in metin:
                continue
        sonuc.append(kayit)
    return sonuc


def satis_fatura_detay_yukle(fatura_id: int) -> dict[str, Any] | None:
    with _db_baglan() as conn:
        c_id_col = _cari_id_kolonu(conn)
        s_ad_col = _stok_ad_kolonu(conn)
        b_meta = _fatura_baslik_meta(conn)
        d_meta = _fatura_detay_meta(conn)

        vade_expr = f"COALESCE({b_meta['vade']}, {b_meta['tarih']})" if b_meta["vade"] else b_meta["tarih"]
        mkod_join = f"TRIM(m.CariKod) = TRIM(fb.{b_meta['mkod']})" if b_meta["mkod"] else "1=0"
        baslik = conn.execute(
            f"""SELECT fb.{b_meta['id']} AS FaturaID,
                       m.{c_id_col} AS CariID,
                       COALESCE(m.CariKod, {b_meta['mkod']}, '') AS CariKod,
                       COALESCE(m.Unvan, {b_meta['unvan']}, '') AS Unvan,
                       {b_meta['no']} AS FaturaNo,
                       {b_meta['tarih']} AS Tarih,
                       {vade_expr} AS VadeTarihi,
                       {b_meta['tur']} AS FaturaTipi
                FROM FaturaBaslik fb
                LEFT JOIN Musteriler m ON {mkod_join}
                WHERE fb.{b_meta['id']} = ?""",
            (int(fatura_id),),
        ).fetchone()
        if not baslik:
            return None

        fatura_no_val = str(baslik["FaturaNo"] or "")
        birim_expr = f"COALESCE(d.{d_meta['birim']}, 'Adet')" if d_meta["birim"] else "'Adet'"
        kdv_tutar_expr = f"d.{d_meta['kdv_tutar']}" if d_meta["kdv_tutar"] else "NULL"

        if d_meta["fatura_no"]:
            detay_where = f"WHERE TRIM(d.{d_meta['fatura_no']}) = TRIM(?)"
            detay_params: tuple[Any, ...] = (fatura_no_val,)
        else:
            detay_where = f"WHERE d.{d_meta['fatura_id']} = ?"
            detay_params = (int(fatura_id),)

        detaylar = conn.execute(
            f"""SELECT COALESCE(d.{d_meta['stok_kod']}, sk.StokKod, '') AS StokKod,
                       COALESCE(d.{d_meta['stok_ad']}, sk.{s_ad_col}, '') AS StokAd,
                       d.{d_meta['miktar']} AS Miktar,
                       {birim_expr} AS Birim,
                       d.{d_meta['fiyat']} AS BirimFiyat,
                       d.{d_meta['kdv_oran']} AS KdvOrani,
                       {kdv_tutar_expr} AS KDVTutari,
                       d.{d_meta['tutar']} AS Tutar
                FROM FaturaDetay d
                LEFT JOIN StokKarti sk ON TRIM(sk.StokKod) = TRIM(d.{d_meta['stok_kod']})
                {detay_where}
                ORDER BY d.{d_meta['id']}""",
            detay_params,
        ).fetchall()

        kalemler = []
        for d in detaylar:
            miktar = float(sayiya_cevir(d["Miktar"]))
            fiyat = float(sayiya_cevir(d["BirimFiyat"]))
            kdv = float(sayiya_cevir(d["KdvOrani"]))
            kalemler.append({
                "stok_kod": str(d["StokKod"] or ""),
                "stok_ad": str(d["StokAd"] or ""),
                "miktar": miktar,
                "birim": str(d["Birim"] or "Adet"),
                "birim_fiyat": fiyat,
                "kdv_orani": kdv,
            })

        return {
            "fatura_id": int(baslik["FaturaID"]),
            "cari_kod": str(baslik["CariKod"] or ""),
            "unvan": str(baslik["Unvan"] or ""),
            "fatura_no": fatura_no_val,
            "islem_tarihi": _iso_tarih_parse(baslik["Tarih"]),
            "vade_tarihi": _iso_tarih_parse(baslik["VadeTarihi"]),
            "faturasiz": "faturasız" in str(baslik["FaturaTipi"] or "").casefold()
            or "faturasiz" in str(baslik["FaturaTipi"] or "").casefold(),
            "kalemler": kalemler,
        }


def satis_fatura_kaydet_veya_guncelle(
    cari_kod: str,
    fatura_no: str,
    islem_tarihi: date,
    vade_tarihi: date,
    faturasiz_mi: bool,
    ham_kalemler: list[dict[str, Any]],
    duzenlenen_fatura_id: int | None = None,
) -> str:
    fatura_no = str(fatura_no or "").strip()
    cari_kod = str(cari_kod or "").strip()
    if not cari_kod:
        raise ValueError("Lütfen cari hesap seçin.")

    islem_str = islem_tarihi.strftime("%Y-%m-%d")
    vade_str = vade_tarihi.strftime("%Y-%m-%d")
    islem_turu = "Faturasız Satış" if faturasiz_mi else "Satış Faturası"
    guncelle = duzenlenen_fatura_id is not None

    with _db_baglan() as conn:
        if not fatura_no:
            fatura_no = siradaki_fatura_no_uret(conn, faturasiz_mi=faturasiz_mi)

        c_id_col = _cari_id_kolonu(conn)
        s_id_col = _stok_id_kolonu(conn)
        s_ad_col = _stok_ad_kolonu(conn)
        b_meta = _fatura_baslik_meta(conn)
        d_meta = _fatura_detay_meta(conn)
        miktar_kolonu = _stok_miktari_kolonu_bul(conn)

        if not d_meta["birim"]:
            conn.execute("ALTER TABLE FaturaDetay ADD COLUMN Birim TEXT")
            d_meta = _fatura_detay_meta(conn)

        cari = conn.execute(
            f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler WHERE TRIM(CariKod) = TRIM(?) COLLATE NOCASE",
            (cari_kod,),
        ).fetchone()
        if not cari:
            raise ValueError(f"'{cari_kod}' kodlu cari hesap bulunamadı.")
        resmi_cari_kod = str(cari["CariKod"] or "")
        unvan = str(cari["Unvan"] or "")

        satirlar = []
        for idx, k in enumerate(ham_kalemler, start=1):
            stok_kod = str(k.get("stok_kod") or "").strip()
            stok_ad = str(k.get("stok_ad") or "").strip()
            if not stok_kod and not stok_ad:
                continue
            if not stok_kod:
                raise ValueError(f"{idx}. satırda geçerli bir stok kartı seçilmelidir.")

            miktar = sayiya_cevir(k.get("miktar"))
            fiyat = sayiya_cevir(k.get("birim_fiyat"))
            kdv = sayiya_cevir(k.get("kdv_orani"))
            if miktar <= Decimal("0"):
                raise ValueError(f"{idx}. satırın miktarı sıfırdan büyük olmalıdır.")
            if fiyat < Decimal("0") or not (Decimal("0") <= kdv <= Decimal("100")):
                raise ValueError(f"{idx}. satırın fiyat veya KDV oranı geçersiz.")

            stok = conn.execute(
                f"SELECT {s_id_col} AS StokID, StokKod, {s_ad_col} AS StokAd "
                "FROM StokKarti WHERE TRIM(StokKod) = TRIM(?) COLLATE NOCASE",
                (stok_kod,),
            ).fetchone()
            if not stok:
                raise ValueError(f"{idx}. satırdaki '{stok_kod}' stok kodu veritabanında bulunamadı.")

            ara = miktar * fiyat
            kdv_tutari = para_yuvarla(ara * kdv / Decimal("100"))
            satir_toplami = para_yuvarla(ara + kdv_tutari)
            satirlar.append({
                "stok_id": int(stok["StokID"]),
                "stok_kod": str(stok["StokKod"]),
                "stok_adi": str(stok["StokAd"]),
                "birim": str(k.get("birim") or "Adet").strip() or "Adet",
                "birim_fiyat": para_yuvarla(fiyat),
                "miktar": miktar,
                "kdv_orani": kdv,
                "kdv_tutari": kdv_tutari,
                "satir_toplami": satir_toplami,
            })

        if not satirlar:
            raise ValueError("Kaydedilecek geçerli ürün kalemi bulunamadı.")

        tekrar = conn.execute(
            f"""SELECT {b_meta['id']}
                FROM FaturaBaslik
                WHERE TRIM({b_meta['no']}) = TRIM(?) COLLATE NOCASE
                  AND {b_meta['id']} != ?""",
            (fatura_no, int(duzenlenen_fatura_id) if guncelle else -1),
        ).fetchone()
        if tekrar:
            raise ValueError(f"'{fatura_no}' numaralı kayıt zaten mevcut.")

        eski_fatura_no = None
        if guncelle:
            eski_baslik = conn.execute(
                f"SELECT {b_meta['no']} FROM FaturaBaslik WHERE {b_meta['id']} = ?",
                (int(duzenlenen_fatura_id),),
            ).fetchone()
            if not eski_baslik:
                raise ValueError("Güncellenecek kayıt artık mevcut değil.")
            eski_fatura_no = str(eski_baslik[0] or "")

            if d_meta["fatura_no"]:
                eski_detaylar = conn.execute(
                    f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                    (eski_fatura_no,),
                ).fetchall()
                for eski_kod, eski_miktar in eski_detaylar:
                    _stok_miktar_guncelle_kod_ile(conn, str(eski_kod or ""), sayiya_cevir(eski_miktar))
                conn.execute(
                    f"DELETE FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                    (eski_fatura_no,),
                )
            else:
                eski_detaylar = conn.execute(
                    f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                    (int(duzenlenen_fatura_id),),
                ).fetchall()
                for eski_kod, eski_miktar in eski_detaylar:
                    _stok_miktar_guncelle_kod_ile(conn, str(eski_kod or ""), sayiya_cevir(eski_miktar))
                conn.execute(
                    f"DELETE FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                    (int(duzenlenen_fatura_id),),
                )

            if faturasiz_mi and eski_fatura_no:
                conn.execute(
                    """DELETE FROM StokGirisOdemesi
                       WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
                         AND IslemTuru = 'Satış Faturası'
                         AND COALESCE(OdemeTutar, 0) = 0""",
                    (eski_fatura_no,),
                )

        if miktar_kolonu:
            for kalem in satirlar:
                stok_durum = conn.execute(
                    f"SELECT COALESCE({miktar_kolonu}, 0) AS Miktar, {s_ad_col} AS StokAd "
                    "FROM StokKarti WHERE TRIM(StokKod) = TRIM(?) COLLATE NOCASE",
                    (kalem["stok_kod"],),
                ).fetchone()
                if stok_durum:
                    mevcut_miktar = sayiya_cevir(stok_durum["Miktar"])
                    if mevcut_miktar < kalem["miktar"]:
                        raise ValueError(
                            f"'{stok_durum['StokAd']}' için yeterli stok yok!\n"
                            f"Mevcut Stok: {tl_format(mevcut_miktar)}, Satılmak İstenen: {tl_format(kalem['miktar'])}"
                        )

        ara_toplam_genel = para_yuvarla(sum((k["miktar"] * k["birim_fiyat"] for k in satirlar), Decimal("0")))
        kdv_toplam_genel = para_yuvarla(sum((k["kdv_tutari"] for k in satirlar), Decimal("0")))
        fatura_toplami = para_yuvarla(sum((k["satir_toplami"] for k in satirlar), Decimal("0")))

        if guncelle:
            set_parcalari = [
                f"{b_meta['no']} = ?",
                f"{b_meta['tur']} = ?",
                f"{b_meta['tarih']} = ?",
            ]
            params: list[Any] = [fatura_no, islem_turu, islem_str]
            if b_meta["vade"]:
                set_parcalari.append(f"{b_meta['vade']} = ?")
                params.append(vade_str)
            if b_meta["mkod"]:
                set_parcalari.append(f"{b_meta['mkod']} = ?")
                params.append(resmi_cari_kod)
            if b_meta["unvan"]:
                set_parcalari.append(f"{b_meta['unvan']} = ?")
                params.append(unvan)
            if b_meta["ara"]:
                set_parcalari.append(f"{b_meta['ara']} = ?")
                params.append(float(ara_toplam_genel))
            if b_meta["kdv"]:
                set_parcalari.append(f"{b_meta['kdv']} = ?")
                params.append(float(kdv_toplam_genel))
            if b_meta["genel"]:
                set_parcalari.append(f"{b_meta['genel']} = ?")
                params.append(float(fatura_toplami))

            params.append(int(duzenlenen_fatura_id))
            conn.execute(
                f"UPDATE FaturaBaslik SET {', '.join(set_parcalari)} WHERE {b_meta['id']} = ?",
                tuple(params),
            )
            fatura_id = int(duzenlenen_fatura_id)
        else:
            ins_kolonlar = [b_meta["no"], b_meta["tur"], b_meta["tarih"]]
            ins_degerler: list[Any] = [fatura_no, islem_turu, islem_str]
            if b_meta["vade"]:
                ins_kolonlar.append(b_meta["vade"])
                ins_degerler.append(vade_str)
            if b_meta["mkod"]:
                ins_kolonlar.append(b_meta["mkod"])
                ins_degerler.append(resmi_cari_kod)
            if b_meta["unvan"]:
                ins_kolonlar.append(b_meta["unvan"])
                ins_degerler.append(unvan)
            if b_meta["ara"]:
                ins_kolonlar.append(b_meta["ara"])
                ins_degerler.append(float(ara_toplam_genel))
            if b_meta["kdv"]:
                ins_kolonlar.append(b_meta["kdv"])
                ins_degerler.append(float(kdv_toplam_genel))
            if b_meta["genel"]:
                ins_kolonlar.append(b_meta["genel"])
                ins_degerler.append(float(fatura_toplami))

            placeholders = ", ".join("?" for _ in ins_kolonlar)
            cur = conn.execute(
                f"INSERT INTO FaturaBaslik ({', '.join(ins_kolonlar)}) VALUES ({placeholders})",
                tuple(ins_degerler),
            )
            fatura_id = int(cur.lastrowid)

        for kalem in satirlar:
            det_cols = []
            det_vals: list[Any] = []
            if d_meta["fatura_no"]:
                det_cols.append(d_meta["fatura_no"])
                det_vals.append(fatura_no)
            if d_meta["fatura_id"]:
                det_cols.append(d_meta["fatura_id"])
                det_vals.append(fatura_id)
            if d_meta["stok_kod"]:
                det_cols.append(d_meta["stok_kod"])
                det_vals.append(kalem["stok_kod"])
            if d_meta["stok_ad"]:
                det_cols.append(d_meta["stok_ad"])
                det_vals.append(kalem["stok_adi"])
            if d_meta["stok_id"]:
                det_cols.append(d_meta["stok_id"])
                det_vals.append(kalem["stok_id"])

            det_cols.append(d_meta["miktar"])
            det_vals.append(float(kalem["miktar"]))
            if d_meta["birim"]:
                det_cols.append(d_meta["birim"])
                det_vals.append(kalem["birim"])
            det_cols.append(d_meta["fiyat"])
            det_vals.append(float(kalem["birim_fiyat"]))
            det_cols.append(d_meta["kdv_oran"])
            det_vals.append(float(kalem["kdv_orani"]))
            if d_meta["kdv_tutar"]:
                det_cols.append(d_meta["kdv_tutar"])
                det_vals.append(float(kalem["kdv_tutari"]))
            det_cols.append(d_meta["tutar"])
            det_vals.append(float(kalem["satir_toplami"]))

            det_ph = ", ".join("?" for _ in det_cols)
            conn.execute(
                f"INSERT INTO FaturaDetay ({', '.join(det_cols)}) VALUES ({det_ph})",
                tuple(det_vals),
            )
            _stok_miktar_guncelle_kod_ile(conn, kalem["stok_kod"], -kalem["miktar"])

        if not faturasiz_mi:
            _tahsilata_aktar(
                conn,
                resmi_cari_kod,
                unvan,
                fatura_no,
                islem_str,
                vade_str,
                fatura_toplami,
                eski_fatura_no=eski_fatura_no,
            )

    if guncelle:
        return f"Kayıt ({fatura_no}) güncellendi (Stok ve cari bakiyeleri yeniden hesaplandı)."
    if faturasiz_mi:
        return f"Faturasız satış ({fatura_no}) başarıyla kaydedildi ve stoktan düşüldü."
    return f"Satış faturası ({fatura_no}) kaydedildi, stoktan düşüldü ve cari hesaba işlendi."


def satis_fatura_sil(fatura_id: int) -> None:
    with _db_baglan() as conn:
        b_meta = _fatura_baslik_meta(conn)
        d_meta = _fatura_detay_meta(conn)

        fatura = conn.execute(
            f"SELECT {b_meta['no']}, {b_meta['tur']} FROM FaturaBaslik WHERE {b_meta['id']} = ?",
            (int(fatura_id),),
        ).fetchone()
        if not fatura:
            raise ValueError("Silinecek fatura kaydı bulunamadı.")

        fatura_no_val = str(fatura[0] or "")
        fatura_tur_val = str(fatura[1] or "")

        if d_meta["fatura_no"] and fatura_no_val:
            detaylar = conn.execute(
                f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                (fatura_no_val,),
            ).fetchall()
            for stok_kod, miktar in detaylar:
                _stok_miktar_guncelle_kod_ile(conn, str(stok_kod or ""), sayiya_cevir(miktar))
            conn.execute(
                f"DELETE FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                (fatura_no_val,),
            )
        elif d_meta["fatura_id"]:
            detaylar = conn.execute(
                f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                (int(fatura_id),),
            ).fetchall()
            for stok_kod, miktar in detaylar:
                _stok_miktar_guncelle_kod_ile(conn, str(stok_kod or ""), sayiya_cevir(miktar))
            conn.execute(
                f"DELETE FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                (int(fatura_id),),
            )

        if (
            fatura_no_val
            and "faturasız" not in fatura_tur_val.casefold()
            and "faturasiz" not in fatura_tur_val.casefold()
        ):
            conn.execute(
                """DELETE FROM StokGirisOdemesi
                   WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
                     AND IslemTuru = 'Satış Faturası'
                     AND COALESCE(OdemeTutar, 0) = 0""",
                (fatura_no_val,),
            )

        conn.execute(
            f"DELETE FROM FaturaBaslik WHERE {b_meta['id']} = ?",
            (int(fatura_id),),
        )


def satis_fatura_pdf_olustur(fatura_id: int) -> bytes:
    """Seçili satış faturası için A4 yatay PDF belgesi üretir."""
    if not REPORTLAB_AKTIF:
        raise RuntimeError("PDF oluşturmak için reportlab kütüphanesi yüklü olmalıdır.")

    veri = satis_fatura_detay_yukle(fatura_id)
    if not veri:
        raise ValueError("PDF için fatura bulunamadı.")

    font_adi = "Helvetica"
    for yol in (
        r"C:\Windows\Fonts\Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.isfile(yol):
            try:
                pdfmetrics.registerFont(TTFont("TrFont", yol))
                font_adi = "TrFont"
                break
            except Exception:
                pass

    satici = satici_bilgisi_yukle()
    cari_kod = veri["cari_kod"]
    cari_unvan = veri["unvan"]
    firma_adresi = "Adres girilmemiş"
    cari_vd = "Belirtilmemiş"
    cari_vn = "Belirtilmemiş"

    with _db_baglan() as conn:
        m_cols = _tablo_kolonlari(conn, "Musteriler")
        if cari_kod:
            row = conn.execute(
                "SELECT * FROM Musteriler WHERE TRIM(CariKod) = TRIM(?) COLLATE NOCASE LIMIT 1",
                (cari_kod,),
            ).fetchone()
            if row:
                keys = set(row.keys())
                adres_parcalari = [
                    str(row[col]).strip()
                    for col in ("Mahalle", "Cadde", "Sokak", "KapiNo", "Ilce", "Il")
                    if col in keys and row[col] and str(row[col]).strip() not in ("", "None")
                ]
                if adres_parcalari:
                    firma_adresi = ", ".join(adres_parcalari)
                if "VergiDairesi" in m_cols and row["VergiDairesi"]:
                    cari_vd = str(row["VergiDairesi"]).strip()
                if "VergiNo" in m_cols and row["VergiNo"]:
                    cari_vn = str(row["VergiNo"]).strip()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        rightMargin=18,
        leftMargin=18,
        topMargin=20,
        bottomMargin=20,
    )
    styles = getSampleStyleSheet()
    sol_stil = ParagraphStyle("SolStil", parent=styles["Normal"], fontName=font_adi, fontSize=9, leading=13, alignment=0)
    sag_stil = ParagraphStyle("SagStil", parent=styles["Normal"], fontName=font_adi, fontSize=10, leading=14, alignment=2)
    baslik_stil = ParagraphStyle("BaslikStil", parent=styles["Normal"], fontSize=14, alignment=1, fontName=font_adi, spaceAfter=10)

    elements = []
    bilgi_metni = (
        f"<b>{html_escape(satici['firma_adi'])}</b><br/>"
        f"{html_escape(satici['adres_satir1'])} • {html_escape(satici['adres_satir2'])}<br/>"
        f"<b>Vergi Dairesi:</b> {html_escape(satici['vergi_dairesi'])} • <b>Vergi No:</b> {html_escape(satici['vergi_no'])}<br/>"
        f"<b>Alıcı / Cari:</b> {html_escape(cari_unvan)} (Kod: {html_escape(cari_kod)})<br/>"
        f"<b>Adres:</b> {html_escape(firma_adresi)}<br/>"
        f"<b>Vergi Dairesi:</b> {html_escape(cari_vd)} • <b>Vergi No:</b> {html_escape(cari_vn)}"
    )
    tarih_tablo = Table(
        [[
            Paragraph(bilgi_metni, sol_stil),
            Paragraph(
                f"<b>Belge No:</b> {html_escape(veri['fatura_no'])}<br/>"
                f"<b>Düzenleme Tarihi:</b> {tr_tarih(veri['islem_tarihi'])}<br/>"
                f"<b>Vade Tarihi:</b> {tr_tarih(veri['vade_tarihi'])}",
                sag_stil,
            ),
        ]],
        colWidths=[160 * mm, 101 * mm],
    )
    tarih_tablo.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    elements.append(tarih_tablo)
    elements.append(Spacer(1, 14))

    tur_baslik = "Faturasız Satış" if veri["faturasiz"] else "Satış Faturası"
    elements.append(Paragraph(f"<b>{tur_baslik}</b>", baslik_stil))
    elements.append(Spacer(1, 8))

    tablo_verisi = [[
        "Stok Kodu", "Stok / Hizmet Adı", "Miktar", "Birim",
        "Birim Fiyat", "KDV %", "KDV Tutarı", "Satır Toplamı",
    ]]

    mal_top = Decimal("0")
    kdv_top = Decimal("0")
    genel_top = Decimal("0")

    for k in veri["kalemler"]:
        m = sayiya_cevir(k["miktar"])
        f = sayiya_cevir(k["birim_fiyat"])
        ko = sayiya_cevir(k["kdv_orani"])
        ara = m * f
        kt = para_yuvarla(ara * ko / Decimal("100"))
        st_top = para_yuvarla(ara + kt)
        mal_top += ara
        kdv_top += kt
        genel_top += st_top
        tablo_verisi.append([
            k["stok_kod"],
            k["stok_ad"],
            tl_format(m),
            k["birim"],
            tl_format(f),
            str(ko).replace(".", ","),
            tl_format(kt),
            tl_format(st_top),
        ])

    hareket_tablo = Table(
        tablo_verisi,
        repeatRows=1,
        colWidths=[35 * mm, 86 * mm, 22 * mm, 18 * mm, 30 * mm, 15 * mm, 25 * mm, 30 * mm],
    )
    hareket_tablo.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2C3E50")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), font_adi),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
        ("ALIGN", (0, 1), (0, -1), "CENTER"),
        ("ALIGN", (3, 1), (3, -1), "CENTER"),
    ]))
    elements.append(hareket_tablo)
    elements.append(Spacer(1, 14))

    alt_tablo = Table(
        [
            ["Mal / Hizmet Toplamı", f"{tl_format(mal_top)} ₺"],
            ["Hesaplanan KDV", f"{tl_format(kdv_top)} ₺"],
            ["Vergiler Dahil Toplam", f"{tl_format(genel_top)} ₺"],
            ["Tahsil Edilecek Tutar", f"{tl_format(genel_top)} ₺"],
        ],
        colWidths=[55 * mm, 45 * mm],
    )
    alt_tablo.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font_adi),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (0, 0), (0, -1), "LEFT"),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
        ("BACKGROUND", (0, 3), (1, 3), colors.HexColor("#EBEDEF")),
    ]))
    wrapper = Table([[alt_tablo]], colWidths=[doc.width])
    wrapper.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "RIGHT")]))
    elements.append(wrapper)

    doc.build(elements)
    return buf.getvalue()


def _anlik_binlik_nokta_js(form_sayac: int = 0) -> None:
    """Miktar ve birim fiyat alanlarında yazarken üç rakamda bir nokta koyar."""
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const win = window.parent;
            const formSayac = {int(form_sayac)};

            function formatla(deger) {{
                let temiz = String(deger || '').replace(/[^0-9,]/g, '');
                if (!temiz) return '';

                const virgul = temiz.indexOf(',');
                let tam = virgul >= 0 ? temiz.substring(0, virgul) : temiz;
                let ondalik = virgul >= 0 ? temiz.substring(virgul + 1).replace(/,/g, '') : null;

                tam = tam.replace(/^0+(?=\\d)/, '');
                tam = tam.replace(/\\B(?=(\\d{{3}})+(?!\\d))/g, '.');

                if (ondalik !== null) {{
                    return (tam || '0') + ',' + ondalik;
                }}
                return tam;
            }}

            function degerYaz(inp, yeniDeger) {{
                const nativeSetter = Object.getOwnPropertyDescriptor(
                    win.HTMLInputElement.prototype,
                    'value'
                )?.set;
                if (nativeSetter) {{
                    nativeSetter.call(inp, yeniDeger);
                }} else {{
                    inp.value = yeniDeger;
                }}
                inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
            }}

            function bagla() {{
                const inputs = doc.querySelectorAll('[data-testid="stTextInput"] input');
                inputs.forEach(function(inp) {{
                    const kapsayici = inp.closest('[data-testid="stTextInput"]');
                    if (!kapsayici) return;
                    const label = kapsayici.querySelector('label');
                    if (!label) return;
                    const etiket = label.innerText.trim();
                    if (etiket !== 'Miktar' && etiket !== 'Birim Fiyat (₺)') return;

                    const anahtar = formSayac + ':' + etiket;
                    if (inp.dataset.binlikBagKey === anahtar) return;
                    inp.dataset.binlikBagKey = anahtar;

                    inp.addEventListener('input', function() {{
                        if (inp.dataset.formatlaniyor === '1') return;
                        const eski = inp.value;
                        const imlec = inp.selectionStart || eski.length;
                        const yeni = formatla(eski);

                        if (eski !== yeni) {{
                            const temizImlec = eski
                                .substring(0, imlec)
                                .replace(/[^0-9,]/g, '').length;

                            let yeniImlec = 0;
                            let sayac = 0;
                            while (yeniImlec < yeni.length && sayac < temizImlec) {{
                                if (yeni[yeniImlec] !== '.') {{
                                    sayac++;
                                }}
                                yeniImlec++;
                            }}

                            inp.dataset.formatlaniyor = '1';
                            degerYaz(inp, yeni);
                            try {{
                                inp.setSelectionRange(yeniImlec, yeniImlec);
                            }} catch (e) {{}}
                            setTimeout(function() {{
                                inp.dataset.formatlaniyor = '0';
                            }}, 0);
                        }}
                    }});
                }});
            }}

            bagla();
            const gozlemci = new MutationObserver(function() {{
                bagla();
            }});
            gozlemci.observe(doc.body, {{ childList: true, subtree: true }});
            setTimeout(function() {{ gozlemci.disconnect(); }}, 60000);
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _stok_secimi_degisti_callback(
    satir_idx: int,
    stok_sec_key: str,
    stok_kod_key: str,
    birim_key: str,
    fiyat_key: str,
    stok_etiket_map: dict[str, str],
    stok_map_kod: dict[str, dict[str, Any]],
    birimler: list[str],
) -> None:
    kalemler = st.session_state.get("fc_kalemler") or []
    if not (0 <= satir_idx < len(kalemler)):
        return

    secilen_etiket = str(st.session_state.get(stok_sec_key) or "— Stok Seçin —")
    kalem = kalemler[satir_idx]

    if secilen_etiket == "— Stok Seçin —":
        kalem["stok_kod"] = ""
        kalem["stok_ad"] = ""
        st.session_state[stok_kod_key] = ""
        return

    secilen_kod = stok_etiket_map.get(secilen_etiket, "")
    stok_bilgi = stok_map_kod.get(secilen_kod)
    if not stok_bilgi:
        return

    kalem["stok_kod"] = secilen_kod
    kalem["stok_ad"] = str(stok_bilgi.get("StokAd") or "")
    st.session_state[stok_kod_key] = secilen_kod

    stok_birim = str(stok_bilgi.get("Birim") or "").strip()
    if stok_birim in birimler:
        kalem["birim"] = stok_birim
        st.session_state[birim_key] = stok_birim

    satis_fiyat = float(sayiya_cevir(stok_bilgi.get("SatisFiyati") or 0))
    if float(sayiya_cevir(kalem.get("birim_fiyat") or 0)) == 0.0 and satis_fiyat > 0.0:
        kalem["birim_fiyat"] = satis_fiyat
        st.session_state[fiyat_key] = fiyat_baslangic_format(satis_fiyat)


def _form_sifirla() -> None:
    st.session_state.fc_duzenlenen_id = None
    st.session_state.fc_cari_kod = ""
    st.session_state.fc_fatura_no = ""
    st.session_state.fc_islem_tarihi = date.today()
    st.session_state.fc_vade_tarihi = date.today()
    st.session_state.fc_faturasiz = False
    st.session_state.fc_kalemler = [
        {"stok_kod": "", "stok_ad": "", "miktar": 0.0, "birim": "Adet", "birim_fiyat": 0.0, "kdv_orani": 0.0}
    ]
    st.session_state.fc_form_sayac = st.session_state.get("fc_form_sayac", 0) + 1

    temizlenecek_anahtarlar = [
        "fc_cari_select",
        "fc_en",
        "fc_boy",
        "fc_adet",
        "fc_hedef_satir",
    ]
    for anahtar in temizlenecek_anahtarlar:
        if anahtar in st.session_state:
            del st.session_state[anahtar]

    for anahtar in list(st.session_state.keys()):
        if anahtar.startswith((
            "fc_miktar_",
            "fc_fiyat_",
            "fc_kdv_",
            "fc_stok_",
            "fc_stok_kod_",
            "fc_birim_",
            "fc_fatura_no_",
        )):
            del st.session_state[anahtar]


def _arsiv_tablo_html_render(satirlar: list[dict[str, Any]]) -> None:
    th_cells = []
    for col in ARSIV_TABLO_KOLONLARI:
        align = "right" if col in ARSIV_SAYISAL_KOLONLAR else "left"
        th_cells.append(f'<th style="text-align:{align};">{html_escape(col)}</th>')

    tr_list = []
    for s in satirlar:
        td_cells = []
        for col in ARSIV_TABLO_KOLONLARI:
            metin = str(s.get(col) or "")
            if col in ARSIV_SAYISAL_KOLONLAR:
                td_cells.append(f'<td class="fc-sayi">{html_escape(metin)}</td>')
            else:
                td_cells.append(f'<td class="fc-metin">{html_escape(metin)}</td>')
        tr_list.append(f"<tr>{''.join(td_cells)}</tr>")

    st.markdown(
        f"""
        <style>
        .fc-tablo-sarici {{
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
            margin-bottom: 0.75rem;
        }}
        table.fc-tablo {{
            width: 100%;
            border-collapse: collapse;
            font-variant-numeric: tabular-nums;
            font-size: 0.9rem;
        }}
        table.fc-tablo th,
        table.fc-tablo td {{
            padding: 7px 10px;
            border-bottom: 1px solid rgba(128, 128, 128, 0.25);
            white-space: nowrap;
        }}
        table.fc-tablo th {{
            font-weight: 700;
            background-color: rgba(105, 105, 105, 0.22);
        }}
        table.fc-tablo td.fc-sayi {{
            text-align: right !important;
        }}
        table.fc-tablo td.fc-metin {{
            text-align: left !important;
        }}
        </style>
        <div class="fc-tablo-sarici">
            <table class="fc-tablo">
                <thead><tr>{''.join(th_cells)}</tr></thead>
                <tbody>{''.join(tr_list)}</tbody>
            </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


def fatura_cikis_ekrani_bileseni():
    st.subheader("Fatura Çıkışı (Satış Faturası / Faturasız Satış)")

    aktif_ekran_anahtari = st.session_state.get("aktif_ekran")
    sayfa_modu_anahtari = st.session_state.get("sayfa_modu")
    onceki_durum = st.session_state.get("fc_son_ekran_durumu")
    suanki_durum = (sayfa_modu_anahtari, aktif_ekran_anahtari)

    if onceki_durum is not None and onceki_durum != suanki_durum:
        if aktif_ekran_anahtari == "FaturaCikisEkrani" and sayfa_modu_anahtari == "ekran":
            _form_sifirla()
    st.session_state.fc_son_ekran_durumu = suanki_durum

    if "fc_kalemler" not in st.session_state:
        _form_sifirla()

    aktif_kalem_kodlari = {
        str(k.get("stok_kod") or "").strip()
        for k in (st.session_state.get("fc_kalemler") or [])
        if str(k.get("stok_kod") or "").strip()
    }
    cariler = carileri_getir()
    stoklar, birimler = stoklari_ve_birimleri_getir(zorunlu_stok_kodlari=aktif_kalem_kodlari)

    if not cariler:
        st.warning("Veritabanında kayıtlı cari hesap bulunamadı. Önce Cari Hesaplar ekranından kayıt ekleyin.")
    if not stoklar:
        st.warning("Satış yapılabilecek stok girişi bulunan ürün kaydı bulunamadı. Önce Fatura Girişi ekranından stok girişi yapın.")

    stok_map_kod = {str(s["StokKod"]): s for s in stoklar}
    stok_etiket_map = {
        f"{s['StokKod']} • {s['StokAd']}": str(s["StokKod"])
        for s in stoklar
    }
    stok_etiket_listesi = ["— Stok Seçin —"] + list(stok_etiket_map.keys())

    tab_cikis, tab_arsiv = st.tabs(["📝 Satış Fatura Giriş / Düzenleme", "📂 Kayıtlı Satış Faturaları"])

    with tab_cikis:
        if st.session_state.get("fc_son_basari_mesaji"):
            st.success(st.session_state.pop("fc_son_basari_mesaji"))

        duz_id = st.session_state.get("fc_duzenlenen_id")
        ust1, ust2 = st.columns([3, 1])
        with ust1:
            if duz_id is not None:
                st.info(f"Düzenleme Modu Aktif (Fatura ID: {duz_id})")
        with ust2:
            if st.button("🆕 Yeni Satış Formu", width="stretch", key="fc_yeni_form_btn"):
                _form_sifirla()
                st.rerun()

        cari_secenekleri = ["— Cari Seçin —"] + [
            f"{c['CariKod']} • {c['Unvan']}" for c in cariler
        ]
        cari_kod_listesi = [""] + [str(c["CariKod"]) for c in cariler]
        mevcut_kod = str(st.session_state.get("fc_cari_kod") or "")
        cari_idx = cari_kod_listesi.index(mevcut_kod) if mevcut_kod in cari_kod_listesi else 0

        if "fc_cari_select" not in st.session_state:
            st.session_state["fc_cari_select"] = cari_idx

        secili_cari_idx = st.selectbox(
            "Cari Hesap (Müşteri)",
            options=range(len(cari_secenekleri)),
            format_func=lambda i: cari_secenekleri[i],
            key="fc_cari_select",
        )
        st.session_state.fc_cari_kod = cari_kod_listesi[secili_cari_idx]

        t1, t2, t3 = st.columns([1, 1, 1])
        with t1:
            st.session_state.fc_islem_tarihi = st.date_input(
                "İşlem Tarihi",
                value=_iso_tarih_parse(st.session_state.get("fc_islem_tarihi")),
                format="DD.MM.YYYY",
            )
        with t2:
            st.session_state.fc_vade_tarihi = st.date_input(
                "Vade Tarihi",
                value=_iso_tarih_parse(st.session_state.get("fc_vade_tarihi")),
                format="DD.MM.YYYY",
            )
        with t3:
            st.write("")
            st.session_state.fc_faturasiz = st.checkbox(
                "Faturasız Satış (Cariye işlenmez)",
                value=bool(st.session_state.get("fc_faturasiz", False)),
            )

        with st.expander("📐 En × Boy ile m² Ölçü Hesaplayıcı (Mermer / Plaka)", expanded=False):
            m1, m2, m3, m4 = st.columns(4)
            with m1:
                en_m = st.number_input("En (metre)", min_value=0.01, max_value=100.0, value=0.60, step=0.05, key="fc_en")
            with m2:
                boy_m = st.number_input("Boy (metre)", min_value=0.01, max_value=100.0, value=2.40, step=0.05, key="fc_boy")
            with m3:
                adet_m = st.number_input("Adet / Levha", min_value=1, max_value=10000, value=1, step=1, key="fc_adet")
            with m4:
                hedef_satir_no = st.number_input(
                    "Uygulanacak Satır No",
                    min_value=1,
                    max_value=max(1, len(st.session_state.fc_kalemler)),
                    value=max(1, len(st.session_state.fc_kalemler)),
                    step=1,
                    key="fc_hedef_satir",
                )
            hesaplanan_m2 = para_yuvarla(Decimal(str(en_m)) * Decimal(str(boy_m)) * Decimal(str(adet_m)))
            st.caption(f"Hesaplanan Alan: **{tl_format(hesaplanan_m2)} m²**")
            if st.button("Hesaplanan m² Değerini Seçili Satıra Aktar", width="stretch", key="fc_m2_aktar"):
                idx_s = int(hedef_satir_no) - 1
                if 0 <= idx_s < len(st.session_state.fc_kalemler):
                    st.session_state.fc_kalemler[idx_s]["miktar"] = float(hesaplanan_m2)
                    st.session_state.fc_kalemler[idx_s]["birim"] = "m2"
                    sayac_aktar = st.session_state.get("fc_form_sayac", 0)
                    st.session_state[f"fc_miktar_{sayac_aktar}_{idx_s}"] = miktar_format(hesaplanan_m2)
                    st.session_state[f"fc_birim_{sayac_aktar}_{idx_s}"] = "m2"
                    st.rerun()

        st.markdown("#### Satış Kalemleri")
        sayac = st.session_state.get("fc_form_sayac", 0)
        fatura_no_key = f"fc_fatura_no_{sayac}"
        if fatura_no_key not in st.session_state:
            st.session_state[fatura_no_key] = str(st.session_state.get("fc_fatura_no") or "")

        fatura_no_giris = st.text_input(
            "Fatura / Fiş No",
            placeholder="Boş bırakılırsa otomatik üretilir (Örn: STS-2026-0001)",
            key=fatura_no_key,
        )
        st.session_state.fc_fatura_no = str(fatura_no_giris or "").strip()

        b_ekle, b_sil = st.columns(2)
        with b_ekle:
            if st.button("➕ Satır Ekle", width="stretch", key="fc_satir_ekle"):
                st.session_state.fc_kalemler.append(
                    {"stok_kod": "", "stok_ad": "", "miktar": 0.0, "birim": "Adet", "birim_fiyat": 0.0, "kdv_orani": 0.0}
                )
                st.rerun()
        with b_sil:
            if st.button("➖ Son Satırı Sil", width="stretch", key="fc_satir_sil") and len(st.session_state.fc_kalemler) > 1:
                st.session_state.fc_kalemler.pop()
                st.rerun()

        mal_hizmet_toplami = Decimal("0")
        hesaplanan_kdv = Decimal("0")
        vergiler_dahil_toplam = Decimal("0")

        for i, kalem in enumerate(st.session_state.fc_kalemler):
            with st.container(border=True):
                st.caption(f"**Kalem #{i + 1}**")

                mevcut_skod = str(kalem.get("stok_kod") or "")
                stok_sec_key = f"fc_stok_{sayac}_{i}"
                stok_kod_key = f"fc_stok_kod_{sayac}_{i}"
                birim_key = f"fc_birim_{sayac}_{i}"
                miktar_key = f"fc_miktar_{sayac}_{i}"
                fiyat_key = f"fc_fiyat_{sayac}_{i}"
                kdv_key = f"fc_kdv_{sayac}_{i}"

                secili_stok_idx = 0
                for idx_e, etiket in enumerate(stok_etiket_listesi):
                    if idx_e > 0 and stok_etiket_map[etiket] == mevcut_skod:
                        secili_stok_idx = idx_e
                        break

                if stok_sec_key not in st.session_state:
                    st.session_state[stok_sec_key] = stok_etiket_listesi[secili_stok_idx]
                if stok_kod_key not in st.session_state:
                    st.session_state[stok_kod_key] = mevcut_skod
                if birim_key not in st.session_state:
                    mevcut_birim = str(kalem.get("birim") or "Adet")
                    st.session_state[birim_key] = mevcut_birim if mevcut_birim in birimler else birimler[0]
                if miktar_key not in st.session_state:
                    st.session_state[miktar_key] = miktar_format(kalem.get("miktar"))
                if fiyat_key not in st.session_state:
                    st.session_state[fiyat_key] = fiyat_baslangic_format(kalem.get("birim_fiyat"))
                if kdv_key not in st.session_state:
                    st.session_state[kdv_key] = float(kalem.get("kdv_orani") or 0.0)

                k1, k2, k3 = st.columns([2.2, 1.0, 0.8])
                with k1:
                    st.selectbox(
                        "Kayıtlı Stok Listesinden Seç",
                        options=stok_etiket_listesi,
                        key=stok_sec_key,
                        on_change=_stok_secimi_degisti_callback,
                        args=(
                            i,
                            stok_sec_key,
                            stok_kod_key,
                            birim_key,
                            fiyat_key,
                            stok_etiket_map,
                            stok_map_kod,
                            birimler,
                        ),
                    )
                with k2:
                    st.text_input(
                        "Stok No / Kodu",
                        disabled=True,
                        key=stok_kod_key,
                    )
                with k3:
                    kalem["birim"] = st.selectbox(
                        "Birim",
                        options=birimler,
                        key=birim_key,
                    )

                k4, k5, k6 = st.columns(3)
                with k4:
                    miktar_str = st.text_input(
                        "Miktar",
                        placeholder="0,0",
                        key=miktar_key,
                    )
                    kalem["miktar"] = float(sayiya_cevir(miktar_str))
                with k5:
                    fiyat_str = st.text_input(
                        "Birim Fiyat (₺)",
                        placeholder="0,00",
                        key=fiyat_key,
                    )
                    kalem["birim_fiyat"] = float(sayiya_cevir(fiyat_str))
                with k6:
                    kalem["kdv_orani"] = st.number_input(
                        "KDV %",
                        min_value=0.0,
                        max_value=100.0,
                        step=1.0,
                        format="%.0f",
                        key=kdv_key,
                    )

                m_dec = sayiya_cevir(kalem["miktar"])
                f_dec = sayiya_cevir(kalem["birim_fiyat"])
                kdv_dec = sayiya_cevir(kalem["kdv_orani"])
                ara_t = m_dec * f_dec
                kdv_t = para_yuvarla(ara_t * kdv_dec / Decimal("100"))
                satir_t = para_yuvarla(ara_t + kdv_t)

                mal_hizmet_toplami += ara_t
                hesaplanan_kdv += kdv_t
                vergiler_dahil_toplam += satir_t

                st.caption(
                    f"KDV Tutarı: **{tl_format(kdv_t)} ₺**  •  Satır Toplamı: **{tl_format(satir_t)} ₺**"
                )

        _anlik_binlik_nokta_js(sayac)

        mal_hizmet_toplami = para_yuvarla(mal_hizmet_toplami)
        hesaplanan_kdv = para_yuvarla(hesaplanan_kdv)
        vergiler_dahil_toplam = para_yuvarla(vergiler_dahil_toplam)

        st.divider()
        m_col1, m_col2, m_col3 = st.columns(3)
        m_col1.metric("Mal / Hizmet Toplamı", f"{tl_format(mal_hizmet_toplami)} ₺")
        m_col2.metric("Hesaplanan KDV", f"{tl_format(hesaplanan_kdv)} ₺")
        m_col3.metric("Tahsil Edilecek Genel Toplam", f"{tl_format(vergiler_dahil_toplam)} ₺")

        btn_etiket = "💾 Değişiklikleri Güncelle" if duz_id is not None else "✅ Satış Faturasını Kaydet"
        if st.button(btn_etiket, type="primary", width="stretch", key="fc_kaydet_btn"):
            try:
                mesaj = satis_fatura_kaydet_veya_guncelle(
                    cari_kod=st.session_state.fc_cari_kod,
                    fatura_no=st.session_state.fc_fatura_no,
                    islem_tarihi=st.session_state.fc_islem_tarihi,
                    vade_tarihi=st.session_state.fc_vade_tarihi,
                    faturasiz_mi=st.session_state.fc_faturasiz,
                    ham_kalemler=st.session_state.fc_kalemler,
                    duzenlenen_fatura_id=duz_id,
                )
                _form_sifirla()
                st.session_state.fc_son_basari_mesaji = mesaj
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    with tab_arsiv:
        arama = st.text_input(
            "Kayıt Ara",
            placeholder="Fatura no, cari ünvanı, tarih veya işlem türü...",
            key="fc_arsiv_arama",
        )
        try:
            faturalar = satis_faturalarini_getir(arama=arama)
        except Exception as exc:
            st.error(f"Fatura listesi okunamadı:\n{exc}")
            return

        st.metric("Listelenen Kayıt Sayısı", len(faturalar))

        if faturalar:
            tablo_verisi = [
                {
                    "Fatura ID": int(f["FaturaID"]),
                    "Cari Unvanı": str(f["CariUnvan"] or ""),
                    "Fatura No": str(f["FaturaNo"] or ""),
                    "İşlem Tarihi": tr_tarih(f["IslemTarihi"]),
                    "Vade Tarihi": tr_tarih(f["VadeTarihi"]),
                    "İşlem Türü": str(f["IslemTuru"] or ""),
                    "Genel Toplam": f"{tl_format(f['GenelToplam'])} ₺",
                }
                for f in faturalar
            ]

            _arsiv_tablo_html_render(tablo_verisi)

            if st.session_state.pop("fc_ilk_sekmeye_gec", False):
                components.html(
                    """
                    <script>
                    (function() {
                        const doc = window.parent.document;
                        const tabs = doc.querySelectorAll('[data-baseweb="tab"]');
                        if (tabs && tabs.length > 0) {
                            tabs[0].click();
                        }
                    })();
                    </script>
                    """,
                    height=0,
                    width=0,
                )

            csv_buf = io.StringIO()
            yazici = csv.writer(csv_buf, delimiter=";")
            yazici.writerow(["Fatura ID", "Cari Unvanı", "Fatura No", "İşlem Tarihi", "Vade Tarihi", "İşlem Türü", "Genel Toplam"])
            for r in tablo_verisi:
                yazici.writerow([
                    r["Fatura ID"],
                    r["Cari Unvanı"],
                    r["Fatura No"],
                    r["İşlem Tarihi"],
                    r["Vade Tarihi"],
                    r["İşlem Türü"],
                    r["Genel Toplam"],
                ])
            st.download_button(
                "📥 Listeyi CSV Olarak İndir",
                data=csv_buf.getvalue().encode("utf-8-sig"),
                file_name="Satis_Fatura_Listesi.csv",
                mime="text/csv",
                width="stretch",
                key="fc_csv_btn",
            )

            secenek_etiketleri = ["— Kayıt Seçin —"] + [
                f"#{f['FaturaID']} • {f['FaturaNo']} • {f['CariUnvan']} ({tr_tarih(f['IslemTarihi'])})"
                for f in faturalar
            ]
            secenek_map = {
                f"#{f['FaturaID']} • {f['FaturaNo']} • {f['CariUnvan']} ({tr_tarih(f['IslemTarihi'])})": int(f["FaturaID"])
                for f in faturalar
            }
            secili_kayit_etiket = st.selectbox(
                "İşlem Yapılacak Faturayı Seçin",
                options=secenek_etiketleri,
                index=0,
                key="fc_sec_fatura",
            )
            secili_fatura_id = secenek_map.get(secili_kayit_etiket)

            if secili_fatura_id is None:
                st.info("İşlem yapmak için yukarıdan '— Kayıt Seçin —' yerine bir fatura seçin.")
            else:
                islem1, islem2, islem3 = st.columns(3)
                with islem1:
                    if st.button("✏️ Düzenlemek İçin Aç", width="stretch", key="fc_duzenle_btn"):
                        detay = satis_fatura_detay_yukle(secili_fatura_id)
                        if detay:
                            st.session_state.fc_duzenlenen_id = detay["fatura_id"]
                            st.session_state.fc_cari_kod = detay["cari_kod"]
                            st.session_state.fc_fatura_no = detay["fatura_no"]
                            st.session_state.fc_islem_tarihi = detay["islem_tarihi"]
                            st.session_state.fc_vade_tarihi = detay["vade_tarihi"]
                            st.session_state.fc_faturasiz = detay["faturasiz"]
                            st.session_state.fc_kalemler = detay["kalemler"] or [
                                {"stok_kod": "", "stok_ad": "", "miktar": 0.0, "birim": "Adet", "birim_fiyat": 0.0, "kdv_orani": 0.0}
                            ]
                            st.session_state.fc_form_sayac = st.session_state.get("fc_form_sayac", 0) + 1
                            st.session_state.fc_ilk_sekmeye_gec = True
                            if "fc_cari_select" in st.session_state:
                                del st.session_state["fc_cari_select"]
                            st.rerun()

                with islem2:
                    if REPORTLAB_AKTIF:
                        try:
                            pdf_bytes = satis_fatura_pdf_olustur(secili_fatura_id)
                            st.download_button(
                                "📄 PDF İndir",
                                data=pdf_bytes,
                                file_name=f"Satis_Faturasi_{secili_fatura_id}.pdf",
                                mime="application/pdf",
                                width="stretch",
                                key="fc_pdf_btn",
                            )
                        except Exception as exc:
                            st.error(f"PDF hatası: {exc}")

                with islem3:
                    if st.button("🗑️ Faturayı Sil", width="stretch", key="fc_sil_btn"):
                        try:
                            satis_fatura_sil(secili_fatura_id)
                            if st.session_state.get("fc_duzenlenen_id") == secili_fatura_id:
                                _form_sifirla()
                            st.success("Fatura silindi ve ürünler stoğa geri iade edildi.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
        else:
            st.info("Kayıtlı satış faturası bulunamadı.")


def main():
    st.set_page_config(
        page_title="Fatura Çıkış Ekranı",
        page_icon="🧾",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    fatura_cikis_ekrani_bileseni()


if __name__ == "__main__":
    main()