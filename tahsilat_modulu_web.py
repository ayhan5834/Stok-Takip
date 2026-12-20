# -*- coding: utf-8 -*-
"""Mobil uyumlu Tahsilat İşlemleri modülü (tahsilat_modulu_web.py)."""
from __future__ import annotations

import html
import json
import re
import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = Path(__file__).resolve().parent
DB_PATH: Path = BASE_DIR / "stok_takip.db"
PARA_KURU = Decimal("0.01")


def tr_lower(metin: str) -> str:
    return str(metin or "").replace("İ", "i").replace("I", "ı").casefold()


def tr_capitalize_word(kelime: str) -> str:
    if not kelime:
        return ""
    kucuk = tr_lower(kelime)
    ilk = kucuk[0]
    if ilk == "i":
        ilk_buyuk = "İ"
    elif ilk == "ı":
        ilk_buyuk = "I"
    else:
        ilk_buyuk = ilk.upper()
    return ilk_buyuk + kucuk[1:]


def baslik_harfleri_buyut(metin: str) -> str:
    temiz = " ".join(str(metin or "").strip().split())
    if not temiz:
        return ""
    return " ".join(tr_capitalize_word(parca) for parca in temiz.split(" "))


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    hedef = db_path or DB_PATH
    hedef.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(hedef), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("LOWER", 1, lambda v: tr_lower(v) if isinstance(v, str) else v)
    return conn


def _tablo_var_mi(conn: sqlite3.Connection, tablo: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE",
        (tablo,),
    ).fetchone()
    return row is not None


def _kolonlar(conn: sqlite3.Connection, tablo: str) -> set[str]:
    return {r["name"] for r in conn.execute(f'PRAGMA table_info("{tablo}")').fetchall()}


def _kolon_bul(cols: set[str], adaylar: tuple[str, ...]) -> str | None:
    for a in adaylar:
        if a in cols:
            return a
    cols_cf = {tr_lower(c): c for c in cols}
    for a in adaylar:
        if tr_lower(a) in cols_cf:
            return cols_cf[tr_lower(a)]
    return None


def _decimal_cevir(val, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None or val == "":
        return default
    if isinstance(val, Decimal):
        return val if val.is_finite() else default
    if isinstance(val, (int, float)):
        d = Decimal(str(val))
        return d if d.is_finite() else default

    s = str(val).strip().replace("₺", "").replace("TL", "").replace(" ", "")
    if not s:
        return default
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s:
        parcalar = s.split(".")
        if len(parcalar) > 2 or (len(parcalar) == 2 and len(parcalar[1]) == 3):
            s = s.replace(".", "")

    try:
        d = Decimal(s)
        return d if d.is_finite() else default
    except InvalidOperation:
        return default


def _para_yuvarla(val: Decimal) -> Decimal:
    return val.quantize(PARA_KURU, rounding=ROUND_HALF_UP)


def format_tl(val) -> str:
    d = _decimal_cevir(val, Decimal("0.00"))
    neg = d < 0
    mutlak = abs(_para_yuvarla(d))
    s = f"{mutlak:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s}"


def parse_tl(text) -> float:
    return float(_para_yuvarla(abs(_decimal_cevir(text, Decimal("0.00")))))


def _tarih_str_tr(val) -> str:
    if isinstance(val, datetime):
        return val.strftime("%d.%m.%Y")
    if isinstance(val, date):
        return val.strftime("%d.%m.%Y")
    s = str(val or "").strip()
    if not s:
        return datetime.now().strftime("%d.%m.%Y")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:19], fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return s


def _tarih_date(val) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return datetime.now().date()


