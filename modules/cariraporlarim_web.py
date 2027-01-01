# -*- coding: utf-8 -*-
"""Mobil uyumlu Cari Raporlarım ekranı (cariraporlarim_web.py)."""
from __future__ import annotations

import csv
import html
import io
import json
import math
import re
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Geçersiz SQL tanımlayıcısı: {name!r}")
    return f'"{name}"'


def _database_url() -> str:
    try:
        from database.db_baglanti import get_database_url
        url = get_database_url()
        return str(url or "").strip()
    except Exception:
        return ""


def _is_pg() -> bool:
    return _database_url().startswith(("postgresql://", "postgres://"))


def _pg_connect():
    url = _database_url()
    if not url:
        raise RuntimeError("PostgreSQL bağlantı dizesi (DATABASE_URL) bulunamadı.")
    try:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(url, row_factory=dict_row, prepare_threshold=None)
    except ImportError:
        try:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            return psycopg2.connect(url, cursor_factory=RealDictCursor)
        except ImportError:
            raise RuntimeError("PostgreSQL için psycopg[binary] veya psycopg2-binary gereklidir.")


def _rollback_if_intrans(conn) -> None:
    if conn is None:
        return
    try:
        info = getattr(conn, "info", None)
        status = getattr(info, "transaction_status", None)
        if status is not None and (
            str(status).endswith("INTRANS") or str(status).endswith("INERROR")
        ):
            conn.rollback()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass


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


def _tr_upper(ch: str) -> str:
    if ch == "i":
        return "İ"
    if ch == "ı":
        return "I"
    return ch.upper()


def _ilk_harf_buyuk(metin: str) -> str:
    s = str(metin or "")
    if not s:
        return ""
    for i, ch in enumerate(s):
        if not ch.isspace():
            return s[:i] + _tr_upper(ch) + s[i + 1 :]
    return s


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
        row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {_quote_ident(tablo)}").fetchone()
        return int(row["cnt"] or 0) if row else 0
    except (sqlite3.Error, ValueError):
        return 0


def _veritabani_bul() -> tuple[Path, dict[str, int]]:
    """Dört temel işlemle aynı SQLite dosyasından rapor al."""
    yol = BASE_DIR / "stok_takip.db"
    if _is_pg() or not yol.is_file():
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
    if val is None or val == "" or isinstance(val, bool):
        return default
    try:
        if isinstance(val, (int, float)):
            num = float(val)
            return num if math.isfinite(num) else default
        s = str(val).strip().replace("₺", "").replace("TL", "").strip()
        if not s:
            return default
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        elif "." in s:
            parcalar = s.split(".")
            if len(parcalar) > 2:
                s = "".join(parcalar[:-1]) + "." + parcalar[-1]
        num = float(s)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _fmt_tl(val) -> str:
    num = _safe_float(val, 0.0)
    neg = num < 0
    num = abs(num)
    s = f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s} TL"


def _tedarikci_mi(grup: str = "", unvan: str = "") -> bool:
    metin = f"{grup} {unvan}".casefold()
    return any(x in metin for x in ("tedarik", "satıcı", "satici", "granitaş", "granitas", "mermer a.ş", "a.ş."))


