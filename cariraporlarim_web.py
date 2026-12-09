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
        "muhasebe_stok.db",
        "stok_takip.db",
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
        return BASE_DIR / "muhasebe_stok.db", {}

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
    return f"{'-' if neg else ''}{s} ₺"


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
    tur_cf: str,
    fis_cf: str,
    borc_tutar: float,
    alacak_tutar: float,
    mevcut_bakiye: float,
) -> float:
    """Alacak/tahsilat/alış/giriş (+), borç/ödeme/satış/çıkış (-) etki üretir."""
    tur = str(tur_cf or "").casefold()
    fis = str(fis_cf or "").strip().upper()
    b_t = abs(_safe_float(borc_tutar, 0.0))
    a_t = abs(_safe_float(alacak_tutar, 0.0))
    degisim = 0.0

    if a_t > 0 and b_t == 0:
        if any(k in tur for k in ("ödeme", "odeme", "kasa çıkış", "kasa cikis", "çıkış", "cikis")) or fis.startswith("ODM-"):
            degisim -= a_t
        else:
            degisim += a_t
    elif b_t > 0 and a_t == 0:
        if any(k in tur for k in ("alış", "alis", "tahsilat", "kasa giriş", "kasa giris", "giriş", "giris")) or fis.startswith("THS-"):
            degisim += b_t
        else:
            degisim -= b_t
    else:
        degisim += a_t - b_t

    return float(mevcut_bakiye or 0.0) + degisim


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
    firma_ozet: dict[str, dict] = {}

    for h in hareketler:
        fk = h["firma_key"]
        onceki = firma_bakiyeleri.get(fk, 0.0)
        yeni_bakiye = _satir_bakiye_adimi(
            h["tur"].casefold(),
            h["fis_no"].upper(),
            h["borc_giris"],
            h["alacak_giris"],
            onceki,
        )
        firma_bakiyeleri[fk] = yeni_bakiye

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
                "hareket_sayisi": 0,
                "hareketler": [],
            }
        firma_ozet[fk]["borc"] += borc_adim
        firma_ozet[fk]["alacak"] += alacak_adim
        firma_ozet[fk]["net_bakiye"] = yeni_bakiye
        firma_ozet[fk]["hareket_sayisi"] += 1
        firma_ozet[fk]["hareketler"].append(
            {
                "tarih": _tarih_tr(h["tarih"]),
                "tur": h["tur"],
                "belge_no": h["fis_no"],
                "aciklama": h["aciklama"],
                "vade": _tarih_tr(h["vade"]),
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
        "* { box-sizing: border-box !important; }"
        "html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; }"
        ".main .block-container { max-width: 100% !important; padding-left: 0.75rem !important; padding-right: 0.75rem !important; padding-bottom: 5.5rem !important; }"
        ".cr-kpi-grid { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 0.5rem; margin: 0.45rem 0 0.85rem 0; }"
        ".cr-kpi { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 0.68rem 0.55rem; text-align: center; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04); min-width: 0; }"
        ".cr-kpi-lbl { font-size: 0.68rem; font-weight: 700; color: #64748b; margin-bottom: 0.2rem; }"
        ".cr-kpi-val { font-size: 0.88rem; font-weight: 800; font-variant-numeric: tabular-nums; white-space: nowrap; }"
        ".cr-borc { color: #dc2626; }"
        ".cr-alacak { color: #16a34a; }"
        ".cr-net { color: #1e293b; }"
        ".cr-kart { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 0.75rem 0.85rem; margin-bottom: 0.55rem; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04); }"
        ".cr-ust { display: flex; justify-content: space-between; align-items: flex-start; gap: 0.5rem; }"
        ".cr-unvan { font-size: 0.92rem; font-weight: 800; color: #0f172a; word-break: break-word; }"
        ".cr-bakiye-borc { font-size: 0.86rem; font-weight: 800; color: #dc2626; background: #fee2e2; padding: 0.2rem 0.5rem; border-radius: 8px; white-space: nowrap; font-variant-numeric: tabular-nums; }"
        ".cr-bakiye-alacak { font-size: 0.86rem; font-weight: 800; color: #15803d; background: #dcfce7; padding: 0.2rem 0.5rem; border-radius: 8px; white-space: nowrap; font-variant-numeric: tabular-nums; }"
        ".cr-bakiye-dengede { font-size: 0.84rem; font-weight: 800; color: #475569; background: #f1f5f9; padding: 0.2rem 0.5rem; border-radius: 8px; white-space: nowrap; font-variant-numeric: tabular-nums; }"
        ".cr-meta { display: flex; flex-wrap: wrap; gap: 0.35rem; margin-top: 0.35rem; font-size: 0.72rem; color: #475569; }"
        ".cr-etiket { background: #f1f5f9; color: #334155; font-weight: 700; padding: 0.14rem 0.48rem; border-radius: 6px; }"
        ".cr-aciklama { font-size: 0.76rem; color: #64748b; margin-top: 0.35rem; word-break: break-word; }"
        ".cr-eks-box { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; padding: 10px; margin-top: 8px; }"
        ".cr-eks-ozet { display: flex; justify-content: space-between; gap: 6px; background: #eef4f6; border-radius: 8px; padding: 7px 8px; margin-bottom: 8px; font-size: 11px; text-align: center; }"
        ".cr-eks-ozet > div { flex: 1; min-width: 0; }"
        ".cr-eks-row { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 8px 10px; margin-bottom: 6px; }"
        ".cr-kalem-tag { font-size: 11px; color: #334155; background: #f1f5f9; border-radius: 6px; padding: 3px 7px; margin-top: 4px; word-break: break-word; }"
        "@media screen and (max-width: 480px) {"
        ".main .block-container { padding-left: 6px !important; padding-right: 6px !important; padding-bottom: 5.5rem !important; }"
        "[data-testid=\"stHorizontalBlock\"] { display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; gap: 6px !important; width: 100% !important; }"
        "[data-testid=\"stHorizontalBlock\"] > div { flex: 1 1 0 !important; min-width: 0 !important; }"
        ".cr-kpi-lbl { font-size: 0.64rem; }"
        ".cr-kpi-val { font-size: 0.75rem; }"
        ".cr-unvan { font-size: 0.84rem; }"
        ".cr-bakiye-borc, .cr-bakiye-alacak, .cr-bakiye-dengede { font-size: 0.76rem; padding: 0.16rem 0.42rem; }"
        "}"
        "</style>",
        unsafe_allow_html=True,
    )


def _hareket_turu_sinifi(h: dict) -> str:
    tur_cf = str(h.get("tur") or "").casefold()
    kaynak = str(h.get("kaynak") or "")
    if kaynak in ("tahsilatlar", "odemeler", "kasa_hareketleri") or any(
        k in tur_cf for k in ("kasa", "tahsilat", "ödeme", "odeme")
    ):
        return "Tahsilat / Ödeme / Kasa"
    return "Faturalar / Belgeler"


def cari_raporlarim_bileseni():
    _inject_styles()

    if "cr_acik_cari" not in st.session_state:
        st.session_state.cr_acik_cari = None
    if st.session_state.get("cr_arama_sifirla"):
        st.session_state["cr_arama"] = ""
        st.session_state["cr_arama_sifirla"] = False

    st.markdown(
        "<h2 style='margin: 2px 0 8px 0; font-size: 22px; font-weight: 800; color: #0f172a;'>Cari Raporlarım</h2>",
        unsafe_allow_html=True,
    )

    hareketler, firma_ozet, sayimlar = _hareketleri_yukle()

    if not hareketler:
        st.info(f"Henüz cari hareket kaydı bulunamadı. (Veritabanı: {Path(DB_PATH_STR).name})")
        if sayimlar:
            ozet_satir = ", ".join(f"{k}: {v}" for k, v in sayimlar.items())
            st.caption(f"Tablo satır sayıları → {ozet_satir}")
        return

    firma_listesi = ["Tüm Cariler"] + [
        f"{v['unvan']} ({v['cari_kod']})" if v["cari_kod"] else v["unvan"]
        for v in sorted(firma_ozet.values(), key=lambda x: x["unvan"].casefold())
    ]
    firma_secim_map = {"Tüm Cariler": None}
    for v in sorted(firma_ozet.values(), key=lambda x: x["unvan"].casefold()):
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
        "Hareket / Belge / Açıklama Ara",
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
    filtrelenmis: list[dict] = []

    for h in hareketler:
        if secili_firma_key and h["firma_key"] != secili_firma_key:
            continue
        if tur_filtre != "Tümü" and _hareket_turu_sinifi(h) != tur_filtre:
            continue
        if tarih_filtre_aktif and h["tarih"]:
            if bas_tarih and h["tarih"] < bas_tarih:
                continue
            if bit_tarih and h["tarih"] > bit_tarih:
                continue
        if vade_filtre != "Tümü":
            vade_d = h.get("vade")
            if not vade_d:
                continue
            fark_gun = (bugun - vade_d).days
            if vade_filtre == "Vadesi Geçmiş" and fark_gun <= 0:
                continue
            if vade_filtre == "Vadesi Yaklaşıyor" and not (0 <= fark_gun <= 5):
                continue
        if arama:
            birlesik = f"{h['unvan']} {h['cari_kod']} {h['fis_no']} {h['tur']} {h['aciklama']}".casefold()
            if arama not in birlesik:
                continue
        filtrelenmis.append(h)

    toplam_borc = sum(x["borc_adim"] for x in filtrelenmis)
    toplam_alacak = sum(x["alacak_adim"] for x in filtrelenmis)
    net_fark = toplam_alacak - toplam_borc

    if secili_firma_key and secili_firma_key in firma_ozet:
        f_info = firma_ozet[secili_firma_key]
        net_cari = f_info["net_bakiye"]
        durum_rozet = "Alacaklı" if net_cari > 0.005 else ("Borçlu" if net_cari < -0.005 else "Dengede")
        detay_satir = f" • {html.escape(f_info['detay'])}" if f_info["detay"] else ""
        st.markdown(
            f"<div class='cr-aciklama' style='margin-bottom: 6px;'><b>Seçili Cari:</b> {html.escape(f_info['unvan'])} "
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

    if not filtrelenmis:
        st.warning("Seçili filtrelere uygun cari hareket bulunamadı.")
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
                "Tarih": _tarih_tr(x["tarih"]),
                "Tür": x["tur"],
                "Borç": _fmt_sayi(x["borc_adim"]),
                "Alacak": _fmt_sayi(x["alacak_adim"]),
                "Bakiye": _fmt_sayi(x["bakiye_mutlak"]),
                "B/A": x["ba"],
                "Açıklama": x["aciklama"],
            }
            for x in filtrelenmis
        ]
        st.dataframe(tablo_satirlari, use_container_width=True, hide_index=True)
    else:
        for idx_h, h in enumerate(filtrelenmis):
            fk = h["firma_key"]
            ba = h["ba"]
            if ba == "Borç":
                b_sinif = "cr-bakiye-borc"
                b_metin = f"Borç: {_fmt_tl(h['bakiye_mutlak'])}"
            elif ba == "Alacak":
                b_sinif = "cr-bakiye-alacak"
                b_metin = f"Alacak: {_fmt_tl(h['bakiye_mutlak'])}"
            else:
                b_sinif = "cr-bakiye-dengede"
                b_metin = f"Bakiye: {_fmt_tl(h['bakiye_mutlak'])}"

            tutar_rozetleri = []
            if h["borc_adim"] > 0:
                tutar_rozetleri.append(f"<span class='cr-etiket'>🔴 Borç: {_fmt_tl(h['borc_adim'])}</span>")
            if h["alacak_adim"] > 0:
                tutar_rozetleri.append(f"<span class='cr-etiket'>🟢 Alacak: {_fmt_tl(h['alacak_adim'])}</span>")

            fis_html = f"<span class='cr-etiket'>📄 {html.escape(h['fis_no'])}</span>" if h["fis_no"] else ""
            vade_html = f"<span class='cr-etiket'>⏳ Vade: {html.escape(_tarih_tr(h['vade']))}</span>" if h["vade"] else ""
            acik_html = f"<div class='cr-aciklama'>📝 {html.escape(h['aciklama'])}</div>" if h["aciklama"] else ""
            rozetler_html = "".join(tutar_rozetleri)

            ekstre_anahtari = f"{fk}::{idx_h}"
            acik_mi = st.session_state.cr_acik_cari == ekstre_anahtari

            with st.container(border=True):
                sol_kolon, sag_kolon = st.columns([1.45, 0.75], gap="small")
                with sol_kolon:
                    sol_html = (
                        f"<div class='cr-unvan'>{html.escape(h['unvan'])}</div>"
                        f"<div class='cr-meta'>"
                        f"<span class='cr-etiket'>📅 {html.escape(_tarih_tr(h['tarih']))}</span>"
                        f"<span class='cr-etiket'>{html.escape(h['tur'])}</span>"
                        f"{fis_html}{vade_html}{rozetler_html}"
                        f"</div>"
                        f"{acik_html}"
                    )
                    st.markdown(sol_html, unsafe_allow_html=True)
                with sag_kolon:
                    st.markdown(
                        f"<div style='display:flex; justify-content:flex-end; margin-bottom:6px;'>"
                        f"<div class='{b_sinif}'>{b_metin}</div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    btn_label = "Ekstreyi Kapat ▲" if acik_mi else "Ekstre Gör"
                    if st.button(
                        btn_label,
                        key=f"cr_eks_btn_{fk}_{idx_h}",
                        type="secondary" if acik_mi else "primary",
                        use_container_width=True,
                    ):
                        st.session_state.cr_acik_cari = None if acik_mi else ekstre_anahtari
                        st.rerun()

                if acik_mi and fk in firma_ozet:
                    c_ozet = firma_ozet[fk]
                    c_hareketler = c_ozet["hareketler"]
                    d_borc = sum(x["borc"] for x in c_hareketler)
                    d_alacak = sum(x["alacak"] for x in c_hareketler)
                    d_net = d_borc - d_alacak
                    unvan_esc = html.escape(c_ozet["unvan"])
                    kod_esc = html.escape(c_ozet["cari_kod"])

                    st.markdown(
                        f"<div class='cr-eks-box'>"
                        f"<div style='font-size:12.5px; font-weight:800; color:#1b4d5c; margin-bottom:6px;'>📄 {unvan_esc} ({kod_esc}) — Detaylı Ekstre</div>"
                        f"<div class='cr-eks-ozet'>"
                        f"<div><div style='color:#64748b;'>Dönem Borç</div><div style='font-weight:800; color:#b91c1c;'>{_fmt_tl(d_borc)}</div></div>"
                        f"<div><div style='color:#64748b;'>Dönem Alacak</div><div style='font-weight:800; color:#15803d;'>{_fmt_tl(d_alacak)}</div></div>"
                        f"<div><div style='color:#64748b;'>Hareket Neti</div><div style='font-weight:800; color:#0f172a;'>{_fmt_tl(d_net)}</div></div>"
                        f"</div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )

                    for ch in reversed(c_hareketler):
                        if ch["borc"] > 0:
                            tutar_html = f"<span style='color:#b91c1c; font-weight:800;'>Borç: {_fmt_tl(ch['borc'])}</span>"
                        else:
                            tutar_html = f"<span style='color:#15803d; font-weight:800;'>Alacak: {_fmt_tl(ch['alacak'])}</span>"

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
                            f"<div style='display:flex; justify-content:space-between; gap:6px; align-items:center; font-size:12.5px;'>"
                            f"<span style='font-weight:800; color:#0f172a;'>{html.escape(str(ch['tur']))} • <span style='color:#1b4d5c;'>{html.escape(str(ch['belge_no']))}</span></span>"
                            f"{tutar_html}"
                            f"</div>"
                            f"<div style='display:flex; justify-content:space-between; gap:6px; align-items:center; font-size:11px; color:#64748b; margin-top:3px;'>"
                            f"<span>📅 {html.escape(str(ch['tarih']))} {('• ' + alt_metin) if alt_metin else ''}</span>"
                            f"<span style='font-weight:700; color:#334155; white-space:nowrap;'>Bakiye: {_fmt_tl(ch['kalan_bakiye'])}</span>"
                            f"</div>"
                            f"{kalem_html}"
                            f"</div>",
                            unsafe_allow_html=True,
                        )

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
                            "Alacak (TL)": ch["alacak"],
                            "Yürüyen Bakiye (TL)": ch["kalan_bakiye"],
                        }
                        for ch in c_hareketler
                    ])
                    csv_eks_buf = io.StringIO()
                    df_eks.to_csv(csv_eks_buf, index=False, sep=";")
                    st.download_button(
                        label="📥 Ayrıntılı Ekstreyi CSV İndir",
                        data=csv_eks_buf.getvalue().encode("utf-8-sig"),
                        file_name=f"{c_ozet['cari_kod'] or 'cari'}_ekstre.csv",
                        mime="text/csv",
                        key=f"cr_eks_csv_{fk}_{idx_h}",
                        use_container_width=True,
                    )

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf, delimiter=";")
    writer.writerow(["Unvan", "Cari Kodu", "Belge No", "Tarih", "Islem Turu", "Borc", "Alacak", "Bakiye", "B/A", "Aciklama", "Vade"])
    for h in filtrelenmis:
        writer.writerow(
            [
                h["unvan"],
                h["cari_kod"],
                h["fis_no"],
                _tarih_tr(h["tarih"]),
                h["tur"],
                _fmt_sayi(h["borc_adim"]),
                _fmt_sayi(h["alacak_adim"]),
                _fmt_sayi(h["bakiye_mutlak"]),
                h["ba"],
                h["aciklama"],
                _tarih_tr(h["vade"]),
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