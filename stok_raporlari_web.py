# -*- coding: utf-8 -*-
"""
StokRaporlari.py mantığını temel alan Streamlit uyumlu modül.
FaturaBaslik + FaturaDetay (ve varsa StokGirisi / TopluStokSatis) tablolarıyla çalışır.
"""

from __future__ import annotations

import csv
import datetime
import html
import io
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "Veritabani.db"
PARA_KURU = Decimal("0.01")

TABLO_KOLONLARI = (
    "İşlem Türü",
    "Fatura Fiş",
    "Stok Adı",
    "İşlem Tarihi",
    "Birim Fiyatı",
    "Stok Miktarı",
    "Birim",
    "KDV",
    "KDV Tutarı",
    "Toplam",
)

SAYISAL_KOLONLAR = {
    "Birim Fiyatı",
    "Stok Miktarı",
    "KDV",
    "KDV Tutarı",
    "Toplam",
}


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {
        row[1]
        for row in conn.execute(f'PRAGMA table_info("{tablo_adi}")').fetchall()
    }


def _mevcut_tablolar(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }


def _sec_kolon(cols: set[str], adaylar: list[str], varsayilan: str) -> str:
    for ad in adaylar:
        if ad in cols:
            return ad
    return varsayilan


def _fatura_semasi(conn: sqlite3.Connection) -> dict[str, str]:
    tablolar = _mevcut_tablolar(conn)
    fb_cols = _tablo_kolonlari(conn, "FaturaBaslik") if "FaturaBaslik" in tablolar else set()
    fd_cols = _tablo_kolonlari(conn, "FaturaDetay") if "FaturaDetay" in tablolar else set()
    sk_cols = _tablo_kolonlari(conn, "StokKarti") if "StokKarti" in tablolar else set()

    return {
        "fb_id": _sec_kolon(fb_cols, ["Id", "FaturaID", "FaturaId"], "rowid"),
        "fb_fis": _sec_kolon(fb_cols, ["FaturaFisNo", "FaturaNo", "FisNo"], "''"),
        "fb_tur": _sec_kolon(fb_cols, ["IslemTuru", "FaturaTipi", "Tur"], "''"),
        "fb_tarih": _sec_kolon(fb_cols, ["IslemTarihi", "Tarih", "FaturaTarihi"], "''"),
        "fd_fatura_id": _sec_kolon(fd_cols, ["FaturaId", "FaturaID"], ""),
        "fd_fatura_no": _sec_kolon(fd_cols, ["FaturaNo", "FaturaFisNo", "FisNo"], ""),
        "fd_stok_id": _sec_kolon(fd_cols, ["StokId", "StokID"], ""),
        "fd_stok_kod": _sec_kolon(fd_cols, ["StokKod", "StokKodu"], ""),
        "fd_stok_ad": _sec_kolon(fd_cols, ["StokAd", "StokAdi", "Adi"], ""),
        "fd_fiyat": _sec_kolon(fd_cols, ["BirimFiyat", "BirimFiyati", "Fiyat"], "0"),
        "fd_miktar": _sec_kolon(fd_cols, ["Miktar", "StokMiktar", "Adet"], "0"),
        "fd_birim": _sec_kolon(fd_cols, ["Birim"], "'Adet'"),
        "fd_kdv_oran": _sec_kolon(fd_cols, ["KdvOrani", "KDVOrani", "KDV", "Kdv"], "0"),
        "fd_kdv_tutar": _sec_kolon(fd_cols, ["KdvTutari", "KDVTutari", "KdvTutar"], "0"),
        "fd_toplam": _sec_kolon(fd_cols, ["SatirToplami", "Toplam", "Tutar"], "0"),
        "sk_id": _sec_kolon(sk_cols, ["Id", "StokID", "StokId"], ""),
        "sk_kod": _sec_kolon(sk_cols, ["StokKod", "StokKodu"], ""),
        "sk_ad": _sec_kolon(sk_cols, ["StokAd", "StokAdi", "Adi"], "''"),
    }


