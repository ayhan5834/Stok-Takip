# -*- coding: utf-8 -*-
"""Mobil uyumlu Cari Raporlarım ekranı (cariraporlarim_web.py)."""
from __future__ import annotations

import csv
import html
import io
import sqlite3
import os
import json
import math
from decimal import Decimal
from datetime import date, datetime
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components

def _database_url():
    try:
        url = st.secrets.get("DATABASE_URL", "")
    except Exception:
        url = ""
    return str(url or os.environ.get("DATABASE_URL", "")).strip()


def _is_pg():
    return _database_url().startswith(("postgresql://", "postgres://"))


def _pg_connect():
    try:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(_database_url(),row_factory=dict_row,prepare_threshold=None)
    except ImportError:
        try:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            return psycopg2.connect(_database_url(),cursor_factory=RealDictCursor)
        except ImportError:
            raise RuntimeError("PostgreSQL için psycopg[binary] veya psycopg2-binary gereklidir.")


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
    """Dort temel islemle ayni SQLite dosyasindan rapor al."""
    yol = BASE_DIR / "stok_takip.db"
    if _is_pg():
        return yol, {}
    if not yol.is_file():
        return yol, {}
    conn = sqlite3.connect(str(yol), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        sayim = {t: _tablo_satir_sayisi(conn, t) for t in HAREKET_TABLOLARI}
        sayim["cariler"] = _tablo_satir_sayisi(conn, "cariler")
        return yol, sayim
    finally:
        conn.close()


DB_PATH, DB_SAYIMLARI = _veritabani_bul()
DB_PATH_STR = str(DB_PATH)


def _safe_float(val, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        if isinstance(val, (int, float)):
            return float(val) if math.isfinite(float(val)) else default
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


def _fmt_bakiye_etiket(val, grup="") -> str:
    num = _safe_float(val, 0.0)
    if abs(num) <= 0.005:
        return _fmt_tl(0.0)
    tedarikci = any(x in str(grup).casefold() for x in ("tedarik", "satıcı", "satici"))
    etiket = ("Borç" if num > 0 else "Avans / Alacak") if tedarikci else ("Alacak" if num > 0 else "Avans / Borç")
    return f"{_fmt_tl(abs(num))} {etiket}"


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


def _postgres_verilerini_oku():
    """PostgreSQL veri kaynağını değiştirmeyen, yalnızca okunur rapor görüntüsü."""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.create_function("LOWER", 1, lambda v: v.casefold() if isinstance(v,str) else v)
    conn = _pg_connect()
    cur = conn.cursor()
    try:
        cur.execute("""SELECT table_name FROM information_schema.tables
                       WHERE table_schema='public'""")
        available = {r["table_name"] for r in cur.fetchall()}
        for name in (*HAREKET_TABLOLARI, "cariler", "stok_giris_kalemleri",
                     "stok_cikis_kalemleri", "alis_fatura_kalemleri", "satis_fatura_kalemleri"):
            if name not in available:
                continue
            cur.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position""", (name,))
            columns = [r["column_name"] for r in cur.fetchall()]
            if not columns:
                continue
            colsql = ",".join('"'+c.replace('"','""')+'"' for c in columns)
            db.execute(f'CREATE TABLE "{name}" ({colsql})')
            cur.execute(f'SELECT {colsql} FROM public."{name}"')
            placeholders = ",".join("?" for _ in columns)
            for row in cur.fetchall():
                vals = [row[c] for c in columns]
                vals = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list))
                        else (str(v) if isinstance(v, (date, datetime, Decimal)) else v)
                        for v in vals]
                db.execute(f'INSERT INTO "{name}" VALUES ({placeholders})', vals)
        db.commit()
        return db
    except Exception:
        db.close()
        raise
    finally:
        cur.close()
        conn.close()


def _baglan(db_yol: str = DB_PATH_STR) -> sqlite3.Connection:
    if _is_pg():
        return _postgres_verilerini_oku()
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


def _satir_bakiye_adimi(kaynak: str, tur_cf: str, fis_cf: str,
                        borc_tutar: float, alacak_tutar: float,
                        mevcut_bakiye: float, alis_borc_gordu: bool,
                        kayitli_etki: float | None = None) -> tuple[float,bool]:
    """Cari kartıyla uyumlu: fatura (+), tahsilat/ödeme (-)."""
    kaynak = str(kaynak or "").casefold()
    tur = str(tur_cf or "").casefold()
    fis = str(fis_cf or "").upper()
    tutar = abs(_safe_float(borc_tutar)) + abs(_safe_float(alacak_tutar))
    if kaynak in ("odemeler","tahsilatlar") or fis.startswith(("ODM-","THS-")):
        return round(mevcut_bakiye - tutar,2), alis_borc_gordu
    if kaynak in ("stok_giris_belgeleri","alis_faturalari","stok_cikis_belgeleri","satis_faturalari") or fis.startswith(("ALS-","STS-")):
        return round(mevcut_bakiye + tutar,2), alis_borc_gordu
    if kaynak == "kasa_hareketleri":
        return mevcut_bakiye, alis_borc_gordu
    if kayitli_etki is not None:
        return round(mevcut_bakiye + kayitli_etki,2), alis_borc_gordu
    return round(mevcut_bakiye + alacak_tutar - borc_tutar,2), alis_borc_gordu


def _satis_hareketi_mi(tur_str: str, fis_no: str, kaynak_str: str = "") -> bool:
    kay = str(kaynak_str or "").strip().casefold()
    tur = str(tur_str or "").strip().casefold()
    fis = str(fis_no or "").strip().upper()
    return (
        kay in ("satis_faturalari", "stok_cikis_belgeleri")
        or fis.startswith("STS-")
        or any(k in tur for k in ("satış", "satis", "stok çıkış", "stok cikis"))
    )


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
    c_unvan_yedek = "unvan" if "unvan" in cols and c_unvan != "unvan" else None
    c_grubu = _kolon_bul(cols, ("grup", "grubu"))
    c_tel = _kolon_bul(cols, ("telefon",))
    c_ilce = _kolon_bul(cols, ("ilce",))
    c_il = _kolon_bul(cols, ("il",))
    c_bakiye = _kolon_bul(cols, ("bakiye",))

    sec = []
    if c_kod:
        sec.append(f'"{c_kod}" AS Kod')
    if c_unvan:
        if c_unvan_yedek:
            sec.append(f'COALESCE(NULLIF(TRIM("{c_unvan}"), \'\'), NULLIF(TRIM("{c_unvan_yedek}"), \'\'), \'\') AS Unvan')
        else:
            sec.append(f'COALESCE("{c_unvan}", \'\') AS Unvan')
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
        if unvan:
            cari_map[unvan.casefold()] = cari_map.get(
                anahtar,
                {"kod": kod, "unvan": unvan, "grup": "GENEL", "detay": detay, "bakiye": bakiye_val},
            )

    return cari_map, unvan_to_kod


def _hareketleri_yukle() -> tuple[list[dict], dict[str, dict], dict[str, int]]:
    global DB_PATH, DB_SAYIMLARI, DB_PATH_STR
    DB_PATH, DB_SAYIMLARI = _veritabani_bul()
    DB_PATH_STR = str(DB_PATH)

    conn = _baglan(DB_PATH_STR)
    if _is_pg():
        DB_SAYIMLARI = {t: _tablo_satir_sayisi(conn,t) for t in (*HAREKET_TABLOLARI,"cariler")}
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

        for _, r in enumerate(conn.execute('SELECT rowid AS rid, * FROM "cari_hareketler"').fetchall(), start=1):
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
                    "sira": int(_safe_float(d.get("rid"), 0)),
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

        for _, r in enumerate(conn.execute(f'SELECT rowid AS rid, * FROM "{tablo}"').fetchall(), start=1):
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
            ana_kayit_id = d.get("id") if d.get("id") is not None else d.get("rid")
            if kalem_var and kalem_fk and ana_kayit_id is not None:
                try:
                    for krow in conn.execute(
                        f'SELECT * FROM "{kalem_tablo}" WHERE "{kalem_fk}" = ?',
                        (ana_kayit_id,),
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
                    "sira": int(_safe_float(d.get("rid"), 0)) + 100000,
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

        for _, r in enumerate(conn.execute(f'SELECT rowid AS rid, * FROM "{tablo}"').fetchall(), start=1):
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
                    "kayitli_etki": None,
                    "aciklama": acik_birlesik,
                    "vade": _tarih_obj(d.get(c_vade)) if c_vade else None,
                    "sira": int(_safe_float(d.get("rid"), 0)) + 200000,
                    "kalemler": [],
                }
            )

    if False and _tablo_var_mi(conn, "kasa_hareketleri"):
        cols = _kolonlar(conn, "kasa_hareketleri")
        c_tarih = _kolon_bul(cols, ("tarih",))
        c_tur = _kolon_bul(cols, ("islem_turu",))
        c_kanal = _kolon_bul(cols, ("kanal", "odeme_yontemi", "odeme_kanali"))
        c_unvan = _kolon_bul(cols, ("cari_unvan",))
        c_ref = _kolon_bul(cols, ("referans_no", "belge_no"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_acik = _kolon_bul(cols, ("aciklama",))

        if c_tutar:
            for r in conn.execute('SELECT rowid AS rid, * FROM "kasa_hareketleri"').fetchall():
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
                        "sira": int(_safe_float(d.get("rid"), 0)) + 300000,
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
                "son_kaynak": h["kaynak"],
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
            firma_ozet[fk]["son_kaynak"] = h["kaynak"]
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
                "kaynak": h["kaynak"],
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

    for fk, ozet in firma_ozet.items():
        row = cari_map.get(fk, {})
        if row:
            kayitli = round(_safe_float(row.get("bakiye"), 0.0), 2)
            hesaplanan = round(ozet["net_bakiye"], 2)
            ozet["kayitli_bakiye"] = kayitli
            ozet["bakiye_farki"] = round(kayitli - hesaplanan, 2)
        else:
            ozet["kayitli_bakiye"] = None
            ozet["bakiye_farki"] = None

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
        """
        <style>
        .block-container,
        [data-testid="stAppViewBlockContainer"] {
            max-width: 620px !important;
            width: 100% !important;
            margin-left: auto !important;
            margin-right: auto !important;
            padding-top: 20px !important;
            padding-left: 14px !important;
            padding-right: 14px !important;
            padding-bottom: 96px !important;
        }
        .cr-kpi-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 8px;
            margin: 8px 0 12px 0;
        }
        .cr-kpi {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 10px 8px;
            text-align: center;
            box-shadow: 0 1px 4px rgba(15, 23, 42, 0.04);
            min-width: 0;
            overflow: hidden;
        }
        .cr-kpi-lbl {
            font-size: 11px;
            font-weight: 700;
            color: #64748b;
            margin-bottom: 3px;
        }
        .cr-kpi-val {
            font-size: clamp(12.5px, 3.5vw, 15px);
            font-weight: 800;
            font-variant-numeric: tabular-nums;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .cr-kpi-sub {
            font-size: 10.5px;
            font-weight: 600;
            color: #64748b;
            margin-top: 3px;
            white-space: normal;
            line-height: 1.25;
            overflow-wrap: anywhere;
        }
        .cr-borc { color: #dc2626; }
        .cr-alacak { color: #16a34a; }
        .cr-net { color: #0f172a; }

        details.cr-html-card {
            background: #ffffff;
            border: 1px solid #d1d5db;
            border-radius: 16px;
            padding: 15px 16px;
            margin-bottom: 12px;
            box-shadow: 0 3px 10px rgba(15, 23, 42, 0.05);
        }
        details.cr-html-card > summary {
            list-style: none;
            cursor: pointer;
            outline: none;
        }
        details.cr-html-card > summary::-webkit-details-marker {
            display: none;
        }
        .cr-top-bar {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 10px;
            margin-bottom: 10px;
        }
        .cr-unvan {
            font-size: 15.5px;
            font-weight: 800;
            color: #0f172a;
            line-height: 1.25;
        }
        .cr-sag-grup {
            display: flex;
            align-items: center;
            gap: 8px;
            flex-shrink: 0;
        }
        .cr-bakiye {
            font-size: 14.5px;
            font-weight: 800;
            color: #0f172a;
            white-space: nowrap;
            font-variant-numeric: tabular-nums;
        }
        .cr-ok-kutu {
            width: 34px;
            height: 34px;
            border-radius: 10px;
            border: 1px solid #cbd5e1;
            background: #ffffff;
            color: #475569;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            font-size: 17px;
            font-weight: 700;
            line-height: 1;
            transition: all 0.15s ease;
        }
        details.cr-html-card[open] > summary .cr-ok-kutu {
            transform: rotate(90deg);
            background: #f1f5f9;
            color: #0f172a;
        }
        .cr-sub-satir {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 10px;
            font-size: 13px;
            padding-bottom: 12px;
            margin-bottom: 14px;
            border-bottom: 1px solid #cbd5e1;
        }
        .cr-tarih {
            color: #64748b;
            font-weight: 500;
        }
        .cr-yon-alacak {
            color: #16a34a;
            font-weight: 700;
            white-space: nowrap;
        }
        .cr-yon-borc {
            color: #dc2626;
            font-weight: 700;
            white-space: nowrap;
        }
        .cr-yon-notr {
            color: #334155;
            font-weight: 700;
            white-space: nowrap;
        }
        .cr-kv {
            display: flex;
            justify-content: space-between;
            align-items: baseline;
            gap: 14px;
            font-size: 14px;
            margin-bottom: 10px;
        }
        .cr-kv:last-child {
            margin-bottom: 0;
        }
        .cr-lbl {
            color: #374151;
            font-weight: 500;
        }
        .cr-val {
            color: #0f172a;
            font-weight: 700;
            text-align: right;
            word-break: break-word;
        }

        .cr-ekstre-icerik {
            margin-top: 14px;
            padding-top: 14px;
            border-top: 1px solid #cbd5e1;
        }
        .cr-ekstre-ozet {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 12px;
            margin-bottom: 10px;
        }
        .cr-ekstre-baslik {
            font-size: 13px;
            font-weight: 800;
            color: #0f172a;
            margin-bottom: 10px;
            padding-bottom: 8px;
            border-bottom: 1px solid #e2e8f0;
        }
        .cr-ekstre-3 {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 8px;
            text-align: center;
        }
        .cr-ekstre-lbl {
            font-size: 11.5px;
            color: #64748b;
            margin-bottom: 3px;
        }
        .cr-ekstre-val {
            font-size: 13.5px;
            font-weight: 800;
            font-variant-numeric: tabular-nums;
        }
        .cr-hareket-satir {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 10px;
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #cbd5e1;
            border-radius: 10px;
            padding: 10px 12px;
            margin-bottom: 7px;
        }
        .cr-hs-borc { border-left-color: #dc2626; }
        .cr-hs-dusulen { border-left-color: #16a34a; }
        .cr-hs-sol { min-width: 0; flex: 1; }
        .cr-hs-baslik { font-size: 12.5px; font-weight: 800; color: #0f172a; }
        .cr-hs-belge { color: #0f766e; font-weight: 700; }
        .cr-hs-alt { font-size: 11px; color: #64748b; margin-top: 3px; }
        .cr-hs-kalem {
            font-size: 11px;
            color: #334155;
            background: #f1f5f9;
            border-radius: 6px;
            padding: 4px 8px;
            margin-top: 5px;
        }
        .cr-hs-sag { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
        .cr-hs-tutar-borc { font-size: 12.5px; font-weight: 800; color: #dc2626; }
        .cr-hs-tutar-dusulen { font-size: 12.5px; font-weight: 800; color: #16a34a; }
        .cr-hs-kalan { font-size: 11px; font-weight: 700; color: #334155; margin-top: 3px; }

        @media (max-width: 640px) {
            .block-container,
            [data-testid="stAppViewBlockContainer"] {
                max-width: 100% !important;
                padding-top: 14px !important;
                padding-left: 10px !important;
                padding-right: 10px !important;
                padding-bottom: 92px !important;
            }
            [data-testid="stHorizontalBlock"] {
                flex-wrap: wrap !important;
                gap: 8px !important;
            }
            [data-testid="stHorizontalBlock"] > [data-testid="column"] {
                flex: 1 1 100% !important;
                width: 100% !important;
                min-width: 100% !important;
            }
            details.cr-html-card {
                padding: 13px 14px;
            }
            .cr-top-bar {
                flex-wrap: wrap;
                gap: 8px;
            }
            .cr-unvan {
                font-size: 15px;
            }
            .cr-ekstre-3 {
                grid-template-columns: 1fr;
                gap: 6px;
                text-align: left;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _hareket_turu_sinifi(tur_str: str, kaynak_str: str = "") -> str:
    tur_cf = str(tur_str or "").casefold()
    kaynak = str(kaynak_str or "").casefold()
    if kaynak in ("tahsilatlar", "odemeler", "kasa_hareketleri") or any(
        k in tur_cf for k in ("kasa", "tahsilat", "ödeme", "odeme")
    ):
        return "Tahsilat / Ödeme / Kasa"
    return "Faturalar / Belgeler"


def cari_raporlarim_bileseni():
    _inject_styles()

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

    uyusmayanlar = [
        x for x in firma_ozet.values()
        if x.get("bakiye_farki") is not None and abs(x["bakiye_farki"]) > 0.01
    ]
    if uyusmayanlar:
        st.warning(
            f"{len(uyusmayanlar)} caride kayıtlı bakiye ile belgelerden hesaplanan "
            "bakiye farklı. Açılış bakiyesi veya eski kayıtlar kontrol edilmeli. "
            "Rapor hiçbir bakiyeyi otomatik değiştirmez."
        )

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
        placeholder="",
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
            if tur_filtre != "Tümü" and _hareket_turu_sinifi(ch["tur"], ch.get("kaynak", "")) != tur_filtre:
                continue
            if tarih_filtre_aktif:
                hareket_tarihi = ch.get("tarih_obj")
                if not hareket_tarihi:
                    continue
                if bas_tarih and hareket_tarihi < bas_tarih:
                    continue
                if bit_tarih and hareket_tarihi > bit_tarih:
                    continue
            if vade_filtre != "Tümü":
                vade_d = ch.get("vade_obj")
                if not vade_d:
                    continue
                fark_gun = (vade_d - bugun).days
                if vade_filtre == "Vadesi Geçmiş" and fark_gun >= 0:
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

        if (tur_filtre != "Tümü" or tarih_filtre_aktif or vade_filtre != "Tümü") and not cari_uygun_hareketler:
            continue

        kopya_firma = dict(f_info)
        kopya_firma["gorunen_hareketler"] = cari_uygun_hareketler
        filtrelenmis_firmalar.append(kopya_firma)

        for ch in cari_uygun_hareketler:
            filtrelenmis_hareketler.append(
                {
                    "kaynak": ch.get("kaynak", ""),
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

    def _tutar_buyuklugu(kayit: dict) -> float:
        b = _safe_float(kayit.get("borc"), 0.0)
        a = _safe_float(kayit.get("alacak"), 0.0)
        return b if b > 0 else a

    alis_toplam = 0.0
    satis_toplam = 0.0
    tahsilat_toplam = 0.0
    odeme_toplam = 0.0

    for x in filtrelenmis_hareketler:
        kay = str(x.get("kaynak") or "").strip().casefold()
        tur = str(x.get("tur") or "").strip().casefold()
        fis = str(x.get("fis_no") or "").strip().upper()
        tutar = _tutar_buyuklugu(x)

        if kay in ("alis_faturalari", "stok_giris_belgeleri") or fis.startswith("ALS-") or any(
            k in tur for k in ("alış", "alis", "stok giriş", "stok giris")
        ):
            alis_toplam += tutar
        elif _satis_hareketi_mi(tur, fis, kay):
            satis_toplam += tutar
        elif kay == "tahsilatlar" or fis.startswith("THS-") or "tahsilat" in tur:
            tahsilat_toplam += tutar
        elif kay == "odemeler" or fis.startswith("ODM-") or any(k in tur for k in ("ödeme", "odeme")):
            odeme_toplam += tutar
        elif kay == "kasa_hareketleri" or "kasa" in tur:
            if any(k in tur for k in ("çıkış", "cikis", "ödeme", "odeme", "gider")):
                odeme_toplam += tutar
            else:
                tahsilat_toplam += tutar
        else:
            alis_toplam += _safe_float(x.get("borc"), 0.0)
            satis_toplam += _safe_float(x.get("alacak"), 0.0)

    tahsilat_odeme_toplam = tahsilat_toplam + odeme_toplam
    # Ticari + nakit akışı net farkı: (Satış + Tahsilat) - (Alış + Ödeme)
    net_fark = (satis_toplam + tahsilat_toplam) - (alis_toplam + odeme_toplam)
    net_renk_sinif = "cr-alacak" if net_fark >= 0 else "cr-borc"

    st.markdown(
        f"""
        <div class="cr-kpi-grid">
            <div class="cr-kpi">
                <div class="cr-kpi-lbl">Alış Toplam</div>
                <div class="cr-kpi-val cr-borc">{_fmt_tl(alis_toplam)}</div>
            </div>
            <div class="cr-kpi">
                <div class="cr-kpi-lbl">Satış Toplam</div>
                <div class="cr-kpi-val cr-alacak">{_fmt_tl(satis_toplam)}</div>
            </div>
            <div class="cr-kpi">
                <div class="cr-kpi-lbl">Tahsilat / Ödeme</div>
                <div class="cr-kpi-val cr-net">{_fmt_tl(tahsilat_odeme_toplam)}</div>
                <div class="cr-kpi-sub">T: {_fmt_sayi(tahsilat_toplam)} · Ö: {_fmt_sayi(odeme_toplam)}</div>
            </div>
            <div class="cr-kpi">
                <div class="cr-kpi-lbl">Net Fark</div>
                <div class="cr-kpi-val {net_renk_sinif}">{_fmt_tl(net_fark)}</div>
            </div>
        </div>
        """,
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
                "Düşülen": _fmt_sayi(x["alacak"]),
                "Bakiye": _fmt_sayi(x["bakiye_mutlak"]),
                "B/A": x["ba"],
                "Açıklama": x["aciklama"],
            }
            for x in filtrelenmis_hareketler
        ]
        st.dataframe(tablo_satirlari, use_container_width=True, hide_index=True)
    else:
        for f_item in filtrelenmis_firmalar:
            net_firma = f_item["net_bakiye"]
            bakiye_gosterim = _fmt_tl(abs(net_firma))

            son_b = f_item["son_borc"]
            son_a = f_item["son_alacak"]
            son_satis_mi = _satis_hareketi_mi(
                f_item.get("son_tur", ""),
                f_item.get("son_belge_no", ""),
                f_item.get("son_kaynak", ""),
            )
            if son_a > 0 and son_b == 0:
                etiket = "Satış" if son_satis_mi else "Ödenen"
                yon_html = f"<span class='cr-yon-alacak'>▲ {etiket}: {_fmt_tl(son_a)}</span>"
            elif son_b > 0 and son_a == 0:
                yon_html = f"<span class='cr-yon-borc'>▼ Borç: {_fmt_tl(son_b)}</span>"
            else:
                yon_html = f"<span class='cr-yon-notr'>{html.escape(_fmt_bakiye_etiket(net_firma, f_item.get('grup', '')))}</span>"

            vade_html = (
                f"<div class='cr-kv'><span class='cr-lbl'>Son Vade</span>"
                f"<span class='cr-val'>{html.escape(_tarih_tr(f_item['son_vade']))}</span></div>"
                if f_item["son_vade"]
                else ""
            )

            tum_sirali_ters = list(reversed(f_item["gorunen_hareketler"]))
            hareket_kartlari_html = []
            for ch in tum_sirali_ters[:VARSAYILAN_EKSTRE_LIMIT]:
                borc_mi = ch["borc"] > 0
                hs_sinif = "cr-hs-borc" if borc_mi else "cr-hs-dusulen"
                tutar_sinif = "cr-hs-tutar-borc" if borc_mi else "cr-hs-tutar-dusulen"
                ch_satis_mi = _satis_hareketi_mi(
                    ch.get("tur", ""),
                    ch.get("belge_no", ""),
                    ch.get("kaynak", ""),
                )
                if borc_mi:
                    tutar_metin = f"Borç: {_fmt_tl(ch['borc'])}"
                elif ch_satis_mi:
                    tutar_metin = f"Satış: {_fmt_tl(ch['alacak'])}"
                else:
                    tutar_metin = f"Ödenen: {_fmt_tl(ch['alacak'])}"

                ekstra_bilgi = []
                if ch.get("vade"):
                    ekstra_bilgi.append(f"Vade: {html.escape(str(ch['vade']))}")
                if ch.get("aciklama"):
                    ekstra_bilgi.append(html.escape(str(ch["aciklama"])))
                alt_metin = " • ".join(ekstra_bilgi)

                kalem_html = (
                    f"<div class='cr-hs-kalem'>{'<br>'.join('• ' + html.escape(str(k)) for k in ch['kalemler'])}</div>"
                    if ch.get("kalemler")
                    else ""
                )

                hareket_kartlari_html.append(
                    f"<div class='cr-hareket-satir {hs_sinif}'>"
                    f"<div class='cr-hs-sol'>"
                    f"<div class='cr-hs-baslik'>{html.escape(str(ch['tur']))} <span class='cr-hs-belge'>• {html.escape(str(ch['belge_no']))}</span></div>"
                    f"<div class='cr-hs-alt'>📅 {html.escape(str(ch['tarih']))} {('• ' + alt_metin) if alt_metin else ''}</div>"
                    f"{kalem_html}"
                    f"</div>"
                    f"<div class='cr-hs-sag'>"
                    f"<div class='{tutar_sinif}'>{tutar_metin}</div>"
                    f"<div class='cr-hs-kalan'>{html.escape(_fmt_bakiye_etiket(ch['kalan_bakiye'], f_item.get('grup', '')))}</div>"
                    f"</div>"
                    f"</div>"
                )

            ekstre_detay_html = (
                f"<div class='cr-ekstre-icerik'>"
                f"<div class='cr-detay-ustbar'>"
                f"<button type='button' class='cr-detay-geri' data-cr-kapat='1'>← Listeye Dön</button>"
                f"<span class='cr-detay-ustbaslik'>{html.escape(str(f_item['unvan']))}</span>"
                f"</div>"
                f"<div class='cr-ekstre-ozet'>"
                f"<div class='cr-ekstre-baslik'>{html.escape(str(f_item['unvan']))} — Detaylı Ekstre ({f_item['hareket_sayisi']} işlem)</div>"
                f"<div class='cr-ekstre-3'>"
                f"<div><div class='cr-ekstre-lbl'>Toplam Borç</div><div class='cr-ekstre-val cr-borc'>{_fmt_tl(f_item['borc'])}</div></div>"
                f"<div><div class='cr-ekstre-lbl'>Alacak / Ödenen</div><div class='cr-ekstre-val cr-alacak'>{_fmt_tl(f_item['alacak'])}</div></div>"
                f"<div><div class='cr-ekstre-lbl'>Kalan Bakiye</div><div class='cr-ekstre-val cr-net'>{html.escape(_fmt_bakiye_etiket(net_firma, f_item.get('grup', '')))}</div></div>"
                f"</div>"
                f"</div>"
                f"{''.join(hareket_kartlari_html)}"
                f"</div>"
            )

            kart_tam_html = (
                f"<details class='cr-html-card'>"
                f"<summary>"
                f"<div class='cr-top-bar'>"
                f"<span class='cr-unvan'>{html.escape(str(f_item['unvan']))}</span>"
                f"<div class='cr-sag-grup'>"
                f"<span class='cr-bakiye'>{html.escape(bakiye_gosterim)}</span>"
                f"<span class='cr-ok-kutu'>›</span>"
                f"</div>"
                f"</div>"
                f"<div class='cr-sub-satir'>"
                f"<span class='cr-tarih'>{html.escape(_tarih_tr(f_item['son_tarih']))} • {f_item['hareket_sayisi']} işlem</span>"
                f"{yon_html}"
                f"</div>"
                f"<div class='cr-kv'><span class='cr-lbl'>Son İşlem</span><span class='cr-val'>{html.escape(str(f_item['son_tur'] or '-'))}</span></div>"
                f"<div class='cr-kv'><span class='cr-lbl'>Son Belge No</span><span class='cr-val'>{html.escape(str(f_item['son_belge_no'] or '-'))}</span></div>"
                f"{vade_html}"
                f"<div class='cr-kv'><span class='cr-lbl'>Son Açıklama</span><span class='cr-val'>{html.escape(str(f_item['son_aciklama'] or '-'))}</span></div>"
                f"</summary>"
                f"{ekstre_detay_html}"
                f"</details>"
            )

            st.markdown(kart_tam_html, unsafe_allow_html=True)

        components.html(
            """
            <script>
            (function () {
              const doc = window.parent.document;
              if (window.parent.__crDetayEkranKurulu) return;
              window.parent.__crDetayEkranKurulu = true;

              function ekranOlustur() {
                let ekran = doc.getElementById("cr-detay-ekran");
                if (!ekran) {
                  ekran = doc.createElement("div");
                  ekran.id = "cr-detay-ekran";
                  ekran.className = "cr-detay-ekran";
                  doc.body.appendChild(ekran);
                }
                return ekran;
              }

              function ekranKapat() {
                const ekran = doc.getElementById("cr-detay-ekran");
                if (!ekran) return;
                ekran.classList.remove("acik");
                doc.querySelectorAll("details.cr-html-card[open]").forEach((d) => d.removeAttribute("open"));
                const scroller = doc.querySelector("section.main") || doc.scrollingElement || doc.documentElement;
                if (scroller) scroller.scrollLeft = 0;
                window.parent.scrollTo({ left: 0, behavior: "smooth" });
              }

              doc.addEventListener("click", function (e) {
                const geriBtn = e.target.closest("[data-cr-kapat='1']");
                if (geriBtn) {
                  e.preventDefault();
                  e.stopPropagation();
                  ekranKapat();
                  return;
                }

                const ok = e.target.closest("details.cr-html-card > summary .cr-ok-kutu");
                const summary = e.target.closest("details.cr-html-card > summary");
                if (!ok && !summary) return;

                const card = summary.parentElement;
                const icerik = card.querySelector(".cr-ekstre-icerik");
                if (!icerik) return;

                e.preventDefault();
                e.stopPropagation();

                doc.querySelectorAll("details.cr-html-card[open]").forEach((d) => {
                  if (d !== card) d.removeAttribute("open");
                });
                card.setAttribute("open", "");

                const ekran = ekranOlustur();
                ekran.innerHTML = "";
                ekran.appendChild(icerik.cloneNode(true));
                ekran.scrollTop = 0;
                ekran.scrollLeft = 0;

                requestAnimationFrame(() => {
                  ekran.classList.add("acik");
                });
              }, true);
            })();
            </script>
            """,
            height=0,
            width=0,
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
