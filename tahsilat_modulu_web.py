# -*- coding: utf-8 -*-
"""Mobil uyumlu Tahsilat İşlemleri modülü (tahsilat_modulu_web.py)."""
from __future__ import annotations

import html
import re
import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = Path(__file__).resolve().parent
PARA_KURU = Decimal("0.01")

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


def _veritabani_bul() -> Path:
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
        return BASE_DIR / "stok_takip.db"

    en_iyi_yol = mevcut_yollar[0]
    en_yuksek_skor = -1

    for yol in mevcut_yollar:
        try:
            conn = sqlite3.connect(str(yol), timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            hareket_top = sum(_tablo_satir_sayisi(conn, t) for t in HAREKET_TABLOLARI)
            cari_say = _tablo_satir_sayisi(conn, "cariler")
            conn.close()
            skor = hareket_top * 10 + cari_say
            if skor > en_yuksek_skor:
                en_yuksek_skor = skor
                en_iyi_yol = yol
        except sqlite3.Error:
            continue

    return en_iyi_yol


DB_PATH: Path = _veritabani_bul()


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    hedef = db_path or DB_PATH
    hedef.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(hedef), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.create_function("LOWER", 1, lambda v: v.casefold() if isinstance(v, str) else v)
    return conn


def _kolonlar(conn: sqlite3.Connection, tablo: str) -> set[str]:
    return {r["name"] for r in conn.execute(f'PRAGMA table_info("{tablo}")').fetchall()}


def _kolon_bul(cols: set[str], adaylar: tuple[str, ...]) -> str | None:
    for a in adaylar:
        if a in cols:
            return a
    cols_cf = {c.casefold(): c for c in cols}
    for a in adaylar:
        if a.casefold() in cols_cf:
            return cols_cf[a.casefold()]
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


def init_db():
    global DB_PATH
    DB_PATH = _veritabani_bul()

    with get_connection(DB_PATH) as conn:
        conn.execute("""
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
        """)

        conn.execute("""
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
        """)

        conn.execute("""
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
        """)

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

        conn.commit()


def _carileri_yukle() -> list[dict]:
    init_db()
    with get_connection(DB_PATH) as conn:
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
            unvan = str(r["unvan"] or "").strip()
            if not unvan:
                continue
            key = unvan.casefold()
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


def _cari_mevcut_bakiye(conn: sqlite3.Connection, cari_id, cari_unvan: str) -> Decimal:
    if not _tablo_var_mi(conn, "cariler"):
        return Decimal("0.00")
    cols = _kolonlar(conn, "cariler")
    c_bakiye = _kolon_bul(cols, ("bakiye",))
    if not c_bakiye:
        return Decimal("0.00")

    unvan_temiz = (cari_unvan or "").strip()
    if cari_id is not None:
        row = conn.execute(
            f'SELECT COALESCE("{c_bakiye}", 0.0) AS b FROM "cariler" WHERE id = ? LIMIT 1',
            (cari_id,),
        ).fetchone()
        if row:
            return _decimal_cevir(row["b"], Decimal("0.00"))

    if unvan_temiz:
        c_unvan = _kolon_bul(cols, ("ticari_unvan", "unvan", "cari_adi"))
        if c_unvan:
            row = conn.execute(
                f'SELECT COALESCE("{c_bakiye}", 0.0) AS b FROM "cariler" '
                f'WHERE TRIM("{c_unvan}") = TRIM(?) COLLATE NOCASE LIMIT 1',
                (unvan_temiz,),
            ).fetchone()
            if row:
                return _decimal_cevir(row["b"], Decimal("0.00"))

    return Decimal("0.00")


def _cari_alis_veya_borc_hareketi_var_mi(conn: sqlite3.Connection, cari_unvan: str) -> bool:
    unvan_temiz = (cari_unvan or "").strip()
    if not unvan_temiz:
        return False

    for tablo in ("alis_faturalari", "stok_giris_belgeleri"):
        if not _tablo_var_mi(conn, tablo):
            continue
        cols = _kolonlar(conn, tablo)
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani", "tedarikci_unvan", "unvan"))
        if not c_unvan:
            continue
        row = conn.execute(
            f'SELECT 1 FROM "{tablo}" WHERE TRIM(COALESCE("{c_unvan}", \'\')) = TRIM(?) COLLATE NOCASE LIMIT 1',
            (unvan_temiz,),
        ).fetchone()
        if row:
            return True

    if _tablo_var_mi(conn, "cari_hareketler"):
        cols = _kolonlar(conn, "cari_hareketler")
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani", "unvan"))
        c_borc = _kolon_bul(cols, ("borc", "borc_tutari"))
        c_belge = _kolon_bul(cols, ("belge_no", "islem_turu", "tur"))
        if c_unvan:
            kosullar = [f'TRIM(COALESCE("{c_unvan}", \'\')) = TRIM(?) COLLATE NOCASE']
            if c_borc:
                kosullar.append(f'COALESCE("{c_borc}", 0.0) > 0')
            elif c_belge:
                kosullar.append(
                    f'(UPPER(COALESCE("{c_belge}", \'\')) LIKE \'ALS-%\' '
                    f'OR LOWER(COALESCE("{c_belge}", \'\')) LIKE \'%alış%\' '
                    f'OR LOWER(COALESCE("{c_belge}", \'\')) LIKE \'%alis%\')'
                )
            sql = f'SELECT 1 FROM "cari_hareketler" WHERE {" AND ".join(kosullar)} LIMIT 1'
            if conn.execute(sql, (unvan_temiz,)).fetchone():
                return True

    return False


def _tahsilat_bakiye_etkisi_hesapla(conn: sqlite3.Connection, cari_id, cari_unvan: str, tutar_net: Decimal) -> Decimal:
    """
    Aynı firmadan mal/borç alımı varsa (veya bakiye borç yönündeyse) tahsilat tutarı borca eklenir (-tutar).
    Müşteri alacağı söz konusuysa (bakiye > 0 ve alış/borç hareketi yoksa) alacaktan düşülür (-tutar).
    """
    mevcut_bakiye = _cari_mevcut_bakiye(conn, cari_id, cari_unvan)
    alis_veya_borc_var = _cari_alis_veya_borc_hareketi_var_mi(conn, cari_unvan)

    if mevcut_bakiye < Decimal("0.00") or alis_veya_borc_var:
        return -tutar_net
    return -tutar_net


def _cari_bakiye_guncelle(conn: sqlite3.Connection, cari_id, cari_unvan: str, degisim_tutar: float):
    if not _tablo_var_mi(conn, "cariler"):
        return
    cols = _kolonlar(conn, "cariler")
    c_bakiye = _kolon_bul(cols, ("bakiye",))
    if not c_bakiye:
        return

    unvan_temiz = (cari_unvan or "").strip()
    if cari_id is not None:
        conn.execute(
            f'UPDATE "cariler" SET "{c_bakiye}" = COALESCE("{c_bakiye}", 0.0) + ? WHERE id = ?',
            (degisim_tutar, cari_id),
        )
    elif unvan_temiz:
        c_unvan = _kolon_bul(cols, ("ticari_unvan", "unvan", "cari_adi"))
        if c_unvan:
            conn.execute(
                f'UPDATE "cariler" SET "{c_bakiye}" = COALESCE("{c_bakiye}", 0.0) + ? '
                f'WHERE TRIM("{c_unvan}") = TRIM(?) COLLATE NOCASE',
                (degisim_tutar, unvan_temiz),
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
    with get_connection(DB_PATH) as conn:
        return _sonraki_makbuz_no(conn)


def kanal_eslestir(yontem: str) -> str:
    y = (yontem or "").casefold()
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
):
    if not _tablo_var_mi(conn, "kasa_hareketleri"):
        return
    cols = _kolonlar(conn, "kasa_hareketleri")
    kanal = kanal_eslestir(odeme_yontemi)
    kasa_acik = (aciklama or "").strip() or f"Tahsilat - {makbuz_no}"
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


def _kasa_kaydi_sil(conn: sqlite3.Connection, makbuz_no: str):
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
) -> str:
    init_db()
    tarih_str = _tarih_str_tr(tarih)
    unvan_temiz = (cari_unvan or "").strip()
    yontem_temiz = (odeme_yontemi or "Nakit").strip()
    acik_temiz = (aciklama or "").strip()
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)

    with get_connection(DB_PATH) as conn:
        cols = _kolonlar(conn, "tahsilatlar")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
        makbuz_aday = (makbuz_no or "").strip() or _sonraki_makbuz_no(conn)

        var_mi = conn.execute(
            f'SELECT 1 FROM "tahsilatlar" WHERE TRIM(COALESCE("{c_makbuz}", \'\')) = TRIM(?) COLLATE NOCASE LIMIT 1',
            (makbuz_aday,),
        ).fetchone()
        if var_mi:
            makbuz_aday = _sonraki_makbuz_no(conn)

        bakiye_etkisi_dec = _tahsilat_bakiye_etkisi_hesapla(conn, cari_id, unvan_temiz, tutar_dec)
        bakiye_etkisi_flt = float(bakiye_etkisi_dec)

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

    return makbuz_aday