def db_connect() -> sqlite3.Connection:
    if not DB_FILE.is_file():
        raise FileNotFoundError(f"Veritabanı bulunamadı:\n{DB_FILE}")
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def sayiya_cevir(deger: Any) -> Decimal:
    """Türkçe/uluslararası sayı girişini Decimal'e çevirir."""
    if deger is None:
        return Decimal("0")

    metin = str(deger).strip()
    metin = metin.replace("₺", "").replace("TL", "").replace(" ", "")
    if not metin:
        return Decimal("0")

    if "," in metin:
        metin = metin.replace(".", "").replace(",", ".")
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
    """Decimal veya sayısal değeri 1.234,56 biçiminde gösterir."""
    try:
        d = para_yuvarla(deger if isinstance(deger, Decimal) else sayiya_cevir(deger))
    except Exception:
        d = Decimal("0.00")
    metin = f"{d:,.2f}"
    return metin.replace(",", "X").replace(".", ",").replace("X", ".")


def format_tarih_tr(tarih_str: Any) -> str:
    if not tarih_str or str(tarih_str).strip() in ("", "None"):
        return "-"
    s = str(tarih_str).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return s


def _parse_iso_tarih(tarih_str: Any) -> datetime.date | None:
    if not tarih_str or str(tarih_str).strip() in ("", "None"):
        return None
    s = str(tarih_str).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _kolon_ifadesi(alias: str, kolon: str, varsayilan: str = "0") -> str:
    if not kolon or kolon in ("0", "''", "'Adet'"):
        return kolon if kolon else varsayilan
    return f'{alias}."{kolon}"'


def _kdv_tutar_ifadesi(s: dict[str, str]) -> str:
    kolon = s.get("fd_kdv_tutar", "0")
    if kolon and kolon not in ("0", "''"):
        return _kolon_ifadesi("fd", kolon, "0")

    oran = _kolon_ifadesi("fd", s.get("fd_kdv_oran", "0"), "0")
    toplam = _kolon_ifadesi("fd", s.get("fd_toplam", "0"), "0")
    return (
        f"CASE WHEN COALESCE(CAST({oran} AS REAL), 0) > 0 "
        f"THEN ROUND(COALESCE(CAST({toplam} AS REAL), 0) * "
        f"CAST({oran} AS REAL) / (100.0 + CAST({oran} AS REAL)), 2) "
        f"ELSE 0 END"
    )


def _fatura_join_sql(s: dict[str, str]) -> tuple[str, str]:
    if s["fd_stok_ad"]:
        kolon = s["fd_stok_ad"]
        stok_ad_expr = f"COALESCE(NULLIF(TRIM(CAST(fd.\"{kolon}\" AS TEXT)), ''), '')"
    elif s["fd_stok_kod"]:
        kolon = s["fd_stok_kod"]
        stok_ad_expr = f"COALESCE(TRIM(CAST(fd.\"{kolon}\" AS TEXT)), '')"
    else:
        stok_ad_expr = "''"

    if s["fd_fatura_id"]:
        fatura_join = f'JOIN FaturaDetay fd ON fd."{s["fd_fatura_id"]}" = fb."{s["fb_id"]}"'
    elif s["fd_fatura_no"] and s["fb_fis"] != "''":
        fatura_join = (
            f'JOIN FaturaDetay fd ON TRIM(CAST(fd."{s["fd_fatura_no"]}" AS TEXT)) = '
            f'TRIM(CAST(fb."{s["fb_fis"]}" AS TEXT))'
        )
    else:
        fatura_join = "JOIN FaturaDetay fd ON 0"

    join_sql = f"""
        FROM FaturaBaslik fb
        {fatura_join}
    """
    return join_sql, stok_ad_expr