def _fmt_bakiye_etiket(val, grup="", unvan="") -> str:
    num = _safe_float(val, 0.0)
    if abs(num) <= 0.005:
        return _fmt_tl(0.0)
    tedarikci = _tedarikci_mi(grup, unvan)
    if tedarikci:
        etiket = "Alacak" if num > 0 else "Borç"
    else:
        etiket = "Borç" if num > 0 else "Alacak"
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
    db.create_function("LOWER", 1, lambda v: v.casefold() if isinstance(v, str) else v)
    conn = _pg_connect()
    cur = conn.cursor()
    try:
        cur.execute(
            """SELECT table_name FROM information_schema.tables
               WHERE table_schema='public'"""
        )
        available = {r["table_name"] for r in cur.fetchall()}
        for name in (
            *HAREKET_TABLOLARI,
            "cariler",
            "stok_giris_kalemleri",
            "stok_cikis_kalemleri",
            "alis_fatura_kalemleri",
            "satis_fatura_kalemleri",
        ):
            if name not in available:
                continue
            cur.execute(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position""",
                (name,),
            )
            columns = [r["column_name"] for r in cur.fetchall() if _IDENT_RE.match(str(r["column_name"] or ""))]
            if not columns:
                continue
            colsql = ", ".join(_quote_ident(c) for c in columns)
            db.execute(f"CREATE TABLE {_quote_ident(name)} ({colsql})")
            cur.execute(f"SELECT {colsql} FROM public.{_quote_ident(name)}")
            placeholders = ", ".join("?" for _ in columns)
            for row in cur.fetchall():
                vals = [row[c] for c in columns]
                vals = [
                    json.dumps(v, ensure_ascii=False)
                    if isinstance(v, (dict, list))
                    else (str(v) if isinstance(v, (date, datetime, Decimal)) else v)
                    for v in vals
                ]
                db.execute(f"INSERT INTO {_quote_ident(name)} VALUES ({placeholders})", vals)
        db.commit()
        return db
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        db.close()
        raise
    finally:
        _rollback_if_intrans(conn)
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
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({_quote_ident(tablo)})")}


def _kolon_bul(cols: set[str], adaylar: tuple[str, ...]) -> str | None:
    for a in adaylar:
        if a in cols:
            return a
    for c in cols:
        c_low = c.casefold()
        if any(a.casefold() in c_low for a in adaylar):
            return c
    return None


def _satir_borc_alacak_yonu(
    kaynak: str,
    tur_cf: str,
    fis_cf: str,
    borc_giris: float,
    alacak_giris: float,
    kayitli_etki: float | None = None,
) -> tuple[float, float, float]:
    """Klasik muhasebe yönü:
    - Satış faturası (STS-): Müşteri Borç (+)
    - Tahsilat (THS-): Müşteri Alacak (-)
    - Alış faturası (ALS-): Tedarikçi Alacak (+)
    - Ödeme (ODM-): Tedarikçi Borç (-)
    Döndürür: (borc_tutar, alacak_tutar, net_etki)
    """
    kay = str(kaynak or "").casefold()
    tur = str(tur_cf or "").casefold()
    fis = str(fis_cf or "").upper()
    tutar = abs(_safe_float(borc_giris)) + abs(_safe_float(alacak_giris))

    if kay in ("satis_faturalari", "stok_cikis_belgeleri") or fis.startswith("STS-") or any(
        k in tur for k in ("satış", "satis", "stok çıkış", "stok cikis")
    ):
        return round(tutar, 2), 0.0, round(tutar, 2)

    if kay == "tahsilatlar" or fis.startswith("THS-") or "tahsilat" in tur:
        return 0.0, round(tutar, 2), round(-tutar, 2)

    if kay in ("alis_faturalari", "stok_giris_belgeleri") or fis.startswith("ALS-") or any(
        k in tur for k in ("alış", "alis", "stok giriş", "stok giris")
    ):
        return 0.0, round(tutar, 2), round(tutar, 2)

    if kay == "odemeler" or fis.startswith("ODM-") or any(k in tur for k in ("ödeme", "odeme")):
        return round(tutar, 2), 0.0, round(-tutar, 2)

    if kay == "kasa_hareketleri":
        return 0.0, 0.0, 0.0

    if kayitli_etki is not None:
        etki = round(_safe_float(kayitli_etki), 2)
        return (abs(etki), 0.0, etki) if etki < 0 else (0.0, abs(etki), etki)

    b = round(abs(_safe_float(borc_giris)), 2)
    a = round(abs(_safe_float(alacak_giris)), 2)
    return b, a, round(b - a, 2)


def _satis_hareketi_mi(tur_str: str, fis_no: str, kaynak_str: str = "") -> bool:
    kay = str(kaynak_str or "").strip().casefold()
    tur = str(tur_str or "").strip().casefold()
    fis = str(fis_no or "").strip().upper()
    return (
        kay in ("satis_faturalari", "stok_cikis_belgeleri")
        or fis.startswith("STS-")
        or any(k in tur for k in ("satış", "satis", "stok çıkış", "stok cikis"))
    )


def _alacak_etiketi(tur_str: str, fis_no: str, kaynak_str: str = "") -> str:
    kay = str(kaynak_str or "").strip().casefold()
    tur = str(tur_str or "").strip().casefold()
    fis = str(fis_no or "").strip().upper()
    if _satis_hareketi_mi(tur_str, fis_no, kaynak_str):
        return "Satış"
    if kay in ("alis_faturalari", "stok_giris_belgeleri") or fis.startswith("ALS-") or any(
        k in tur for k in ("alış", "alis", "stok giriş", "stok giris")
    ):
        return "Alış"
    if kay == "tahsilatlar" or fis.startswith("THS-") or "tahsilat" in tur:
        return "Tahsilat"
    return "Ödenen"


def metni_sayiya_cevir(deger: str) -> float:
    if not deger or not str(deger).strip():
        return 0.0
    ham = str(deger).strip()
    if "," in ham:
        parcalar = ham.split(",", 1)
        tam_kisim = re.sub(r"[^\d]", "", parcalar[0]) or "0"
        kurus_kisim = re.sub(r"[^\d]", "", parcalar[1])[:2]
        if kurus_kisim:
            return float(f"{tam_kisim}.{kurus_kisim}")
        return float(tam_kisim)
    if "." in ham:
        nokta_parcalar = ham.split(".")
        if len(nokta_parcalar) == 2 and nokta_parcalar[1].isdigit() and len(nokta_parcalar[1]) in (1, 2):
            tam_kisim = nokta_parcalar[0] or "0"
            return float(f"{tam_kisim}.{nokta_parcalar[1]}")
        if len(nokta_parcalar) == 2 and nokta_parcalar[1].isdigit() and len(nokta_parcalar[1]) == 3:
            tam_kisim = nokta_parcalar[0] or "0"
            if nokta_parcalar[1] == "000":
                return float(tam_kisim)
            return float(f"{tam_kisim}.{nokta_parcalar[1]}")
        if all(p.isdigit() for p in nokta_parcalar):
            return float("".join(nokta_parcalar))
    temiz = re.sub(r"[^\d]", "", ham)
    return float(temiz) if temiz else 0.0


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
    mik_str = f"{mik:.0f}" if float(mik).is_integer() else _fmt_sayi(mik)
    return f"{sad}{ek_detay} ({mik_str} {brm} × {_fmt_tl(fyt)})"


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
        sec.append(f"{_quote_ident(c_kod)} AS Kod")
    if c_unvan:
        if c_unvan_yedek:
            sec.append(
                f"COALESCE(NULLIF(TRIM({_quote_ident(c_unvan)}), ''), "
                f"NULLIF(TRIM({_quote_ident(c_unvan_yedek)}), ''), '') AS Unvan"
            )
        else:
            sec.append(f"COALESCE({_quote_ident(c_unvan)}, '') AS Unvan")
    for k in (c_grubu, c_tel, c_ilce, c_il):
        if k:
            sec.append(f"COALESCE({_quote_ident(k)}, '') AS {_quote_ident(k)}")
    if c_bakiye:
        sec.append(f"COALESCE({_quote_ident(c_bakiye)}, 0.0) AS Bakiye")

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
    try:
        if _is_pg():
            DB_SAYIMLARI = {t: _tablo_satir_sayisi(conn, t) for t in (*HAREKET_TABLOLARI, "cariler")}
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

            for r in conn.execute('SELECT rowid AS rid, * FROM "cari_hareketler"').fetchall():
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
            ("alis_faturalari", "Alış Faturası", "alacak", "alis_fatura_kalemleri", "fatura_id"),
            ("satis_faturalari", "Satış Faturası", "borc", "satis_fatura_kalemleri", "fatura_id"),
            ("stok_giris_belgeleri", "Stok Giriş Belgesi", "alacak", "stok_giris_kalemleri", "belge_id"),
            ("stok_cikis_belgeleri", "Stok Çıkış Belgesi", "borc", "stok_cikis_kalemleri", "belge_id"),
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

            for r in conn.execute(f"SELECT rowid AS rid, * FROM {_quote_ident(tablo)}").fetchall():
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
                            f"SELECT * FROM {_quote_ident(kalem_tablo)} WHERE {_quote_ident(kalem_fk)} = ?",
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

            for r in conn.execute(f"SELECT rowid AS rid, * FROM {_quote_ident(tablo)}").fetchall():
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
    finally:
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

        borc_adim, alacak_adim, net_etki = _satir_borc_alacak_yonu(
            h["kaynak"],
            h["tur"].casefold(),
            h["fis_no"].upper(),
            h["borc_giris"],
            h["alacak_giris"],
            h.get("kayitli_etki"),
        )
        yeni_bakiye = round(onceki + net_etki, 2)
        firma_bakiyeleri[fk] = yeni_bakiye

        h["borc_adim"] = borc_adim
        h["alacak_adim"] = alacak_adim
        h["bakiye"] = yeni_bakiye
        h["bakiye_mutlak"] = abs(yeni_bakiye)

        c_meta_tmp = cari_map.get(fk, {})
        grup_tmp = c_meta_tmp.get("grup", "Müşteri")
        tedarikci_tmp = _tedarikci_mi(grup_tmp, h["unvan"])
        if abs(yeni_bakiye) <= 0.005:
            h["ba"] = "-"
        elif tedarikci_tmp:
            h["ba"] = "Alacak" if yeni_bakiye > 0 else "Borç"
        else:
            h["ba"] = "Borç" if yeni_bakiye > 0 else "Alacak"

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

        firma_ozet[fk]["borc"] = round(firma_ozet[fk]["borc"] + borc_adim, 2)
        firma_ozet[fk]["alacak"] = round(firma_ozet[fk]["alacak"] + alacak_adim, 2)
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
        /* Mobilde yalnızca Cari Seç/Yenile ve Hareket Türü/Vade satırları yan yana. */
        @media (max-width: 768px) {
            .st-key-cr_mobil_cari_satir [data-testid="stHorizontalBlock"],
            .st-key-cr_mobil_filtre_satir [data-testid="stHorizontalBlock"] {
                flex-direction: row !important;
                flex-wrap: nowrap !important;
                align-items: flex-start !important;
                gap: 8px !important;
            }
            .st-key-cr_mobil_cari_satir [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                min-width: 0 !important;
                flex: 0 0 calc(34% - 4px) !important;
                width: calc(34% - 4px) !important;
            }
            .st-key-cr_mobil_cari_satir [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:first-child {
                flex-basis: calc(66% - 4px) !important;
                width: calc(66% - 4px) !important;
            }
            .st-key-cr_mobil_filtre_satir [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                min-width: 0 !important;
                flex: 0 0 calc(50% - 4px) !important;
                width: calc(50% - 4px) !important;
            }
            .st-key-cr_mobil_cari_satir [data-testid="stSelectbox"],
            .st-key-cr_mobil_filtre_satir [data-testid="stSelectbox"] {min-width:0 !important;}
            .st-key-cr_mobil_cari_satir button {white-space:nowrap;font-size:12px;}
        }
        .cr-kpi-grid {
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 8px;
            margin: 8px 0 18px 0;
        }
        @media (max-width: 768px) {
            .cr-kpi-grid {
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }
        }
        .cr-kpi {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 10px 8px;
            text-align: center;
            box-shadow: 0 1px 4px rgba(15, 23, 42, 0.04);
            min-width: 0;
        }
        .cr-kpi-lbl {
            font-size: 11px;
            font-weight: 700;
            color: #64748b;
            margin-bottom: 3px;
        }
        .cr-kpi-val {
            font-size: 13px;
            font-weight: 800;
            font-variant-numeric: tabular-nums;
            white-space: nowrap;
        }
        .cr-kpi-sub {
            font-size: clamp(9px, 2.3vw, 10.5px);
            font-weight: 600;
            color: #64748b;
            margin-top: 2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .cr-borc { color: #dc2626; }
        .cr-alacak { color: #16a34a; }
        .cr-net { color: #0f172a; }

        details.cr-html-card {
            background: #ffffff;
            border: 1px solid #d1d5db;
            border-radius: 16px;
            padding: 16px 18px;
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
            gap: 12px;
            margin-bottom: 10px;
        }
        .cr-unvan {
            font-size: 16px;
            font-weight: 800;
            color: #0f172a;
            line-height: 1.25;
        }
        .cr-sag-grup {
            display: flex;
            align-items: center;
            gap: 10px;
            flex-shrink: 0;
        }
        .cr-bakiye {
            font-size: 15px;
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

        details.cr-html-card:not([open]) > .cr-ekstre-icerik,
        details.cr-html-card[open] > .cr-ekstre-icerik {
            display: none;
        }
        #cr-detay-ekran .cr-ekstre-icerik {
            display: block;
            margin-top: 0;
            padding-top: 0;
            border-top: none;
        }
        .cr-detay-ekran {
            position: fixed;
            inset: 0;
            z-index: 999990;
            background: #f8fafc;
            overflow-y: auto;
            overflow-x: hidden;
            padding: 14px 16px 88px 16px;
            transform: translateX(100%);
            transition: transform 0.24s ease;
            box-shadow: -8px 0 28px rgba(15, 23, 42, 0.14);
        }
        .cr-detay-ekran.acik {
            transform: translateX(0);
        }
        .cr-detay-ustbar {
            position: sticky;
            top: -14px;
            z-index: 2;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 10px;
            background: #ffffff;
            border: 1px solid #d1d5db;
            border-radius: 12px;
            padding: 10px 12px;
            margin-bottom: 12px;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.06);
        }
        .cr-detay-geri {
            border: 1px solid #cbd5e1;
            background: #f1f5f9;
            color: #0f172a;
            border-radius: 10px;
            padding: 7px 12px;
            font-size: 13px;
            font-weight: 800;
            cursor: pointer;
            white-space: nowrap;
        }
        .cr-detay-ustbaslik {
            font-size: 14px;
            font-weight: 800;
            color: #0f172a;
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
        }
        .cr-ekstre-ozet {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 12px;
            margin-bottom: 10px;
        }
        .cr-pdf-screen {position:fixed;inset:0;z-index:999995;background:#e9eef4;overflow:auto;padding:14px 16px 50px;transform:translateX(100%);transition:transform .24s ease;}
        .cr-pdf-screen.acik {transform:translateX(0)}
        .cr-pdf-top {position:sticky;top:0;z-index:2;display:flex;justify-content:space-between;align-items:center;background:white;border:1px solid #cbd5e1;border-radius:10px;padding:10px;margin-bottom:14px;gap:10px}
        .cr-pdf-back {border:1px solid #cbd5e1;border-radius:8px;background:#f1f5f9;padding:8px 12px;font-weight:800;color:#0f172a;cursor:pointer}
        .cr-pdf-sheet {background:white;max-width:900px;margin:0 auto;padding:30px;box-shadow:0 3px 18px #0002;color:#17283e}
        .cr-pdf-sheet h2 {font-size:20px;font-weight:900;margin:3px 0 4px;color:#233e5d}
        .cr-pdf-small,.cr-pdf-sub {font-size:11px;color:#64748b}
        .cr-pdf-sub {border-bottom:2px solid #233e5d;padding-bottom:10px;margin-bottom:10px}
        .cr-pdf-scroll {overflow-x:auto}
        .cr-pdf-table {border-collapse:collapse;width:100%;font-size:11px;min-width:570px;table-layout:fixed;font-variant-numeric:tabular-nums}
        .cr-pdf-table th:nth-child(1),.cr-pdf-table td:nth-child(1){width:13%;white-space:nowrap}
        .cr-pdf-table th:nth-child(2),.cr-pdf-table td:nth-child(2){width:35%;text-align:left;overflow-wrap:anywhere}
        .cr-pdf-table th:nth-child(3),.cr-pdf-table td:nth-child(3){width:16%;text-align:right}
        .cr-pdf-table th:nth-child(4),.cr-pdf-table td:nth-child(4){width:17%;text-align:right}
        .cr-pdf-table th:nth-child(5),.cr-pdf-table td:nth-child(5){width:19%;text-align:right}
        .cr-pdf-table th {background:#233e5d;color:white;text-align:left;padding:8px 8px;vertical-align:middle}
        .cr-pdf-table td {padding:7px 8px;border-bottom:1px solid #e2e8f0;vertical-align:middle}
        .cr-pdf-table tbody tr:nth-child(even) {background:#f4f7fa}
        .cr-pdf-num {text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
        .cr-pdf-totals {background:#f1f5f9;border:1px solid #dbe2eb;border-radius:6px;padding:10px 14px;margin-top:14px;font-size:12px}
        .cr-pdf-check {margin-top:9px;border-left:3px solid #10b981;background:#ecfdf5;padding:10px;color:#065f46;font-size:11px}
        .cr-pdf-send-row {max-width:900px;margin:14px auto;display:flex;justify-content:flex-end}
        .cr-pdf-send {border:1px solid #0f766e;background:#0f766e;color:white;border-radius:10px;padding:10px 18px;font-weight:800;cursor:pointer}
        .cr-pdf-totals>div {display:flex;justify-content:space-between;gap:10px;margin:4px 0}
        @media(max-width:600px){.cr-pdf-sheet{padding:14px}.cr-pdf-sheet h2{font-size:15px}}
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


def _arama_degisti() -> None:
    ham = st.session_state.get("cr_arama", "")
    duzeltilmis = _ilk_harf_buyuk(ham)
    if duzeltilmis != ham:
        st.session_state["cr_arama"] = duzeltilmis
    st.session_state["cr_liste_acik"] = bool(str(st.session_state.get("cr_arama", "")).strip())


def cari_raporlarim_bileseni(liste_varsayilan_acik: bool = False):
    _inject_styles()

    if st.session_state.get("cr_arama_sifirla"):
        st.session_state["cr_arama"] = ""
        st.session_state["cr_liste_acik"] = False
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

    with st.container(key="cr_mobil_cari_satir"):
        col_u1, col_u2 = st.columns([1.4, 0.6])
        with col_u1:
            secili_cari_etiket = st.selectbox("Cari Seç", firma_listesi, key="cr_cari_sec")
        with col_u2:
            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
            if st.button("🔄 Yenile", width="stretch", key="cr_yenile_btn"):
                st.session_state["cr_arama_sifirla"] = True
                st.rerun()

    with st.container(key="cr_arama_kutu"):
        arama_ham = st.text_input(
            "Cari / Hareket / Belge Ara",
            placeholder="",
            key="cr_arama",
            on_change=_arama_degisti,
        )

    arama_duz = _ilk_harf_buyuk(arama_ham)
    arama = arama_duz.strip().casefold()

    oneri_kayitlari: list[dict] = []
    gorulen_oneri: set[str] = set()
    for f_info in sirali_firmalar:
        unvan_lbl = _ilk_harf_buyuk(str(f_info.get("unvan") or "").strip())
        kod_lbl = str(f_info.get("cari_kod") or "").strip()
        if unvan_lbl:
            key_u = f"cari|{unvan_lbl.casefold()}"
            if key_u not in gorulen_oneri:
                gorulen_oneri.add(key_u)
                oneri_kayitlari.append({
                    "kind": "cari",
                    "deger": unvan_lbl,
                    "alt": kod_lbl or "Kayıtlı Cari",
                })
        for ch in f_info.get("hareketler", [])[:10]:
            belge_lbl = str(ch.get("belge_no") or "").strip()
            tur_lbl = _ilk_harf_buyuk(str(ch.get("tur") or "").strip())
            if belge_lbl:
                key_b = f"belge|{belge_lbl.casefold()}"
                if key_b not in gorulen_oneri:
                    gorulen_oneri.add(key_b)
                    oneri_kayitlari.append({
                        "kind": "belge",
                        "deger": belge_lbl,
                        "alt": f"{unvan_lbl} • {tur_lbl}".strip(" •"),
                    })

    with st.container(key="cr_mobil_filtre_satir"):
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

        if (tur_filtre != "Tümü" or tarih_filtre_aktif or vade_filtre != "Tümü" or bool(arama)) and not cari_uygun_hareketler:
            continue

        kopya_firma = dict(f_info)
        kopya_firma["gorunen_hareketler"] = cari_uygun_hareketler
        filtrelenmis_firmalar.append(kopya_firma)

        tedarikci_mi = _tedarikci_mi(f_info.get("grup", ""), f_info["unvan"])
        for ch in cari_uygun_hareketler:
            kalan = ch["kalan_bakiye"]
            if abs(kalan) <= 0.005:
                ba_etiket = "-"
            elif tedarikci_mi:
                ba_etiket = "Alacak" if kalan > 0 else "Borç"
            else:
                ba_etiket = "Borç" if kalan > 0 else "Alacak"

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
                    "bakiye_mutlak": abs(kalan),
                    "ba": ba_etiket,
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
            alis_toplam += _safe_float(x.get("alacak"), 0.0)
            satis_toplam += _safe_float(x.get("borc"), 0.0)

    tahsilat_odeme_toplam = tahsilat_toplam + odeme_toplam
    ticari_net_fark = satis_toplam - alis_toplam
    kasa_net_fark = tahsilat_toplam - odeme_toplam
    net_renk_sinif = "cr-alacak" if ticari_net_fark >= 0 else "cr-borc"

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
                <div class="cr-kpi-lbl">Net Fark (Satış-Alış)</div>
                <div class="cr-kpi-val {net_renk_sinif}">{_fmt_tl(ticari_net_fark)}</div>
                <div class="cr-kpi-sub">T-Ö: {_fmt_sayi(kasa_net_fark)}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not filtrelenmis_firmalar:
        st.warning("Seçili filtrelere uygun cari veya hareket bulunamadı.")
        return

    arama_acik = bool(arama) or bool(st.session_state.get("cr_liste_acik", False))
    liste_acik = bool(liste_varsayilan_acik) or arama_acik

    with st.expander(
        f"📋 Cari Rapor Listesi ({len(filtrelenmis_firmalar)} Kayıt)",
        expanded=liste_acik,
    ):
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
            st.dataframe(tablo_satirlari, width="stretch", hide_index=True, key="cr_ozet_tablo_df")
        else:
            for f_item in filtrelenmis_firmalar:
                net_firma = f_item["net_bakiye"]
                bakiye_gosterim = _fmt_tl(abs(net_firma))
                grup_str = f_item.get("grup", "")
                unvan_str = str(f_item["unvan"])
                tedarikci_mi = _tedarikci_mi(grup_str, unvan_str)

                son_b = f_item["son_borc"]
                son_a = f_item["son_alacak"]
                if son_b > 0 and son_a == 0:
                    etiket = _alacak_etiketi(
                        f_item.get("son_tur", ""),
                        f_item.get("son_belge_no", ""),
                        f_item.get("son_kaynak", ""),
                    )
                    yon_html = f"<span class='cr-yon-borc'>▼ {etiket}: {_fmt_tl(son_b)}</span>"
                elif son_a > 0 and son_b == 0:
                    etiket = _alacak_etiketi(
                        f_item.get("son_tur", ""),
                        f_item.get("son_belge_no", ""),
                        f_item.get("son_kaynak", ""),
                    )
                    yon_html = f"<span class='cr-yon-alacak'>▲ {etiket}: {_fmt_tl(son_a)}</span>"
                else:
                    yon_html = f"<span class='cr-yon-notr'>{html.escape(_fmt_bakiye_etiket(net_firma, grup_str, unvan_str))}</span>"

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
                    etiket = _alacak_etiketi(
                        ch.get("tur", ""),
                        ch.get("belge_no", ""),
                        ch.get("kaynak", ""),
                    )
                    if borc_mi:
                        tutar_metin = f"{etiket}: {_fmt_tl(ch['borc'])}"
                    else:
                        tutar_metin = f"{etiket}: {_fmt_tl(ch['alacak'])}"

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
                        f"<div class='cr-hs-kalan'>{html.escape(_fmt_bakiye_etiket(ch['kalan_bakiye'], grup_str, unvan_str))}</div>"
                        f"</div>"
                        f"</div>"
                    )

                pdf_satirlar = []
                for h in f_item["gorunen_hareketler"]:
                    aciklama = str(h.get("tur") or "")
                    if h.get("belge_no"):
                        aciklama += " • " + str(h["belge_no"])
                    if h.get("aciklama"):
                        aciklama += " • " + str(h["aciklama"])
                    bakiye = h["kalan_bakiye"]
                    renk = "#047857" if bakiye < -0.005 else "#0f172a"
                    pdf_satirlar.append(
                        "<tr>"
                        f"<td>{html.escape(str(h.get('tarih') or '-'))}</td>"
                        f"<td>{html.escape(aciklama)}</td>"
                        f"<td class='cr-pdf-num'>{_fmt_tl(h['borc']) if h['borc'] else '-'}</td>"
                        f"<td class='cr-pdf-num'>{_fmt_tl(h['alacak']) if h['alacak'] else '-'}</td>"
                        f"<td class='cr-pdf-num' style='color:{renk};font-weight:800'>{html.escape(_fmt_bakiye_etiket(bakiye, grup_str, unvan_str))}</td>"
                        "</tr>"
                    )
                pdf_icerik = (
                    "<div class='cr-pdf-sheet'>"
                    "<div class='cr-pdf-small'>34-0778 ARSLAN MERMER AYHAN ARSLAN</div>"
                    f"<h2>{html.escape(unvan_str.upper())} — CARİ HESAP DÖKÜMÜ</h2>"
                    "<div class='cr-pdf-sub'>Tarih Sırasına Göre Düzenlenmiş ve Güncellenmiş Hesap Özeti</div>"
                    "<div class='cr-pdf-scroll'><table class='cr-pdf-table'><thead><tr>"
                    "<th>Tarih</th><th>Açıklama / Belge No</th><th>Borç</th>"
                    "<th>Alacak / Ödeme</th><th>Güncel Bakiye</th></tr></thead><tbody>"
                    + "".join(pdf_satirlar)
                    + "</tbody></table></div>"
                    "<div class='cr-pdf-totals'>"
                    f"<div><b>Toplam Borç:</b><b>{_fmt_tl(f_item['borc'])}</b></div>"
                    f"<div><b>Toplam Alacak / Ödeme:</b><b>{_fmt_tl(f_item['alacak'])}</b></div>"
                    f"<div><b>Güncel Net Bakiye:</b><b>{html.escape(_fmt_bakiye_etiket(f_item['net_bakiye'], grup_str, unvan_str))}</b></div>"
                    "</div>"
                    "</div>"
                )

                ozet_sol_lbl = "Toplam Borç (Alış/Ödeme)" if tedarikci_mi else "Toplam Borç (Satış)"
                ozet_sag_lbl = "Alacak (Alış)" if tedarikci_mi else "Tahsilat / Alacak"
                ekstre_detay_html = (
                    f"<div class='cr-ekstre-icerik'>"
                    f"<div class='cr-detay-ustbar'>"
                    f"<button type='button' class='cr-detay-geri' data-cr-kapat='1'>← Listeye Dön</button>"
                    f"<span class='cr-detay-ustbaslik'>{html.escape(unvan_str)}</span>"
                    f"</div>"
                    f"<div class='cr-pdf-data' style='display:none'>{pdf_icerik}</div>"
                    f"<div class='cr-ekstre-ozet'>"
                    f"<div class='cr-ekstre-baslik' style='display:flex;justify-content:space-between;align-items:center;gap:12px'>"
                    f"<span>{html.escape(unvan_str)} — Detaylı Ekstre ({f_item['hareket_sayisi']} işlem)</span>"
                    f"<span data-cr-pdf-preview='1' role='button' tabindex='0' style='margin-left:auto;color:#0f766e;font-weight:800;white-space:nowrap;cursor:pointer'>PDF</span></div>"
                    f"<div class='cr-ekstre-3'>"
                    f"<div><div class='cr-ekstre-lbl'>{ozet_sol_lbl}</div><div class='cr-ekstre-val cr-borc'>{_fmt_tl(f_item['borc'])}</div></div>"
                    f"<div><div class='cr-ekstre-lbl'>{ozet_sag_lbl}</div><div class='cr-ekstre-val cr-alacak'>{_fmt_tl(f_item['alacak'])}</div></div>"
                    f"<div><div class='cr-ekstre-lbl'>Kalan Bakiye</div><div class='cr-ekstre-val cr-net'>{html.escape(_fmt_bakiye_etiket(net_firma, grup_str, unvan_str))}</div></div>"
                    f"</div>"
                    f"</div>"
                    f"{''.join(hareket_kartlari_html)}"
                    f"</div>"
                )

                kart_tam_html = (
                    f"<details class='cr-html-card'>"
                    f"<summary>"
                    f"<div class='cr-top-bar'>"
                    f"<span class='cr-unvan'>{html.escape(unvan_str)}</span>"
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

        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf, delimiter=";")
        writer.writerow(["Unvan", "Cari Kodu", "Belge No", "Tarih", "Islem Turu", "Borc", "Alacak", "Bakiye", "B/A", "Aciklama"])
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
            width="stretch",
            key="cr_csv_btn",
        )

    oneri_json = json.dumps(oneri_kayitlari[:80], ensure_ascii=False)
    components.html(
        f"""
        <script>
        (function () {{
          const doc = window.parent.document;
          const items = {oneri_json};

          function trFirstUpper(str) {{
            if (!str) return str;
            const i = str.search(/\\S/);
            if (i === -1) return str;
            const ch = str[i];
            let up = ch.toLocaleUpperCase("tr-TR");
            if (ch === "i") up = "İ";
            if (ch === "ı") up = "I";
            return str.slice(0, i) + up + str.slice(i + 1);
          }}

          function findSearchInput() {{
            const wrap = doc.querySelector(".st-key-cr_arama_kutu");
            return wrap ? wrap.querySelector("input[type='text']") : null;
          }}

          function ekranOlustur() {{
            let ekran = doc.getElementById("cr-detay-ekran");
            if (!ekran) {{
              ekran = doc.createElement("div");
              ekran.id = "cr-detay-ekran";
              ekran.className = "cr-detay-ekran";
              doc.body.appendChild(ekran);
            }}
            return ekran;
          }}

          function ekranKapat() {{
            const ekran = doc.getElementById("cr-detay-ekran");
            if (ekran) ekran.classList.remove("acik");
            doc.querySelectorAll("details.cr-html-card[open]").forEach((d) => d.removeAttribute("open"));
            const scroller = doc.querySelector("section.main") || doc.scrollingElement || doc.documentElement;
            if (scroller) scroller.scrollLeft = 0;
            window.parent.scrollTo({{ left: 0, behavior: "smooth" }});
          }}

          function openEkstreForCari(cariAd) {{
            if (!cariAd) return false;
            const hedef = cariAd.trim().toLocaleLowerCase("tr-TR");
            const cards = Array.from(doc.querySelectorAll("details.cr-html-card"));
            if (!cards.length) return false;

            const expSummary = Array.from(doc.querySelectorAll("[data-testid='stExpander'] summary")).find(
              (s) => (s.innerText || "").includes("Cari Rapor Listesi")
            );
            if (expSummary && expSummary.getAttribute("aria-expanded") === "false") {{
              expSummary.click();
            }}

            const matchCard = cards.find((c) => {{
              const unvanEl = c.querySelector(".cr-unvan");
              const txt = (unvanEl ? unvanEl.textContent : "").trim().toLocaleLowerCase("tr-TR");
              return txt === hedef || txt.includes(hedef);
            }}) || cards[0];

            const icerik = matchCard && matchCard.querySelector(".cr-ekstre-icerik");
            if (!icerik) return false;

            doc.querySelectorAll("details.cr-html-card[open]").forEach((d) => d.removeAttribute("open"));
            const ekran = ekranOlustur();
            ekran.innerHTML = "";
            ekran.appendChild(icerik.cloneNode(true));
            ekran.scrollTop = 0;
            ekran.scrollLeft = 0;
            requestAnimationFrame(() => ekran.classList.add("acik"));
            return true;
          }}

          function pdfPreviewOpen(btn) {{
            const detail = btn.closest('.cr-ekstre-icerik');
            const source = detail && detail.querySelector('.cr-pdf-data');
            if (!source) return;
            let panel = doc.getElementById('cr-pdf-screen');
            if (!panel) {{
              panel = doc.createElement('div');
              panel.id = 'cr-pdf-screen';
              panel.className = 'cr-pdf-screen';
              doc.body.appendChild(panel);
            }}
            panel.innerHTML = '<div class="cr-pdf-top"><button type="button" class="cr-pdf-back" data-cr-pdf-close="1">← Ekstreye Dön</button><strong>Cari Hesap Dökümü</strong></div>' + source.innerHTML + '<div class="cr-pdf-send-row"><button type="button" class="cr-pdf-send" data-cr-send="1" aria-label="Gönder">➤ Gönder</button></div>';
            panel.scrollTop = 0;
            requestAnimationFrame(() => panel.classList.add('acik'));
          }}

          function ensureMenu(input) {{
            let menu = doc.getElementById("cr-kayitli-oneri-menu");
            if (!menu) {{
              menu = doc.createElement("div");
              menu.id = "cr-kayitli-oneri-menu";
              menu.style.cssText = [
                "position:fixed",
                "z-index:999985",
                "background:#ffffff",
                "border:1px solid #cbd5e1",
                "border-radius:12px",
                "box-shadow:0 10px 28px rgba(15,23,42,0.16)",
                "max-height:260px",
                "overflow-y:auto",
                "display:none",
                "padding:4px 0"
              ].join(";");
              doc.body.appendChild(menu);
            }}
            const rect = input.getBoundingClientRect();
            menu.style.left = rect.left + "px";
            menu.style.top = (rect.bottom + 4) + "px";
            menu.style.width = rect.width + "px";
            return menu;
          }}

          function setNativeValue(input, val) {{
            const setter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, "value").set;
            setter.call(input, val);
            input.dispatchEvent(new Event("input", {{ bubbles: true }}));
            input.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", code: "Enter", keyCode: 13, bubbles: true }}));
            input.dispatchEvent(new Event("change", {{ bubbles: true }}));
          }}

          function renderMenu(input) {{
            const menu = ensureMenu(input);
            const q = (input.value || "").trim().toLocaleLowerCase("tr-TR");
            const matches = items.filter((it) => {{
              if (!q) return true;
              return (it.deger || "").toLocaleLowerCase("tr-TR").includes(q)
                  || (it.alt || "").toLocaleLowerCase("tr-TR").includes(q);
            }}).slice(0, 8);

            if (!matches.length) {{
              menu.style.display = "none";
              return;
            }}

            menu.innerHTML = matches.map((it) => `
              <div class="cr-sug-row" data-val="${{it.deger.replace(/"/g, "&quot;")}}" data-kind="${{it.kind || "cari"}}" style="padding:9px 12px;cursor:pointer;border-bottom:1px solid #f1f5f9;">
                <div style="font-size:13px;font-weight:700;color:#0f172a;">${{it.deger}}</div>
                <div style="font-size:11px;color:#64748b;">${{it.alt || ""}}</div>
              </div>
            `).join("");
            menu.style.display = "block";

            menu.querySelectorAll(".cr-sug-row").forEach((row) => {{
              row.onmousedown = (ev) => {{
                ev.preventDefault();
                const val = trFirstUpper(row.getAttribute("data-val") || "");
                const kind = row.getAttribute("data-kind") || "cari";
                if (kind === "cari") {{
                  window.parent.__crPendingEkstreCari = val;
                }}
                setNativeValue(input, val);
                menu.style.display = "none";
                if (kind === "cari") {{
                  setTimeout(() => openEkstreForCari(val), 180);
                }}
              }};
            }});
          }}

          const input = findSearchInput();
          if (input && !input.dataset.crBound) {{
            input.dataset.crBound = "1";
            input.addEventListener("input", () => {{
              const fixed = trFirstUpper(input.value);
              if (fixed !== input.value) {{
                const pos = input.selectionStart;
                input.value = fixed;
                if (pos !== null) input.setSelectionRange(pos, pos);
              }}
              renderMenu(input);
            }});
            input.addEventListener("focus", () => renderMenu(input));
            doc.addEventListener("click", (ev) => {{
              const menu = doc.getElementById("cr-kayitli-oneri-menu");
              if (!menu) return;
              if (!menu.contains(ev.target) && ev.target !== input) {{
                menu.style.display = "none";
              }}
            }});
          }}

          if (window.parent.__crDetayClickHandler) {{
            doc.removeEventListener("click", window.parent.__crDetayClickHandler, true);
          }}

          const handler = function (e) {{
            const send = e.target.closest('[data-cr-send]');
            if (send) {{
              e.preventDefault();
              const panel = doc.getElementById('cr-pdf-screen');
              const sheet = panel && panel.querySelector('.cr-pdf-sheet');
              if (!sheet) return;
              const text = sheet.innerText;
              if (navigator.share) {{
                navigator.share({{ title: 'Cari Hesap Dökümü', text: text }}).catch(() => {{}});
              }} else {{
                const printWindow = window.parent.open('', '_blank', 'noopener,noreferrer');
                if (printWindow) {{
                  printWindow.document.write('<html><head><title>Cari Hesap Dökümü</title><style>body{{font-family:Arial,sans-serif;padding:20px;color:#17283e}}table{{border-collapse:collapse;width:100%;font-size:11px}}th{{background:#233e5d;color:white}}td,th{{padding:7px;border-bottom:1px solid #ddd}}h2{{color:#233e5d}}.cr-pdf-totals{{margin-top:15px;background:#f1f5f9;padding:10px}}.cr-pdf-totals div{{display:flex;justify-content:space-between}}.cr-pdf-check{{background:#ecfdf5;padding:10px}}</style></head><body>' + sheet.innerHTML + '</body></html>');
                  printWindow.document.close();
                  printWindow.focus();
                  printWindow.print();
                }}
              }}
              return;
            }}

            const closePdf = e.target.closest('[data-cr-pdf-close]');
            if (closePdf) {{
              e.preventDefault();
              const panel = doc.getElementById('cr-pdf-screen');
              if (panel) panel.classList.remove('acik');
              return;
            }}

            const openPdf = e.target.closest('[data-cr-pdf-preview]');
            if (openPdf) {{
              e.preventDefault();
              e.stopPropagation();
              pdfPreviewOpen(openPdf);
              return;
            }}

            const geriBtn = e.target.closest("[data-cr-kapat='1']");
            if (geriBtn) {{
              e.preventDefault();
              e.stopPropagation();
              ekranKapat();
              return;
            }}

            const summary = e.target.closest("details.cr-html-card > summary");
            if (!summary) return;

            const card = summary.parentElement;
            const icerik = card && card.querySelector(".cr-ekstre-icerik");
            if (!icerik) return;

            e.preventDefault();
            e.stopPropagation();

            doc.querySelectorAll("details.cr-html-card[open]").forEach((d) => d.removeAttribute("open"));

            const ekran = ekranOlustur();
            ekran.innerHTML = "";
            ekran.appendChild(icerik.cloneNode(true));
            ekran.scrollTop = 0;
            ekran.scrollLeft = 0;

            requestAnimationFrame(() => ekran.classList.add("acik"));
          }};

          window.parent.__crDetayClickHandler = handler;
          doc.addEventListener("click", handler, true);

          const pendingCari = window.parent.__crPendingEkstreCari;
          if (pendingCari) {{
            let deneme = 0;
            const timer = setInterval(() => {{
              deneme += 1;
              if (openEkstreForCari(pendingCari) || deneme >= 12) {{
                window.parent.__crPendingEkstreCari = null;
                clearInterval(timer);
              }}
            }}, 120);
          }}
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


cari_raporlari_bileseni = cari_raporlarim_bileseni

if __name__ == "__main__":
    st.set_page_config(page_title="Cari Raporlarım", layout="wide")
    cari_raporlarim_bileseni()