def _cari_alanlarini_uyumla(conn):
    """Mevcut cari verilerine dokunmadan eksik alanlari ekler ve bos karsiliklarini doldurur."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cariler'").fetchone():
        return
    alanlar = {r[1] for r in conn.execute('PRAGMA table_info("cariler")')}
    for ad, tip in (("unvan", "TEXT"), ("ticari_unvan", "TEXT"),
                    ("grup", "TEXT"), ("grubu", "TEXT"), ("bakiye", "REAL DEFAULT 0.0")):
        if ad not in alanlar:
            conn.execute(f'ALTER TABLE "cariler" ADD COLUMN "{ad}" {tip}')
    # Iki ayni anlami tasiyan sutundan bos olana digerini kopyala.
    conn.execute("""UPDATE cariler SET
        unvan = CASE WHEN TRIM(COALESCE(unvan,'')) = '' THEN ticari_unvan ELSE unvan END,
        ticari_unvan = CASE WHEN TRIM(COALESCE(ticari_unvan,'')) = '' THEN unvan ELSE ticari_unvan END,
        grup = CASE WHEN TRIM(COALESCE(grup,'')) = '' THEN grubu ELSE grup END,
        grubu = CASE WHEN TRIM(COALESCE(grubu,'')) = '' THEN grup ELSE grubu END
        WHERE TRIM(COALESCE(unvan,'')) = '' OR TRIM(COALESCE(ticari_unvan,'')) = ''
           OR TRIM(COALESCE(grup,'')) = '' OR TRIM(COALESCE(grubu,'')) = ''""")


def init_db() -> None:
    conn = get_connection(DB_PATH)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cariler (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unvan TEXT NOT NULL UNIQUE,
                cari_kodu TEXT,
                grubu TEXT DEFAULT 'GENEL',
                yetkili_kisi TEXT,
                ticari_unvan TEXT,
                vergi_dairesi TEXT,
                vergi_no TEXT,
                telefon TEXT,
                eposta TEXT,
                ilce TEXT,
                il TEXT,
                mahalle TEXT,
                cadde TEXT,
                sokak TEXT,
                kapi_no TEXT,
                bakiye REAL DEFAULT 0.0,
                olusturma_tarihi TEXT
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tahsilatlar (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                makbuz_no TEXT UNIQUE NOT NULL,
                tarih TEXT NOT NULL,
                cari_id INTEGER,
                cari_unvan TEXT NOT NULL,
                odeme_yontemi TEXT NOT NULL,
                tutar REAL NOT NULL,
                aciklama TEXT,
                bakiye_etkisi REAL DEFAULT 0.0,
                olusturma_zamani TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kasa_hareketleri (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tarih TEXT NOT NULL,
                islem_turu TEXT NOT NULL,
                belge_no TEXT,
                cari_unvan TEXT,
                odeme_yontemi TEXT,
                tutar REAL NOT NULL,
                aciklama TEXT
            )
            """
        )

        t_cols = _kolonlar(conn, "tahsilatlar")
        for col_adi, col_tip in (
            ("makbuz_no", "TEXT"),
            ("tarih", "TEXT"),
            ("cari_id", "INTEGER"),
            ("cari_unvan", "TEXT"),
            ("odeme_yontemi", "TEXT"),
            ("tutar", "REAL DEFAULT 0.0"),
            ("aciklama", "TEXT"),
            ("bakiye_etkisi", "REAL DEFAULT 0.0"),
            ("olusturma_zamani", "TEXT"),
        ):
            if col_adi not in t_cols:
                conn.execute(f'ALTER TABLE "tahsilatlar" ADD COLUMN "{col_adi}" {col_tip}')

        _cari_alanlarini_uyumla(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _carileri_yukle() -> list[dict]:
    init_db()
    conn = get_connection(DB_PATH)
    try:
        if not _tablo_var_mi(conn, "cariler"):
            return []
        cols = _kolonlar(conn, "cariler")
        c_id = "id" if "id" in cols else None
        c_kod = _kolon_bul(cols, ("cari_kodu", "CariKod"))
        c_unvan = _kolon_bul(cols, ("ticari_unvan", "unvan", "cari_adi"))
        c_grubu = _kolon_bul(cols, ("grubu", "grup"))
        c_bakiye = _kolon_bul(cols, ("bakiye",))

        if not c_unvan:
            return []

        sec = [
            f'"{c_id}" AS id' if c_id else "rowid AS id",
            f'COALESCE("{c_kod}", \'\') AS cari_kodu' if c_kod else "'' AS cari_kodu",
            f'COALESCE("{c_unvan}", \'\') AS unvan',
            f'COALESCE("{c_grubu}", \'GENEL\') AS grubu' if c_grubu else "'GENEL' AS grubu",
            f'COALESCE("{c_bakiye}", 0.0) AS bakiye' if c_bakiye else "0.0 AS bakiye",
        ]
        rows = conn.execute(
            f'SELECT {", ".join(sec)} FROM "cariler" '
            f'WHERE "{c_unvan}" IS NOT NULL AND TRIM("{c_unvan}") != "" '
            f'ORDER BY TRIM("{c_unvan}") COLLATE NOCASE ASC'
        ).fetchall()

        kayitlar: list[dict] = []
        gorulen: set[str] = set()
        for r in rows:
            unvan = baslik_harfleri_buyut(str(r["unvan"] or "").strip())
            if not unvan:
                continue
            key = tr_lower(unvan)
            if key in gorulen:
                continue
            gorulen.add(key)
            kayitlar.append(
                {
                    "id": r["id"],
                    "cari_kodu": str(r["cari_kodu"] or "").strip(),
                    "unvan": unvan,
                    "grubu": str(r["grubu"] or "GENEL").strip(),
                    "bakiye": float(_decimal_cevir(r["bakiye"], Decimal("0.00"))),
                }
            )
        return kayitlar
    finally:
        conn.close()


def _cari_bakiye_guncelle(conn: sqlite3.Connection, cari_id, cari_unvan: str, degisim_tutar: float) -> None:
    """Cari bakiyesini ayni veritabaninda, dogru kayitta gunceller."""
    if not _tablo_var_mi(conn, "cariler"):
        raise sqlite3.IntegrityError("Cari tablosu bulunamadi.")
    cols = _kolonlar(conn, "cariler")
    c_bakiye = _kolon_bul(cols, ("bakiye",))
    c_unvan = _kolon_bul(cols, ("ticari_unvan", "unvan", "cari_adi"))
    if not c_bakiye or not c_unvan:
        raise sqlite3.IntegrityError("Cari bakiye veya unvan alani bulunamadi.")
    unvan_temiz = (cari_unvan or "").strip()
    if not unvan_temiz:
        raise sqlite3.IntegrityError("Cari unvani bos olamaz.")
    if cari_id is not None:
        rows = conn.execute(
            f'SELECT id FROM "cariler" WHERE id = ? AND LOWER(TRIM("{c_unvan}")) = LOWER(TRIM(?))',
            (cari_id, unvan_temiz),
        ).fetchall()
    else:
        rows = conn.execute(
            f'SELECT id FROM "cariler" WHERE LOWER(TRIM("{c_unvan}")) = LOWER(TRIM(?))',
            (unvan_temiz,),
        ).fetchall()
    if len(rows) != 1:
        raise sqlite3.IntegrityError("Cari kaydi bulunamadi veya unvan birden fazla kayitta var. Kayit yapilmadi.")
    conn.execute(
        f'UPDATE "cariler" SET "{c_bakiye}" = ROUND(COALESCE("{c_bakiye}", 0.0) + ?, 2) WHERE id = ?',
        (degisim_tutar, rows[0]["id"]),
    )


def _sonraki_makbuz_no(conn: sqlite3.Connection) -> str:
    yil = datetime.now().year
    prefix = f"THS-{yil}-"
    cols = _kolonlar(conn, "tahsilatlar")
    c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
    if not c_makbuz:
        return f"{prefix}0001"

    rows = conn.execute(
        f'SELECT "{c_makbuz}" AS mno FROM "tahsilatlar" WHERE "{c_makbuz}" LIKE ?',
        (f"{prefix}%",),
    ).fetchall()
    max_num = 0
    for r in rows:
        mno = str(r["mno"] or "").strip()
        m = re.search(r"(\d+)$", mno)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{prefix}{max_num + 1:04d}"


def sonraki_makbuz_no() -> str:
    init_db()
    conn = get_connection(DB_PATH)
    try:
        return _sonraki_makbuz_no(conn)
    finally:
        conn.close()


def kanal_eslestir(yontem: str) -> str:
    y = tr_lower(yontem)
    if "nakit" in y:
        return "Nakit Kasa"
    if "havale" in y or "eft" in y or "banka" in y:
        return "Banka / Havale"
    if "kredi" in y or "pos" in y or "kart" in y:
        return "POS / Kredi Kartı"
    return "Çek / Senet"


def _kasa_kaydi_ekle(
    conn: sqlite3.Connection,
    tarih_str: str,
    cari_unvan: str,
    odeme_yontemi: str,
    makbuz_no: str,
    tutar: float,
    aciklama: str,
) -> None:
    if not _tablo_var_mi(conn, "kasa_hareketleri"):
        return
    cols = _kolonlar(conn, "kasa_hareketleri")
    kanal = kanal_eslestir(odeme_yontemi)
    kasa_acik = baslik_harfleri_buyut(aciklama) or f"Tahsilat - {makbuz_no}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    veri_adaylari: dict[str, object] = {
        "tarih": tarih_str,
        "islem_turu": "GİRİŞ",
        "kanal": kanal,
        "odeme_kanali": kanal,
        "cari_unvan": cari_unvan,
        "ilgili_kisi": cari_unvan,
        "referans_no": makbuz_no,
        "belge_no": makbuz_no,
        "odeme_yontemi": odeme_yontemi,
        "tutar": tutar,
        "aciklama": kasa_acik,
        "olusturma_zamani": now_str,
        "created_at": now_str,
    }

    hedef_kolonlar = [k for k in veri_adaylari if k in cols]
    if not hedef_kolonlar or "tutar" not in hedef_kolonlar:
        return

    placeholders = ", ".join("?" for _ in hedef_kolonlar)
    kolon_sql = ", ".join(f'"{k}"' for k in hedef_kolonlar)
    degerler = [veri_adaylari[k] for k in hedef_kolonlar]
    conn.execute(f'INSERT INTO "kasa_hareketleri" ({kolon_sql}) VALUES ({placeholders})', degerler)


def _kasa_kaydi_sil(conn: sqlite3.Connection, makbuz_no: str) -> None:
    if not makbuz_no or not _tablo_var_mi(conn, "kasa_hareketleri"):
        return
    cols = _kolonlar(conn, "kasa_hareketleri")
    ref_col = _kolon_bul(cols, ("referans_no", "belge_no"))
    if not ref_col:
        return
    tur_col = _kolon_bul(cols, ("islem_turu",))
    if tur_col:
        conn.execute(
            f'DELETE FROM "kasa_hareketleri" WHERE "{ref_col}" = ? '
            f'AND (LOWER(COALESCE("{tur_col}", \'\')) LIKE \'%giriş%\' OR LOWER(COALESCE("{tur_col}", \'\')) LIKE \'%giris%\')',
            (makbuz_no,),
        )
    else:
        conn.execute(f'DELETE FROM "kasa_hareketleri" WHERE "{ref_col}" = ?', (makbuz_no,))


def tahsilat_kaydet(
    makbuz_no: str,
    tarih,
    cari_id,
    cari_unvan: str,
    odeme_yontemi: str,
    tutar: float,
    aciklama: str,
) -> tuple[bool, str]:
    init_db()
    tarih_str = _tarih_str_tr(tarih)
    unvan_temiz = baslik_harfleri_buyut(cari_unvan)
    yontem_temiz = (odeme_yontemi or "Nakit").strip()
    acik_temiz = baslik_harfleri_buyut(aciklama)
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)

    conn = get_connection(DB_PATH)
    try:
        cols = _kolonlar(conn, "tahsilatlar")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
        makbuz_aday = (makbuz_no or "").strip() or _sonraki_makbuz_no(conn)

        var_mi = conn.execute(
            f'SELECT 1 FROM "tahsilatlar" WHERE LOWER(TRIM(COALESCE("{c_makbuz}", \'\'))) = LOWER(TRIM(?)) LIMIT 1',
            (makbuz_aday,),
        ).fetchone()
        if var_mi:
            makbuz_aday = _sonraki_makbuz_no(conn)

        bakiye_etkisi_flt = float(-tutar_dec)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        veri_adaylari: dict[str, object] = {
            "makbuz_no": makbuz_aday,
            "fis_no": makbuz_aday,
            "belge_no": makbuz_aday,
            "tarih": tarih_str,
            "islem_tarihi": tarih_str,
            "cari_id": cari_id,
            "cari_unvan": unvan_temiz,
            "firma_unvani": unvan_temiz,
            "odeme_yontemi": yontem_temiz,
            "islem_turu": yontem_temiz,
            "tutar": tutar_net,
            "bakiye_etkisi": bakiye_etkisi_flt,
            "aciklama": acik_temiz,
            "olusturma_zamani": now_str,
            "created_at": now_str,
        }
        hedef_kolonlar = [k for k in veri_adaylari if k in cols]
        placeholders = ", ".join("?" for _ in hedef_kolonlar)
        kolon_sql = ", ".join(f'"{k}"' for k in hedef_kolonlar)
        degerler = [veri_adaylari[k] for k in hedef_kolonlar]

        conn.execute(f'INSERT INTO "tahsilatlar" ({kolon_sql}) VALUES ({placeholders})', degerler)
        _kasa_kaydi_ekle(conn, tarih_str, unvan_temiz, yontem_temiz, makbuz_aday, tutar_net, acik_temiz)
        _cari_bakiye_guncelle(conn, cari_id, unvan_temiz, bakiye_etkisi_flt)
        conn.commit()
        return True, f"{makbuz_aday} kaydedildi ve kasa/cari bakiyeleri güncellendi."
    except sqlite3.Error as exc:
        conn.rollback()
        return False, f"Tahsilat kaydı sırasında veritabanı hatası: {exc}"
    finally:
        conn.close()