def _ortalama_maliyetleri_hesapla(conn: sqlite3.Connection) -> dict[str, Decimal]:
    ortalama_maliyetler: dict[str, Decimal] = {}
    tablolar = _mevcut_tablolar(conn)
    s = _fatura_semasi(conn)

    maliyet_sorgulari: list[str] = []
    if "FaturaBaslik" in tablolar and "FaturaDetay" in tablolar:
        join_sql, stok_ad_expr = _fatura_join_sql(s)
        tur_expr = _kolon_ifadesi("fb", s["fb_tur"], "''")
        fiyat_expr = _kolon_ifadesi("fd", s["fd_fiyat"], "0")
        miktar_expr = _kolon_ifadesi("fd", s["fd_miktar"], "0")
        maliyet_sorgulari.append(f"""
            SELECT {stok_ad_expr}, {fiyat_expr}, {miktar_expr}
            {join_sql}
            WHERE (TRIM(COALESCE({tur_expr}, '')) IN ('Alış Faturası', 'Faturasız Giriş'))
        """)
    if "StokGirisi" in tablolar:
        sg_cols = _tablo_kolonlari(conn, "StokGirisi")
        ad_c = _sec_kolon(sg_cols, ["StokAdi", "StokAd", "Adi"], "''")
        fiy_c = _sec_kolon(sg_cols, ["BirimFiyati", "BirimFiyat", "Fiyat"], "0")
        mik_c = _sec_kolon(sg_cols, ["Miktar", "Adet"], "0")
        maliyet_sorgulari.append(
            f'SELECT "{ad_c}", "{fiy_c}", "{mik_c}" FROM StokGirisi'
        )

    if not maliyet_sorgulari:
        return ortalama_maliyetler

    tum_alislar = conn.execute(" UNION ALL ".join(maliyet_sorgulari)).fetchall()
    stok_maliyet_toplam: dict[str, Decimal] = {}
    stok_adet_toplam: dict[str, Decimal] = {}

    for stok_adi, bfiyat, miktar in tum_alislar:
        if not stok_adi:
            continue
        s_adi = str(stok_adi).strip().casefold()
        b_fiyat = sayiya_cevir(bfiyat)
        mik = sayiya_cevir(miktar)
        if mik > Decimal("0"):
            stok_maliyet_toplam[s_adi] = (
                stok_maliyet_toplam.get(s_adi, Decimal("0")) + (b_fiyat * mik)
            )
            stok_adet_toplam[s_adi] = (
                stok_adet_toplam.get(s_adi, Decimal("0")) + mik
            )

    for s_adi, top_maliyet in stok_maliyet_toplam.items():
        if stok_adet_toplam.get(s_adi, Decimal("0")) > Decimal("0"):
            ortalama_maliyetler[s_adi] = top_maliyet / stok_adet_toplam[s_adi]

    return ortalama_maliyetler