def tahsilat_sil(tahsilat_id: int):
    init_db()
    with get_connection(DB_PATH) as conn:
        cols = _kolonlar(conn, "tahsilatlar")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
        c_cari_id = "cari_id" if "cari_id" in cols else None

        row = conn.execute('SELECT * FROM "tahsilatlar" WHERE id = ?', (tahsilat_id,)).fetchone()
        if not row:
            return

        makbuz_no = str(row[c_makbuz] or "").strip() if c_makbuz else ""
        unvan = str(row[c_unvan] or "").strip() if c_unvan else ""
        tutar_val = float(_para_yuvarla(abs(_decimal_cevir(row[c_tutar], Decimal("0.00"))))) if c_tutar else 0.0
        etki_val = float(_para_yuvarla(_decimal_cevir(row[c_etki], Decimal("0.00")))) if c_etki else 0.0
        cari_id = row[c_cari_id] if c_cari_id else None

        geri_alinacak_etki = -etki_val if etki_val != 0.0 else tutar_val

        _kasa_kaydi_sil(conn, makbuz_no)
        _cari_bakiye_guncelle(conn, cari_id, unvan, geri_alinacak_etki)
        conn.execute('DELETE FROM "tahsilatlar" WHERE id = ?', (tahsilat_id,))
        conn.commit()