def tahsilat_guncelle(
    tahsilat_id: int,
    makbuz_no: str,
    tarih,
    cari_id,
    cari_unvan: str,
    odeme_yontemi: str,
    tutar: float,
    aciklama: str,
) -> tuple[bool, str]:
    init_db()
    tarih_str = _tarih_str_tr(tarih)
    unvan_temiz = baslik_harfleri_buyut(cari_unvan)
    yontem_temiz = (odeme_yontemi or "Nakit").strip()
    acik_temiz = baslik_harfleri_buyut(aciklama)
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)
    bakiye_etkisi_flt = float(-tutar_dec)

    conn = get_connection(DB_PATH)
    try:
        cols = _kolonlar(conn, "tahsilatlar")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
        c_cari_id = "cari_id" if "cari_id" in cols else None

        eski = conn.execute('SELECT * FROM "tahsilatlar" WHERE id = ?', (tahsilat_id,)).fetchone()
        if not eski:
            return False, "Güncellenecek tahsilat kaydı bulunamadı."

        eski_makbuz = str(eski[c_makbuz] or "").strip() if c_makbuz else ""
        eski_unvan = str(eski[c_unvan] or "").strip() if c_unvan else ""
        eski_tutar = float(_para_yuvarla(abs(_decimal_cevir(eski[c_tutar], Decimal("0.00"))))) if c_tutar else 0.0
        eski_etki = float(_para_yuvarla(_decimal_cevir(eski[c_etki], Decimal("0.00")))) if c_etki else 0.0
        eski_cari_id = eski[c_cari_id] if c_cari_id else None

        geri_etki = -eski_etki
        _kasa_kaydi_sil(conn, eski_makbuz)
        _cari_bakiye_guncelle(conn, eski_cari_id, eski_unvan, geri_etki)

        makbuz_aday = (makbuz_no or "").strip() or eski_makbuz or _sonraki_makbuz_no(conn)
        cakisma = conn.execute(
            f'SELECT 1 FROM "tahsilatlar" WHERE id != ? AND LOWER(TRIM(COALESCE("{c_makbuz}", \'\'))) = LOWER(TRIM(?)) LIMIT 1',
            (tahsilat_id, makbuz_aday),
        ).fetchone()
        if cakisma:
            makbuz_aday = _sonraki_makbuz_no(conn)

        veri_adaylari: dict[str, object] = {
            "makbuz_no": makbuz_aday,
            "fis_no": makbuz_aday,
            "belge_no": makbuz_aday,
            "tarih": tarih_str,
            "islem_tarihi": tarih_str,
            "cari_id": cari_id,
            "cari_unvan": unvan_temiz,
            "firma_unvani": unvan_temiz,
            "odeme_yontemi": yontem_temiz,
            "islem_turu": yontem_temiz,
            "tutar": tutar_net,
            "bakiye_etkisi": bakiye_etkisi_flt,
            "aciklama": acik_temiz,
        }
        hedef_kolonlar = [k for k in veri_adaylari if k in cols]
        set_sql = ", ".join(f'"{k}" = ?' for k in hedef_kolonlar)
        degerler = [veri_adaylari[k] for k in hedef_kolonlar] + [tahsilat_id]

        conn.execute(f'UPDATE "tahsilatlar" SET {set_sql} WHERE id = ?', degerler)
        _kasa_kaydi_ekle(conn, tarih_str, unvan_temiz, yontem_temiz, makbuz_aday, tutar_net, acik_temiz)
        _cari_bakiye_guncelle(conn, cari_id, unvan_temiz, bakiye_etkisi_flt)
        conn.commit()
        return True, f"{makbuz_aday} güncellendi ve kasa/cari bakiyeleri düzeltildi."
    except sqlite3.Error as exc:
        conn.rollback()
        return False, f"Güncelleme sırasında veritabanı hatası: {exc}"
    finally:
        conn.close()


def tahsilat_sil(tahsilat_id: int) -> tuple[bool, str]:
    init_db()
    conn = get_connection(DB_PATH)
    try:
        cols = _kolonlar(conn, "tahsilatlar")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
        c_cari_id = "cari_id" if "cari_id" in cols else None

        row = conn.execute('SELECT * FROM "tahsilatlar" WHERE id = ?', (tahsilat_id,)).fetchone()
        if not row:
            return False, "Silinecek tahsilat kaydı bulunamadı."

        makbuz_no = str(row[c_makbuz] or "").strip() if c_makbuz else ""
        unvan = str(row[c_unvan] or "").strip() if c_unvan else ""
        tutar_val = float(_para_yuvarla(abs(_decimal_cevir(row[c_tutar], Decimal("0.00"))))) if c_tutar else 0.0
        etki_val = float(_para_yuvarla(_decimal_cevir(row[c_etki], Decimal("0.00")))) if c_etki else 0.0
        cari_id = row[c_cari_id] if c_cari_id else None

        geri_alinacak_etki = -etki_val

        _kasa_kaydi_sil(conn, makbuz_no)
        _cari_bakiye_guncelle(conn, cari_id, unvan, geri_alinacak_etki)
        conn.execute('DELETE FROM "tahsilatlar" WHERE id = ?', (tahsilat_id,))
        conn.commit()
        return True, f"{makbuz_no or 'Kayıt'} silindi ve kasa/cari etkileri geri alındı."
    except sqlite3.Error as exc:
        conn.rollback()
        return False, f"Silme sırasında veritabanı hatası: {exc}"
    finally:
        conn.close()