def stok_raporlarini_yukle(
    arama: str = "",
    islem_tipi: str = "Hepsi",
    tarih_aktif: bool = False,
    baslangic_tarih: datetime.date | None = None,
    bitis_tarih: datetime.date | None = None,
) -> dict[str, Any]:
    with db_connect() as conn:
        cur = conn.cursor()
        tablolar = _mevcut_tablolar(conn)
        s = _fatura_semasi(conn)

        sorgular: list[str] = []
        if "FaturaBaslik" in tablolar and "FaturaDetay" in tablolar:
            join_sql, stok_ad_expr = _fatura_join_sql(s)
            tur_expr = _kolon_ifadesi("fb", s["fb_tur"], "''")
            fis_expr = _kolon_ifadesi("fb", s["fb_fis"], "''")
            tarih_expr = _kolon_ifadesi("fb", s["fb_tarih"], "''")
            fiyat_expr = _kolon_ifadesi("fd", s["fd_fiyat"], "0")
            miktar_expr = _kolon_ifadesi("fd", s["fd_miktar"], "0")
            birim_expr = (
                f'COALESCE(fd."{s["fd_birim"]}", \'Adet\')'
                if s["fd_birim"] not in ("0", "''", "'Adet'")
                else "'Adet'"
            )
            kdv_oran_expr = _kolon_ifadesi("fd", s["fd_kdv_oran"], "0")
            kdv_tutar_expr = _kdv_tutar_ifadesi(s)
            toplam_expr = _kolon_ifadesi("fd", s["fd_toplam"], "0")

            sorgular.append(f"""
                SELECT
                    CASE
                        WHEN TRIM(COALESCE({tur_expr}, '')) IN ('Alış Faturası', 'Faturasız Giriş') THEN 'Alis'
                        ELSE 'Satis'
                    END AS Tip,
                    {fis_expr} AS FaturaFis,
                    {stok_ad_expr} AS StokAdi,
                    {tarih_expr} AS IslemTarihi,
                    {fiyat_expr} AS BirimFiyati,
                    {miktar_expr} AS Miktar,
                    {birim_expr} AS Birim,
                    {kdv_oran_expr} AS KDV,
                    {kdv_tutar_expr} AS KDVTutari,
                    {toplam_expr} AS Toplam
                {join_sql}
            """)

        if "StokGirisi" in tablolar:
            sg_cols = _tablo_kolonlari(conn, "StokGirisi")
            fis_c = _sec_kolon(sg_cols, ["FaturaFis", "FaturaNo", "FisNo"], "''")
            ad_c = _sec_kolon(sg_cols, ["StokAdi", "StokAd", "Adi"], "''")
            tar_c = _sec_kolon(sg_cols, ["IslemTarihi", "Tarih"], "''")
            fiy_c = _sec_kolon(sg_cols, ["BirimFiyati", "BirimFiyat", "Fiyat"], "0")
            mik_c = _sec_kolon(sg_cols, ["Miktar", "Adet"], "0")
            bir_c = _sec_kolon(sg_cols, ["Birim"], "'Adet'")
            kdv_c = _sec_kolon(sg_cols, ["KDV", "KdvOrani", "KDVOrani"], "0")
            kdvt_c = _sec_kolon(sg_cols, ["KDVTutari", "KdvTutari"], "0")
            top_c = _sec_kolon(sg_cols, ["Toplam", "SatirToplami", "Tutar"], "")
            top_expr = f'"{top_c}"' if top_c else f'("{fiy_c}" * "{mik_c}")'
            bir_expr = f'COALESCE("{bir_c}", \'Adet\')' if bir_c != "'Adet'" else "'Adet'"

            sorgular.append(f"""
                SELECT 'Alis' AS Tip,
                       "{fis_c}" AS FaturaFis,
                       "{ad_c}" AS StokAdi,
                       "{tar_c}" AS IslemTarihi,
                       "{fiy_c}" AS BirimFiyati,
                       "{mik_c}" AS Miktar,
                       {bir_expr} AS Birim,
                       "{kdv_c}" AS KDV,
                       "{kdvt_c}" AS KDVTutari,
                       {top_expr} AS Toplam
                FROM StokGirisi
            """)

        if "TopluStokSatis" in tablolar:
            ts_cols = _tablo_kolonlari(conn, "TopluStokSatis")
            fis_c = _sec_kolon(ts_cols, ["FaturaFis", "FaturaNo", "FisNo"], "''")
            ad_c = _sec_kolon(ts_cols, ["StokAdi", "StokAd", "Adi"], "''")
            tar_c = _sec_kolon(ts_cols, ["IslemTarihi", "Tarih"], "''")
            fiy_c = _sec_kolon(ts_cols, ["BirimFiyati", "BirimFiyat", "Fiyat"], "0")
            mik_c = _sec_kolon(ts_cols, ["Miktar", "Adet"], "0")
            bir_c = _sec_kolon(ts_cols, ["Birim"], "'Adet'")
            kdv_c = _sec_kolon(ts_cols, ["KDV", "KdvOrani", "KDVOrani"], "0")
            kdvt_c = _sec_kolon(ts_cols, ["KDVTutari", "KdvTutari"], "0")
            top_c = _sec_kolon(ts_cols, ["Toplam", "SatirToplami", "Tutar"], "0")
            bir_expr = f'COALESCE("{bir_c}", \'Adet\')' if bir_c != "'Adet'" else "'Adet'"

            sorgular.append(f"""
                SELECT 'Satis' AS Tip,
                       "{fis_c}" AS FaturaFis,
                       "{ad_c}" AS StokAdi,
                       "{tar_c}" AS IslemTarihi,
                       "{fiy_c}" AS BirimFiyati,
                       "{mik_c}" AS Miktar,
                       {bir_expr} AS Birim,
                       "{kdv_c}" AS KDV,
                       "{kdvt_c}" AS KDVTutari,
                       "{top_c}" AS Toplam
                FROM TopluStokSatis
            """)

        rows = (
            cur.execute(" UNION ALL ".join(sorgular) + " ORDER BY IslemTarihi DESC").fetchall()
            if sorgular
            else []
        )
        ortalama_maliyetler = _ortalama_maliyetleri_hesapla(conn)

    arama_cf = str(arama or "").strip().casefold()
    satirlar: list[dict[str, Any]] = []

    alis_ara_toplam = Decimal("0")
    alis_ara_miktar = Decimal("0")
    alis_ara_kdv = Decimal("0")

    satis_ara_toplam = Decimal("0")
    satis_ara_miktar = Decimal("0")
    satis_ara_kdv = Decimal("0")

    net_kar_zarar = Decimal("0")

    for r in rows:
        tip_ham = str(r["Tip"] or "Satis").strip()
        tip_norm = "Alis" if tip_ham == "Alis" else "Satis"

        if islem_tipi == "Alış" and tip_norm != "Alis":
            continue
        if islem_tipi == "Satış" and tip_norm != "Satis":
            continue

        fis_no = str(r["FaturaFis"] or "").strip()
        stok_adi = str(r["StokAdi"] or "").strip()
        tarih_ham = r["IslemTarihi"]
        tarih_obj = _parse_iso_tarih(tarih_ham)

        if tarih_aktif and tarih_obj is not None:
            if baslangic_tarih and tarih_obj < baslangic_tarih:
                continue
            if bitis_tarih and tarih_obj > bitis_tarih:
                continue
        elif tarih_aktif and tarih_obj is None:
            continue

        if arama_cf:
            if arama_cf not in fis_no.casefold() and arama_cf not in stok_adi.casefold():
                continue

        val_fiyat = sayiya_cevir(r["BirimFiyati"])
        val_miktar = sayiya_cevir(r["Miktar"])
        birim = str(r["Birim"] or "Adet").strip() or "Adet"
        val_kdv_oran = sayiya_cevir(r["KDV"])
        val_kdv_tutar = sayiya_cevir(r["KDVTutari"])
        val_toplam = sayiya_cevir(r["Toplam"])
        val_kdvsiz = val_toplam - val_kdv_tutar

        if tip_norm == "Alis":
            alis_ara_miktar += val_miktar
            alis_ara_kdv += val_kdv_tutar
            alis_ara_toplam += val_kdvsiz
        else:
            satis_ara_miktar += val_miktar
            satis_ara_kdv += val_kdv_tutar
            satis_ara_toplam += val_kdvsiz

            birim_maliyet = ortalama_maliyetler.get(stok_adi.casefold(), Decimal("0"))
            satis_birim_kdvsiz = (
                (val_kdvsiz / val_miktar) if val_miktar > Decimal("0") else val_fiyat
            )
            net_kar_zarar += (satis_birim_kdvsiz - birim_maliyet) * val_miktar

        satirlar.append({
            "tip": tip_norm,
            "islem_turu_etiket": "📥 Alış" if tip_norm == "Alis" else "📤 Satış",
            "fatura_fis": fis_no,
            "stok_adi": stok_adi,
            "tarih_tr": format_tarih_tr(tarih_ham),
            "birim_fiyat": val_fiyat,
            "miktar": val_miktar,
            "birim": birim,
            "kdv_oran": val_kdv_oran,
            "kdv_tutar": val_kdv_tutar,
            "toplam": val_toplam,
        })

    alis_genel_toplam = alis_ara_toplam + alis_ara_kdv
    satis_genel_toplam = satis_ara_toplam + satis_ara_kdv

    return {
        "satirlar": satirlar,
        "toplam_kayit": len(satirlar),
        "alis_ara_toplam": alis_ara_toplam,
        "alis_ara_kdv": alis_ara_kdv,
        "alis_ara_miktar": alis_ara_miktar,
        "alis_genel_toplam": alis_genel_toplam,
        "satis_ara_toplam": satis_ara_toplam,
        "satis_ara_kdv": satis_ara_kdv,
        "satis_ara_miktar": satis_ara_miktar,
        "satis_genel_toplam": satis_genel_toplam,
        "net_kar_zarar": net_kar_zarar,
    }


