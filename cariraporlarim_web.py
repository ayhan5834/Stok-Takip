# -*- coding: utf-8 -*-
"""Mobil uyumlu Cari Raporlarım ekranı (cariraporlarim_web.py)."""
from __future__ import annotations

import csv
import html
import io
import sqlite3
from datetime import date, datetime
from pathlib import Path
import pandas as pd
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
VARSAYILAN_EKSTRE_LIMIT = 5

HAREKET_TABLOLARI = (
    "cari_hareketler",
    "alis_faturalari",
    "satis_faturalari",
    "stok_giris_belgeleri",
    "stok_cikis_belgeleri",
    "tahsilatlar",
    "odemeler",
    "kasa_hareketleri",
)


def _tablo_var_mi(conn: sqlite3.Connection, tablo: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE",
        (tablo,),
    ).fetchone()
    return row is not None


def _tablo_satir_sayisi(conn: sqlite3.Connection, tablo: str) -> int:
    if not _tablo_var_mi(conn, tablo):
        return 0
    try:
        row = conn.execute(f'SELECT COUNT(*) AS cnt FROM "{tablo}"').fetchone()
        return int(row["cnt"] or 0) if row else 0
    except sqlite3.Error:
        return 0


def _veritabani_bul() -> tuple[Path, dict[str, int]]:
    adaylar = [
        "stok_takip.db",
        "muhasebe_stok.db",
        "muhasebe.db",
        "Veritabani.db",
    ]
    mevcut_yollar: list[Path] = []
    for ad in adaylar:
        yol = BASE_DIR / ad
        if yol.is_file() and yol not in mevcut_yollar:
            mevcut_yollar.append(yol)
    for yol in sorted(BASE_DIR.glob("*.db")):
        if yol not in mevcut_yollar:
            mevcut_yollar.append(yol)

    if not mevcut_yollar:
        return BASE_DIR / "stok_takip.db", {}

    en_iyi_yol = mevcut_yollar[0]
    en_iyi_sayim: dict[str, int] = {}
    en_yuksek_hareket = -1

    for yol in mevcut_yollar:
        try:
            conn = sqlite3.connect(str(yol), timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            sayim = {t: _tablo_satir_sayisi(conn, t) for t in HAREKET_TABLOLARI}
            sayim["cariler"] = _tablo_satir_sayisi(conn, "cariler")
            conn.close()
            toplam_hareket = sum(sayim[t] for t in HAREKET_TABLOLARI)
            if toplam_hareket > en_yuksek_hareket:
                en_yuksek_hareket = toplam_hareket
                en_iyi_yol = yol
                en_iyi_sayim = sayim
        except sqlite3.Error:
            continue

    return en_iyi_yol, en_iyi_sayim


DB_PATH, DB_SAYIMLARI = _veritabani_bul()
DB_PATH_STR = str(DB_PATH)


def _safe_float(val, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        if isinstance(val, (int, float)):
            return float(val)
        s = str(val).strip().replace("₺", "").replace("TL", "").strip()
        if not s:
            return default
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        elif "." in s:
            parcalar = s.split(".")
            if len(parcalar) == 2 and len(parcalar[1]) == 3:
                s = s.replace(".", "")
        return float(s)
    except (TypeError, ValueError):
        return default


def _fmt_tl(val) -> str:
    num = _safe_float(val, 0.0)
    neg = num < 0
    num = abs(num)
    s = f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s} TL"


def _fmt_bakiye_etiket(val) -> str:
    num = _safe_float(val, 0.0)
    if num < -0.005:
        return f"{_fmt_tl(abs(num))} Borç"
    if num > 0.005:
        return f"{_fmt_tl(abs(num))} Alacak"
    return _fmt_tl(0.0)


def _fmt_sayi(val) -> str:
    num = _safe_float(val, 0.0)
    neg = num < 0
    num = abs(num)
    s = f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s}"


def _tarih_obj(val) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s or s.lower() == "none":
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:19], fmt).date()
        except ValueError:
            continue
    return None


def _tarih_tr(val) -> str:
    d = _tarih_obj(val)
    if d:
        return d.strftime("%d.%m.%Y")
    return str(val or "").strip()