def _tahsilatlari_yukle(limit: int = 20) -> tuple[list[dict], dict[str, Decimal]]:
    init_db()
    bugun_str = datetime.now().strftime("%d.%m.%Y")

    with get_connection(DB_PATH) as conn:
        cols = _kolonlar(conn, "tahsilatlar")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
        c_tarih = _kolon_bul(cols, ("tarih", "islem_tarihi"))
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_yontem = _kolon_bul(cols, ("odeme_yontemi", "islem_turu"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_acik = _kolon_bul(cols, ("aciklama",))

        tutar_expr = f'COALESCE("{c_tutar}", 0.0)' if c_tutar else "0.0"
        toplam_tahsilat = _decimal_cevir(
            conn.execute(f'SELECT COALESCE(SUM({tutar_expr}), 0.0) AS s FROM "tahsilatlar"').fetchone()["s"]
        )

        if c_tarih:
            bugun_tahsilat = _decimal_cevir(
                conn.execute(
                    f'SELECT COALESCE(SUM({tutar_expr}), 0.0) AS s FROM "tahsilatlar" WHERE "{c_tarih}" = ?',
                    (bugun_str,),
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
                    "makbuz_no": str(r[c_makbuz] or "-").strip() if c_makbuz else "-",
                    "tarih": _tarih_str_tr(r[c_tarih]) if c_tarih else bugun_str,
                    "cari_unvan": str(r[c_unvan] or "-").strip() if c_unvan else "-",
                    "odeme_yontemi": str(r[c_yontem] or "Nakit").strip() if c_yontem else "Nakit",
                    "tutar": float(tutar_d),
                    "aciklama": str(r[c_acik] or "").strip() if c_acik else "",
                }
            )

    return kayitlar, {
        "toplam": _para_yuvarla(toplam_tahsilat),
        "bugun": _para_yuvarla(bugun_tahsilat),
        "kalan_alacak": _para_yuvarla(toplam_alacak),
    }


def canli_para_formati_aktif_et():
    components.html(
        """
        <script>
        const doc = window.parent.document;

        function nativeInputSet(input, value) {
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
            setter.call(input, value);
            input.dispatchEvent(new Event("input", { bubbles: true }));
        }

        function formatla(e) {
            if (e.isTrusted === false) return;
            const input = e.target;
            let val = input.value;
            val = val.replace(/[^0-9.,]/g, '');

            let kurusKismi = '';
            let tamKisim = val;

            const kurusMatch = val.match(/([.,])(\\d{0,2})$/);
            if (kurusMatch) {
                const ayrac = kurusMatch[1];
                const rakamlar = kurusMatch[2];
                const oncesi = val.slice(0, val.length - kurusMatch[0].length);
                if (ayrac === ',' || rakamlar.length < 3) {
                    tamKisim = oncesi;
                    kurusKismi = ',' + rakamlar;
                }
            }

            let safRakam = tamKisim.replace(/\\D/g, '');
            if (safRakam.length > 1 && safRakam.startsWith('0')) {
                safRakam = safRakam.replace(/^0+/, '') || '0';
            }
            const formatliTam = safRakam.replace(/\\B(?=(\\d{3})+(?!\\d))/g, '.');
            const yeniDeger = (safRakam || kurusKismi) ? (formatliTam + kurusKismi) : '';

            if (input.value !== yeniDeger) {
                nativeInputSet(input, yeniDeger);
            }
        }

        function bagla() {
            const kutular = doc.querySelectorAll('input[placeholder="0,00"]');
            kutular.forEach(input => {
                if (!input.dataset.formatBagli) {
                    input.dataset.formatBagli = "true";
                    input.setAttribute("inputmode", "decimal");
                    input.addEventListener("input", formatla);
                }
            });
        }

        bagla();
        const observer = new MutationObserver(bagla);
        if (doc.body) {
            observer.observe(doc.body, { childList: true, subtree: true });
        }
        </script>
        """,
        height=0,
        width=0,
    )


def inject_tahsilat_css():
    st.markdown(
        """
<style>
* {
    box-sizing: border-box !important;
}
html, body, .stApp {
    overflow-x: hidden !important;
    max-width: 100vw !important;
}
.main .block-container {
    max-width: 100% !important;
    padding-left: 0.75rem !important;
    padding-right: 0.75rem !important;
}
.ths-title {
    font-size: 1.38rem;
    font-weight: 800;
    color: #162129;
    margin: 4px 0 12px 0;
}
.ths-hero {
    background: linear-gradient(135deg, #166534 0%, #15803d 100%);
    border-radius: 14px;
    padding: 14px 12px;
    color: #ffffff;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    box-shadow: 0 4px 14px rgba(21,128,61,0.18);
    margin-bottom: 14px;
}
.ths-hero-col {
    flex: 1;
    min-width: 0;
    text-align: center;
}
.ths-hero-lbl {
    font-size: 0.72rem;
    color: #dcfce7;
    margin-bottom: 3px;
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.ths-hero-val {
    font-size: 0.98rem;
    font-weight: 800;
    color: #ffffff;
    letter-spacing: -0.2px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-variant-numeric: tabular-nums;
}
.ths-sec-head {
    font-size: 1.05rem;
    font-weight: 800;
    color: #162129;
    margin: 14px 0 8px 0;
}
.ths-card {
    background: #ffffff;
    border: 1px solid #e1e8ed;
    border-radius: 14px;
    padding: 12px 13px;
    box-shadow: 0 2px 6px rgba(15,23,42,0.04);
    margin-bottom: 10px;
    min-width: 0;
}
.ths-badge {
    display: inline-block;
    font-size: 0.68rem;
    font-weight: 800;
    letter-spacing: 0.3px;
    padding: 3px 8px;
    border-radius: 6px;
    color: #ffffff;
    margin-bottom: 6px;
    text-transform: uppercase;
}
.ths-badge-havale { background: #0284c7; }
.ths-badge-nakit { background: #16a34a; }
.ths-badge-kart { background: #7c3aed; }
.ths-badge-cek { background: #d97706; }
.ths-name {
    font-size: 0.96rem;
    font-weight: 800;
    color: #162129;
    line-height: 1.25;
    word-break: break-word;
}
.ths-sub {
    font-size: 0.78rem;
    color: #5b6b79;
    margin: 2px 0 8px 0;
    word-break: break-word;
}
.ths-amt-pill {
    display: inline-block;
    background: #dcfce7;
    color: #15803d;
    font-size: 0.80rem;
    font-weight: 800;
    padding: 4px 10px;
    border-radius: 8px;
    font-variant-numeric: tabular-nums;
}
div[data-baseweb="select"] > div,
div[data-baseweb="select"] span,
div[data-testid="stTextInput"] input,
label {
    min-width: 0 !important;
}
div[data-baseweb="select"] span {
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    white-space: nowrap !important;
}
div[data-testid="stButton"] > button[kind="primary"],
div[data-testid="stButton"] > button[data-testid="stBaseButton-primary"] {
    background-color: #15803d !important;
    color: #ffffff !important;
    border: none !important;
    border-radius: 10px !important;
    font-weight: 700 !important;
    padding: 0.62rem 1rem !important;
    width: 100% !important;
}
div[data-testid="stButton"] > button[kind="primary"]:hover,
div[data-testid="stButton"] > button[data-testid="stBaseButton-primary"]:hover {
    background-color: #166534 !important;
    color: #ffffff !important;
}

@media screen and (max-width: 480px) {
    .main .block-container {
        padding-left: 6px !important;
        padding-right: 6px !important;
    }
    [data-testid="stHorizontalBlock"] {
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        gap: 6px !important;
        width: 100% !important;
    }
    [data-testid="stHorizontalBlock"] > div {
        flex: 1 1 0 !important;
        min-width: 0 !important;
    }
    .ths-title { font-size: 1.15rem !important; }
    .ths-hero { padding: 10px 8px !important; border-radius: 12px !important; gap: 4px !important; }
    .ths-hero-lbl { font-size: 0.62rem !important; }
    .ths-hero-val { font-size: 0.78rem !important; }
    .ths-card { padding: 9px 10px !important; border-radius: 11px !important; }
    .ths-name { font-size: 0.82rem !important; }
    .ths-sub { font-size: 0.68rem !important; }
    .ths-amt-pill { font-size: 0.70rem !important; padding: 3px 7px !important; }
    div[data-testid="stTextInput"] input,
    div[data-baseweb="select"] > div,
    div[data-baseweb="select"] span,
    label {
        font-size: 0.78rem !important;
    }
    div.stButton > button {
        width: 100% !important;
        min-width: 0 !important;
        font-size: 0.75rem !important;
        padding: 5px 4px !important;
    }
}
</style>
""",
        unsafe_allow_html=True,
    )


def badge_class_for(yontem: str) -> str:
    y = (yontem or "").casefold()
    if "nakit" in y:
        return "ths-badge-nakit"
    if "havale" in y or "eft" in y or "banka" in y:
        return "ths-badge-havale"
    if "kredi" in y or "pos" in y or "kart" in y:
        return "ths-badge-kart"
    return "ths-badge-cek"


def _form_durumunu_hazirla(rev: int):
    k_makbuz = f"ths_makbuz_{rev}"
    k_tarih = f"ths_tarih_{rev}"
    k_cari = f"ths_cari_sec_{rev}"
    k_musteri = f"ths_musteri_unvan_{rev}"
    k_yontem = f"ths_odeme_yontemi_{rev}"
    k_tutar = f"ths_tutar_{rev}"
    k_aciklama = f"ths_aciklama_{rev}"

    if k_makbuz not in st.session_state:
        st.session_state[k_makbuz] = sonraki_makbuz_no()
    if k_tarih not in st.session_state:
        st.session_state[k_tarih] = datetime.now().date()
    if k_cari not in st.session_state:
        st.session_state[k_cari] = "— Cari Seçin —"
    if k_musteri not in st.session_state:
        st.session_state[k_musteri] = ""
    if k_yontem not in st.session_state:
        st.session_state[k_yontem] = "Nakit"
    if k_tutar not in st.session_state:
        st.session_state[k_tutar] = "0,00"
    if k_aciklama not in st.session_state:
        st.session_state[k_aciklama] = ""

    return k_makbuz, k_tarih, k_cari, k_musteri, k_yontem, k_tutar, k_aciklama


def tahsilat_modulu_bileseni():
    init_db()
    inject_tahsilat_css()

    if "ths_form_rev" not in st.session_state:
        st.session_state["ths_form_rev"] = 0
    if "ths_onceki_cari" not in st.session_state:
        st.session_state["ths_onceki_cari"] = "— Cari Seçin —"

    rev = int(st.session_state["ths_form_rev"])
    k_makbuz, k_tarih, k_cari, k_musteri, k_yontem, k_tutar, k_aciklama = _form_durumunu_hazirla(rev)

    if "_ths_bildirim" in st.session_state and st.session_state["_ths_bildirim"]:
        tur_msg, icerik_msg = st.session_state.pop("_ths_bildirim")
        if tur_msg == "success":
            st.success(icerik_msg)
        elif tur_msg == "warning":
            st.warning(icerik_msg)
        else:
            st.error(icerik_msg)

    tahsilatlar, ozet = _tahsilatlari_yukle(limit=20)
    cariler = _carileri_yukle()

    st.markdown('<div class="ths-title">Tahsilat İşlemleri</div>', unsafe_allow_html=True)

    hero_html = (
        '<div class="ths-hero">'
        '<div class="ths-hero-col"><div class="ths-hero-lbl">Toplam Tahsilat:</div>'
        f'<div class="ths-hero-val">₺ {format_tl(ozet["toplam"])}</div></div>'
        '<div class="ths-hero-col"><div class="ths-hero-lbl">Bugün:</div>'
        f'<div class="ths-hero-val">₺ {format_tl(ozet["bugun"])}</div></div>'
        '<div class="ths-hero-col"><div class="ths-hero-lbl">Kalan Alacak:</div>'
        f'<div class="ths-hero-val">₺ {format_tl(ozet["kalan_alacak"])}</div></div>'
        "</div>"
    )
    st.markdown(hero_html, unsafe_allow_html=True)

    with st.container(border=True):
        st.markdown('<div class="ths-sec-head" style="margin-top:0;">Yeni Tahsilat Kaydı</div>', unsafe_allow_html=True)

        c1, c2 = st.columns(2, gap="small")
        with c1:
            makbuz_no = st.text_input("Makbuz No", key=k_makbuz)
        with c2:
            tarih_dt = st.date_input("Tarih", format="DD.MM.YYYY", key=k_tarih)

        c3, c4 = st.columns(2, gap="small")
        cari_secenekleri = ["— Cari Seçin —"]
        cari_map: dict[str, dict] = {}
        for c in cariler:
            etiket = f"{c['unvan']} ({c['cari_kodu']})" if c["cari_kodu"] else c["unvan"]
            if etiket not in cari_map:
                cari_secenekleri.append(etiket)
                cari_map[etiket] = c

        with c3:
            secilen_cari_etiket = st.selectbox("Cari Hesap", options=cari_secenekleri, key=k_cari)
            if secilen_cari_etiket != st.session_state["ths_onceki_cari"]:
                st.session_state["ths_onceki_cari"] = secilen_cari_etiket
                if secilen_cari_etiket in cari_map:
                    st.session_state[k_musteri] = cari_map[secilen_cari_etiket]["unvan"]
                else:
                    st.session_state[k_musteri] = ""
                st.rerun()

        with c4:
            musteri_unvan = st.text_input("Müşteri / Ünvan", placeholder="", key=k_musteri)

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

        kaydet_btn = st.button(
            "Tahsilatı Kaydet",
            type="primary",
            use_container_width=True,
            key=f"ths_kaydet_{rev}",
        )

        if kaydet_btn:
            tutar_val = parse_tl(tutar_str)
            secili_cari_obj = cari_map.get(secilen_cari_etiket)
            yazilan_isim = (musteri_unvan or "").strip()
            cari_unvan = yazilan_isim or (secili_cari_obj["unvan"] if secili_cari_obj else "")
            cari_id = secili_cari_obj["id"] if secili_cari_obj else None

            if not cari_unvan:
                st.warning("Lütfen bir cari hesap seçin veya müşteri / ünvan yazın.")
            elif tutar_val <= 0:
                st.warning("Lütfen 0'dan büyük geçerli bir tahsilat tutarı girin.")
            else:
                try:
                    kaydedilen_makbuz = tahsilat_kaydet(
                        makbuz_no=(makbuz_no or "").strip(),
                        tarih=tarih_dt,
                        cari_id=cari_id,
                        cari_unvan=cari_unvan,
                        odeme_yontemi=odeme_yontemi,
                        tutar=tutar_val,
                        aciklama=(aciklama or "").strip(),
                    )
                    yeni_rev = rev + 1
                    st.session_state["ths_form_rev"] = yeni_rev
                    st.session_state["ths_onceki_cari"] = "— Cari Seçin —"
                    st.session_state[f"ths_makbuz_{yeni_rev}"] = sonraki_makbuz_no()
                    st.session_state[f"ths_tarih_{yeni_rev}"] = datetime.now().date()
                    st.session_state[f"ths_cari_sec_{yeni_rev}"] = "— Cari Seçin —"
                    st.session_state[f"ths_musteri_unvan_{yeni_rev}"] = ""
                    st.session_state[f"ths_odeme_yontemi_{yeni_rev}"] = "Nakit"
                    st.session_state[f"ths_tutar_{yeni_rev}"] = "0,00"
                    st.session_state[f"ths_aciklama_{yeni_rev}"] = ""
                    st.session_state["_ths_bildirim"] = (
                        "success",
                        f"{cari_unvan} için ₺ {format_tl(tutar_val)} tahsilat kaydedildi ({kaydedilen_makbuz}).",
                    )
                    st.rerun()
                except sqlite3.Error as exc:
                    st.error(f"Tahsilat kaydı sırasında veritabanı hatası oluştu: {exc}")

    st.markdown('<div class="ths-sec-head" style="margin-top:0.85rem;">Son Tahsilatlar</div>', unsafe_allow_html=True)

    if not tahsilatlar:
        st.info("Henüz kayıtlı tahsilat işlemi bulunmuyor. Yukarıdaki formdan ilk tahsilatınızı kaydedebilirsiniz.")
    else:
        for i in range(0, len(tahsilatlar), 2):
            cols = st.columns(2, gap="small")
            for j in range(2):
                if i + j < len(tahsilatlar):
                    item = tahsilatlar[i + j]
                    b_cls = badge_class_for(item["odeme_yontemi"])
                    yontem_txt = html.escape((item["odeme_yontemi"] or "NAKİT").upper())
                    unvan_txt = html.escape(item["cari_unvan"] or "-")
                    makbuz_txt = html.escape(item["makbuz_no"] or "-")
                    tarih_txt = html.escape(item["tarih"] or "-")
                    tutar_txt = html.escape(format_tl(item["tutar"]))
                    acik_html = (
                        f'<div class="ths-sub" style="margin-top:-4px;">{html.escape(item["aciklama"])}</div>'
                        if item.get("aciklama")
                        else ""
                    )
                    card_html = (
                        f'<div class="ths-card">'
                        f'<span class="ths-badge {b_cls}">{yontem_txt}</span>'
                        f'<div class="ths-name">{unvan_txt}</div>'
                        f'<div class="ths-sub">Makbuz: {makbuz_txt} • {tarih_txt}</div>'
                        f"{acik_html}"
                        f'<span class="ths-amt-pill">₺ {tutar_txt}</span>'
                        f"</div>"
                    )
                    with cols[j]:
                        st.markdown(card_html, unsafe_allow_html=True)
                        if st.button("Sil", key=f"del_ths_{item['id']}", use_container_width=True):
                            tahsilat_sil(int(item["id"]))
                            st.rerun()

    canli_para_formati_aktif_et()


def main():
    st.set_page_config(page_title="Tahsilat İşlemleri", page_icon="💰", layout="centered")
    tahsilat_modulu_bileseni()


if __name__ == "__main__":
    main()