def stok_raporu_csv_olustur(veri: dict[str, Any], secim: str = "Hepsi") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([
        "İşlem Türü",
        "Fatura Fiş",
        "Stok Adı",
        "İşlem Tarihi",
        "Birim Fiyatı",
        "Stok Miktarı",
        "Birim",
        "KDV %",
        "KDV Tutarı",
        "Toplam",
    ])

    top_miktar = Decimal("0")
    top_kdv = Decimal("0")
    top_tutar = Decimal("0")

    for s in veri.get("satirlar", []):
        if secim == "Alış" and s["tip"] != "Alis":
            continue
        if secim == "Satış" and s["tip"] != "Satis":
            continue

        top_miktar += s["miktar"]
        top_kdv += s["kdv_tutar"]
        top_tutar += s["toplam"]

        writer.writerow([
            "Alış" if s["tip"] == "Alis" else "Satış",
            s["fatura_fis"],
            s["stok_adi"],
            s["tarih_tr"],
            tl_format(s["birim_fiyat"]),
            tl_format(s["miktar"]),
            s["birim"],
            tl_format(s["kdv_oran"]),
            tl_format(s["kdv_tutar"]),
            tl_format(s["toplam"]),
        ])

    writer.writerow([])
    writer.writerow(["Rapor Türü", secim.upper()])
    writer.writerow(["Miktar Toplamı", f"{tl_format(top_miktar)} Br"])
    writer.writerow(["KDV Toplamı", f"{tl_format(top_kdv)} ₺"])
    writer.writerow(["Genel Toplam", f"{tl_format(top_tutar)} ₺"])
    return buf.getvalue().encode("utf-8-sig")