def _baglan(db_yol: str = DB_PATH_STR) -> sqlite3.Connection:
    conn = sqlite3.connect(db_yol, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.create_function("LOWER", 1, lambda v: v.casefold() if isinstance(v, str) else v)
    return conn


def _kolonlar(conn: sqlite3.Connection, tablo: str) -> set[str]:
    return {r["name"] for r in conn.execute(f'PRAGMA table_info("{tablo}")')}


def _kolon_bul(cols: set[str], adaylar: tuple[str, ...]) -> str | None:
    for a in adaylar:
        if a in cols:
            return a
    for c in cols:
        c_low = c.casefold()
        if any(a.casefold() in c_low for a in adaylar):
            return c
    return None


def _satir_bakiye_adimi(
    kaynak: str,
    tur_cf: str,
    fis_cf: str,
    borc_tutar: float,
    alacak_tutar: float,
    mevcut_bakiye: float,
    alis_borc_gordu: bool,
    kayitli_etki: float | None = None,
) -> tuple[float, bool]:
    """
    Net bakiye işareti (kullanıcının carideki borç/alacak akışı):
      - Negatif (< 0): Kullanıcının cariye borcu
      - Pozitif (> 0): Borcun kapanması / alacak yönü
    """
    tur = str(tur_cf or "").casefold()
    fis = str(fis_cf or "").strip().upper()
    kay = str(kaynak or "").strip().casefold()
    b_t = abs(_safe_float(borc_tutar, 0.0))
    a_t = abs(_safe_float(alacak_tutar, 0.0))
    tutar = b_t if b_t > 0 else a_t
    bakiye = float(mevcut_bakiye or 0.0)
    yeni_alis_borc_gordu = alis_borc_gordu

    # 1) Ödeme (ODM-) -> Yapılan borç ödemesi borcu azaltır (bakiyeyi yukarı taşır)
    if kay == "odemeler" or fis.startswith("ODM-") or any(k in tur for k in ("ödeme", "odeme")):
        return bakiye + tutar, yeni_alis_borc_gordu

    # 2) Stok Girişi / Alış (ALS-) -> Mal alma borcu doğurur (bakiyeyi negatifte artırır)
    if kay in ("alis_faturalari", "stok_giris_belgeleri") or fis.startswith("ALS-") or any(
        k in tur for k in ("alış", "alis", "stok giriş", "stok giris")
    ):
        yeni_alis_borc_gordu = True
        return bakiye - tutar, yeni_alis_borc_gordu

    # 3) Tahsilat (THS-) -> Bu senaryoda alınan para borç bakiyesini artırır
    if kay == "tahsilatlar" or fis.startswith("THS-") or "tahsilat" in tur:
        yeni_alis_borc_gordu = True
        return bakiye - tutar, yeni_alis_borc_gordu

    # 4) Satış / Stok Çıkış (STS-)
    if kay in ("satis_faturalari", "stok_cikis_belgeleri") or fis.startswith("STS-") or any(
        k in tur for k in ("satış", "satis", "stok çıkış", "stok cikis")
    ):
        return bakiye + tutar, yeni_alis_borc_gordu

    if kay == "kasa_hareketleri" or "kasa" in tur:
        if any(k in tur for k in ("çıkış", "cikis", "ödeme", "odeme", "gider")):
            return bakiye + tutar, yeni_alis_borc_gordu
        return bakiye - tutar, yeni_alis_borc_gordu

    if kayitli_etki is not None and abs(kayitli_etki) > 0:
        if kayitli_etki < 0:
            yeni_alis_borc_gordu = True
        return bakiye + kayitli_etki, yeni_alis_borc_gordu

    if a_t > 0 and b_t == 0:
        return bakiye + a_t, yeni_alis_borc_gordu
    if b_t > 0 and a_t == 0:
        yeni_alis_borc_gordu = True
        return bakiye - b_t, yeni_alis_borc_gordu

    return bakiye + (a_t - b_t), yeni_alis_borc_gordu


def _kalem_fiyat_ve_metin(kd: dict) -> str:
    sad = kd.get("stok_adi") or kd.get("urun_adi") or "Ürün"
    mik = _safe_float(kd.get("miktar"), 0.0)
    brm = kd.get("birim") or "Adet"
    kalinlik = kd.get("kalinlik") or kd.get("ebat") or ""

    fyt_raw = kd.get("birim_fiyat")
    if fyt_raw in (None, ""):
        fyt_raw = kd.get("fiyat")
    if fyt_raw in (None, ""):
        fyt_raw = kd.get("alis_fiyati")

    if fyt_raw not in (None, ""):
        fyt = _safe_float(fyt_raw, 0.0)
    else:
        satir_top = _safe_float(
            kd.get("toplam_tutar") or kd.get("tutar") or kd.get("genel_toplam"), 0.0
        )
        fyt = (satir_top / mik) if mik else 0.0

    ek_detay = f" [{kalinlik}]" if str(kalinlik).strip() else ""
    return f"{sad}{ek_detay} ({mik:g} {brm} × {_fmt_tl(fyt)})"


def _cari_haritasini_yukle(conn: sqlite3.Connection) -> tuple[dict[str, dict], dict[str, str]]:
    cari_map: dict[str, dict] = {}
    unvan_to_kod: dict[str, str] = {}

    if not _tablo_var_mi(conn, "cariler"):
        return cari_map, unvan_to_kod

    cols = _kolonlar(conn, "cariler")
    c_kod = _kolon_bul(cols, ("cari_kodu", "CariKod", "MKod"))
    c_unvan = _kolon_bul(cols, ("ticari_unvan", "unvan", "cari_adi"))
    c_grubu = _kolon_bul(cols, ("grubu", "grup"))
    c_tel = _kolon_bul(cols, ("telefon",))
    c_ilce = _kolon_bul(cols, ("ilce",))
    c_il = _kolon_bul(cols, ("il",))
    c_bakiye = _kolon_bul(cols, ("bakiye",))

    sec = []
    if c_kod:
        sec.append(f'"{c_kod}" AS Kod')
    if c_unvan:
        sec.append(f'"{c_unvan}" AS Unvan')
    for k in (c_grubu, c_tel, c_ilce, c_il):
        if k:
            sec.append(f'COALESCE("{k}", \'\') AS "{k}"')
    if c_bakiye:
        sec.append(f'COALESCE("{c_bakiye}", 0.0) AS Bakiye')

    if not sec:
        return cari_map, unvan_to_kod

    for r in conn.execute(f'SELECT {", ".join(sec)} FROM "cariler"').fetchall():
        d = dict(r)
        kod = str(d.get("Kod") or "").strip()
        unvan = str(d.get("Unvan") or "").strip()
        detay_parca = []
        for k in (c_grubu, c_tel, c_ilce, c_il):
            if k:
                v = str(d.get(k) or "").strip()
                if v and v.lower() != "none":
                    detay_parca.append(v)
        detay = " • ".join(detay_parca)
        bakiye_val = _safe_float(d.get("Bakiye"), 0.0)

        anahtar = (kod or unvan).casefold()
        if anahtar:
            cari_map[anahtar] = {
                "kod": kod,
                "unvan": unvan or kod,
                "grup": str(d.get(c_grubu) or "Müşteri").strip() if c_grubu else "Müşteri",
                "detay": detay,
                "bakiye": bakiye_val,
            }
        if unvan and kod:
            unvan_to_kod[unvan.casefold()] = kod

    return cari_map, unvan_to_kod


def _hareketleri_yukle() -> tuple[list[dict], dict[str, dict], dict[str, int]]:
    global DB_PATH, DB_SAYIMLARI, DB_PATH_STR
    DB_PATH, DB_SAYIMLARI = _veritabani_bul()
    DB_PATH_STR = str(DB_PATH)

    conn = _baglan(DB_PATH_STR)
    cari_map, unvan_to_kod = _cari_haritasini_yukle(conn)
    hareketler: list[dict] = []
    mevcut_belgeler: set[tuple[str, str]] = set()

    if _tablo_var_mi(conn, "cari_hareketler"):
        cols = _kolonlar(conn, "cari_hareketler")
        c_tarih = _kolon_bul(cols, ("tarih", "islem_tarihi"))
        c_unvan = _kolon_bul(cols, ("cari_unvan", "unvan", "ticari_unvan"))
        c_tur = _kolon_bul(cols, ("islem_turu", "tur"))
        c_belge = _kolon_bul(cols, ("belge_no", "fis_no", "fatura_no"))
        c_borc = _kolon_bul(cols, ("borc",))
        c_alacak = _kolon_bul(cols, ("alacak",))
        c_acik = _kolon_bul(cols, ("aciklama",))
        c_vade = _kolon_bul(cols, ("vade_tarihi",))

        for idx, r in enumerate(conn.execute('SELECT rowid AS rid, * FROM "cari_hareketler"').fetchall(), start=1):
            d = dict(r)
            unvan = str(d.get(c_unvan) or "").strip() if c_unvan else ""
            if not unvan:
                continue
            kod = unvan_to_kod.get(unvan.casefold(), "")
            belge = str(d.get(c_belge) or "").strip() if c_belge else ""
            tur = str(d.get(c_tur) or "Cari Hareket").strip() if c_tur else "Cari Hareket"
            borc_t = abs(_safe_float(d.get(c_borc), 0.0)) if c_borc else 0.0
            alacak_t = abs(_safe_float(d.get(c_alacak), 0.0)) if c_alacak else 0.0

            firma_key = (kod or unvan).casefold()
            if belge:
                mevcut_belgeler.add((firma_key, belge.upper()))

            hareketler.append(
                {
                    "kaynak": "cari_hareketler",
                    "firma_key": firma_key,
                    "cari_kod": kod,
                    "unvan": unvan,
                    "fis_no": belge,
                    "tarih": _tarih_obj(d.get(c_tarih)) if c_tarih else None,
                    "tur": tur,
                    "borc_giris": borc_t,
                    "alacak_giris": alacak_t,
                    "kayitli_etki": None,
                    "aciklama": str(d.get(c_acik) or "").strip() if c_acik else "",
                    "vade": _tarih_obj(d.get(c_vade)) if c_vade else None,
                    "sira": int(_safe_float(d.get("rid"), idx)),
                    "kalemler": [],
                }
            )

    belge_kaynaklari = [
        ("alis_faturalari", "Alış Faturası", "borc", "alis_fatura_kalemleri", "fatura_id"),
        ("satis_faturalari", "Satış Faturası", "alacak", "satis_fatura_kalemleri", "fatura_id"),
        ("stok_giris_belgeleri", "Stok Giriş Belgesi", "borc", "stok_giris_kalemleri", "belge_id"),
        ("stok_cikis_belgeleri", "Stok Çıkış Belgesi", "alacak", "stok_cikis_kalemleri", "belge_id"),
    ]
    for tablo, varsayilan_tur, yon, kalem_tablo, varsayilan_fk in belge_kaynaklari:
        if not _tablo_var_mi(conn, tablo):
            continue
        cols = _kolonlar(conn, tablo)
        c_unvan = _kolon_bul(cols, ("cari_unvan", "unvan", "ticari_unvan"))
        c_belge = _kolon_bul(cols, ("belge_no", "fatura_no"))
        c_tarih = _kolon_bul(cols, ("tarih", "islem_tarihi"))
        c_vade = _kolon_bul(cols, ("vade_tarihi",))
        c_tip = _kolon_bul(cols, ("belge_tipi", "belge_turu"))
        c_tutar = _kolon_bul(cols, ("genel_toplam", "ara_toplam", "tutar"))
        c_acik = _kolon_bul(cols, ("aciklama",))

        if not c_tutar:
            continue

        kalem_var = _tablo_var_mi(conn, kalem_tablo)
        kalem_fk = None
        if kalem_var:
            kcols = _kolonlar(conn, kalem_tablo)
            kalem_fk = varsayilan_fk if varsayilan_fk in kcols else _kolon_bul(kcols, ("belge_id", "fatura_id"))

        for idx, r in enumerate(conn.execute(f'SELECT rowid AS rid, * FROM "{tablo}"').fetchall(), start=1):
            d = dict(r)
            unvan = str(d.get(c_unvan) or "").strip() if c_unvan else ""
            if not unvan:
                continue
            kod = unvan_to_kod.get(unvan.casefold(), "")
            belge = str(d.get(c_belge) or "").strip() if c_belge else ""
            firma_key = (kod or unvan).casefold()

            if belge and (firma_key, belge.upper()) in mevcut_belgeler:
                continue

            tutar = abs(_safe_float(d.get(c_tutar), 0.0))
            tur = str(d.get(c_tip) or varsayilan_tur).strip() if c_tip else varsayilan_tur

            kalem_ozet: list[str] = []
            if kalem_var and kalem_fk and d.get("id") is not None:
                try:
                    for krow in conn.execute(
                        f'SELECT * FROM "{kalem_tablo}" WHERE "{kalem_fk}" = ?',
                        (d.get("id"),),
                    ).fetchall():
                        kalem_ozet.append(_kalem_fiyat_ve_metin(dict(krow)))
                except sqlite3.Error:
                    pass

            if belge:
                mevcut_belgeler.add((firma_key, belge.upper()))

            hareketler.append(
                {
                    "kaynak": tablo,
                    "firma_key": firma_key,
                    "cari_kod": kod,
                    "unvan": unvan,
                    "fis_no": belge,
                    "tarih": _tarih_obj(d.get(c_tarih)) if c_tarih else None,
                    "tur": tur,
                    "borc_giris": tutar if yon == "borc" else 0.0,
                    "alacak_giris": tutar if yon == "alacak" else 0.0,
                    "kayitli_etki": None,
                    "aciklama": str(d.get(c_acik) or "").strip() if c_acik else "",
                    "vade": _tarih_obj(d.get(c_vade)) if c_vade else None,
                    "sira": int(_safe_float(d.get("rid"), idx)) + 100000,
                    "kalemler": kalem_ozet,
                }
            )

    for tablo, tur_etiket, yon in (("tahsilatlar", "Tahsilat", "alacak"), ("odemeler", "Ödeme", "borc")):
        if not _tablo_var_mi(conn, tablo):
            continue
        cols = _kolonlar(conn, tablo)
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani", "unvan"))
        c_tarih = _kolon_bul(cols, ("tarih", "islem_tarihi"))
        c_fis = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
        c_yontem = _kolon_bul(cols, ("odeme_yontemi", "islem_turu"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
        c_acik = _kolon_bul(cols, ("aciklama",))
        c_vade = _kolon_bul(cols, ("vade_tarihi",))

        if not c_tutar:
            continue

        for idx, r in enumerate(conn.execute(f'SELECT rowid AS rid, * FROM "{tablo}"').fetchall(), start=1):
            d = dict(r)
            unvan = str(d.get(c_unvan) or "").strip() if c_unvan else ""
            if not unvan:
                continue
            kod = unvan_to_kod.get(unvan.casefold(), "")
            fis = str(d.get(c_fis) or "").strip() if c_fis else ""
            firma_key = (kod or unvan).casefold()

            if fis and (firma_key, fis.upper()) in mevcut_belgeler:
                continue

            tutar = abs(_safe_float(d.get(c_tutar), 0.0))
            etki_val = _safe_float(d.get(c_etki), 0.0) if c_etki else 0.0
            yontem = str(d.get(c_yontem) or "").strip() if c_yontem else ""
            acik = str(d.get(c_acik) or "").strip() if c_acik else ""
            acik_birlesik = f"{yontem} | {acik}" if (yontem and acik) else (yontem or acik)

            if fis:
                mevcut_belgeler.add((firma_key, fis.upper()))

            hareketler.append(
                {
                    "kaynak": tablo,
                    "firma_key": firma_key,
                    "cari_kod": kod,
                    "unvan": unvan,
                    "fis_no": fis,
                    "tarih": _tarih_obj(d.get(c_tarih)) if c_tarih else None,
                    "tur": tur_etiket,
                    "borc_giris": tutar if yon == "borc" else 0.0,
                    "alacak_giris": tutar if yon == "alacak" else 0.0,
                    "kayitli_etki": None,
                    "aciklama": acik_birlesik,
                    "vade": _tarih_obj(d.get(c_vade)) if c_vade else None,
                    "sira": int(_safe_float(d.get("rid"), idx)) + 200000,
                    "kalemler": [],
                }
            )

    if _tablo_var_mi(conn, "kasa_hareketleri"):
        cols = _kolonlar(conn, "kasa_hareketleri")
        c_tarih = _kolon_bul(cols, ("tarih",))
        c_tur = _kolon_bul(cols, ("islem_turu",))
        c_kanal = _kolon_bul(cols, ("kanal", "odeme_yontemi", "odeme_kanali"))
        c_unvan = _kolon_bul(cols, ("cari_unvan",))
        c_ref = _kolon_bul(cols, ("referans_no", "belge_no"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_acik = _kolon_bul(cols, ("aciklama",))

        if c_tutar:
            for idx, r in enumerate(conn.execute(f'SELECT rowid AS rid, * FROM "kasa_hareketleri"').fetchall(), start=1):
                d = dict(r)
                unvan = str(d.get(c_unvan) or "").strip() if c_unvan else ""
                if not unvan:
                    continue
                ref = str(d.get(c_ref) or "").strip() if c_ref else ""
                kod = unvan_to_kod.get(unvan.casefold(), "")
                firma_key = (kod or unvan).casefold()

                if ref and (firma_key, ref.upper()) in mevcut_belgeler:
                    continue

                tur_raw = str(d.get(c_tur) or "Kasa Hareketi").strip() if c_tur else "Kasa Hareketi"
                tur_cf = tur_raw.casefold()
                tutar = abs(_safe_float(d.get(c_tutar), 0.0))
                kanal = str(d.get(c_kanal) or "").strip() if c_kanal else ""
                acik = str(d.get(c_acik) or "").strip() if c_acik else ""
                acik_parca = [p for p in (kanal, acik) if p]

                cikis_mi = any(k in tur_cf for k in ("çıkış", "cikis", "ödeme", "odeme", "gider"))
                giris_mi = any(k in tur_cf for k in ("giriş", "giris", "tahsilat", "gelir"))

                hareketler.append(
                    {
                        "kaynak": "kasa_hareketleri",
                        "firma_key": firma_key,
                        "cari_kod": kod,
                        "unvan": unvan,
                        "fis_no": ref,
                        "tarih": _tarih_obj(d.get(c_tarih)) if c_tarih else None,
                        "tur": f"Kasa - {tur_raw}",
                        "borc_giris": tutar if cikis_mi else 0.0,
                        "alacak_giris": tutar if (giris_mi or not cikis_mi) else 0.0,
                        "kayitli_etki": None,
                        "aciklama": " | ".join(acik_parca),
                        "vade": None,
                        "sira": int(_safe_float(d.get("rid"), idx)) + 300000,
                        "kalemler": [],
                    }
                )

    conn.close()

    hareketler.sort(
        key=lambda x: (
            x["firma_key"],
            x["tarih"] or date.min,
            x["sira"],
        )
    )

    firma_bakiyeleri: dict[str, float] = {}
    firma_alis_borc_durumu: dict[str, bool] = {}
    firma_ozet: dict[str, dict] = {}

    for h in hareketler:
        fk = h["firma_key"]
        onceki = firma_bakiyeleri.get(fk, 0.0)
        onceki_alis_borc = firma_alis_borc_durumu.get(fk, False)

        yeni_bakiye, yeni_alis_borc = _satir_bakiye_adimi(
            h["kaynak"],
            h["tur"].casefold(),
            h["fis_no"].upper(),
            h["borc_giris"],
            h["alacak_giris"],
            onceki,
            onceki_alis_borc,
            h.get("kayitli_etki"),
        )
        firma_bakiyeleri[fk] = yeni_bakiye
        firma_alis_borc_durumu[fk] = yeni_alis_borc

        fark = yeni_bakiye - onceki
        borc_adim = max(-fark, 0.0)
        alacak_adim = max(fark, 0.0)

        h["borc_adim"] = borc_adim
        h["alacak_adim"] = alacak_adim
        h["bakiye"] = yeni_bakiye
        h["bakiye_mutlak"] = abs(yeni_bakiye)
        if yeni_bakiye > 0.005:
            h["ba"] = "Alacak"
        elif yeni_bakiye < -0.005:
            h["ba"] = "Borç"
        else:
            h["ba"] = "-"

        if fk not in firma_ozet:
            c_meta = cari_map.get(fk, {})
            firma_ozet[fk] = {
                "firma_key": fk,
                "cari_kod": h["cari_kod"],
                "unvan": h["unvan"],
                "grup": c_meta.get("grup", "Müşteri"),
                "detay": c_meta.get("detay", ""),
                "borc": 0.0,
                "alacak": 0.0,
                "net_bakiye": 0.0,
                "son_tarih": h["tarih"],
                "son_tur": h["tur"],
                "son_belge_no": h["fis_no"],
                "son_aciklama": h["aciklama"],
                "son_vade": h["vade"],
                "son_borc": 0.0,
                "son_alacak": 0.0,
                "hareket_sayisi": 0,
                "hareketler": [],
            }

        firma_ozet[fk]["borc"] += borc_adim
        firma_ozet[fk]["alacak"] += alacak_adim
        firma_ozet[fk]["net_bakiye"] = yeni_bakiye
        firma_ozet[fk]["hareket_sayisi"] += 1

        son_t = firma_ozet[fk]["son_tarih"]
        if (h["tarih"] or date.min) >= (son_t or date.min):
            firma_ozet[fk]["son_tarih"] = h["tarih"]
            firma_ozet[fk]["son_tur"] = h["tur"]
            firma_ozet[fk]["son_belge_no"] = h["fis_no"]
            firma_ozet[fk]["son_aciklama"] = h["aciklama"]
            firma_ozet[fk]["son_vade"] = h["vade"]
            firma_ozet[fk]["son_borc"] = borc_adim
            firma_ozet[fk]["son_alacak"] = alacak_adim

        firma_ozet[fk]["hareketler"].append(
            {
                "tarih": _tarih_tr(h["tarih"]),
                "tarih_obj": h["tarih"],
                "tur": h["tur"],
                "belge_no": h["fis_no"],
                "aciklama": h["aciklama"],
                "vade": _tarih_tr(h["vade"]),
                "vade_obj": h["vade"],
                "odeme_yontemi": "",
                "borc": borc_adim,
                "alacak": alacak_adim,
                "kalan_bakiye": yeni_bakiye,
                "kalemler": h["kalemler"],
            }
        )

    hareketler_gosterim = sorted(
        hareketler,
        key=lambda x: (
            x["tarih"] or date.min,
            x["sira"],
        ),
        reverse=True,
    )
    return hareketler_gosterim, firma_ozet, DB_SAYIMLARI


def _inject_styles():
    st.markdown(
        "<style>"
        ".cr-kpi-grid { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 0.5rem; margin: 0.45rem 0 0.85rem 0; }"
        ".cr-kpi { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 0.68rem 0.55rem; text-align: center; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04); min-width: 0; }"
        ".cr-kpi-lbl { font-size: 0.64rem; font-weight: 700; color: #64748b; margin-bottom: 0.2rem; }"
        ".cr-kpi-val { font-size: 0.8rem; font-weight: 800; font-variant-numeric: tabular-nums; white-space: nowrap; }"
        ".cr-borc { color: #dc2626; }"
        ".cr-alacak { color: #16a34a; }"
        ".cr-net { color: #1e293b; }"
        ".cr-card-box { background-color: #ffffff; border: 1px solid #e5e7eb; border-radius: 14px; padding: 14px 16px 14px 16px; margin-bottom: 10px; box-shadow: 0 2px 6px rgba(0,0,0,0.04); font-family: sans-serif; }"
        ".cr-top-bar { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 10px; }"
        ".cr-title-group { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex: 1; min-width: 0; padding-top: 4px; }"
        ".row-between { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 10px; }"
        ".row-between:last-child { margin-bottom: 0; }"
        ".cr-sub-divider-row { padding-bottom: 10px; border-bottom: 1px solid #e5e7eb; }"
        ".title-text { font-size: 14.5px; font-weight: 700; color: #111827; word-break: break-word; line-height: 1.25; min-width: 0; }"
        ".balance-text { font-size: 14.5px; font-weight: 700; color: #111827; white-space: nowrap; flex-shrink: 0; font-variant-numeric: tabular-nums; line-height: 1.25; }"
        ".sub-left { font-size: 13px; color: #6b7280; }"
        ".sub-right { font-size: 13px; font-weight: 700; color: #16a34a; white-space: nowrap; }"
        ".sub-right-borc { font-size: 13px; font-weight: 700; color: #dc2626; white-space: nowrap; }"
        ".sub-right-notr { font-size: 13px; font-weight: 700; color: #374151; white-space: nowrap; }"
        ".detail-label { font-size: 14px; color: #374151; }"
        ".detail-value { font-size: 14px; font-weight: 700; color: #111827; text-align: right; word-break: break-word; }"
        ".ekstre-box { background-color: #f9fafb; border: 1px solid #e5e7eb; border-radius: 12px; padding: 14px; margin-top: 12px; }"
        ".ekstre-title { font-size: 13px; font-weight: 700; color: #111827; margin-bottom: 12px; border-bottom: 1px solid #e5e7eb; padding-bottom: 8px; }"
        ".summary-grid { display: flex; justify-content: space-between; text-align: center; gap: 6px; }"
        ".summary-item { flex: 1; min-width: 0; }"
        ".summary-label { font-size: 10px; color: #6b7280; margin-bottom: 4px; }"
        ".val-borc { font-size: 13px; font-weight: 700; color: #dc2626; }"
        ".val-alacak { font-size: 13px; font-weight: 700; color: #16a34a; }"
        ".val-net { font-size: 13px; font-weight: 700; color: #111827; }"
        ".cr-eks-row { background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 8px 10px; margin-top: 8px; }"
        ".cr-kalem-tag { font-size: 9.5px; color: #334155; background: #f1f5f9; border-radius: 6px; padding: 3px 7px; margin-top: 4px; word-break: break-word; }"
        ".cr-aciklama { font-size: 0.72rem; color: #64748b; margin-bottom: 6px; word-break: break-word; }"
        "div[data-testid=\"stButton\"] > button { color: #111827 !important; background-color: #ffffff !important; border: 1px solid #d1d5db !important; border-radius: 10px !important; font-weight: 700 !important; min-height: 36px !important; padding: 0 10px !important; opacity: 1 !important; }"
        "div[data-testid=\"stButton\"] > button p, div[data-testid=\"stButton\"] > button span { color: #111827 !important; font-size: 13px !important; font-weight: 700 !important; opacity: 1 !important; }"
        "div[data-testid=\"stHorizontalBlock\"]:has(.cr-card-marker) { display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; align-items: flex-start !important; gap: 0 !important; background-color: #ffffff; border: 1px solid #e5e7eb; border-radius: 14px; padding: 14px 14px 14px 16px; margin-bottom: 10px; box-shadow: 0 2px 6px rgba(0,0,0,0.04); }"
        "div[data-testid=\"stHorizontalBlock\"]:has(.cr-card-marker) > div:first-child { flex: 1 1 auto !important; min-width: 0 !important; padding-right: 8px !important; }"
        "div[data-testid=\"stHorizontalBlock\"]:has(.cr-card-marker) > div:last-child { flex: 0 0 32px !important; width: 32px !important; min-width: 32px !important; max-width: 32px !important; }"
        "div[data-testid=\"stHorizontalBlock\"]:has(.cr-card-marker) div[data-testid=\"stButton\"] > button { width: 32px !important; height: 32px !important; min-width: 32px !important; max-width: 32px !important; min-height: 32px !important; max-height: 32px !important; padding: 0 !important; border-radius: 8px !important; display: inline-flex !important; align-items: center !important; justify-content: center !important; }"
        "div[data-testid=\"stHorizontalBlock\"]:has(.cr-card-marker) div[data-testid=\"stButton\"] > button p, div[data-testid=\"stHorizontalBlock\"]:has(.cr-card-marker) div[data-testid=\"stButton\"] > button span { font-size: 14px !important; line-height: 1 !important; margin: 0 !important; }"
        "@media screen and (max-width: 480px) {"
        ".main .block-container { padding-left: 6px !important; padding-right: 6px !important; padding-bottom: 5.5rem !important; }"
        "[data-testid=\"stHorizontalBlock\"]:not(:has(.cr-card-marker)) { display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; gap: 6px !important; width: 100% !important; }"
        "[data-testid=\"stHorizontalBlock\"]:not(:has(.cr-card-marker)) > div { flex: 1 1 0 !important; min-width: 0 !important; }"
        ".cr-kpi-lbl { font-size: 0.58rem; }"
        ".cr-kpi-val { font-size: 0.68rem; }"
        ".title-text, .balance-text { font-size: 13px; }"
        ".detail-label, .detail-value, .sub-left, .sub-right, .sub-right-borc, .sub-right-notr { font-size: 12px; }"
        "}"
        "</style>",
        unsafe_allow_html=True,
    )


def _hareket_turu_sinifi(tur_str: str, kaynak_str: str = "") -> str:
    tur_cf = str(tur_str or "").casefold()
    kaynak = str(kaynak_str or "")
    if kaynak in ("tahsilatlar", "odemeler", "kasa_hareketleri") or any(
        k in tur_cf for k in ("kasa", "tahsilat", "ödeme", "odeme")
    ):
        return "Tahsilat / Ödeme / Kasa"
    return "Faturalar / Belgeler"


def cari_raporlarim_bileseni():
    _inject_styles()

    if "cr_acik_cari" not in st.session_state:
        st.session_state.cr_acik_cari = None
    if "cr_tum_hareket_acik" not in st.session_state:
        st.session_state.cr_tum_hareket_acik = {}
    if st.session_state.get("cr_arama_sifirla"):
        st.session_state["cr_arama"] = ""
        st.session_state["cr_arama_sifirla"] = False

    st.markdown(
        "<h2 style='margin: 2px 0 8px 0; font-size: 20px; font-weight: 800; color: #0f172a;'>Cari Raporlarım</h2>",
        unsafe_allow_html=True,
    )

    hareketler, firma_ozet, sayimlar = _hareketleri_yukle()

    if not hareketler or not firma_ozet:
        st.info(f"Henüz cari hareket kaydı bulunamadı. (Veritabanı: {Path(DB_PATH_STR).name})")
        if sayimlar:
            ozet_satir = ", ".join(f"{k}: {v}" for k, v in sayimlar.items())
            st.caption(f"Tablo satır sayıları → {ozet_satir}")
        return

    sirali_firmalar = sorted(firma_ozet.values(), key=lambda x: x["unvan"].casefold())
    firma_listesi = ["Tüm Cariler"] + [
        f"{v['unvan']} ({v['cari_kod']})" if v["cari_kod"] else v["unvan"]
        for v in sirali_firmalar
    ]
    firma_secim_map = {"Tüm Cariler": None}
    for v in sirali_firmalar:
        etiket = f"{v['unvan']} ({v['cari_kod']})" if v["cari_kod"] else v["unvan"]
        firma_secim_map[etiket] = v["firma_key"]

    col_u1, col_u2 = st.columns([1.4, 0.6])
    with col_u1:
        secili_cari_etiket = st.selectbox("Cari Seç", firma_listesi, key="cr_cari_sec")
    with col_u2:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if st.button("🔄 Yenile", use_container_width=True, key="cr_yenile_btn"):
            st.session_state["cr_arama_sifirla"] = True
            st.rerun()

    arama = st.text_input(
        "Cari / Hareket / Belge Ara",
        placeholder="Ünvan, cari kodu, belge/makbuz no veya açıklama...",
        key="cr_arama",
    ).strip().casefold()

    col_f1, col_f2 = st.columns(2)
    with col_f1:
        tur_filtre = st.selectbox(
            "Hareket Türü",
            ["Tümü", "Faturalar / Belgeler", "Tahsilat / Ödeme / Kasa"],
            key="cr_tur_filtre",
        )
    with col_f2:
        vade_filtre = st.selectbox(
            "Vade Durumu",
            ["Tümü", "Vadesi Geçmiş", "Vadesi Yaklaşıyor"],
            key="cr_vade_filtre",
        )

    tarih_filtre_aktif = st.checkbox("Tarih Aralığı Filtrele", value=False, key="cr_tarih_aktif")
    bas_tarih = None
    bit_tarih = None
    if tarih_filtre_aktif:
        col_d1, col_d2 = st.columns(2)
        with col_d1:
            bas_tarih = st.date_input("Başlangıç", value=date.today().replace(day=1), format="DD.MM.YYYY", key="cr_bas_t")
        with col_d2:
            bit_tarih = st.date_input("Bitiş", value=date.today(), format="DD.MM.YYYY", key="cr_bit_t")
        if bas_tarih and bit_tarih and bas_tarih > bit_tarih:
            bas_tarih, bit_tarih = bit_tarih, bas_tarih

    secili_firma_key = firma_secim_map.get(secili_cari_etiket)
    bugun = date.today()

    filtrelenmis_firmalar: list[dict] = []
    filtrelenmis_hareketler: list[dict] = []

    for f_info in sirali_firmalar:
        fk = f_info["firma_key"]
        if secili_firma_key and fk != secili_firma_key:
            continue

        cari_uygun_hareketler: list[dict] = []
        for ch in f_info["hareketler"]:
            if tur_filtre != "Tümü" and _hareket_turu_sinifi(ch["tur"]) != tur_filtre:
                continue
            if tarih_filtre_aktif and ch.get("tarih_obj"):
                if bas_tarih and ch["tarih_obj"] < bas_tarih:
                    continue
                if bit_tarih and ch["tarih_obj"] > bit_tarih:
                    continue
            if vade_filtre != "Tümü":
                vade_d = ch.get("vade_obj")
                if not vade_d:
                    continue
                fark_gun = (bugun - vade_d).days
                if vade_filtre == "Vadesi Geçmiş" and fark_gun <= 0:
                    continue
                if vade_filtre == "Vadesi Yaklaşıyor" and not (0 <= fark_gun <= 5):
                    continue
            if arama:
                birlesik_h = (
                    f"{f_info['unvan']} {f_info['cari_kod']} {ch['belge_no']} {ch['tur']} {ch['aciklama']}"
                ).casefold()
                birlesik_f = f"{f_info['unvan']} {f_info['cari_kod']} {f_info['detay']}".casefold()
                if arama not in birlesik_h and arama not in birlesik_f:
                    continue
            cari_uygun_hareketler.append(ch)

        if arama and not cari_uygun_hareketler:
            birlesik_f = f"{f_info['unvan']} {f_info['cari_kod']} {f_info['detay']}".casefold()
            if arama not in birlesik_f:
                continue
            cari_uygun_hareketler = list(f_info["hareketler"])

        if (tur_filtre != "Tümü" or tarih_filtre_aktif or vade_filtre != "Tümü") and not cari_uygun_hareketler:
            continue

        kopya_firma = dict(f_info)
        kopya_firma["gorunen_hareketler"] = cari_uygun_hareketler
        filtrelenmis_firmalar.append(kopya_firma)

        for ch in cari_uygun_hareketler:
            filtrelenmis_hareketler.append(
                {
                    "unvan": f_info["unvan"],
                    "cari_kod": f_info["cari_kod"],
                    "fis_no": ch["belge_no"],
                    "tarih": ch["tarih"],
                    "tur": ch["tur"],
                    "borc": ch["borc"],
                    "alacak": ch["alacak"],
                    "bakiye_mutlak": abs(ch["kalan_bakiye"]),
                    "ba": "Alacak" if ch["kalan_bakiye"] > 0.005 else ("Borç" if ch["kalan_bakiye"] < -0.005 else "-"),
                    "aciklama": ch["aciklama"],
                }
            )

    toplam_borc = sum(x["borc"] for x in filtrelenmis_hareketler)
    toplam_alacak = sum(x["alacak"] for x in filtrelenmis_hareketler)
    net_fark = toplam_alacak - toplam_borc

    if secili_firma_key and secili_firma_key in firma_ozet:
        f_info = firma_ozet[secili_firma_key]
        net_cari = f_info["net_bakiye"]
        durum_rozet = "Alacaklı" if net_cari > 0.005 else ("Borçlu" if net_cari < -0.005 else "Dengede")
        detay_satir = f" • {html.escape(f_info['detay'])}" if f_info["detay"] else ""
        st.markdown(
            f"<div class='cr-aciklama'><b>Seçili Cari:</b> {html.escape(f_info['unvan'])} "
            f"({durum_rozet}: <b>{_fmt_tl(abs(net_cari))}</b>){detay_satir}</div>",
            unsafe_allow_html=True,
        )

    st.markdown(
        f"<div class='cr-kpi-grid'>"
        f"<div class='cr-kpi'><div class='cr-kpi-lbl'>Toplam Borç</div><div class='cr-kpi-val cr-borc'>{_fmt_tl(toplam_borc)}</div></div>"
        f"<div class='cr-kpi'><div class='cr-kpi-lbl'>Toplam Alacak</div><div class='cr-kpi-val cr-alacak'>{_fmt_tl(toplam_alacak)}</div></div>"
        f"<div class='cr-kpi'><div class='cr-kpi-lbl'>Net Fark</div><div class='cr-kpi-val cr-net'>{_fmt_tl(net_fark)}</div></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    if not filtrelenmis_firmalar:
        st.warning("Seçili filtrelere uygun cari veya hareket bulunamadı.")
        return

    gorunum = st.radio(
        "Görünüm",
        ["Kart Listesi", "Özet Tablo"],
        index=0,
        horizontal=True,
        key="cr_gorunum",
    )

    if gorunum == "Özet Tablo":
        tablo_satirlari = [
            {
                "Ünvan": x["unvan"],
                "Belge/Fiş": x["fis_no"],
                "Tarih": x["tarih"],
                "Tür": x["tur"],
                "Borç": _fmt_sayi(x["borc"]),
                "Alacak": _fmt_sayi(x["alacak"]),
                "Bakiye": _fmt_sayi(x["bakiye_mutlak"]),
                "B/A": x["ba"],
                "Açıklama": x["aciklama"],
            }
            for x in filtrelenmis_hareketler
        ]
        st.dataframe(tablo_satirlari, use_container_width=True, hide_index=True)
    else:
        for idx_f, f_item in enumerate(filtrelenmis_firmalar):
            fk = f_item["firma_key"]
            ekstre_acik = st.session_state.cr_acik_cari == fk
            tum_hareket_acik = bool(st.session_state.cr_tum_hareket_acik.get(fk, False))

            net_firma = f_item["net_bakiye"]
            bakiye_gosterim = _fmt_bakiye_etiket(net_firma)

            son_b = f_item["son_borc"]
            son_a = f_item["son_alacak"]
            if son_a > 0 and son_b == 0:
                yon_html = f"<span class='sub-right'>▲ Azalan: {_fmt_tl(son_a)}</span>"
            elif son_b > 0 and son_a == 0:
                yon_html = f"<span class='sub-right-borc'>▼ Borç: {_fmt_tl(son_b)}</span>"
            else:
                yon_html = f"<span class='sub-right-notr'>{_fmt_bakiye_etiket(net_firma)}</span>"

            ekstre_html = ""
            if ekstre_acik:
                d_borc = f_item["borc"]
                d_alacak = f_item["alacak"]
                d_net_etiket = _fmt_bakiye_etiket(net_firma)
                unvan_esc = html.escape(f_item["unvan"])

                ekstre_html = (
                    f"<div class='ekstre-box'>"
                    f"<div class='ekstre-title'>{unvan_esc} — Detaylı Ekstre ({f_item['hareket_sayisi']} işlem)</div>"
                    f"<div class='summary-grid'>"
                    f"<div class='summary-item'><div class='summary-label'>Toplam Borç</div><div class='val-borc'>{_fmt_tl(d_borc)}</div></div>"
                    f"<div class='summary-item'><div class='summary-label'>Ödenen / Düşülen</div><div class='val-alacak'>{_fmt_tl(d_alacak)}</div></div>"
                    f"<div class='summary-item'><div class='summary-label'>Kalan Bakiye</div><div class='val-net'>{html.escape(d_net_etiket)}</div></div>"
                    f"</div>"
                    f"</div>"
                )

            vade_satir_html = ""
            if f_item["son_vade"]:
                vade_satir_html = (
                    f"<div class='row-between'>"
                    f"<span class='detail-label'>Son Vade</span>"
                    f"<span class='detail-value'>{html.escape(_tarih_tr(f_item['son_vade']))}</span>"
                    f"</div>"
                )
            # Mevcut satır:
# col_kart, col_ikon = st.columns([1, 0.14])

# Güncel satır (Ortalamak için):
            col_kart, col_ikon = st.columns([1, 0.14], vertical_alignment="center")



            
            with col_kart:
                kart_html = (
                    f"<div class='cr-card-marker'></div>"
                    f"<div class='cr-title-group'>"
                    f"<span class='title-text'>{html.escape(str(f_item['unvan']))}</span>"
                    f"<span class='balance-text'>{html.escape(bakiye_gosterim)}</span>"
                    f"</div>"
                    f"<div style='height: 10px;'></div>"
                    f"<div class='row-between cr-sub-divider-row'>"
                    f"<span class='sub-left'>{html.escape(_tarih_tr(f_item['son_tarih']))} • {f_item['hareket_sayisi']} işlem</span>"
                    f"{yon_html}"
                    f"</div>"
                    f"<div class='row-between'>"
                    f"<span class='detail-label'>Son İşlem</span>"
                    f"<span class='detail-value'>{html.escape(str(f_item['son_tur'] or '-'))}</span>"
                    f"</div>"
                    f"<div class='row-between'>"
                    f"<span class='detail-label'>Son Belge No</span>"
                    f"<span class='detail-value'>{html.escape(str(f_item['son_belge_no'] or '-'))}</span>"
                    f"</div>"
                    f"{vade_satir_html}"
                    f"<div class='row-between'>"
                    f"<span class='detail-label'>Son Açıklama</span>"
                    f"<span class='detail-value'>{html.escape(str(f_item['son_aciklama'] or '-'))}</span>"
                    f"</div>"
                    f"{ekstre_html}"
                )
                st.markdown(kart_html, unsafe_allow_html=True)
                    # 5. fotoğraftaki kart çizdirme satırının hemen altı:
                st.markdown(kart_html, unsafe_allow_html=True)

    # --- ESKİ BLOĞU SİLİP BUNU YAPIŞTIR ---
            with col_ikon:
                 ikon = "▲" if ekstre_acik else "▼"
                 if st.button(ikon, key=f"cr_eks_btn_{fk}_{idx_f}", use_container_width=True):
                     st.session_state.cr_acik_cari = None if ekstre_acik else fk
                     st.rerun()
    # ---------------------------------------

    


        

            if ekstre_acik:
                tum_sirali_ters = list(reversed(f_item["gorunen_hareketler"]))
                gosterilecek_hareketler = (
                    tum_sirali_ters if tum_hareket_acik else tum_sirali_ters[:VARSAYILAN_EKSTRE_LIMIT]
                )

                for ch in gosterilecek_hareketler:
                    if ch["borc"] > 0:
                        tutar_html = f"<span style='color:#dc2626; font-weight:700;'>Borç: {_fmt_tl(ch['borc'])}</span>"
                    else:
                        tutar_html = f"<span style='color:#16a34a; font-weight:700;'>Düşülen: {_fmt_tl(ch['alacak'])}</span>"

                    ekstra_bilgi = []
                    if ch.get("vade"):
                        ekstra_bilgi.append(f"Vade: {html.escape(str(ch['vade']))}")
                    if ch.get("odeme_yontemi"):
                        ekstra_bilgi.append(html.escape(str(ch["odeme_yontemi"])))
                    if ch.get("aciklama"):
                        ekstra_bilgi.append(html.escape(str(ch["aciklama"])))
                    alt_metin = " • ".join(ekstra_bilgi)

                    kalem_html = ""
                    if ch.get("kalemler"):
                        kalem_satirlari = "<br>".join(f"• {html.escape(str(k))}" for k in ch["kalemler"])
                        kalem_html = f"<div class='cr-kalem-tag'>{kalem_satirlari}</div>"

                    st.markdown(
                        f"<div class='cr-eks-row'>"
                        f"<div style='display:flex; justify-content:space-between; gap:6px; align-items:center; font-size:10.5px;'>"
                        f"<span style='font-weight:700; color:#111827;'>{html.escape(str(ch['tur']))} • <span style='color:#1b4d5c;'>{html.escape(str(ch['belge_no']))}</span></span>"
                        f"{tutar_html}"
                        f"</div>"
                        f"<div style='display:flex; justify-content:space-between; gap:6px; align-items:center; font-size:9px; color:#6b7280; margin-top:3px;'>"
                        f"<span>📅 {html.escape(str(ch['tarih']))} {('• ' + alt_metin) if alt_metin else ''}</span>"
                        f"<span style='font-weight:700; color:#374151; white-space:nowrap;'>Bakiye: {html.escape(_fmt_bakiye_etiket(ch['kalan_bakiye']))}</span>"
                        f"</div>"
                        f"{kalem_html}"
                        f"</div>",
                        unsafe_allow_html=True,
                    )

                if len(tum_sirali_ters) > VARSAYILAN_EKSTRE_LIMIT:
                    buton_etiketi = (
                        "Son 5 Hareketi Göster"
                        if tum_hareket_acik
                        else f"Tüm Hareketleri Göster ({len(tum_sirali_ters)} işlem)"
                    )
                    if st.button(buton_etiketi, key=f"cr_tum_h_{fk}_{idx_f}", use_container_width=True):
                        st.session_state.cr_tum_hareket_acik[fk] = not tum_hareket_acik
                        st.rerun()

                df_eks = pd.DataFrame([
                    {
                        "Tarih": ch["tarih"],
                        "İşlem Türü": ch["tur"],
                        "Belge No": ch["belge_no"],
                        "Açıklama": ch["aciklama"],
                        "Vade": ch["vade"],
                        "Ödeme Yöntemi": ch["odeme_yontemi"],
                        "Kalemler": " | ".join(ch["kalemler"]),
                        "Borç (TL)": ch["borc"],
                        "Düşülen (TL)": ch["alacak"],
                        "Yürüyen Bakiye (TL)": ch["kalan_bakiye"],
                    }
                    for ch in f_item["hareketler"]
                ])
                csv_eks_buf = io.StringIO()
                df_eks.to_csv(csv_eks_buf, index=False, sep=";")
                st.download_button(
                    label="📥 Ayrıntılı Ekstreyi CSV İndir",
                    data=csv_eks_buf.getvalue().encode("utf-8-sig"),
                    file_name=f"{f_item['cari_kod'] or 'cari'}_ekstre.csv",
                    mime="text/csv",
                    key=f"cr_eks_csv_{fk}_{idx_f}",
                    use_container_width=True,
                )

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf, delimiter=";")
    writer.writerow(["Unvan", "Cari Kodu", "Belge No", "Tarih", "Islem Turu", "Borc", "Dusulen", "Bakiye", "B/A", "Aciklama"])
    for h in filtrelenmis_hareketler:
        writer.writerow(
            [
                h["unvan"],
                h["cari_kod"],
                h["fis_no"],
                h["tarih"],
                h["tur"],
                _fmt_sayi(h["borc"]),
                _fmt_sayi(h["alacak"]),
                _fmt_sayi(h["bakiye_mutlak"]),
                h["ba"],
                h["aciklama"],
            ]
        )

    st.download_button(
        "📥 Cari Ekstre CSV İndir",
        data=csv_buf.getvalue().encode("utf-8-sig"),
        file_name="cari_ekstre.csv",
        mime="text/csv",
        use_container_width=True,
        key="cr_csv_btn",
    )


cari_raporlari_bileseni = cari_raporlarim_bileseni

if __name__ == "__main__":
    st.set_page_config(page_title="Cari Raporlarım", layout="centered")
    cari_raporlarim_bileseni()