def _tahsilatlari_yukle(limit: int = 200) -> tuple[list[dict], dict[str, Decimal]]:
    init_db()
    bugun_tr = datetime.now().strftime("%d.%m.%Y")
    bugun_iso = datetime.now().strftime("%Y-%m-%d")

    conn = get_connection(DB_PATH)
    try:
        cols = _kolonlar(conn, "tahsilatlar")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
        c_tarih = _kolon_bul(cols, ("tarih", "islem_tarihi"))
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_yontem = _kolon_bul(cols, ("odeme_yontemi", "islem_turu"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_acik = _kolon_bul(cols, ("aciklama",))
        c_cari_id = "cari_id" if "cari_id" in cols else None

        tutar_expr = f'COALESCE("{c_tutar}", 0.0)' if c_tutar else "0.0"
        toplam_tahsilat = _decimal_cevir(
            conn.execute(f'SELECT COALESCE(SUM({tutar_expr}), 0.0) AS s FROM "tahsilatlar"').fetchone()["s"]
        )

        if c_tarih:
            bugun_tahsilat = _decimal_cevir(
                conn.execute(
                    f'SELECT COALESCE(SUM({tutar_expr}), 0.0) AS s FROM "tahsilatlar" '
                    f'WHERE TRIM("{c_tarih}") IN (?, ?)',
                    (bugun_tr, bugun_iso),
                ).fetchone()["s"]
            )
        else:
            bugun_tahsilat = Decimal("0.00")

        toplam_alacak = Decimal("0.00")
        if _tablo_var_mi(conn, "cariler"):
            c_cols = _kolonlar(conn, "cariler")
            c_bak = _kolon_bul(c_cols, ("bakiye",))
            if c_bak:
                toplam_alacak = _decimal_cevir(
                    conn.execute(
                        f'SELECT COALESCE(SUM("{c_bak}"), 0.0) AS s FROM "cariler" WHERE "{c_bak}" > 0'
                    ).fetchone()["s"]
                )

        rows = conn.execute('SELECT * FROM "tahsilatlar" ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
        kayitlar: list[dict] = []
        for r in rows:
            tutar_d = _decimal_cevir(r[c_tutar], Decimal("0.00")) if c_tutar else Decimal("0.00")
            kayitlar.append(
                {
                    "id": r["id"],
                    "cari_id": r[c_cari_id] if c_cari_id else None,
                    "makbuz_no": str(r[c_makbuz] or "-").strip() if c_makbuz else "-",
                    "tarih": _tarih_str_tr(r[c_tarih]) if c_tarih else bugun_tr,
                    "cari_unvan": baslik_harfleri_buyut(str(r[c_unvan] or "-").strip()) if c_unvan else "-",
                    "odeme_yontemi": str(r[c_yontem] or "Nakit").strip() if c_yontem else "Nakit",
                    "tutar": float(tutar_d),
                    "aciklama": baslik_harfleri_buyut(str(r[c_acik] or "").strip()) if c_acik else "",
                }
            )

        return kayitlar, {
            "toplam": _para_yuvarla(toplam_tahsilat),
            "bugun": _para_yuvarla(bugun_tahsilat),
            "kalan_alacak": _para_yuvarla(toplam_alacak),
        }
    finally:
        conn.close()


def canli_para_formati_aktif_et(rev: int = 0, oturum_id: int = 0) -> None:
    components.html(
        r"""
        <script>
        (function () {
            const doc = window.parent.document;
            const win = window.parent;

            // Ortak sayfada tahsilat modulunun dinleyicilerine dokunma.
            if (win.__thsParaFormatHandler) {
                doc.removeEventListener("input", win.__thsParaFormatHandler, true);
            }
            if (win.__thsParaFocusHandler) {
                doc.removeEventListener("focusin", win.__thsParaFocusHandler, true);
            }
            if (win.__thsParaBlurHandler) {
                doc.removeEventListener("focusout", win.__thsParaBlurHandler, true);
            }
            if (win.__thsParaObs) {
                win.__thsParaObs.disconnect();
                win.__thsParaObs = null;
            }

            function tutarAlaniMi(input) {
                // Sadece odeme modulunun Tutar girdisini isle.
                return input && input.tagName === "INPUT" &&
                    input.getAttribute("placeholder") === "0,00" &&
                    !!input.closest('[class*="st-key-ths_tutar_"]');
            }

            function degerAta(input, yeniDeger) {
                const eski = input.value;
                const setter = Object.getOwnPropertyDescriptor(
                    win.HTMLInputElement.prototype, "value"
                )?.set;
                if (setter) setter.call(input, yeniDeger);
                else input.value = yeniDeger;
                // React'e eski ve yeni deger farkini bildir.
                if (input._valueTracker) input._valueTracker.setValue(eski);
                input.dispatchEvent(new win.Event("input", { bubbles: true }));
            }

            function durumGuncelle(input) {
                if (!tutarAlaniMi(input)) return;
                const wrap = input.closest('[data-testid="stTextInput"]');
                const col = input.closest('[data-testid="column"]');
                const raw = String(input.value || "").trim();
                const aktif = doc.activeElement === input || (raw && raw !== "0,00");
                if (wrap) wrap.classList.toggle("ths-tutar-aktif", !!aktif);
                if (col) {
                    if (aktif) {
                        col.dataset.thsGenis = "1";
                        col.style.flex = "1.85 1 0%";
                        col.style.minWidth = "220px";
                    } else if (col.dataset.thsGenis === "1") {
                        col.style.flex = "";
                        col.style.minWidth = "";
                        delete col.dataset.thsGenis;
                    }
                }
                input.style.fontSize = aktif ? "1.15rem" : "";
                input.style.fontWeight = aktif ? "700" : "";
                input.style.minHeight = aktif ? "48px" : "";
                input.style.paddingTop = aktif ? "10px" : "";
                input.style.paddingBottom = aktif ? "10px" : "";
                input.style.backgroundColor = aktif ? "#f0fdfa" : "";
                input.style.borderColor = aktif ? "#0f766e" : "";
            }

            function formatla(e) {
                if (!e.isTrusted || !tutarAlaniMi(e.target)) return;
                const input = e.target;
                const eski = input.value;
                const imlec = input.selectionStart == null ? eski.length : input.selectionStart;
                const val = eski.replace(/[^0-9.,]/g, "");
                const virgulIdx = val.lastIndexOf(",");
                let tamKisim = val;
                let kurusKismi = "";
                if (virgulIdx !== -1) {
                    tamKisim = val.slice(0, virgulIdx);
                    kurusKismi = "," + val.slice(virgulIdx + 1).replace(/\D/g, "").slice(0, 2);
                } else {
                    const m = val.match(/\.(\d{1,2})$/);
                    if (m) {
                        tamKisim = val.slice(0, -m[0].length);
                        kurusKismi = "," + m[1];
                    }
                }
                let rakam = tamKisim.replace(/\D/g, "").replace(/^0+(?=\d)/, "");
                if (!rakam && kurusKismi) rakam = "0";
                const formatliTam = rakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                const yeni = formatliTam + kurusKismi;
                if (eski !== yeni) {
                    // Imlecin solundaki rakam sayisini koru (binlik noktalardan etkilenmesin).
                    const oncesiRakam = (eski.slice(0, imlec).match(/\d/g) || []).length;
                    const kurusta = eski.slice(0, imlec).includes(",");
                    degerAta(input, yeni);
                    let pos = 0, say = 0;
                    while (pos < yeni.length && say < oncesiRakam) {
                        if (/\d/.test(yeni[pos])) say++;
                        pos++;
                    }
                    if (kurusta && yeni.includes(",")) pos = Math.max(pos, yeni.indexOf(",") + 1);
                    try { input.setSelectionRange(pos, pos); } catch (_) {}
                }
                durumGuncelle(input);
            }

            win.__thsParaFormatHandler = formatla;
            doc.addEventListener("input", formatla, true);
            win.__thsParaFocusHandler = function (e) {
                if (!tutarAlaniMi(e.target)) return;
                e.target.setAttribute("inputmode", "decimal");
                durumGuncelle(e.target);
            };
            doc.addEventListener("focusin", win.__thsParaFocusHandler, true);
            win.__thsParaBlurHandler = function (e) {
                if (!tutarAlaniMi(e.target)) return;
                setTimeout(function () { durumGuncelle(e.target); }, 0);
            };
            doc.addEventListener("focusout", win.__thsParaBlurHandler, true);

            // Form her kayitta yeniden olusturulsa da merkezi dinleyici calisir.
            doc.querySelectorAll('input[placeholder="0,00"]').forEach(function (input) {
                if (tutarAlaniMi(input)) {
                    input.setAttribute("inputmode", "decimal");
                    durumGuncelle(input);
                }
            });
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def acilir_oneri_listesini_aktif_et(cari_onerileri: list[dict], rev: int = 0, oturum_id: int = 0) -> None:
    cari_js = json.dumps(cari_onerileri if isinstance(cari_onerileri, list) else [], ensure_ascii=False)
    tag = f"{oturum_id}:{rev}"
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const cariList = {cari_js};
            const revTag = "{tag}";

            if (!doc.getElementById("ths-acilir-oneri-stil")) {{
                const style = doc.createElement("style");
                style.id = "ths-acilir-oneri-stil";
                style.textContent = `
                    .acilir-oneri-menu {{
                        position: fixed !important;
                        z-index: 99998 !important;
                        background: #2c3e50 !important;
                        border: 1px solid #4a587f !important;
                        border-radius: 10px !important;
                        box-shadow: 0 12px 28px rgba(15, 23, 42, 0.35) !important;
                        max-height: 240px !important;
                        overflow-y: auto !important;
                        padding: 4px 0 !important;
                    }}
                    .acilir-oneri-oge {{
                        padding: 8px 12px !important;
                        cursor: pointer !important;
                        color: #f8fafc !important;
                        border-bottom: 1px solid rgba(255, 255, 255, 0.08) !important;
                        font-size: 12.5px !important;
                        line-height: 1.35 !important;
                    }}
                    .acilir-oneri-oge:last-child {{ border-bottom: none !important; }}
                    .acilir-oneri-oge:hover {{ background: #164e63 !important; }}
                    .acilir-oneri-baslik {{ font-weight: 700 !important; color: #ffffff !important; display: block !important; }}
                    .acilir-oneri-alt {{ font-size: 11px !important; color: #cbd5e1 !important; display: block !important; margin-top: 2px !important; }}
                `;
                doc.head.appendChild(style);
            }}

            function trKucuk(s) {{
                return String(s || "").replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase();
            }}

            function trBaslik(str) {{
                return String(str || "")
                    .split(/(\\s+)/)
                    .map(parca => {{
                        if (/^\\s+$/.test(parca) || !parca) return parca;
                        const low = parca
                            .replace(/İ/g, "i")
                            .replace(/I/g, "ı")
                            .toLocaleLowerCase("tr-TR");
                        const ilk = low.charAt(0);
                        const ilkBuyuk = ilk === "i" ? "İ" : (ilk === "ı" ? "I" : ilk.toLocaleUpperCase("tr-TR"));
                        return ilkBuyuk + low.slice(1);
                    }})
                    .join("");
            }}

            function nativeDegerAta(inp, val) {{
                const proto = window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) setter.call(inp, val);
                else inp.value = val;
                if (inp._valueTracker) inp._valueTracker.setValue("");
                inp.dispatchEvent(new Event("input", {{ bubbles: true }}));
                inp.dispatchEvent(new Event("change", {{ bubbles: true }}));
            }}

            function kapat() {{
                const m = doc.getElementById("ths-aktif-acilir-oneri-menu");
                if (m) m.remove();
            }}

            function goster(inp) {{
                kapat();
                const q = trKucuk(inp.value).trim();
                const eslesen = (q
                    ? cariList.filter(x =>
                        trKucuk(x.unvan).includes(q) ||
                        trKucuk(x.kod).includes(q) ||
                        trKucuk(x.grup).includes(q)
                    )
                    : cariList
                ).slice(0, 8);
                if (!eslesen.length) return;

                const rect = inp.getBoundingClientRect();
                if (!rect.width) return;

                const menu = doc.createElement("div");
                menu.id = "ths-aktif-acilir-oneri-menu";
                menu.className = "acilir-oneri-menu";
                menu.style.left = Math.max(8, rect.left) + "px";
                menu.style.top = (rect.bottom + 4) + "px";
                menu.style.width = Math.max(rect.width, 240) + "px";

                eslesen.forEach(item => {{
                    const div = doc.createElement("div");
                    div.className = "acilir-oneri-oge";
                    const altTxt = [item.kod, item.grup, item.bakiye_txt].filter(Boolean).join(" • ");
                    div.innerHTML = `<span class="acilir-oneri-baslik">${{item.unvan}}</span><span class="acilir-oneri-alt">${{altTxt}}</span>`;
                    div.addEventListener("pointerdown", e => {{
                        e.preventDefault();
                        e.stopPropagation();
                        nativeDegerAta(inp, item.unvan);
                        kapat();
                    }});
                    menu.appendChild(div);
                }});
                doc.body.appendChild(menu);
            }}

            function bagla() {{
                doc.querySelectorAll('[data-testid="stTextInput"] input').forEach(inp => {{
                    const wrap = inp.closest('[data-testid="stTextInput"]');
                    const lbl = wrap ? wrap.querySelector("label") : null;
                    const lblText = lbl ? lbl.textContent : "";
                    const ph = inp.getAttribute("placeholder") || "";

                    const isCariInput = lblText.includes("Müşteri / Ünvan");
                    const isAciklama = lblText.includes("Açıklama");
                    const isAra = ph.includes("Ara");

                    if (!isCariInput && !isAciklama && !isAra) return;
                    if (inp.dataset.thsOneriRev === revTag) return;
                    inp.dataset.thsOneriRev = revTag;

                    inp.addEventListener("input", () => {{
                        const bas = inp.selectionStart ?? inp.value.length;
                        const son = inp.selectionEnd ?? inp.value.length;
                        const yeni = trBaslik(inp.value);
                        if (yeni !== inp.value) {{
                            nativeDegerAta(inp, yeni);
                            try {{ inp.setSelectionRange(bas, son); }} catch (_) {{}}
                        }}
                        if (isCariInput || isAra) goster(inp);
                    }});
                    inp.addEventListener("focus", () => {{ if (isCariInput || isAra) goster(inp); }});
                    inp.addEventListener("click", () => {{ if (isCariInput || isAra) goster(inp); }});
                }});
            }}

            if (window.parent.__thsOneriDocClick) {{
                doc.removeEventListener("pointerdown", window.parent.__thsOneriDocClick, true);
            }}
            window.parent.__thsOneriDocClick = e => {{
                const m = doc.getElementById("ths-aktif-acilir-oneri-menu");
                if (!m) return;
                if (m.contains(e.target)) return;
                if (e.target && e.target.tagName === "INPUT") return;
                kapat();
            }};
            doc.addEventListener("pointerdown", window.parent.__thsOneriDocClick, true);

            if (window.parent.__thsOneriScroll) {{
                window.parent.removeEventListener("scroll", window.parent.__thsOneriScroll, true);
            }}
            window.parent.__thsOneriScroll = kapat;
            window.parent.addEventListener("scroll", window.parent.__thsOneriScroll, true);

            if (window.parent.__thsOneriObs) {{
                window.parent.__thsOneriObs.disconnect();
            }}
            kapat();
            bagla();
            const obs = new MutationObserver(bagla);
            if (doc.body) obs.observe(doc.body, {{ childList: true, subtree: true }});
            window.parent.__thsOneriObs = obs;
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _tahsilat_detay_icerigi_ciz(item: dict) -> None:
    st.markdown(
        f"""<div style="display:flex; justify-content:space-between; border-bottom:1px dashed #cbd5e1; padding-bottom:8px; margin-bottom:10px; gap:8px; flex-wrap:wrap; font-size:13px;">
<div>
<div style="font-weight:700; color:#0f172a; font-size:14px;">TAHSİLAT MAKBUZU</div>
<div>Makbuz No: <strong>{html.escape(item.get('makbuz_no') or '-')}</strong></div>
<div>Cari: <strong>{html.escape(baslik_harfleri_buyut(item.get('cari_unvan') or '-'))}</strong></div>
</div>
<div style="text-align:right;">
<div>Tarih: <strong>{html.escape(item.get('tarih') or '-')}</strong></div>
<div>Yöntem: <strong>{html.escape(item.get('odeme_yontemi') or 'Nakit')}</strong></div>
<div style="color:#0f766e; font-weight:700;">₺ {html.escape(format_tl(item.get('tutar') or 0.0))}</div>
</div>
</div>
<div style="font-size:12.5px; color:#0f172a; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px;">
<strong>Açıklama:</strong> {html.escape(baslik_harfleri_buyut(item.get('aciklama') or '-') or '-')}
</div>""",
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Tahsilat Detayı")
    def _tahsilat_tam_ekran_dialog(item: dict):
        _tahsilat_detay_icerigi_ciz(item)


def tahsilat_tam_ekran_ac(item: dict) -> None:
    if hasattr(st, "dialog"):
        _tahsilat_tam_ekran_dialog(item)
    else:
        st.session_state["ths_tam_ekran_kayit"] = item
        st.rerun()


def inject_tahsilat_css() -> None:
    st.markdown(
        """
<style>
* { box-sizing: border-box !important; }
html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; background-color: #f4f6f8; }
.main .block-container { max-width: 100% !important; padding-top: 0.75rem !important; padding-bottom: 2rem !important; padding-left: 0.75rem !important; padding-right: 0.75rem !important; }
.sg-hero-box { background: linear-gradient(135deg, #164e63 0%, #0f766e 100%); border-radius: 16px; padding: 15px 12px; color: #ffffff; margin-bottom: 12px; box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16); width: 100%; min-width: 0; }
.sg-hero-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); align-items: center; gap: 6px; width: 100%; margin-top: 10px; }
.sg-hero-col { text-align: center; background: rgba(255, 255, 255, 0.12); border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 10px; padding: 8px 4px; min-width: 0; }
.sg-hero-lbl { font-size: 10.5px; color: #ccfbf1; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sg-hero-val { font-size: 14px; font-weight: 700; letter-spacing: -0.2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-variant-numeric: tabular-nums; }
.sg-header-bar { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 11px 14px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04); }
.sg-total-strip { background: #e9f2f4; border: 1px solid #c5dce0; border-radius: 10px; padding: 9px 10px; font-size: 12px; font-weight: 600; color: #0b4f5c; text-align: center; margin: 10px 0 12px 0; line-height: 1.45; }
.kat-rozet { background: #e0f2fe; color: #0369a1; font-size: 11px; font-weight: 700; padding: 3px 10px; border-radius: 99px; white-space: nowrap; }
.ozet-tablo-wrap { width: 100%; overflow-x: auto; border-radius: 10px; border: 1px solid #e2e8f0; background: #ffffff; margin-top: 8px; box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08); -webkit-overflow-scrolling: touch; }
.ozet-tablo { width: 100%; border-collapse: collapse; font-size: 13px; background: #ffffff; }
.ozet-tablo thead tr { background-color: #164e63; color: #ffffff; text-align: left; }
.ozet-tablo th, .ozet-tablo td { padding: 8px 10px; border-bottom: 1px solid #f1f5f9; white-space: nowrap; color: #0f172a; }
.ozet-tablo th { color: #ffffff; font-weight: 700; }
.ozet-tablo tbody tr:nth-child(even) { background-color: #f8fafc; }
.ozet-tablo tbody tr:hover { background-color: #f0fdfa; }
.ozet-liste-ozet-kutu { margin-top: 10px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 12px; display: flex; justify-content: flex-end; box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04); }
.num-col { text-align: right !important; font-variant-numeric: tabular-nums; }
.ths-tutar-aktif input {
    font-size: 1.15rem !important;
    font-weight: 700 !important;
    min-height: 48px !important;
    background-color: #f0fdfa !important;
    border-color: #0f766e !important;
    box-shadow: 0 0 0 3px rgba(15, 118, 110, 0.14) !important;
}
div.stButton > button[kind="primary"], div.stButton > button[data-testid="stBaseButton-primary"] { background-color: #164e63 !important; border-color: #164e63 !important; color: #ffffff !important; font-weight: 700 !important; opacity: 1 !important; }
div.stButton > button[kind="primary"]:hover, div.stButton > button[data-testid="stBaseButton-primary"]:hover { background-color: #0f766e !important; border-color: #0f766e !important; color: #ffffff !important; }
div.stButton > button[kind="secondary"], div.stButton > button[data-testid="stBaseButton-secondary"], div.stButton > button:disabled { background-color: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important; font-weight: 600 !important; opacity: 1 !important; }
div.stButton > button:disabled { color: #94a3b8 !important; cursor: not-allowed !important; }
div[class*="st-key-kart_duzenle_"], div[class*="st-key-kart_tam_ekran_"] { display: flex !important; justify-content: flex-end !important; align-items: center !important; }
div[class*="st-key-kart_duzenle_"] button, div[class*="st-key-kart_tam_ekran_"] button { background-color: #f8fafc !important; border: 1px solid #cbd5e1 !important; border-radius: 10px !important; padding: 6px 6px !important; min-height: 36px !important; height: 36px !important; font-size: 14px !important; line-height: 1 !important; width: 34px !important; min-width: 34px !important; max-width: 34px !important; }
@media screen and (max-width: 480px) {
    .main .block-container { padding-left: 6px !important; padding-right: 6px !important; padding-top: 8px !important; }
    .sg-hero-box { padding: 11px 8px !important; border-radius: 12px !important; }
    .sg-hero-lbl { font-size: 9px !important; }
    .sg-hero-val { font-size: 11.5px !important; }
    .ozet-tablo { min-width: 560px !important; font-size: 10px !important; }
    .ozet-tablo th, .ozet-tablo td { padding: 5px 6px !important; }
}
</style>
""",
        unsafe_allow_html=True,
    )


def _form_durumunu_hazirla(rev: int):
    k_makbuz = f"ths_makbuz_{rev}"
    k_tarih = f"ths_tarih_{rev}"
    k_musteri = f"ths_musteri_unvan_{rev}"
    k_yontem = f"ths_odeme_yontemi_{rev}"
    k_tutar = f"ths_tutar_{rev}"
    k_aciklama = f"ths_aciklama_{rev}"

    if k_makbuz not in st.session_state:
        st.session_state[k_makbuz] = sonraki_makbuz_no()
    if k_tarih not in st.session_state:
        st.session_state[k_tarih] = datetime.now().date()
    if k_musteri not in st.session_state:
        st.session_state[k_musteri] = ""
    if k_yontem not in st.session_state:
        st.session_state[k_yontem] = "Nakit"
    if k_tutar not in st.session_state:
        st.session_state[k_tutar] = ""
    if k_aciklama not in st.session_state:
        st.session_state[k_aciklama] = ""

    return k_makbuz, k_tarih, k_musteri, k_yontem, k_tutar, k_aciklama


def modulu_yeniden_baslat(bildirim: tuple[str, str] | None = None) -> None:
    silinecek = [
        k for k in st.session_state.keys()
        if str(k).startswith((
            "ths_makbuz_",
            "ths_tarih_",
            "ths_musteri_unvan_",
            "ths_odeme_yontemi_",
            "ths_tutar_",
            "ths_aciklama_",
            "ths_arama_",
            "ths_yontem_filtre_",
            "ths_gorunum_",
            "ths_tablo_sec_",
        ))
    ]
    for k in silinecek:
        del st.session_state[k]

    st.session_state["ths_oturum_id"] = int(st.session_state.get("ths_oturum_id", 0)) + 1
    st.session_state["ths_form_rev"] = 0
    st.session_state["ths_secili_id"] = None
    st.session_state["ths_sil_onay_form"] = False
    st.session_state["ths_arama_temizle_bekliyor"] = False
    st.session_state["ths_liste_filtre"] = ""
    if bildirim:
        st.session_state["ths_bildirim"] = bildirim


def tahsilat_modulu_bileseni() -> None:
    init_db()
    inject_tahsilat_css()

    if "ths_oturum_id" not in st.session_state:
        st.session_state["ths_oturum_id"] = 0
    if "ths_form_rev" not in st.session_state:
        st.session_state["ths_form_rev"] = 0
    if "ths_secili_id" not in st.session_state:
        st.session_state["ths_secili_id"] = None
    if "ths_sil_onay_form" not in st.session_state:
        st.session_state["ths_sil_onay_form"] = False
    if "ths_tam_ekran_kayit" not in st.session_state:
        st.session_state["ths_tam_ekran_kayit"] = None
    if "ths_liste_filtre" not in st.session_state:
        st.session_state["ths_liste_filtre"] = ""
    if "ths_arama_temizle_bekliyor" not in st.session_state:
        st.session_state["ths_arama_temizle_bekliyor"] = False
    if "ths_yontem_filtre_kalici" not in st.session_state:
        st.session_state["ths_yontem_filtre_kalici"] = "Tüm Yöntemler"
    if "ths_gorunum_kalici" not in st.session_state:
        st.session_state["ths_gorunum_kalici"] = "Mobil Kartlar"

    if st.session_state.get("ths_tam_ekran_kayit") and not hasattr(st, "dialog"):
        with st.container(border=True):
            b_sol, b_sag = st.columns([5.2, 1.4], gap="small")
            with b_sol:
                st.markdown("### 🖥️ Tahsilat Detayı")
            with b_sag:
                if st.button("✖ Kapat", key="ths_tam_ekran_kapat", use_container_width=True):
                    st.session_state["ths_tam_ekran_kayit"] = None
                    st.rerun()
            _tahsilat_detay_icerigi_ciz(st.session_state["ths_tam_ekran_kayit"])

    if "ths_bildirim" in st.session_state and st.session_state["ths_bildirim"]:
        tur_msg, icerik_msg = st.session_state.pop("ths_bildirim")
        if tur_msg == "ok":
            st.success(icerik_msg)
        elif tur_msg == "warn":
            st.warning(icerik_msg)
        else:
            st.error(icerik_msg)

    tahsilatlar, ozet = _tahsilatlari_yukle(limit=200)
    cariler = _carileri_yukle()

    def formu_temizle():
        yeni_rev = int(st.session_state["ths_form_rev"]) + 1
        st.session_state["ths_form_rev"] = yeni_rev
        st.session_state["ths_secili_id"] = None
        st.session_state["ths_sil_onay_form"] = False
        st.session_state[f"ths_makbuz_{yeni_rev}"] = sonraki_makbuz_no()
        st.session_state[f"ths_tarih_{yeni_rev}"] = datetime.now().date()
        st.session_state[f"ths_musteri_unvan_{yeni_rev}"] = ""
        st.session_state[f"ths_odeme_yontemi_{yeni_rev}"] = "Nakit"
        st.session_state[f"ths_tutar_{yeni_rev}"] = ""
        st.session_state[f"ths_aciklama_{yeni_rev}"] = ""

    def tahsilati_forma_aktar(tahsilat_id: int):
        kayit = next((t for t in tahsilatlar if int(t["id"]) == int(tahsilat_id)), None)
        if not kayit:
            return
        yeni_rev = int(st.session_state["ths_form_rev"]) + 1
        st.session_state["ths_form_rev"] = yeni_rev
        st.session_state["ths_secili_id"] = int(kayit["id"])
        st.session_state["ths_sil_onay_form"] = False

        unvan_temiz = baslik_harfleri_buyut(kayit.get("cari_unvan") or "")
        yontem_secenekleri = ["Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"]
        yontem_kayit = kayit.get("odeme_yontemi") or "Nakit"
        if yontem_kayit not in yontem_secenekleri:
            for ys in yontem_secenekleri:
                if tr_lower(ys) in tr_lower(yontem_kayit) or tr_lower(yontem_kayit) in tr_lower(ys):
                    yontem_kayit = ys
                    break
            else:
                yontem_kayit = "Nakit"

        st.session_state[f"ths_makbuz_{yeni_rev}"] = kayit.get("makbuz_no") or sonraki_makbuz_no()
        st.session_state[f"ths_tarih_{yeni_rev}"] = _tarih_date(kayit.get("tarih"))
        st.session_state[f"ths_musteri_unvan_{yeni_rev}"] = unvan_temiz
        st.session_state[f"ths_odeme_yontemi_{yeni_rev}"] = yontem_kayit
        st.session_state[f"ths_tutar_{yeni_rev}"] = format_tl(kayit.get("tutar") or 0.0)
        st.session_state[f"ths_aciklama_{yeni_rev}"] = baslik_harfleri_buyut(kayit.get("aciklama") or "")

    rev = int(st.session_state["ths_form_rev"])
    oturum_id = int(st.session_state["ths_oturum_id"])
    k_makbuz, k_tarih, k_musteri, k_yontem, k_tutar, k_aciklama = _form_durumunu_hazirla(rev)
    duzenleme_aktif = bool(st.session_state.get("ths_secili_id"))

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">💰 Tahsilat İşlemleri</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Tahsilat girişi, kasa hareketleri ve cari bakiye düşümü</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{len(tahsilatlar)}<br><span style="font-size:10px; font-weight:400;">Makbuz</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Toplam Tahsilat</div><div class="sg-hero-val">₺ {format_tl(ozet["toplam"])}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün</div><div class="sg-hero-val">₺ {format_tl(ozet["bugun"])}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Kalan Alacak</div><div class="sg-hero-val">₺ {format_tl(ozet["kalan_alacak"])}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar">
<span style="font-weight:700; color:#0f172a;">🧾 Tahsilat Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Makbuz No</span>
</div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        if duzenleme_aktif:
            st.markdown("#### ✏️ Düzenleme")

        c1, c2 = st.columns(2, gap="small")
        with c1:
            makbuz_no = st.text_input("Makbuz No", key=k_makbuz)
        with c2:
            tarih_dt = st.date_input("Tarih", format="DD.MM.YYYY", key=k_tarih)

        musteri_unvan = st.text_input("Müşteri / Ünvan", placeholder="Cari aramak için yazın...", key=k_musteri)

        c5, c6 = st.columns(2, gap="small")
        with c5:
            odeme_yontemi = st.selectbox(
                "Tahsilat Yöntemi",
                options=["Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"],
                key=k_yontem,
            )
        with c6:
            tutar_str = st.text_input("Tutar (₺)", placeholder="0,00", key=k_tutar)

        aciklama = st.text_input("Açıklama (Opsiyonel)", placeholder="", key=k_aciklama)

        cari_unvan_map: dict[str, dict] = {tr_lower(c["unvan"]): c for c in cariler}
        cari_unvan = baslik_harfleri_buyut(musteri_unvan)
        eslesen_cari = cari_unvan_map.get(tr_lower(cari_unvan)) if cari_unvan else None
        cari_id = eslesen_cari["id"] if eslesen_cari else None
        tutar_val = parse_tl(tutar_str)

        st.markdown(
            f'<div class="sg-total-strip">Makbuz: <b>{html.escape((makbuz_no or "").strip() or "-")}</b> | '
            f'Yöntem: <b>{html.escape(odeme_yontemi)}</b> | '
            f'Tahsilat Tutarı: <b>₺ {format_tl(tutar_val)}</b></div>',
            unsafe_allow_html=True,
        )

        s1_c1, s1_c2 = st.columns(2, gap="small")
        s2_c1, s2_c2 = st.columns(2, gap="small")

        with s1_c1:
            if st.button(
                "💾 Kaydet",
                type="primary" if not duzenleme_aktif else "secondary",
                disabled=duzenleme_aktif,
                use_container_width=True,
                key=f"ths_kaydet_{rev}",
            ):
                if not cari_unvan:
                    st.warning("Lütfen müşteri / ünvan yazın veya öneri listesinden seçin.")
                elif tutar_val <= 0:
                    st.warning("Lütfen 0'dan büyük geçerli bir tahsilat tutarı girin.")
                else:
                    ok, msg = tahsilat_kaydet(
                        makbuz_no=(makbuz_no or "").strip(),
                        tarih=tarih_dt,
                        cari_id=cari_id,
                        cari_unvan=cari_unvan,
                        odeme_yontemi=odeme_yontemi,
                        tutar=tutar_val,
                        aciklama=(aciklama or "").strip(),
                    )
                    if ok:
                        modulu_yeniden_baslat(("ok", msg))
                        st.rerun()
                    else:
                        st.error(msg)

        with s1_c2:
            if st.button(
                "✏️ Düzenle",
                type="primary" if duzenleme_aktif else "secondary",
                disabled=not duzenleme_aktif,
                use_container_width=True,
                key=f"ths_duzenle_{rev}",
            ):
                if not cari_unvan:
                    st.warning("Lütfen müşteri / ünvan yazın veya öneri listesinden seçin.")
                elif tutar_val <= 0:
                    st.warning("Lütfen 0'dan büyük geçerli bir tahsilat tutarı girin.")
                else:
                    ok, msg = tahsilat_guncelle(
                        tahsilat_id=int(st.session_state["ths_secili_id"]),
                        makbuz_no=(makbuz_no or "").strip(),
                        tarih=tarih_dt,
                        cari_id=cari_id,
                        cari_unvan=cari_unvan,
                        odeme_yontemi=odeme_yontemi,
                        tutar=tutar_val,
                        aciklama=(aciklama or "").strip(),
                    )
                    if ok:
                        modulu_yeniden_baslat(("ok", msg))
                        st.rerun()
                    else:
                        st.error(msg)

        with s2_c1:
            if st.button(
                "🗑️ Sil",
                type="primary" if duzenleme_aktif else "secondary",
                disabled=not duzenleme_aktif,
                use_container_width=True,
                key=f"ths_sil_form_{rev}",
            ):
                st.session_state["ths_sil_onay_form"] = True
                st.rerun()

        with s2_c2:
            if st.button(
                "🧹 Temizle",
                type="secondary",
                use_container_width=True,
                key=f"ths_temizle_{rev}",
            ):
                formu_temizle()
                st.rerun()

        if duzenleme_aktif and st.session_state.get("ths_sil_onay_form"):
            st.warning(f"**{makbuz_no}** makbuzunu silmek istediğinize emin misiniz?")
            o1, o2 = st.columns(2, gap="small")
            with o1:
                if st.button("Onayla", type="primary", key=f"conf_form_ths_{rev}", use_container_width=True):
                    ok, msg = tahsilat_sil(int(st.session_state["ths_secili_id"]))
                    if ok:
                        modulu_yeniden_baslat(("warn", msg))
                        st.rerun()
                    else:
                        st.error(msg)
            with o2:
                if st.button("Vazgeç", key=f"canc_form_ths_{rev}", use_container_width=True):
                    st.session_state["ths_sil_onay_form"] = False
                    st.rerun()

    with st.expander(f"📋 Son Tahsilatlar ({len(tahsilatlar)} Kayıt)", expanded=False):
        if not tahsilatlar:
            st.info("Henüz kayıtlı tahsilat işlemi bulunmuyor.")
        else:
            arama_key = f"ths_arama_{rev}"
            if st.session_state.get("ths_arama_temizle_bekliyor"):
                st.session_state[arama_key] = ""
                st.session_state["ths_arama_temizle_bekliyor"] = False

            def _arama_bitti_uygula():
                st.session_state["ths_liste_filtre"] = str(st.session_state.get(arama_key) or "").strip()
                st.session_state["ths_arama_temizle_bekliyor"] = True

            st.text_input("Ara", placeholder="🔍 Ara...", label_visibility="collapsed", key=arama_key, on_change=_arama_bitti_uygula)

            aktif_filtre = str(st.session_state.get("ths_liste_filtre") or "").strip()
            if aktif_filtre:
                t_sol, t_sag = st.columns([4.2, 1.3], gap="small")
                with t_sol:
                    st.caption(f"Filtre: **{aktif_filtre}**")
                with t_sag:
                    if st.button("Temizle", key=f"ths_filtre_temizle_{rev}", use_container_width=True):
                        st.session_state["ths_liste_filtre"] = ""
                        st.session_state["ths_arama_temizle_bekliyor"] = True
                        st.rerun()

            f_col1, f_col2 = st.columns(2, gap="small")
            yontem_filtreleri = ["Tüm Yöntemler", "Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"]
            gorunum_secenekleri = ["Mobil Kartlar", "Özet Tablo"]
            with f_col1:
                yontem_filtre = st.selectbox(
                    "Yöntem",
                    yontem_filtreleri,
                    index=yontem_filtreleri.index(st.session_state["ths_yontem_filtre_kalici"])
                    if st.session_state["ths_yontem_filtre_kalici"] in yontem_filtreleri else 0,
                    key=f"ths_yontem_filtre_{rev}",
                )
                st.session_state["ths_yontem_filtre_kalici"] = yontem_filtre
            with f_col2:
                gorunum_turu = st.selectbox(
                    "Görünüm Türü",
                    gorunum_secenekleri,
                    index=gorunum_secenekleri.index(st.session_state["ths_gorunum_kalici"])
                    if st.session_state["ths_gorunum_kalici"] in gorunum_secenekleri else 0,
                    key=f"ths_gorunum_{rev}",
                )
                st.session_state["ths_gorunum_kalici"] = gorunum_turu

            filtreli = tahsilatlar
            if yontem_filtre != "Tüm Yöntemler":
                filtreli = [x for x in filtreli if tr_lower(x.get("odeme_yontemi")) == tr_lower(yontem_filtre)]
            if aktif_filtre:
                q = tr_lower(aktif_filtre)
                filtreli = [
                    x for x in filtreli
                    if q in tr_lower(x["cari_unvan"])
                    or q in tr_lower(x["makbuz_no"])
                    or q in tr_lower(x["odeme_yontemi"])
                    or q in tr_lower(x["aciklama"])
                ]

            st.caption(f"Gösterilen kayıt: {len(filtreli)} (Toplam: {len(tahsilatlar)})")

            if not filtreli:
                st.info("Gösterilecek tahsilat kaydı bulunamadı.")
            elif gorunum_turu == "Mobil Kartlar":
                with st.container(height=620, border=False):
                    for item in filtreli:
                        item_id = int(item["id"])
                        unvan_txt = html.escape(baslik_harfleri_buyut(item["cari_unvan"] or "-"))
                        makbuz_txt = html.escape(item["makbuz_no"] or "-")
                        tarih_txt = html.escape(item["tarih"] or "-")
                        yontem_txt = html.escape(item["odeme_yontemi"] or "Nakit")
                        tutar_txt = html.escape(format_tl(item["tutar"]))
                        acik_txt = html.escape(baslik_harfleri_buyut(item["aciklama"] or "-"))

                        with st.container(border=True):
                            u_sol, u_sag = st.columns([4.2, 2.4], gap="small")
                            with u_sol:
                                st.markdown(
                                    f'<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">'
                                    f'<span style="font-weight:700; font-size:15px; color:#0f172a;">{makbuz_txt}</span>'
                                    f'<span class="kat-rozet">{yontem_txt}</span>'
                                    f'</div>'
                                    f'<div style="font-size:12px; color:#64748b; margin-top:2px;">{unvan_txt} • {tarih_txt}</div>',
                                    unsafe_allow_html=True,
                                )
                            with u_sag:
                                b_duz, b_tam = st.columns(2, gap="small")
                                with b_duz:
                                    st.button(
                                        "✏️",
                                        key=f"kart_duzenle_{item_id}_{rev}",
                                        on_click=tahsilati_forma_aktar,
                                        args=(item_id,),
                                        help="Tahsilatı düzenlemek için forma aktar",
                                    )
                                with b_tam:
                                    if st.button("⛶", key=f"kart_tam_ekran_{item_id}_{rev}", help="Detayı tam ekran aç"):
                                        tahsilat_tam_ekran_ac(item)

                            st.markdown(
                                f'<div style="font-size:12px; color:#334155; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin:6px 0 2px 0;">'
                                f'<span>🧾 Açıklama: <strong>{acik_txt}</strong></span>'
                                f'<span>💰 Tutar: <strong style="color:#0f766e;">₺ {tutar_txt}</strong></span>'
                                f'</div>'
                                f'<details style="border-top:1px solid #e2e8f0; padding-top:8px; margin-top:6px;">'
                                f'<summary style="list-style:none; cursor:pointer; font-size:12px; font-weight:700; color:#0f766e;">&gt; Detay &amp; İşlem</summary>'
                                f'<div style="margin-top:8px; background:#ffffff; border:1px solid #e2e8f0; border-radius:10px; padding:10px; font-size:12px; color:#0f172a;">'
                                f'<div>Cari: <strong>{unvan_txt}</strong> • Makbuz: <strong>{makbuz_txt}</strong></div>'
                                f'<div>Tarih: <strong>{tarih_txt}</strong> • Yöntem: <strong>{yontem_txt}</strong></div>'
                                f'<div>Açıklama: {acik_txt}</div>'
                                f'</div></details>',
                                unsafe_allow_html=True,
                            )
            else:
                satirlar_html = []
                toplam_filtre = Decimal("0.00")
                secenekler = {}
                for item in filtreli:
                    tutar_d = _decimal_cevir(item["tutar"], Decimal("0.00"))
                    toplam_filtre += tutar_d
                    unvan_goster = baslik_harfleri_buyut(item["cari_unvan"])
                    satirlar_html.append(
                        f"<tr>"
                        f"<td><strong>{html.escape(item['makbuz_no'])}</strong></td>"
                        f"<td>{html.escape(item['tarih'])}</td>"
                        f"<td>{html.escape(unvan_goster)}</td>"
                        f"<td>{html.escape(item['odeme_yontemi'])}</td>"
                        f"<td class=\"num-col\"><strong>₺ {html.escape(format_tl(tutar_d))}</strong></td>"
                        f"<td>{html.escape(baslik_harfleri_buyut(item['aciklama']) or '-')}</td>"
                        f"</tr>"
                    )
                    secenekler[f"{item['makbuz_no']} - {unvan_goster}"] = int(item["id"])

                st.markdown(
                    f"""<div class="ozet-tablo-wrap">
<table class="ozet-tablo"><thead><tr><th>Makbuz No</th><th>Tarih</th><th>Müşteri / Cari</th><th>Yöntem</th><th class="num-col">Tutar</th><th>Açıklama</th></tr></thead><tbody>{''.join(satirlar_html)}</tbody></table>
</div>
<div class="ozet-liste-ozet-kutu">
<table style="width:260px; max-width:100%; border-collapse:collapse; font-size:13px;">
<tr><td style="padding:4px 6px; color:#334155;">Kayıt Sayısı</td><td style="padding:4px 6px; text-align:right; font-weight:600;">{len(filtreli)}</td></tr>
<tr style="background:#e2e8f0;"><td style="padding:6px 6px; font-weight:700;">Toplam Tahsilat</td><td style="padding:6px 6px; text-align:right; font-weight:700;">₺ {format_tl(toplam_filtre)}</td></tr>
</table>
</div>""",
                    unsafe_allow_html=True,
                )

                secilen_etiket = st.selectbox(
                    "Düzenlemek için tahsilat seçin",
                    ["— Tahsilat Seçin —"] + list(secenekler.keys()),
                    key=f"ths_tablo_sec_{rev}",
                )
                if secilen_etiket != "— Tahsilat Seçin —":
                    st.button(
                        "📌 Seçili Kaydı Forma Aktar",
                        type="secondary",
                        on_click=tahsilati_forma_aktar,
                        args=(secenekler[secilen_etiket],),
                        use_container_width=True,
                        key=f"ths_tablo_aktar_{rev}",
                    )

    cari_onerileri = [
        {
            "unvan": c["unvan"],
            "kod": c["cari_kodu"],
            "grup": c["grubu"],
            "bakiye_txt": f"₺ {format_tl(c['bakiye'])}",
        }
        for c in cariler
    ]

    canli_para_formati_aktif_et(rev, oturum_id)
    acilir_oneri_listesini_aktif_et(cari_onerileri, rev, oturum_id)


def main() -> None:
    st.set_page_config(page_title="Tahsilat İşlemleri", page_icon="💰", layout="wide", initial_sidebar_state="collapsed")
    tahsilat_modulu_bileseni()


if __name__ == "__main__":
    main()