def _stok_tablo_html_render(satirlar: list[dict[str, Any]]) -> None:
    th_cells = []
    for col in TABLO_KOLONLARI:
        align = "right" if col in SAYISAL_KOLONLAR else "left"
        th_cells.append(f'<th style="text-align:{align};">{html.escape(col)}</th>')

    tr_list = []
    for s in satirlar:
        hucre_degerleri = {
            "İşlem Türü": s["islem_turu_etiket"],
            "Fatura Fiş": s["fatura_fis"],
            "Stok Adı": s["stok_adi"],
            "İşlem Tarihi": s["tarih_tr"],
            "Birim Fiyatı": tl_format(s["birim_fiyat"]),
            "Stok Miktarı": tl_format(s["miktar"]),
            "Birim": s["birim"],
            "KDV": tl_format(s["kdv_oran"]),
            "KDV Tutarı": tl_format(s["kdv_tutar"]),
            "Toplam": tl_format(s["toplam"]),
        }
        td_cells = []
        for col in TABLO_KOLONLARI:
            metin = str(hucre_degerleri.get(col) or "")
            if col in SAYISAL_KOLONLAR:
                td_cells.append(f'<td class="sr-sayi">{html.escape(metin)}</td>')
            else:
                td_cells.append(f'<td class="sr-metin">{html.escape(metin)}</td>')
        tr_list.append(f"<tr>{''.join(td_cells)}</tr>")

    st.markdown(
        f"""
        <style>
        .sr-tablo-sarici {{
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
            margin-bottom: 0.75rem;
        }}
        table.sr-tablo {{
            width: 100%;
            border-collapse: collapse;
            font-variant-numeric: tabular-nums;
            font-size: 0.9rem;
        }}
        table.sr-tablo th,
        table.sr-tablo td {{
            padding: 7px 10px;
            border-bottom: 1px solid rgba(128, 128, 128, 0.25);
            white-space: nowrap;
        }}
        table.sr-tablo th {{
            font-weight: 700;
            background-color: rgba(105, 105, 105, 0.22);
        }}
        table.sr-tablo td.sr-sayi {{
            text-align: right !important;
        }}
        table.sr-tablo td.sr-metin {{
            text-align: left !important;
        }}
        </style>
        <div class="sr-tablo-sarici">
            <table class="sr-tablo">
                <thead><tr>{''.join(th_cells)}</tr></thead>
                <tbody>{''.join(tr_list)}</tbody>
            </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


def stok_raporlari_bileseni():
    st.subheader("📊 Stok Raporları")

    today = datetime.date.today()
    default_bas = today.replace(day=1)

    c1, c2 = st.columns([3, 1])
    with c1:
        arama_metni = st.text_input(
            "Stok Adı veya Fiş No Ara",
            placeholder="Stok adı veya fatura fiş numarası girin...",
            key="sr_arama_input",
        )
    with c2:
        islem_tipi = st.selectbox(
            "İşlem Türü",
            options=["Hepsi", "Alış", "Satış"],
            key="sr_tip_select",
        )

    t1, t2, t3 = st.columns([1, 1, 1])
    with t1:
        tarih_aktif = st.checkbox("Tarih Aralığı Filtresi", value=False, key="sr_tarih_aktif")
    with t2:
        bas_tarih = st.date_input(
            "Başlangıç Tarihi",
            value=default_bas,
            format="DD.MM.YYYY",
            disabled=not tarih_aktif,
            key="sr_bas_tarih",
        )
    with t3:
        bit_tarih = st.date_input(
            "Bitiş Tarihi",
            value=today,
            format="DD.MM.YYYY",
            disabled=not tarih_aktif,
            key="sr_bit_tarih",
        )

    try:
        veri = stok_raporlarini_yukle(
            arama=arama_metni,
            islem_tipi=islem_tipi,
            tarih_aktif=tarih_aktif,
            baslangic_tarih=bas_tarih if tarih_aktif else None,
            bitis_tarih=bit_tarih if tarih_aktif else None,
        )
    except Exception as exc:
        st.error(f"Stok raporları yüklenemedi:\n{exc}")
        return

    satirlar = veri["satirlar"]
    net_kar_zarar: Decimal = veri["net_kar_zarar"]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Toplam Kayıt", str(veri["toplam_kayit"]))
    m2.metric("Alış Genel Toplam", f"{tl_format(veri['alis_genel_toplam'])} ₺")
    m3.metric("Satış Genel Toplam", f"{tl_format(veri['satis_genel_toplam'])} ₺")
    if net_kar_zarar >= Decimal("0"):
        m4.metric("Net Kâr Durumu", f"{tl_format(abs(net_kar_zarar))} ₺", delta="Kâr Durumu")
    else:
        m4.metric(
            "Net Zarar Durumu",
            f"-{tl_format(abs(net_kar_zarar))} ₺",
            delta="Zarar Durumu",
            delta_color="inverse",
        )

    with st.expander("Alış ve Satış Kırılım Detayları", expanded=False):
        k1, k2 = st.columns(2)
        with k1:
            st.markdown("**📥 Alış Detayları**")
            st.write(f"• KDV'siz Toplam: **{tl_format(veri['alis_ara_toplam'])} ₺**")
            st.write(f"• KDV Toplamı: **{tl_format(veri['alis_ara_kdv'])} ₺**")
            st.write(f"• Miktar Toplamı: **{tl_format(veri['alis_ara_miktar'])} Br**")
            st.write(f"• Genel Toplam: **{tl_format(veri['alis_genel_toplam'])} ₺**")
        with k2:
            st.markdown("**📤 Satış Detayları**")
            st.write(f"• KDV'siz Toplam: **{tl_format(veri['satis_ara_toplam'])} ₺**")
            st.write(f"• KDV Toplamı: **{tl_format(veri['satis_ara_kdv'])} ₺**")
            st.write(f"• Miktar Toplamı: **{tl_format(veri['satis_ara_miktar'])} Br**")
            st.write(f"• Genel Toplam: **{tl_format(veri['satis_genel_toplam'])} ₺**")

    if satirlar:
        _stok_tablo_html_render(satirlar)

        d1, d2, d3 = st.columns(3)
        with d1:
            st.download_button(
                "📥 Tüm Hareketleri İndir (CSV)",
                data=stok_raporu_csv_olustur(veri, secim="Hepsi"),
                file_name="Stok_Hareket_Raporu_Hepsi.csv",
                mime="text/csv",
                width="stretch",
                key="sr_csv_hepsi",
            )
        with d2:
            st.download_button(
                "📥 Sadece Alışları İndir (CSV)",
                data=stok_raporu_csv_olustur(veri, secim="Alış"),
                file_name="Stok_Hareket_Raporu_Alis.csv",
                mime="text/csv",
                width="stretch",
                key="sr_csv_alis",
            )
        with d3:
            st.download_button(
                "📥 Sadece Satışları İndir (CSV)",
                data=stok_raporu_csv_olustur(veri, secim="Satış"),
                file_name="Stok_Hareket_Raporu_Satis.csv",
                mime="text/csv",
                width="stretch",
                key="sr_csv_satis",
            )
    else:
        st.info("Seçili kriterlere uygun stok hareket kaydı bulunamadı.")


def main():
    st.set_page_config(
        page_title="Stok Raporları",
        page_icon="📊",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    stok_raporlari_bileseni()


if __name__ == "__main__":
    main()