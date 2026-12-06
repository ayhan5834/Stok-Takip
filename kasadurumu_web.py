# -*- coding: utf-8 -*-
"""
Kasa.py (Kasa Durumu ve Nakit Akışı) mantığını temel alan Streamlit uyumlu modül.
KasaHareketleri, Giderler, StokGirisOdemesi, FaturaBaslik ve Musteriler tablolarıyla çalışır.
"""

from __future__ import annotations

import csv
import html
import io
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "Veritabani.db"

ZERO = Decimal("0")
CENT = Decimal("0.01")

TABLO_KOLONLARI = (
    "Tarih",
    "Fatura / Fiş",
    "Kaynak / Modül",
    "İşlem Türü",
    "Açıklama / Cari",
    "Giren Nakit (₺)",
    "Çıkan Nakit (₺)",
)

SAYISAL_KOLONLAR = {
    "Giren Nakit (₺)",
    "Çıkan Nakit (₺)",
}


def D(value: Any) -> Decimal:
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def yuvarla(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def para_formatla(value: Any) -> str:
    try:
        amount = yuvarla(D(value))
    except (InvalidOperation, ValueError, TypeError):
        amount = ZERO
    text = f"{amount:,.2f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def sayiya_cevir(value: Any) -> Decimal:
    text = (
        str(value or "")
        .strip()
        .replace("₺", "")
        .replace("TL", "")
        .replace(" ", "")
    )
    if not text:
        return ZERO
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    elif "." in text:
        left, right = text.split(".", 1)
        if len(right) == 3 and len(left.lstrip("+-")) <= 3:
            text = left + right
    try:
        res = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Geçersiz tutar: {value}") from exc
    if not res.is_finite():
        raise ValueError(f"Geçersiz tutar: {value}")
    return res


def tarih_tr(tarih_iso: str | None) -> str:
    s = str(tarih_iso or "").strip()[:10]
    if not s:
        return "-"
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return s


def _kasa_semasi(conn: sqlite3.Connection) -> dict[str, str]:
    cols = {
        c[1] for c in conn.execute('PRAGMA table_info("KasaHareketleri")').fetchall()
    }
    return {
        "id": "Id" if "Id" in cols else ("KasaID" if "KasaID" in cols else "rowid"),
        "yon": "HareketTipi" if "HareketTipi" in cols else ("IslemYonu" if "IslemYonu" in cols else "HareketTipi"),
        "kaynak": "Kaynak" if "Kaynak" in cols else "",
        "ref": "ReferansNo" if "ReferansNo" in cols else "",
        "aciklama": "Aciklama" if "Aciklama" in cols else "",
        "tutar": "Tutar" if "Tutar" in cols else "0",
        "tarih": "Tarih" if "Tarih" in cols else "",
    }


def _yon_giris_mi(yon_degeri: Any) -> bool:
    metin = str(yon_degeri or "").strip().casefold()
    return (
        metin in {"giris", "giriş", "tahsilat", "gelir", "alacak", "satış", "satis"}
        or "giriş" in metin
        or "giris" in metin
    )


def _yon_cikis_mi(yon_degeri: Any) -> bool:
    metin = str(yon_degeri or "").strip().casefold()
    return (
        metin in {"cikis", "çıkış", "odeme", "ödeme", "gider", "borc", "borç", "alış", "alis"}
        or "çıkış" in metin
        or "cikis" in metin
    )


def _nakit_islem_mi(tur_metni: str, aciklama_metni: str) -> bool:
    """
    Gerçek muhasebe kuralına göre çek, senet, banka havale/EFT, kredi kartı ve
    vadeli işlemleri kasaya dahil etmez; yalnızca nakit işlemleri kasaya yansıtır.
    """
    birlesik = f"{tur_metni} {aciklama_metni}".strip().casefold()
    nakit_disi_anahtarlar = (
        "çek",
        "cek",
        "senet",
        "havale",
        "eft",
        "banka",
        "kredi kartı",
        "kredi karti",
        "pos",
        "vadeli",
        "virman",
    )
    if any(kelime in birlesik for kelime in nakit_disi_anahtarlar):
        return False
    return True


@contextmanager
def db_connect():
    if not os.path.isfile(DB_FILE):
        raise FileNotFoundError(f"Veritabanı bulunamadı:\n{DB_FILE}")

    conn = sqlite3.connect(str(DB_FILE), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS KasaHareketleri (
                Id INTEGER PRIMARY KEY AUTOINCREMENT,
                Tarih TEXT NOT NULL,
                HareketTipi TEXT NOT NULL,
                Kaynak TEXT DEFAULT 'Manuel',
                ReferansNo TEXT DEFAULT '',
                Tutar REAL NOT NULL DEFAULT 0.0,
                Aciklama TEXT DEFAULT ''
            )"""
        )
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
    return {
        c[1] for c in conn.execute(f'PRAGMA table_info("{tablo_adi}")').fetchall()
    }


def _yeni_referans_no_uret(conn: sqlite3.Connection, ks: dict[str, str], tarih_iso: str) -> str:
    yil = tarih_iso[:4] if len(tarih_iso) >= 4 and tarih_iso[:4].isdigit() else str(date.today().year)
    oneki = f"KSA-{yil}-"
    mevcut_numaralar: list[int] = []

    if ks.get("ref"):
        rows = conn.execute(
            f'SELECT "{ks["ref"]}" AS RefNo FROM KasaHareketleri WHERE "{ks["ref"]}" IS NOT NULL'
        ).fetchall()
        for r in rows:
            metin = str(r["RefNo"] or "").strip()
            match = re.match(rf"^KSA-{re.escape(yil)}-(\d+)$", metin, flags=re.IGNORECASE)
            if match:
                mevcut_numaralar.append(int(match.group(1)))

    siradaki = (max(mevcut_numaralar) + 1) if mevcut_numaralar else 1
    while True:
        aday = f"{oneki}{siradaki:04d}"
        if not ks.get("ref"):
            return aday
        var_mi = conn.execute(
            f'SELECT 1 FROM KasaHareketleri WHERE "{ks["ref"]}" = ? LIMIT 1',
            (aday,),
        ).fetchone()
        if var_mi is None:
            return aday
        siradaki += 1


def musterileri_getir() -> list[str]:
    try:
        with db_connect() as conn:
            if not _tablo_var_mi(conn, "Musteriler"):
                return []
            cols = _tablo_kolonlari(conn, "Musteriler")
            unvan_col = next(
                (c for c in ("Unvan", "TicariUnvan", "MusteriAdi", "Adi") if c in cols),
                None,
            )
            if not unvan_col:
                return []
            rows = conn.execute(
                f"""SELECT DISTINCT TRIM(CAST("{unvan_col}" AS TEXT)) AS Unvan
                    FROM Musteriler
                    WHERE TRIM(COALESCE(CAST("{unvan_col}" AS TEXT), '')) != ''
                    ORDER BY Unvan COLLATE NOCASE"""
            ).fetchall()
            return [str(r["Unvan"]) for r in rows if r["Unvan"]]
    except Exception:
        return []


def _tum_hareketleri_topla(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    hareketler: list[dict[str, Any]] = []

    # 1. KasaHareketleri
    ks = _kasa_semasi(conn)
    kaynak_expr = f'"{ks["kaynak"]}"' if ks["kaynak"] else "'Manuel'"
    ref_expr = f'"{ks["ref"]}"' if ks["ref"] else "''"
    aciklama_expr = f'"{ks["aciklama"]}"' if ks["aciklama"] else "''"

    rows_kasa = conn.execute(
        f"""SELECT "{ks['id']}" AS KayitId,
                   "{ks['tarih']}" AS Tarih,
                   "{ks['yon']}" AS Yon,
                   {kaynak_expr} AS Kaynak,
                   {ref_expr} AS ReferansNo,
                   {aciklama_expr} AS Aciklama,
                   "{ks['tutar']}" AS Tutar
            FROM KasaHareketleri"""
    ).fetchall()
    for r in rows_kasa:
        kaynak_metni = str(r["Kaynak"] or "").strip()
        ref_no = str(r["ReferansNo"] or "").strip()
        aciklama_metni = str(r["Aciklama"] or "").strip()
        yon_str = str(r["Yon"] or "").strip()

        if not _nakit_islem_mi(f"{kaynak_metni} {yon_str}", f"{ref_no} {aciklama_metni}"):
            continue

        tutar = D(r["Tutar"])
        yon_val = r["Yon"]
        if _yon_giris_mi(yon_val):
            giris, cikis = tutar, ZERO
        elif _yon_cikis_mi(yon_val):
            giris, cikis = ZERO, tutar
        else:
            giris, cikis = (tutar, ZERO) if tutar >= ZERO else (ZERO, abs(tutar))

        manuel_mi = not kaynak_metni or kaynak_metni.casefold() == "manuel"

        hareketler.append({
            "tarih": str(r["Tarih"] or "")[:10],
            "fis_no": ref_no or "-",
            "kaynak": "Manuel Kasa" if manuel_mi else kaynak_metni,
            "tur": yon_str or ("Kasa Giriş" if giris > ZERO else "Kasa Çıkış"),
            "aciklama": aciklama_metni or "-",
            "giren": giris,
            "cikis": cikis,
            "kasa_id": int(r["KayitId"]) if (manuel_mi and r["KayitId"] is not None) else None,
        })

    # 2. Nakit İşletme Giderleri
    if _tablo_var_mi(conn, "Giderler"):
        g_cols = _tablo_kolonlari(conn, "Giderler")
        odeme_sekli_expr = (
            'COALESCE("OdemeSekli", COALESCE("OdemeTuru", \'\'))'
            if {"OdemeSekli", "OdemeTuru"}.intersection(g_cols)
            else "''"
        )
        rows_gider = conn.execute(
            f"""SELECT Tarih, GiderTuru, Aciklama, Tutar, {odeme_sekli_expr} AS OdemeSekli
                FROM Giderler"""
        ).fetchall()
        for r in rows_gider:
            gider_turu = str(r["GiderTuru"] or "").strip()
            aciklama_parca = str(r["Aciklama"] or "").strip()
            odeme_sekli = str(r["OdemeSekli"] or "").strip()
            aciklama = f"{gider_turu} - {aciklama_parca}".strip(" -")

            if not _nakit_islem_mi(f"{gider_turu} {odeme_sekli}", aciklama):
                continue

            hareketler.append({
                "tarih": str(r["Tarih"] or "")[:10],
                "fis_no": "-",
                "kaynak": "Giderler",
                "tur": "Nakit Gider",
                "aciklama": aciklama or "Nakit Gider Ödemesi",
                "giren": ZERO,
                "cikis": D(r["Tutar"]),
                "kasa_id": None,
            })

    # 3. StokGirisOdemesi (Yalnızca Nakit Tahsilat ve Nakit Ödemeler)
    if _tablo_var_mi(conn, "StokGirisOdemesi"):
        cols = _tablo_kolonlari(conn, "StokGirisOdemesi")
        if {"IslemTarihi", "IslemTuru"}.issubset(cols):
            unvan_col = "TicariUnvan" if "TicariUnvan" in cols else "''"
            fis_col = "FaturaFis" if "FaturaFis" in cols else "''"
            aciklama_col = "Aciklama" if "Aciklama" in cols else "''"
            fatura_col = "FaturaTutar" if "FaturaTutar" in cols else "0"
            odeme_col = "OdemeTutar" if "OdemeTutar" in cols else "0"

            sorgu_odeme = f"""
                SELECT
                    IslemTarihi,
                    {unvan_col} AS Unvan,
                    {fis_col} AS FisNo,
                    IslemTuru,
                    {aciklama_col} AS Aciklama,
                    COALESCE({fatura_col}, 0) AS FaturaTutar,
                    COALESCE({odeme_col}, 0) AS OdemeTutar
                FROM "StokGirisOdemesi"
            """
            for r in conn.execute(sorgu_odeme).fetchall():
                tur_metni = str(r["IslemTuru"] or "").strip()
                tur_cf = tur_metni.casefold()
                fis_no = str(r["FisNo"] or "").strip()
                fis_cf = fis_no.casefold()
                aciklama_raw = str(r["Aciklama"] or "").strip()
                aciklama_cf = aciklama_raw.casefold()

                if "fatura" in tur_cf or "faturasız" in tur_cf or "faturasiz" in tur_cf:
                    continue

                if not _nakit_islem_mi(tur_metni, f"{fis_no} {aciklama_raw}"):
                    continue

                tahsilat_mi = (
                    fis_cf.startswith("ths-")
                    or "tahsilat" in tur_cf
                    or "tahsilat" in aciklama_cf
                )
                odeme_mi = (
                    fis_cf.startswith("odm-")
                    or "ödeme" in tur_cf
                    or "odeme" in tur_cf
                    or "ödeme" in aciklama_cf
                    or "odeme" in aciklama_cf
                )

                if not tahsilat_mi and not odeme_mi:
                    continue

                o_tutar = D(r["OdemeTutar"])
                f_tutar = D(r["FaturaTutar"])
                tutar = o_tutar if o_tutar > ZERO else f_tutar
                if tutar <= ZERO:
                    continue

                parcalar = [
                    str(r["Unvan"] or "").strip(),
                    aciklama_raw,
                ]
                aciklama_metni = " | ".join(p for p in parcalar if p)

                if tahsilat_mi:
                    hareketler.append({
                        "tarih": str(r["IslemTarihi"] or "")[:10],
                        "fis_no": fis_no or "-",
                        "kaynak": "Tahsilat Modülü",
                        "tur": "Nakit Tahsilat",
                        "aciklama": aciklama_metni or "Müşteri Nakit Tahsilatı",
                        "giren": tutar,
                        "cikis": ZERO,
                        "kasa_id": None,
                    })
                else:
                    hareketler.append({
                        "tarih": str(r["IslemTarihi"] or "")[:10],
                        "fis_no": fis_no or "-",
                        "kaynak": "Ödeme Modülü",
                        "tur": "Nakit Ödeme",
                        "aciklama": aciklama_metni or "Tedarikçi Nakit Ödemesi",
                        "giren": ZERO,
                        "cikis": tutar,
                        "kasa_id": None,
                    })

    # 4. Peşin Nakit Faturalar
    if _tablo_var_mi(conn, "FaturaBaslik"):
        odeme_fisleri: set[str] = set()
        if _tablo_var_mi(conn, "StokGirisOdemesi"):
            o_cols = _tablo_kolonlari(conn, "StokGirisOdemesi")
            if "FaturaFis" in o_cols:
                for row_f in conn.execute(
                    'SELECT DISTINCT LOWER(TRIM(CAST("FaturaFis" AS TEXT))) AS Fis FROM StokGirisOdemesi'
                ).fetchall():
                    if row_f["Fis"]:
                        odeme_fisleri.add(row_f["Fis"])

        cols = _tablo_kolonlari(conn, "FaturaBaslik")
        odeme_col = next(
            (c for c in ("OdemeSekli", "OdemeTuru", "OdemeTipi") if c in cols),
            None,
        )
        toplam_col = next(
            (c for c in ("GenelToplam", "ToplamTutar", "Toplam") if c in cols),
            None,
        )
        tarih_col = next(
            (c for c in ("Tarih", "IslemTarihi", "FaturaTarihi") if c in cols),
            None,
        )
        fis_col = next(
            (c for c in ("FaturaNo", "FaturaFisNo", "FisNo") if c in cols),
            None,
        )
        tur_col = next(
            (c for c in ("FaturaTipi", "IslemTuru", "Tur") if c in cols),
            None,
        )
        fb_cari_col = next(
            (c for c in ("MKod", "CariID", "CariId", "MusteriId") if c in cols),
            None,
        )
        fb_unvan_col = "TicariUnvan" if "TicariUnvan" in cols else None

        if odeme_col and toplam_col and tarih_col:
            join_sql = ""
            unvan_expr = f'f."{fb_unvan_col}"' if fb_unvan_col else "''"
            if fb_cari_col and _tablo_var_mi(conn, "Musteriler"):
                m_cols = _tablo_kolonlari(conn, "Musteriler")
                if fb_cari_col == "MKod" and "CariKod" in m_cols and "Unvan" in m_cols:
                    join_sql = 'LEFT JOIN Musteriler m ON m."CariKod" = f."MKod"'
                    unvan_expr = (
                        f'COALESCE(NULLIF(f."{fb_unvan_col}", \'\'), m."Unvan", \'\')'
                        if fb_unvan_col
                        else 'COALESCE(m."Unvan", \'\')'
                    )
                else:
                    m_id_col = "CariID" if "CariID" in m_cols else ("Id" if "Id" in m_cols else "")
                    m_unvan_col = "Unvan" if "Unvan" in m_cols else ("TicariUnvan" if "TicariUnvan" in m_cols else "")
                    if m_id_col and m_unvan_col:
                        join_sql = f'LEFT JOIN Musteriler m ON m."{m_id_col}" = f."{fb_cari_col}"'
                        unvan_expr = f'COALESCE(m."{m_unvan_col}", \'\')'

            fis_expr = f'f."{fis_col}"' if fis_col else "''"
            tur_expr = f'f."{tur_col}"' if tur_col else "''"

            rows_fat = conn.execute(
                f"""SELECT f."{tarih_col}" AS IslemTarihi,
                           {fis_expr} AS FaturaFisNo,
                           {tur_expr} AS IslemTuru,
                           f."{odeme_col}" AS Odeme,
                           f."{toplam_col}" AS Toplam,
                           {unvan_expr} AS Unvan
                    FROM FaturaBaslik f
                    {join_sql}"""
            ).fetchall()
            for r in rows_fat:
                fis_no_raw = str(r["FaturaFisNo"] or "").strip()
                fis_no_cf = fis_no_raw.casefold()
                if fis_no_cf and fis_no_cf in odeme_fisleri:
                    continue

                odeme = str(r["Odeme"] or "").casefold()
                if "peşin" in odeme or "pesin" in odeme or "nakit" in odeme:
                    tur = str(r["IslemTuru"] or "")
                    tur_cf = tur.casefold()
                    tutar = D(r["Toplam"])
                    aciklama = str(r["Unvan"] or "").strip() or "-"
                    if "satış" in tur_cf or "satis" in tur_cf:
                        hareketler.append({
                            "tarih": str(r["IslemTarihi"] or "")[:10],
                            "fis_no": fis_no_raw or "-",
                            "kaynak": "Fatura (Peşin Nakit)",
                            "tur": "Peşin Satış (Nakit)",
                            "aciklama": aciklama,
                            "giren": tutar,
                            "cikis": ZERO,
                            "kasa_id": None,
                        })
                    elif "alış" in tur_cf or "alis" in tur_cf:
                        hareketler.append({
                            "tarih": str(r["IslemTarihi"] or "")[:10],
                            "fis_no": fis_no_raw or "-",
                            "kaynak": "Fatura (Peşin Nakit)",
                            "tur": "Peşin Alış (Nakit)",
                            "aciklama": aciklama,
                            "giren": ZERO,
                            "cikis": tutar,
                            "kasa_id": None,
                        })

    hareketler.sort(
        key=lambda x: (
            x["tarih"],
            int(x["kasa_id"]) if x["kasa_id"] is not None else -1,
            x["kaynak"],
            x["fis_no"],
        ),
        reverse=True,
    )
    return hareketler


def kasa_verilerini_yukle(baslangic_tarihi: date, bitis_tarihi: date) -> dict[str, Any]:
    bas_iso = baslangic_tarihi.strftime("%Y-%m-%d")
    bit_iso = bitis_tarihi.strftime("%Y-%m-%d")
    with db_connect() as conn:
        tum_hareketler = _tum_hareketleri_topla(conn)

    genel_giren = sum((h["giren"] for h in tum_hareketler), ZERO)
    genel_cikis = sum((h["cikis"] for h in tum_hareketler), ZERO)
    genel_bakiye = genel_giren - genel_cikis

    donem_hareketler = [
        h for h in tum_hareketler if bas_iso <= h["tarih"] <= bit_iso
    ]
    donem_giren = sum((h["giren"] for h in donem_hareketler), ZERO)
    donem_cikis = sum((h["cikis"] for h in donem_hareketler), ZERO)
    donem_net = donem_giren - donem_cikis

    return {
        "hareketler": donem_hareketler,
        "donem_giren": donem_giren,
        "donem_cikis": donem_cikis,
        "donem_net": donem_net,
        "genel_bakiye": genel_bakiye,
    }


def manuel_kasa_kaydi_ekle(
    islem_tarihi: date,
    yon_giris_mi: bool,
    aciklama: str,
    tutar_metni: str,
) -> str:
    tutar = sayiya_cevir(tutar_metni)
    if tutar <= ZERO:
        raise ValueError("Lütfen sıfırdan büyük bir tutar girin.")

    tarih_iso = islem_tarihi.strftime("%Y-%m-%d")
    temiz_aciklama = str(aciklama or "").strip()
    if not temiz_aciklama:
        temiz_aciklama = "Manuel Kasa Girişi" if yon_giris_mi else "Manuel Kasa Çıkışı"

    with db_connect() as conn:
        ks = _kasa_semasi(conn)
        yon_degeri = (
            "GIRIS" if (yon_giris_mi and ks["yon"] == "IslemYonu")
            else ("CIKIS" if ks["yon"] == "IslemYonu" else ("Giriş" if yon_giris_mi else "Çıkış"))
        )
        ref_no = _yeni_referans_no_uret(conn, ks, tarih_iso)
        kolonlar = [f'"{ks["tarih"]}"', f'"{ks["yon"]}"', f'"{ks["tutar"]}"']
        degerler: list[Any] = [tarih_iso, yon_degeri, float(yuvarla(tutar))]

        if ks["kaynak"]:
            kolonlar.append(f'"{ks["kaynak"]}"')
            degerler.append("Manuel")
        if ks["ref"]:
            kolonlar.append(f'"{ks["ref"]}"')
            degerler.append(ref_no)
        if ks["aciklama"]:
            kolonlar.append(f'"{ks["aciklama"]}"')
            degerler.append(temiz_aciklama)

        placeholders = ", ".join("?" for _ in kolonlar)
        conn.execute(
            f'INSERT INTO KasaHareketleri ({", ".join(kolonlar)}) VALUES ({placeholders})',
            tuple(degerler),
        )

    return f"Kasa hareketi kaydedildi (Fiş/Ref No: {ref_no})."


def manuel_kasa_kaydi_sil(kasa_id: int) -> None:
    with db_connect() as conn:
        ks = _kasa_semasi(conn)
        cur = conn.execute(
            f'DELETE FROM KasaHareketleri WHERE "{ks["id"]}" = ?',
            (int(kasa_id),),
        )
        if cur.rowcount == 0:
            raise ValueError("Silinecek manuel kasa kaydı bulunamadı.")


def kasa_raporu_csv_olustur(
    hareketler: list[dict[str, Any]],
    donem_giren: Decimal,
    donem_cikis: Decimal,
    donem_net: Decimal,
    genel_bakiye: Decimal,
) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([
        "Tarih",
        "Fatura / Fiş",
        "Kaynak / Modül",
        "İşlem Türü",
        "Açıklama / Cari",
        "Giren Nakit (₺)",
        "Çıkan Nakit (₺)",
    ])
    for h in hareketler:
        writer.writerow([
            tarih_tr(h["tarih"]),
            h["fis_no"],
            h["kaynak"],
            h["tur"],
            h["aciklama"],
            para_formatla(h["giren"]) if h["giren"] > ZERO else "-",
            para_formatla(h["cikis"]) if h["cikis"] > ZERO else "-",
        ])
    writer.writerow([])
    writer.writerow([f"Dönem Giren: {para_formatla(donem_giren)} ₺"])
    writer.writerow([f"Dönem Çıkan: {para_formatla(donem_cikis)} ₺"])
    writer.writerow([f"Dönem Net Akış: {para_formatla(donem_net)} ₺"])
    writer.writerow([f"GÜNCEL KASA BAKİYESİ: {para_formatla(genel_bakiye)} ₺"])
    return buf.getvalue().encode("utf-8-sig")


def _kasa_tablo_html_render(tablo_satirlari: list[dict[str, Any]]) -> None:
    th_cells = []
    for col in TABLO_KOLONLARI:
        align = "right" if col in SAYISAL_KOLONLAR else "left"
        th_cells.append(f'<th style="text-align:{align};">{html.escape(col)}</th>')

    tr_list = []
    for satir in tablo_satirlari:
        td_cells = []
        for col in TABLO_KOLONLARI:
            metin = str(satir.get(col) or "")
            if col in SAYISAL_KOLONLAR:
                td_cells.append(f'<td class="kd-sayi">{html.escape(metin)}</td>')
            else:
                td_cells.append(f'<td class="kd-metin">{html.escape(metin)}</td>')
        tr_list.append(f"<tr>{''.join(td_cells)}</tr>")

    st.markdown(
        f"""
        <style>
        .kd-tablo-sarici {{
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
            margin-bottom: 0.75rem;
        }}
        table.kd-tablo {{
            width: 100%;
            border-collapse: collapse;
            font-variant-numeric: tabular-nums;
            font-size: 0.9rem;
        }}
        table.kd-tablo th,
        table.kd-tablo td {{
            padding: 7px 10px;
            border-bottom: 1px solid rgba(128, 128, 128, 0.25);
            white-space: nowrap;
        }}
        table.kd-tablo th {{
            font-weight: 700;
            background-color: rgba(105, 105, 105, 0.22);
        }}
        table.kd-tablo td.kd-sayi {{
            text-align: right !important;
        }}
        table.kd-tablo td.kd-metin {{
            text-align: left !important;
        }}
        </style>
        <div class="kd-tablo-sarici">
            <table class="kd-tablo">
                <thead><tr>{''.join(th_cells)}</tr></thead>
                <tbody>{''.join(tr_list)}</tbody>
            </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


def kasa_durumu_bileseni():
    st.subheader("Kasa Durumu ve Nakit Akışı")

    today = date.today()
    varsayilan_bas = date(today.year, today.month, 1)

    with st.expander("➕ Manuel Kasa Giriş / Çıkış Ekle", expanded=False):
        musteriler = musterileri_getir()
        m1, m2, m3 = st.columns([1, 1, 1])
        with m1:
            islem_tarihi = st.date_input("İşlem Tarihi", value=today, format="DD.MM.YYYY", key="kd_islem_tarih")
        with m2:
            yon_secimi = st.selectbox("İşlem Yönü", options=["Giriş (+)", "Çıkış (-)"], key="kd_yon")
        with m3:
            tutar_metni = st.text_input("Tutar (₺)", placeholder="Örn: 1.500,00", key="kd_tutar")

        c1, c2 = st.columns([1, 2])
        with c1:
            secili_cari = st.selectbox(
                "Kayıtlı Cari Seç (İsteğe Bağlı)",
                options=[""] + musteriler,
                format_func=lambda x: "— Cari Seçmeyin —" if x == "" else x,
                key="kd_cari_sec",
            )
        with c2:
            aciklama_metni = st.text_input(
                "Açıklama / Cari",
                value=secili_cari,
                placeholder="Müşteri adı veya açıklama girin...",
                key="kd_aciklama",
            )

        if st.button("💾 Kasa Hareketi Ekle", type="primary", width="stretch", key="kd_ekle_btn"):
            try:
                mesaj = manuel_kasa_kaydi_ekle(
                    islem_tarihi=islem_tarihi,
                    yon_giris_mi=(yon_secimi == "Giriş (+)"),
                    aciklama=aciklama_metni,
                    tutar_metni=tutar_metni,
                )
                st.success(mesaj)
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    f1, f2, f3 = st.columns([1, 1, 1])
    with f1:
        baslangic = st.date_input("Başlangıç Tarihi", value=varsayilan_bas, format="DD.MM.YYYY", key="kd_bas")
    with f2:
        bitis = st.date_input("Bitiş Tarihi", value=today, format="DD.MM.YYYY", key="kd_bit")
    with f3:
        st.write("")
        if st.button("🔄 Listele / Yenile", width="stretch", key="kd_listele_btn"):
            st.rerun()

    if baslangic > bitis:
        st.warning("Başlangıç tarihi bitiş tarihinden büyük olamaz.")
        return

    try:
        veri = kasa_verilerini_yukle(baslangic, bitis)
    except Exception as exc:
        st.error(f"Kasa verileri okunamadı:\n{exc}")
        return

    m_col1, m_col2, m_col3, m_col4 = st.columns(4)
    m_col1.metric("Dönem Giren", f"{para_formatla(veri['donem_giren'])} ₺")
    m_col2.metric("Dönem Çıkan", f"{para_formatla(veri['donem_cikis'])} ₺")
    m_col3.metric("Dönem Net Akış", f"{para_formatla(veri['donem_net'])} ₺")
    m_col4.metric("Güncel Kasa Bakiyesi", f"{para_formatla(veri['genel_bakiye'])} ₺")

    hareketler = veri["hareketler"]
    if hareketler:
        tablo_satirlari = [
            {
                "Tarih": tarih_tr(h["tarih"]),
                "Fatura / Fiş": h["fis_no"],
                "Kaynak / Modül": h["kaynak"],
                "İşlem Türü": h["tur"],
                "Açıklama / Cari": h["aciklama"],
                "Giren Nakit (₺)": para_formatla(h["giren"]) if h["giren"] > ZERO else "-",
                "Çıkan Nakit (₺)": para_formatla(h["cikis"]) if h["cikis"] > ZERO else "-",
            }
            for h in hareketler
        ]
        _kasa_tablo_html_render(tablo_satirlari)

        csv_bytes = kasa_raporu_csv_olustur(
            hareketler=hareketler,
            donem_giren=veri["donem_giren"],
            donem_cikis=veri["donem_cikis"],
            donem_net=veri["donem_net"],
            genel_bakiye=veri["genel_bakiye"],
        )
        st.download_button(
            "📥 Kasa Raporunu CSV Olarak İndir",
            data=csv_bytes,
            file_name=f"Kasa_Raporu_{today:%Y%m%d}.csv",
            mime="text/csv",
            width="stretch",
            key="kd_csv_btn",
        )

        manuel_kayitlar = [h for h in hareketler if h.get("kasa_id") is not None]
        if manuel_kayitlar:
            with st.expander("🗑️ Manuel Kasa Kaydı Sil", expanded=False):
                sil_map = {
                    f"#{h['kasa_id']} • {tarih_tr(h['tarih'])} • {h['fis_no']} • {h['aciklama']} ({para_formatla(h['giren'] if h['giren'] > ZERO else h['cikis'])} ₺)": int(h["kasa_id"])
                    for h in manuel_kayitlar
                }
                secili_sil_etiket = st.selectbox(
                    "Silinecek Manuel Kasa Hareketi",
                    options=list(sil_map.keys()),
                    key="kd_sil_sec",
                )
                if st.button("Seçili Manuel Kaydı Sil", width="stretch", key="kd_sil_btn"):
                    try:
                        manuel_kasa_kaydi_sil(sil_map[secili_sil_etiket])
                        st.success("Seçili manuel kasa hareketi silindi.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
    else:
        st.info("Seçili tarih aralığında nakit kasa hareketi bulunamadı.")


def main():
    st.set_page_config(
        page_title="Kasa Durumu ve Nakit Akışı",
        page_icon="💰",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    kasa_durumu_bileseni()


if __name__ == "__main__":
    main()