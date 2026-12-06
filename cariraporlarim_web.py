# -*- coding: utf-8 -*-
"""
CariRaporlarim.py mantığını temel alan Streamlit uyumlu Cari Hareketler,
Ekstre ve Vade Takibi modülü.
"""

from __future__ import annotations

import datetime
import io
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "Veritabani.db"
ADRES_KOLONLARI = ("Mahalle", "Cadde", "Sokak", "KapiNo", "Ilce", "Il")


@contextmanager
def _db_baglan():
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.create_function(
        "LOWER",
        1,
        lambda val: val.casefold() if isinstance(val, str) else val,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _tablo_var_mi(conn: sqlite3.Connection, tablo_adi: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (tablo_adi,),
    ).fetchone()
    return row is not None


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {r["name"] for r in conn.execute(f'PRAGMA table_info("{tablo_adi}")')}


def _odeme_id_kolonu(conn: sqlite3.Connection) -> str:
    kolonlar = {r["name"] for r in conn.execute('PRAGMA table_info("StokGirisOdemesi")')}
    return "Id" if "Id" in kolonlar else "KayitID"


def virgul_kaldir(num: Any) -> float:
    try:
        if num is None:
            return 0.0
        s = str(num).strip()
        if not s:
            return 0.0
        s = s.replace("₺", "").replace("TL", "").replace("tl", "").strip()
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        elif "." in s:
            parcalar = s.split(".")
            if len(parcalar) == 2 and len(parcalar[1]) == 3:
                s = s.replace(".", "")
        return float(s)
    except (ValueError, TypeError):
        return 0.0


def format_tr(sayi: Any) -> str:
    try:
        if sayi is None:
            return "0,00"
        val = float(sayi)
        f = f"{val:,.2f}"
        return f.replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "0,00"


def tarih_objesi(deger: Any) -> datetime.date | None:
    if deger is None:
        return None
    if isinstance(deger, datetime.datetime):
        return deger.date()
    if isinstance(deger, datetime.date):
        return deger
    metin = str(deger).strip()
    if not metin or metin == "None":
        return None
    for bicim in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(metin[:19], bicim).date()
        except ValueError:
            continue
    return None


def format_tarih_tr(tarih_str: Any) -> str:
    dt = tarih_objesi(tarih_str)
    if dt is not None:
        return dt.strftime("%d.%m.%Y")
    return "" if tarih_str in (None, "", "None") else str(tarih_str)


def satir_bakiye_adimi(
    m_kod: Any,
    tur_cf: Any,
    fis_cf: Any,
    fatura: Any,
    odeme: Any,
    mevcut_bakiye: float = 0.0,
) -> float:
    tur = str(tur_cf or "").casefold()
    fis = str(fis_cf or "").strip().upper()
    fatura_tutari = float(virgul_kaldir(fatura) or 0.0)
    odeme_tutari = float(virgul_kaldir(odeme) or 0.0)
    bakiye_degisim = 0.0

    if fatura_tutari:
        if "alış" in tur or "alis" in tur:
            bakiye_degisim += abs(fatura_tutari)
        elif "satış" in tur or "satis" in tur:
            bakiye_degisim -= abs(fatura_tutari)
        elif "giriş" in tur or "giris" in tur:
            bakiye_degisim += abs(fatura_tutari)
        elif "çıkış" in tur or "cikis" in tur:
            bakiye_degisim -= abs(fatura_tutari)
        else:
            bakiye_degisim -= fatura_tutari

    if odeme_tutari:
        cikis_mi = (
            fis.startswith("ODM-")
            or "ödeme" in tur or "odeme" in tur
            or "kasa çıkış" in tur or "kasa cikis" in tur
            or "çıkış" in tur or "cikis" in tur
        )
        giris_mi = (
            fis.startswith("THS-")
            or "tahsilat" in tur
            or "kasa giriş" in tur or "kasa giris" in tur
            or "giriş" in tur or "giris" in tur
            or (fis.startswith("KSA-") and not cikis_mi)
        )

        if cikis_mi:
            bakiye_degisim -= abs(odeme_tutari)
        elif giris_mi:
            bakiye_degisim += abs(odeme_tutari)
        else:
            bakiye_degisim += abs(odeme_tutari)

    return float(mevcut_bakiye or 0.0) + bakiye_degisim


def _kasa_birlesim_sql(conn: sqlite3.Connection, where_sql: str = "", params: tuple = ()):
    if not _tablo_var_mi(conn, "KasaHareketleri"):
        return "", ()

    ks_cols = _tablo_kolonlari(conn, "KasaHareketleri")
    yon_col = next((c for c in ("HareketTipi", "IslemYonu", "IslemTuru") if c in ks_cols), "")
    tarih_col = next((c for c in ("Tarih", "IslemTarihi") if c in ks_cols), "")
    tutar_col = next((c for c in ("Tutar", "IslemTutari") if c in ks_cols), "")
    kaynak_col = "Kaynak" if "Kaynak" in ks_cols else ""
    ref_col = next((c for c in ("ReferansNo", "FaturaFis", "FisNo") if c in ks_cols), "")
    aciklama_col = "Aciklama" if "Aciklama" in ks_cols else ""
    if not (yon_col and tarih_col and tutar_col):
        return "", ()

    q = lambda col: f'"{col}"'
    kaynak_expr = f"COALESCE({q(kaynak_col)}, 'Manuel Kasa')" if kaynak_col else "'Manuel Kasa'"
    ref_expr = f"COALESCE({q(ref_col)}, '')" if ref_col else "''"
    aciklama_expr = f"COALESCE({q(aciklama_col)}, '')" if aciklama_col else "''"
    yon_expr = f"COALESCE({q(yon_col)}, '')"
    tutar_expr = f"COALESCE({q(tutar_col)}, 0)"

    dogrudan_kod = next((c for c in ("MKod", "CariKod", "MusteriKod", "FirmaKodu") if c in ks_cols), "")
    dogrudan_unvan = next((c for c in ("TicariUnvan", "Unvan", "MusteriAdi", "FirmaAdi") if c in ks_cols), "")
    kod_expr = f"NULLIF(TRIM(COALESCE({q(dogrudan_kod)}, '')), '')" if dogrudan_kod else "NULL"
    unvan_expr = f"NULLIF(TRIM(COALESCE({q(dogrudan_unvan)}, '')), '')" if dogrudan_unvan else "NULL"

    if _tablo_var_mi(conn, "Musteriler"):
        m_cols = _tablo_kolonlari(conn, "Musteriler")
        musteri_unvan = next((c for c in ("Unvan", "TicariUnvan", "MusteriAdi", "Adi") if c in m_cols), "")
        musteri_kod = next((c for c in ("CariKod", "MKod", "MusteriKod") if c in m_cols), "")
        if musteri_unvan and musteri_kod:
            eslesme = (
                f"(LOWER({aciklama_expr}) LIKE '%' || LOWER(TRIM(m.\"{musteri_unvan}\")) || '%' "
                f"OR LOWER({ref_expr}) LIKE '%' || LOWER(TRIM(m.\"{musteri_unvan}\")) || '%' "
                f"OR LOWER({aciklama_expr}) LIKE '%' || LOWER(TRIM(m.\"{musteri_kod}\")) || '%' "
                f"OR LOWER({ref_expr}) LIKE '%' || LOWER(TRIM(m.\"{musteri_kod}\")) || '%')"
            )
            musteri_kod_expr = (
                f"(SELECT m.\"{musteri_kod}\" FROM Musteriler m "
                f"WHERE TRIM(COALESCE(m.\"{musteri_unvan}\", '')) <> '' AND {eslesme} LIMIT 1)"
            )
            musteri_unvan_expr = (
                f"(SELECT m.\"{musteri_unvan}\" FROM Musteriler m "
                f"WHERE TRIM(COALESCE(m.\"{musteri_unvan}\", '')) <> '' AND {eslesme} LIMIT 1)"
            )
            kod_expr = f"COALESCE({kod_expr}, {musteri_kod_expr}, '')"
            unvan_expr = f"COALESCE({unvan_expr}, {musteri_unvan_expr}, TRIM({aciklama_expr}))"
        else:
            kod_expr = f"COALESCE({kod_expr}, '')"
            unvan_expr = f"COALESCE({unvan_expr}, TRIM({aciklama_expr}))"
    else:
        kod_expr = f"COALESCE({kod_expr}, '')"
        unvan_expr = f"COALESCE({unvan_expr}, TRIM({aciklama_expr}))"

    giris_kosul = (
        f"(LOWER({yon_expr}) LIKE '%giriş%' OR LOWER({yon_expr}) LIKE '%giris%' "
        f"OR LOWER({yon_expr}) LIKE '%tahsilat%' OR LOWER({yon_expr}) LIKE '%gelir%')"
    )
    cikis_kosul = (
        f"(LOWER({yon_expr}) LIKE '%çıkış%' OR LOWER({yon_expr}) LIKE '%cikis%' "
        f"OR LOWER({yon_expr}) LIKE '%ödeme%' OR LOWER({yon_expr}) LIKE '%odeme%' "
        f"OR LOWER({yon_expr}) LIKE '%gider%')"
    )
    tur_expr = (
        f"CASE WHEN {cikis_kosul} THEN 'Kasa Çıkış (Ödeme)' "
        f"WHEN {giris_kosul} THEN 'Kasa Giriş' ELSE 'Kasa Hareketi' END"
    )
    aciklama_birlesik = (
        f"CASE WHEN {ref_expr} <> '' AND {aciklama_expr} <> '' "
        f"THEN 'Kasa (' || {kaynak_expr} || ') | Ref: ' || {ref_expr} || ' | ' || {aciklama_expr} "
        f"WHEN {ref_expr} <> '' THEN 'Kasa (' || {kaynak_expr} || ') | Ref: ' || {ref_expr} "
        f"WHEN {aciklama_expr} <> '' THEN 'Kasa (' || {kaynak_expr} || ') | ' || {aciklama_expr} "
        f"ELSE 'Kasa (' || {kaynak_expr} || ')' END"
    )
    kasa_sql = f"""
        SELECT -rowid AS KayitID, {kod_expr} AS MKod, {unvan_expr} AS TicariUnvan,
               {ref_expr} AS FaturaFis, {q(tarih_col)} AS IslemTarihi,
               {tur_expr} AS IslemTuru, 0.0 AS FaturaTutar,
               CASE WHEN {cikis_kosul} OR {giris_kosul} THEN ABS({tutar_expr}) ELSE 0.0 END AS OdemeTutar,
               {aciklama_birlesik} AS Aciklama, '' AS VadeTarihi,
               'Kasa.py' AS KaynakEkran
        FROM KasaHareketleri
    """
    if where_sql:
        kasa_sql = (
            "SELECT * FROM (" + kasa_sql + ") AS kasa_hareketi "
            f"WHERE ({where_sql})"
        )
    return kasa_sql, params


def _hareket_sorgusu(conn: sqlite3.Connection, where_sql: str = "", params: tuple = ()):
    id_col = _odeme_id_kolonu(conn)
    sorgular = []
    sorgu_parametreleri = []

    odeme_sql = f"""
        SELECT {id_col} AS KayitID, MKod, TicariUnvan, FaturaFis, IslemTarihi,
               IslemTuru, FaturaTutar, OdemeTutar, Aciklama, VadeTarihi,
               CASE
                   WHEN LOWER(COALESCE(IslemTuru, '')) LIKE '%satış%'
                     OR LOWER(COALESCE(IslemTuru, '')) LIKE '%satis%'
                     OR LOWER(COALESCE(IslemTuru, '')) LIKE '%çıkış%'
                     OR LOWER(COALESCE(IslemTuru, '')) LIKE '%cikis%'
                       THEN 'FaturaCikisEkrani.py'
                   WHEN LOWER(COALESCE(IslemTuru, '')) LIKE '%alış%'
                     OR LOWER(COALESCE(IslemTuru, '')) LIKE '%alis%'
                     OR LOWER(COALESCE(IslemTuru, '')) LIKE '%giriş%'
                     OR LOWER(COALESCE(IslemTuru, '')) LIKE '%giris%'
                       THEN 'FaturaGirisEkrani.py'
                   ELSE 'Tahsilat_Modulu.py'
               END AS KaynakEkran
        FROM StokGirisOdemesi
    """
    if where_sql:
        odeme_sql += f" WHERE {where_sql}"
    sorgular.append(odeme_sql)
    sorgu_parametreleri.extend(params)

    if _tablo_var_mi(conn, "FaturaBaslik"):
        fb_cols = _tablo_kolonlari(conn, "FaturaBaslik")
        gerekli = {"Id", "FaturaNo", "FaturaTipi", "MKod", "TicariUnvan", "Tarih", "GenelToplam"}
        if gerekli.issubset(fb_cols):
            vade_expr = 'COALESCE("VadeTarihi", \'\')' if "VadeTarihi" in fb_cols else "''"
            aciklama_expr = 'COALESCE("Aciklama", \'\')' if "Aciklama" in fb_cols else "''"
            fatura_sql = f"""
                SELECT -Id AS KayitID, MKod, TicariUnvan, FaturaNo AS FaturaFis,
                       Tarih AS IslemTarihi, FaturaTipi AS IslemTuru,
                       CASE WHEN LOWER(FaturaTipi) LIKE '%satış%'
                                  OR LOWER(FaturaTipi) LIKE '%satis%'
                                  OR LOWER(FaturaTipi) LIKE '%alış%'
                                  OR LOWER(FaturaTipi) LIKE '%alis%'
                                  OR LOWER(FaturaTipi) LIKE '%giriş%'
                                  OR LOWER(FaturaTipi) LIKE '%giris%'
                                  OR LOWER(FaturaTipi) LIKE '%çıkış%'
                                  OR LOWER(FaturaTipi) LIKE '%cikis%'
                            THEN COALESCE(GenelToplam, 0) ELSE 0 END AS FaturaTutar,
                       0.0 AS OdemeTutar,
                       {aciklama_expr} AS Aciklama, {vade_expr} AS VadeTarihi,
                       CASE
                           WHEN LOWER(COALESCE(FaturaTipi, '')) LIKE '%satış%'
                             OR LOWER(COALESCE(FaturaTipi, '')) LIKE '%satis%'
                             OR LOWER(COALESCE(FaturaTipi, '')) LIKE '%çıkış%'
                             OR LOWER(COALESCE(FaturaTipi, '')) LIKE '%cikis%'
                               THEN 'FaturaCikisEkrani.py'
                           ELSE 'FaturaGirisEkrani.py'
                       END AS KaynakEkran
                FROM FaturaBaslik fb
                WHERE NOT EXISTS (
                    SELECT 1 FROM StokGirisOdemesi so
                    WHERE TRIM(COALESCE(so.MKod, '')) = TRIM(COALESCE(fb.MKod, ''))
                      AND TRIM(COALESCE(so.FaturaFis, '')) = TRIM(COALESCE(fb.FaturaNo, ''))
                )
            """
            if where_sql:
                fatura_sql += f" AND ({where_sql})"
            sorgular.append(fatura_sql)
            sorgu_parametreleri.extend(params)

    kasa_sql, kasa_params = _kasa_birlesim_sql(conn, where_sql, params)
    if kasa_sql:
        sorgular.append(kasa_sql)
        sorgu_parametreleri.extend(kasa_params)

    sql = "SELECT * FROM (" + " UNION ALL ".join(sorgular) + ") "
    sql += "ORDER BY TicariUnvan COLLATE NOCASE, date(IslemTarihi), KayitID"
    return [dict(r) for r in conn.execute(sql, tuple(sorgu_parametreleri)).fetchall()]


def hareketli_carileri_getir() -> list[dict[str, str]]:
    with _db_baglan() as baglanti:
        hareket_carileri: dict[str, tuple[str, str]] = {}

        islemler = baglanti.execute(
            "SELECT DISTINCT TRIM(TicariUnvan) AS TicariUnvan, TRIM(COALESCE(MKod, '')) AS MKod "
            "FROM StokGirisOdemesi "
            "WHERE TicariUnvan IS NOT NULL AND TRIM(TicariUnvan)<>'' "
            "ORDER BY TicariUnvan COLLATE NOCASE"
        ).fetchall()

        for row in islemler:
            unvan = str(row["TicariUnvan"] or "").strip()
            if not unvan:
                continue
            key = unvan.casefold()
            mkod = str(row["MKod"] or "").strip()
            if key not in hareket_carileri:
                hareket_carileri[key] = (unvan, mkod)
            elif mkod and not hareket_carileri[key][1]:
                hareket_carileri[key] = (unvan, mkod)

        musteri_adres_dict: dict[str, str] = {}
        musteriler = []
        if _tablo_var_mi(baglanti, "Musteriler"):
            musteri_kolonlari = _tablo_kolonlari(baglanti, "Musteriler")
            aktif_adres_kolonlari = [col for col in ADRES_KOLONLARI if col in musteri_kolonlari]
            adres_sorgu_kolonlari = ["TRIM(Unvan) AS Unvan"] + [
                f"COALESCE({col}, '') AS {col}" for col in aktif_adres_kolonlari
            ]
            musteriler = baglanti.execute(
                f"SELECT {', '.join(adres_sorgu_kolonlari)} FROM Musteriler "
                "WHERE Unvan IS NOT NULL AND TRIM(Unvan)<>''"
            ).fetchall()

            for m in musteriler:
                u_key = str(m["Unvan"] or "").strip().casefold()
                parcalar = [
                    str(m[col] or "").strip()
                    for col in aktif_adres_kolonlari
                    if str(m[col] or "").strip() and str(m[col] or "").strip() != "None"
                ]
                musteri_adres_dict[u_key] = ", ".join(parcalar) if parcalar else "Adres girilmemiş"

        if _tablo_var_mi(baglanti, "KasaHareketleri"):
            ks_cols = _tablo_kolonlari(baglanti, "KasaHareketleri")
            kod_col = next((c for c in ("MKod", "CariKod", "MusteriKod", "FirmaKodu") if c in ks_cols), "")
            unvan_col = next((c for c in ("TicariUnvan", "Unvan", "MusteriAdi", "FirmaAdi") if c in ks_cols), "")
            if unvan_col:
                kod_sec = f'TRIM(COALESCE("{kod_col}", \'\'))' if kod_col else "''"
                kasa_cariler = baglanti.execute(
                    f'SELECT DISTINCT TRIM("{unvan_col}") AS Unvan, {kod_sec} AS MKod '
                    f'FROM KasaHareketleri '
                    f'WHERE "{unvan_col}" IS NOT NULL AND TRIM("{unvan_col}")<>\'\''
                ).fetchall()
                for k_row in kasa_cariler:
                    unvan = str(k_row["Unvan"] or "").strip()
                    if not unvan:
                        continue
                    key = unvan.casefold()
                    mkod = str(k_row["MKod"] or "").strip()
                    if key not in hareket_carileri:
                        hareket_carileri[key] = (unvan, mkod)
                    elif mkod and not hareket_carileri[key][1]:
                        hareket_carileri[key] = (unvan, mkod)

            if "Aciklama" in ks_cols and musteriler:
                kasa_aciklamalar = baglanti.execute(
                    "SELECT DISTINCT TRIM(Aciklama) AS Aciklama FROM KasaHareketleri "
                    "WHERE Aciklama IS NOT NULL AND TRIM(Aciklama)<>''"
                ).fetchall()
                for k_row in kasa_aciklamalar:
                    acik = str(k_row["Aciklama"] or "").strip().casefold()
                    for m in musteriler:
                        u_orj = str(m["Unvan"] or "").strip()
                        u_key = u_orj.casefold()
                        if u_key and u_key in acik and u_key not in hareket_carileri:
                            hareket_carileri[u_key] = (u_orj, "")

    sonuc = []
    for key in sorted(hareket_carileri.keys(), key=lambda k: hareket_carileri[k][0].casefold()):
        unvan, mkod = hareket_carileri[key]
        sonuc.append({
            "unvan": unvan,
            "mkod": mkod,
            "adres": musteri_adres_dict.get(key, "Adres girilmemiş"),
        })
    return sonuc


def firma_mcod_getir(firma_adi: str) -> str | None:
    firma = str(firma_adi or "").strip()
    if not firma:
        return None
    with _db_baglan() as baglanti:
        if _tablo_var_mi(baglanti, "Musteriler"):
            kolonlar = _tablo_kolonlari(baglanti, "Musteriler")
            unvan_col = next((c for c in ("Unvan", "TicariUnvan", "MusteriAdi", "Adi") if c in kolonlar), "")
            kod_col = next((c for c in ("CariKod", "MKod", "MusteriKod") if c in kolonlar), "")
            if unvan_col and kod_col:
                row = baglanti.execute(
                    f'SELECT "{kod_col}" AS Kod FROM Musteriler '
                    f'WHERE LOWER(TRIM("{unvan_col}")) = LOWER(TRIM(?)) '
                    f"AND TRIM(COALESCE(\"{kod_col}\", '')) <> '' LIMIT 1",
                    (firma,),
                ).fetchone()
                if row and row["Kod"]:
                    return str(row["Kod"]).strip()

        if _tablo_var_mi(baglanti, "StokGirisOdemesi"):
            kolonlar = _tablo_kolonlari(baglanti, "StokGirisOdemesi")
            if "MKod" in kolonlar and "TicariUnvan" in kolonlar:
                row = baglanti.execute(
                    "SELECT MKod AS Kod FROM StokGirisOdemesi "
                    "WHERE LOWER(TRIM(TicariUnvan)) = LOWER(TRIM(?)) "
                    "AND TRIM(COALESCE(MKod, '')) <> '' LIMIT 1",
                    (firma,),
                ).fetchone()
                if row and row["Kod"]:
                    return str(row["Kod"]).strip()

        if _tablo_var_mi(baglanti, "KasaHareketleri"):
            kolonlar = _tablo_kolonlari(baglanti, "KasaHareketleri")
            kod_col = next((c for c in ("MKod", "CariKod", "MusteriKod", "FirmaKodu") if c in kolonlar), "")
            unvan_col = next((c for c in ("TicariUnvan", "Unvan", "MusteriAdi", "FirmaAdi") if c in kolonlar), "")
            if kod_col and unvan_col:
                row = baglanti.execute(
                    f'SELECT "{kod_col}" AS Kod FROM KasaHareketleri '
                    f'WHERE LOWER(TRIM("{unvan_col}")) = LOWER(TRIM(?)) '
                    f"AND TRIM(COALESCE(\"{kod_col}\", '')) <> '' LIMIT 1",
                    (firma,),
                ).fetchone()
                if row and row["Kod"]:
                    return str(row["Kod"]).strip()
    return None


def hareketleri_getir(
    arama: str = "",
    tarih_aktif: bool = False,
    baslangic: datetime.date | None = None,
    bitis: datetime.date | None = None,
    sadece_fatura: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    arama_temiz = str(arama or "").strip()
    filters = []
    params: list[Any] = []

    if arama_temiz:
        cf = arama_temiz.casefold()
        filters.append(
            "("
            "LOWER(TicariUnvan) LIKE ? "
            "OR LOWER(COALESCE(MKod, '')) LIKE ? "
            "OR LOWER(COALESCE(FaturaFis, '')) LIKE ? "
            "OR LOWER(COALESCE(IslemTarihi, '')) LIKE ? "
            "OR LOWER(COALESCE(Aciklama, '')) LIKE ?"
            ")"
        )
        params.extend([f"%{cf}%", f"%{cf}%", f"%{cf}%", f"%{cf}%", f"%{cf}%"])

    if tarih_aktif and baslangic and bitis:
        d1, d2 = (baslangic, bitis) if baslangic <= bitis else (bitis, baslangic)
        filters.append("date(IslemTarihi) BETWEEN date(?) AND date(?)")
        params.extend([d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")])

    if sadece_fatura:
        filters.append(
            "("
            "COALESCE(FaturaTutar, 0) > 0 "
            "OR LOWER(COALESCE(IslemTuru, '')) LIKE '%fatura%' "
            "OR LOWER(COALESCE(IslemTuru, '')) LIKE '%alış%' "
            "OR LOWER(COALESCE(IslemTuru, '')) LIKE '%alis%' "
            "OR LOWER(COALESCE(IslemTuru, '')) LIKE '%satış%' "
            "OR LOWER(COALESCE(IslemTuru, '')) LIKE '%satis%'"
            ")"
        )
        filters.append(
            "LOWER(COALESCE(IslemTuru, '')) NOT LIKE '%kasa%' "
            "AND LOWER(COALESCE(IslemTuru, '')) NOT LIKE '%tahsilat%' "
            "AND LOWER(COALESCE(IslemTuru, '')) NOT LIKE '%ödeme%' "
            "AND LOWER(COALESCE(IslemTuru, '')) NOT LIKE '%odeme%' "
            "AND LOWER(COALESCE(IslemTuru, '')) NOT LIKE '%çek%' "
            "AND LOWER(COALESCE(IslemTuru, '')) NOT LIKE '%cek%' "
            "AND LOWER(COALESCE(IslemTuru, '')) NOT LIKE '%nakit%'"
        )

    where_sql = " AND ".join(filters) if filters else "1=1"

    with _db_baglan() as baglanti:
        ham_kayitlar = _hareket_sorgusu(baglanti, where_sql, tuple(params))

    sirali = sorted(
        ham_kayitlar,
        key=lambda r: (
            str(r.get("MKod") or r.get("TicariUnvan") or "").strip().casefold(),
            tarih_objesi(r.get("IslemTarihi")) or datetime.date.min,
            abs(int(r.get("KayitID") or 0)),
        ),
    )

    firma_bakiyeleri: dict[str, float] = {}
    toplam_borc = 0.0
    toplam_alacak = 0.0
    satirlar = []

    for r in sirali:
        m_kod = str(r.get("MKod") or "").strip()
        unvan = str(r.get("TicariUnvan") or "").strip()
        firma_anahtari = (m_kod or unvan).casefold()
        fis_no = str(r.get("FaturaFis") or "").strip()
        islem_turu = str(r.get("IslemTuru") or "").strip()
        aciklama = str(r.get("Aciklama") or "").strip()
        fatura = float(virgul_kaldir(r.get("FaturaTutar")) or 0.0)
        odeme = float(virgul_kaldir(r.get("OdemeTutar")) or 0.0)
        kayit_id = int(r.get("KayitID") or 0)

        etki = satir_bakiye_adimi(m_kod, islem_turu.casefold(), fis_no.upper(), fatura, odeme, 0.0)
        if etki < 0:
            toplam_borc += abs(etki)
        elif etki > 0:
            toplam_alacak += abs(etki)

        yeni_bakiye = satir_bakiye_adimi(
            m_kod,
            islem_turu.casefold(),
            fis_no.upper(),
            fatura,
            odeme,
            firma_bakiyeleri.get(firma_anahtari, 0.0),
        )
        firma_bakiyeleri[firma_anahtari] = yeni_bakiye

        if yeni_bakiye > 0.005:
            ba_durum = "Alacak"
        elif yeni_bakiye < -0.005:
            ba_durum = "Borç"
        else:
            ba_durum = ""

        satirlar.append({
            "KayitID": kayit_id,
            "MKod": m_kod,
            "Ticari Unvan": unvan,
            "Fat/Fiş No": fis_no,
            "İşlem Tarihi": format_tarih_tr(r.get("IslemTarihi")),
            "İşlem Türü": islem_turu,
            "Fatura Tutarı": round(fatura, 2),
            "Ödeme Tutarı": round(odeme, 2),
            "Bakiye": round(abs(yeni_bakiye), 2),
            "B / A": ba_durum,
            "Açıklama": aciklama,
            "Vadesi": format_tarih_tr(r.get("VadeTarihi")),
            "_fatura_raw": fatura,
            "_odeme_raw": odeme,
            "_kaynak": str(r.get("KaynakEkran") or "").strip(),
        })

    ozet = {
        "toplam_borc": toplam_borc,
        "toplam_alacak": toplam_alacak,
        "net_bakiye": toplam_alacak - toplam_borc,
    }
    return satirlar, ozet


def cari_ekstre_verisi(
    firma: str,
    tarih_aktif: bool = False,
    baslangic: datetime.date | None = None,
    bitis: datetime.date | None = None,
    secim: str = "Hepsi",
) -> dict[str, Any]:
    firma_temiz = str(firma or "").strip()
    if not firma_temiz:
        raise ValueError("Önce bir cari firma seçmelisiniz.")

    mcod = firma_mcod_getir(firma_temiz)
    with _db_baglan() as baglanti:
        if mcod:
            kayitlar = _hareket_sorgusu(baglanti, "TRIM(MKod) = TRIM(?)", (mcod,))
        else:
            kayitlar = _hareket_sorgusu(baglanti, "LOWER(TRIM(TicariUnvan)) = LOWER(TRIM(?))", (firma_temiz,))

    kayitlar = sorted(
        kayitlar,
        key=lambda r: (
            tarih_objesi(r.get("IslemTarihi")) or datetime.date.min,
            abs(int(r.get("KayitID") or 0)),
        ),
    )

    d1, d2 = (None, None)
    if tarih_aktif and baslangic and bitis:
        d1, d2 = (baslangic, bitis) if baslangic <= bitis else (bitis, baslangic)

    devreden = 0.0
    donem_kayitlari = []
    for kayit in kayitlar:
        islem_tarihi = tarih_objesi(kayit.get("IslemTarihi"))
        if d1 and islem_tarihi and islem_tarihi < d1:
            devreden = satir_bakiye_adimi(
                kayit.get("MKod"),
                str(kayit.get("IslemTuru") or "").casefold(),
                str(kayit.get("FaturaFis") or "").strip().upper(),
                kayit.get("FaturaTutar"),
                kayit.get("OdemeTutar"),
                devreden,
            )
            continue
        if d2 and islem_tarihi and islem_tarihi > d2:
            continue
        if d1 and islem_tarihi is None:
            continue
        donem_kayitlari.append(kayit)

    bakiye = devreden
    donem_borc = 0.0
    donem_alacak = 0.0
    satirlar = []

    for kayit in donem_kayitlari:
        onceki_bakiye = bakiye
        tur_cf = str(kayit.get("IslemTuru") or "").casefold()
        fis_cf = str(kayit.get("FaturaFis") or "").strip().upper()
        fatura_tutar = float(virgul_kaldir(kayit.get("FaturaTutar")) or 0.0)
        odeme_tutar = float(virgul_kaldir(kayit.get("OdemeTutar")) or 0.0)

        bakiye = satir_bakiye_adimi(
            kayit.get("MKod"), tur_cf, fis_cf, fatura_tutar, odeme_tutar, bakiye
        )
        hareket_farki = bakiye - onceki_bakiye
        borc = max(-hareket_farki, 0.0)
        alacak = max(hareket_farki, 0.0)

        odeme_hareketi_mi = odeme_tutar > 0.005
        fatura_giris_mi = fatura_tutar > 0.005 and any(k in tur_cf for k in ("alış", "alis", "giriş", "giris"))
        fatura_cikis_mi = fatura_tutar > 0.005 and any(k in tur_cf for k in ("satış", "satis", "çıkış", "cikis"))

        if secim == "Ödeme" and not odeme_hareketi_mi:
            continue
        if secim == "FaturaGiris" and not fatura_giris_mi:
            continue
        if secim == "FaturaCikis" and not fatura_cikis_mi:
            continue

        donem_borc += borc
        donem_alacak += alacak
        satirlar.append({
            "İşlem Tarihi": format_tarih_tr(kayit.get("IslemTarihi")),
            "Fatura / Fiş": str(kayit.get("FaturaFis") or ""),
            "İşlem Türü": str(kayit.get("IslemTuru") or ""),
            "Borç": round(borc, 2),
            "Alacak": round(alacak, 2),
            "Bakiye": round(abs(bakiye), 2),
            "B/A": "A" if bakiye > 0.005 else ("B" if bakiye < -0.005 else "-"),
            "Açıklama": str(kayit.get("Aciklama") or ""),
            "Vade": format_tarih_tr(kayit.get("VadeTarihi")),
        })

    return {
        "firma": firma_temiz,
        "mcod": mcod or "",
        "baslangic": d1,
        "bitis": d2,
        "devreden": devreden,
        "donem_borc": donem_borc,
        "donem_alacak": donem_alacak,
        "kapanis": bakiye,
        "satirlar": satirlar,
    }


def ekstre_csv_olustur(ekstre: dict[str, Any]) -> bytes:
    import csv

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Firma", ekstre["firma"], "Cari Kodu", ekstre["mcod"]])
    donem = (
        f"{ekstre['baslangic']:%d.%m.%Y} - {ekstre['bitis']:%d.%m.%Y}"
        if ekstre["baslangic"] and ekstre["bitis"]
        else "Tüm dönem"
    )
    writer.writerow(["Dönem", donem])
    writer.writerow([
        "Devreden Bakiye", format_tr(ekstre["devreden"]),
        "Dönem Borcu", format_tr(ekstre["donem_borc"]),
        "Dönem Alacağı", format_tr(ekstre["donem_alacak"]),
        "Kapanış Bakiyesi", format_tr(ekstre["kapanis"]),
    ])
    writer.writerow([])
    kolonlar = [
        "İşlem Tarihi", "Fatura / Fiş", "İşlem Türü",
        "Borç", "Alacak", "Bakiye", "B/A", "Açıklama", "Vade",
    ]
    writer.writerow(kolonlar)
    for s in ekstre["satirlar"]:
        writer.writerow([
            format_tr(s.get(c, 0.0)) if c in ("Borç", "Alacak", "Bakiye") else s.get(c, "")
            for c in kolonlar
        ])
    return buf.getvalue().encode("utf-8-sig")


def vade_takibi_getir(durum_filtresi: str = "Tumu") -> list[dict[str, Any]]:
    bugun = datetime.date.today()
    sonuc = []
    with _db_baglan() as baglanti:
        id_col = _odeme_id_kolonu(baglanti)
        kayitlar = baglanti.execute(
            f"""
            SELECT {id_col} AS KayitID, MKod, TicariUnvan, FaturaFis, IslemTarihi,
                   IslemTuru, FaturaTutar, OdemeTutar, Aciklama, VadeTarihi
            FROM StokGirisOdemesi
            WHERE VadeTarihi IS NOT NULL AND TRIM(VadeTarihi) <> ''
            ORDER BY date(VadeTarihi) ASC
            """
        ).fetchall()

    for row in kayitlar:
        fatura_tutar = virgul_kaldir(row["FaturaTutar"])
        odeme_tutar = virgul_kaldir(row["OdemeTutar"])
        kalan_tutar = fatura_tutar - odeme_tutar
        if kalan_tutar <= 0.005:
            continue

        vade_dt = tarih_objesi(row["VadeTarihi"])
        if not vade_dt:
            continue

        gecen_gun = (bugun - vade_dt).days
        if gecen_gun > 0:
            durum = "Vadesi Geçmiş"
        elif 0 <= gecen_gun <= 5:
            durum = "Vadesi Yaklaşıyor"
        else:
            durum = "Vadesi Var"

        if durum_filtresi == "Gecikenler" and gecen_gun <= 0:
            continue
        if durum_filtresi == "Yakinlasanlar" and not (0 <= gecen_gun <= 5):
            continue

        sonuc.append({
            "Ticari Unvan": str(row["TicariUnvan"] or ""),
            "Fat/Fiş No": str(row["FaturaFis"] or ""),
            "Vade Tarihi": vade_dt.strftime("%d.%m.%Y"),
            "Kalan Tutar": round(kalan_tutar, 2),
            "Ödenen Tutar": round(odeme_tutar, 2),
            "Gecikme (Gün)": f"{gecen_gun} Gün" if gecen_gun > 0 else "---",
            "Durum": durum,
            "Açıklama": str(row["Aciklama"] or ""),
            "_kalan_raw": kalan_tutar,
        })
    return sonuc


def odeme_kaydi_guncelle(kayit_id: int, yeni_tutar_metni: str) -> None:
    if int(kayit_id) <= 0:
        raise ValueError("Kasa veya fatura kayıtları bu ekrandan doğrudan tutar olarak güncellenemez.")
    tutar = virgul_kaldir(yeni_tutar_metni)
    if tutar <= 0:
        raise ValueError("Ödeme veya tahsilat tutarı sıfırdan büyük olmalıdır.")

    with _db_baglan() as baglanti:
        id_col = _odeme_id_kolonu(baglanti)
        baglanti.execute(
            f"UPDATE StokGirisOdemesi SET FaturaTutar = 0, OdemeTutar = ? WHERE {id_col} = ?",
            (tutar, int(kayit_id)),
        )


def odeme_kaydi_sil(kayit_id: int) -> None:
    if int(kayit_id) <= 0:
        raise ValueError("Kasa veya fatura kayıtları bu ekrandan silinemez.")
    with _db_baglan() as baglanti:
        id_col = _odeme_id_kolonu(baglanti)
        baglanti.execute(f"DELETE FROM StokGirisOdemesi WHERE {id_col} = ?", (int(kayit_id),))


def cari_raporlarim_bileseni():
    st.subheader("Cari Raporlar & Ekstre")

    # Widget'lar oluşturulmadan önce tablodan seçilen cariyi uygula
    if st.session_state.get("cr_bekleyen_cari") is not None:
        bekleyen_cari = str(st.session_state.pop("cr_bekleyen_cari") or "").strip()
        st.session_state["cr_arama_input"] = bekleyen_cari
        st.session_state["cr_aktif_cari"] = bekleyen_cari

    if "cr_arama_input" not in st.session_state:
        st.session_state["cr_arama_input"] = ""
    if "cr_aktif_cari" not in st.session_state:
        st.session_state["cr_aktif_cari"] = ""
    if "cr_son_tablo_tiklanan_id" not in st.session_state:
        st.session_state["cr_son_tablo_tiklanan_id"] = None

    cariler = hareketli_carileri_getir()
    cari_secenekleri = [""] + [f"{c['unvan']} ({c['mkod']})" if c["mkod"] else c["unvan"] for c in cariler]
    cari_eslesme = {
        (f"{c['unvan']} ({c['mkod']})" if c["mkod"] else c["unvan"]): c["unvan"]
        for c in cariler
    }

    secilen_cari_etiket = st.selectbox(
        "Hareketli Cari Seç (İsteğe Bağlı)",
        options=cari_secenekleri,
        index=0,
        key="cr_cari_sec",
    )
    if secilen_cari_etiket:
        secilen_unvan = cari_eslesme.get(secilen_cari_etiket, "")
        if secilen_unvan and st.session_state.get("cr_son_secili_liste") != secilen_unvan:
            st.session_state["cr_son_secili_liste"] = secilen_unvan
            st.session_state["cr_bekleyen_cari"] = secilen_unvan
            st.rerun()

    arama_metni = st.text_input(
        "Ünvan / Fiş No / Açıklama Ara",
        placeholder="Cari ünvan veya fiş no yazın...",
        key="cr_arama_input",
    )

    c1, c2, c3 = st.columns([1.2, 1, 1])
    with c1:
        tarih_aktif = st.checkbox("Tarih Aralığı Filtrele", value=False, key="cr_tarih_aktif")
    with c2:
        bas_tarih = st.date_input(
            "Başlangıç",
            value=datetime.date.today().replace(day=1),
            format="DD.MM.YYYY",
            disabled=not tarih_aktif,
            key="cr_bas_tarih",
        )
    with c3:
        bit_tarih = st.date_input(
            "Bitiş",
            value=datetime.date.today(),
            format="DD.MM.YYYY",
            disabled=not tarih_aktif,
            key="cr_bit_tarih",
        )

    f1, f2, f3 = st.columns(3)
    with f1:
        sadece_fatura = st.checkbox("Sadece Faturalar", value=False, key="cr_sadece_fatura")
    with f2:
        tumunu_getir = st.button("Tüm Hareketleri Getir", width="stretch", key="cr_tumunu_getir_btn")
    with f3:
        vade_modu = st.checkbox("Vade Takibi Görünümü", value=False, key="cr_vade_modu")

    if tumunu_getir:
        st.session_state["cr_aktif_cari"] = ""
        st.session_state["cr_son_tablo_tiklanan_id"] = None

    st.markdown(
        """
        <style>
        [data-testid="stDataFrame"] [data-testid="glideDataEditor"] {
            font-variant-numeric: tabular-nums;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if vade_modu:
        vade_filtre = st.radio(
            "Vade Durumu",
            options=["Tumu", "Gecikenler", "Yakinlasanlar"],
            format_func=lambda x: {"Tumu": "Tümü", "Gecikenler": "Vadesi Geçmiş", "Yakinlasanlar": "Vadesi Yaklaşan (0-5 Gün)"}[x],
            horizontal=True,
            key="cr_vade_filtre",
        )
        vade_satirlari = vade_takibi_getir(vade_filtre)
        kalan_toplam = sum(x["_kalan_raw"] for x in vade_satirlari)
        st.metric("Ödenmemiş Vade Toplamı", f"{format_tr(kalan_toplam)} ₺")
        if vade_satirlari:
            st.dataframe(
                [{k: v for k, v in s.items() if not k.startswith("_")} for s in vade_satirlari],
                width="stretch",
                hide_index=True,
                key="cr_vade_tablo",
                column_config={
                    "Kalan Tutar": st.column_config.NumberColumn("Kalan Tutar", format="%.2f ₺"),
                    "Ödenen Tutar": st.column_config.NumberColumn("Ödenen Tutar", format="%.2f ₺"),
                },
            )
        else:
            st.info("Seçili kriterde vadesi yaklaşan veya geçmiş kayıt bulunmuyor.")
        return

    aktif_arama = "" if tumunu_getir else arama_metni
    satirlar, ozet = hareketleri_getir(
        arama=aktif_arama,
        tarih_aktif=tarih_aktif,
        baslangic=bas_tarih,
        bitis=bit_tarih,
        sadece_fatura=sadece_fatura,
    )

    m1, m2, m3 = st.columns(3)
    m1.metric("Toplam Borç", f"{format_tr(ozet['toplam_borc'])} ₺")
    m2.metric("Toplam Alacak", f"{format_tr(ozet['toplam_alacak'])} ₺")
    net_bakiye = ozet["net_bakiye"]
    durum_etiketi = "Alacaklı" if net_bakiye > 0.005 else ("Borçlu" if net_bakiye < -0.005 else "Dengede")
    m3.metric(f"Net Bakiye ({durum_etiketi})", f"{format_tr(abs(net_bakiye))} ₺")

    if satirlar:
        gorunum = [
            {k: v for k, v in s.items() if not k.startswith("_")}
            for s in satirlar
        ]
        tablo_olay = st.dataframe(
            gorunum,
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="cr_hareket_tablo",
            column_config={
                "Fatura Tutarı": st.column_config.NumberColumn("Fatura Tutarı", format="%.2f ₺"),
                "Ödeme Tutarı": st.column_config.NumberColumn("Ödeme Tutarı", format="%.2f ₺"),
                "Bakiye": st.column_config.NumberColumn("Bakiye", format="%.2f ₺"),
            },
        )

        secili_satirlar = []
        if hasattr(tablo_olay, "selection") and getattr(tablo_olay.selection, "rows", None):
            secili_satirlar = list(tablo_olay.selection.rows)
        elif isinstance(tablo_olay, dict):
            secili_satirlar = list(tablo_olay.get("selection", {}).get("rows", []))

        if secili_satirlar:
            satir_no = int(secili_satirlar[0])
            if 0 <= satir_no < len(satirlar):
                secilen_kayit = satirlar[satir_no]
                kayit_anahtari = f"{secilen_kayit.get('KayitID')}_{secilen_kayit.get('Fat/Fiş No')}"
                if st.session_state.get("cr_son_tablo_tiklanan_id") != kayit_anahtari:
                    secilen_unvan = str(secilen_kayit.get("Ticari Unvan") or "").strip()
                    st.session_state["cr_son_tablo_tiklanan_id"] = kayit_anahtari
                    if secilen_unvan:
                        st.session_state["cr_bekleyen_cari"] = secilen_unvan
                    st.rerun()
        else:
            st.session_state["cr_son_tablo_tiklanan_id"] = None
    else:
        st.info("Gösterilecek cari hareket bulunamadı. Cari seçebilir, arama yapabilir veya 'Tüm Hareketleri Getir' butonuna basabilirsin.")

    # Seçili veya aranan cari için ekstre panelini açık getir
    ekstre_firmasi = str(
        st.session_state.get("cr_aktif_cari") or arama_metni or ""
    ).strip()
    if ekstre_firmasi:
        with st.expander(f"Seçili Cari Ekstre & CSV İndir — {ekstre_firmasi}", expanded=True):
            ekstre_tur = st.selectbox(
                "Ekstre Hareket Türü",
                options=["Hepsi", "Ödeme", "FaturaGiris", "FaturaCikis"],
                format_func=lambda x: {
                    "Hepsi": "Tüm Hareketler",
                    "Ödeme": "Ödemeler / Tahsilatlar",
                    "FaturaGiris": "Alış / Giriş Faturaları",
                    "FaturaCikis": "Satış / Çıkış Faturaları",
                }[x],
                key="cr_ekstre_tur",
            )
            ekstre = cari_ekstre_verisi(
                firma=ekstre_firmasi,
                tarih_aktif=tarih_aktif,
                baslangic=bas_tarih,
                bitis=bit_tarih,
                secim=ekstre_tur,
            )
            e1, e2, e3, e4 = st.columns(4)
            e1.metric("Devreden", f"{format_tr(ekstre['devreden'])} ₺")
            e2.metric("Dönem Borç", f"{format_tr(ekstre['donem_borc'])} ₺")
            e3.metric("Dönem Alacak", f"{format_tr(ekstre['donem_alacak'])} ₺")
            e4.metric("Kapanış", f"{format_tr(ekstre['kapanis'])} ₺")

            if ekstre["satirlar"]:
                st.dataframe(
                    ekstre["satirlar"],
                    width="stretch",
                    hide_index=True,
                    key="cr_ekstre_tablo",
                    column_config={
                        "Borç": st.column_config.NumberColumn("Borç", format="%.2f ₺"),
                        "Alacak": st.column_config.NumberColumn("Alacak", format="%.2f ₺"),
                        "Bakiye": st.column_config.NumberColumn("Bakiye", format="%.2f ₺"),
                    },
                )
                st.download_button(
                    "Ekstreyi CSV İndir",
                    data=ekstre_csv_olustur(ekstre),
                    file_name=f"Cari_Ekstre_{datetime.date.today():%Y%m%d}.csv",
                    mime="text/csv",
                    width="stretch",
                    key="cr_csv_indir_btn",
                )
            else:
                st.info("Seçili cari ve kriterler için ekstre satırı bulunamadı.")

    odeme_kayitlari = [
        s for s in satirlar
        if s["KayitID"] > 0 and s["_odeme_raw"] > 0 and s["_fatura_raw"] <= 0
    ]
    if odeme_kayitlari:
        with st.expander("Ödeme / Tahsilat Kaydı Düzenle veya Sil"):
            kayit_map = {
                f"#{k['KayitID']} • {k['İşlem Tarihi']} • {k['Ticari Unvan']} • {format_tr(k['Ödeme Tutarı'])} ₺": k
                for k in odeme_kayitlari
            }
            secili_etiket = st.selectbox("Ödeme / Tahsilat Kaydı Seçin", options=list(kayit_map.keys()), key="cr_duzenle_sec")
            secili_kayit = kayit_map[secili_etiket]
            yeni_tutar = st.text_input("Yeni Ödeme / Tahsilat Tutarı", value=format_tr(secili_kayit["Ödeme Tutarı"]), key="cr_yeni_tutar")
            b1, b2 = st.columns(2)
            with b1:
                if st.button("Tutarı Güncelle", width="stretch", key="cr_tutar_guncelle_btn"):
                    try:
                        odeme_kaydi_guncelle(secili_kayit["KayitID"], yeni_tutar)
                        st.success("Ödeme / tahsilat kaydı güncellendi.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
            with b2:
                if st.button("Ödeme / Tahsilat Kaydını Sil", width="stretch", key="cr_kayit_sil_btn"):
                    try:
                        odeme_kaydi_sil(secili_kayit["KayitID"])
                        st.success("Ödeme / tahsilat kaydı silindi.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


def main():
    st.set_page_config(
        page_title="Cari Raporlar & Ekstre",
        page_icon="📒",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    cari_raporlarim_bileseni()


if __name__ == "__main__":
    main()