import os
import re
import sys
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image

try:
    from google import genai
    from google.genai import types
    _GENAI_OK = True
except ImportError:
    genai = None
    types = None
    _GENAI_OK = False

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
if ROOT_DIR and ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

DB_PATH = os.path.join(BASE_DIR, "stok_takip.db")
BIRIM_SECENEKLERI = ["Adet", "m²", "m³", "mtül", "Kg", "Litre", "Paket", "Kutu", "Metre"]


def tr_lower(metin: str) -> str:
    return (
        str(metin or "")
        .replace("İ", "i")
        .replace("I", "ı")
        .lower()
    )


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
    kisaltmalar = {
        "a.ş": "A.Ş.", "a.ş.": "A.Ş.", "a.s": "A.Ş.", "a.s.": "A.Ş.",
        "aş": "A.Ş.", "as": "A.Ş.",
        "ltd": "Ltd.", "ltd.": "Ltd.",
        "şti": "Şti.", "şti.": "Şti.", "sti": "Şti.", "sti.": "Şti.",
        "koop": "Koop.", "koop.": "Koop.",
        "san": "San.", "san.": "San.", "tic": "Tic.", "tic.": "Tic."
    }

    def kelime_duzenle(kelime):
        return kisaltmalar.get(tr_lower(kelime), tr_capitalize_word(kelime))

    return " ".join(
        "-".join(kelime_duzenle(k) for k in parca.split("-"))
        for parca in temiz.split(" ")
    )


def get_database_url() -> str:
    try:
        from database.db_baglanti import get_database_url as ortak_url
        return ortak_url()
    except ModuleNotFoundError:
        env_url = os.environ.get("DATABASE_URL", "")
        if env_url:
            return env_url
        try:
            return str(st.secrets.get("DATABASE_URL", "") or "")
        except Exception:
            return ""


def is_postgres() -> bool:
    url = get_database_url()
    return bool(url and (url.startswith("postgres://") or url.startswith("postgresql://")))


def q_sql(sql: str) -> str:
    if is_postgres():
        return sql.replace("?", "%s")
    return sql


def get_pg_pool():
    try:
        from database.db_baglanti import get_pool
        return get_pool()
    except ModuleNotFoundError:
        return None


@contextmanager
def get_db_cursor(commit=False):
    if is_postgres():
        if psycopg is None:
            raise RuntimeError("psycopg paketi yüklü değil. requirements.txt içine psycopg[binary] ekleyin.")
        pool = get_pg_pool()
        if pool is not None:
            with pool.connection() as conn:
                try:
                    with conn.cursor() as cur:
                        yield cur
                    if commit:
                        conn.commit()
                    elif getattr(conn.info, "transaction_status", None) != 0:
                        conn.rollback()
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise
        else:
            conn = psycopg.connect(get_database_url(), row_factory=dict_row, prepare_threshold=None)
            try:
                with conn.cursor() as cur:
                    yield cur
                if commit:
                    conn.commit()
                else:
                    conn.rollback()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
            finally:
                conn.close()
    else:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            yield cur
            if commit:
                conn.commit()
        finally:
            conn.close()


def ensure_columns(cur, table_name, expected_cols):
    if is_postgres():
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            """,
            (table_name,),
        )
        existing = {row["column_name"] for row in cur.fetchall()}
    else:
        cur.execute(f"PRAGMA table_info({table_name})")
        existing = {row[1] for row in cur.fetchall()}

    for col_name, col_def in expected_cols.items():
        if col_name not in existing:
            cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


@st.cache_resource
def init_db():
    with get_db_cursor(commit=True) as cur:
        if is_postgres():
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS cariler (
                    id SERIAL PRIMARY KEY,
                    cari_kodu TEXT UNIQUE,
                    unvan TEXT NOT NULL,
                    grup TEXT DEFAULT 'Tedarikçi',
                    vergi_dairesi TEXT,
                    vergi_no TEXT,
                    telefon TEXT,
                    il TEXT,
                    ilce TEXT,
                    adres TEXT,
                    bakiye DOUBLE PRECISION DEFAULT 0.0
                )
                """
            )
            ensure_columns(
                cur,
                "cariler",
                {
                    "cari_kodu": "TEXT",
                    "grup": "TEXT DEFAULT 'Tedarikçi'",
                    "vergi_dairesi": "TEXT",
                    "vergi_no": "TEXT",
                    "telefon": "TEXT",
                    "il": "TEXT",
                    "ilce": "TEXT",
                    "adres": "TEXT",
                    "bakiye": "DOUBLE PRECISION DEFAULT 0.0",
                },
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stok_kartlari (
                    id SERIAL PRIMARY KEY,
                    stok_kodu TEXT UNIQUE,
                    stok_adi TEXT NOT NULL,
                    birim TEXT DEFAULT 'm²',
                    stok_turu TEXT DEFAULT 'Plaka',
                    miktar DOUBLE PRECISION DEFAULT 0.0,
                    alis_fiyati DOUBLE PRECISION DEFAULT 0.0,
                    satis_fiyati DOUBLE PRECISION DEFAULT 0.0
                )
                """
            )
            ensure_columns(
                cur,
                "stok_kartlari",
                {
                    "stok_kodu": "TEXT",
                    "birim": "TEXT DEFAULT 'm²'",
                    "stok_turu": "TEXT DEFAULT 'Plaka'",
                    "miktar": "DOUBLE PRECISION DEFAULT 0.0",
                    "alis_fiyati": "DOUBLE PRECISION DEFAULT 0.0",
                    "satis_fiyati": "DOUBLE PRECISION DEFAULT 0.0",
                },
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stok_giris_belgeleri (
                    id SERIAL PRIMARY KEY,
                    belge_no TEXT UNIQUE NOT NULL,
                    belge_turu TEXT DEFAULT 'Alış Faturası',
                    islem_tarihi TEXT NOT NULL,
                    vade_tarihi TEXT,
                    cari_id INTEGER,
                    cari_unvan TEXT,
                    ara_toplam DOUBLE PRECISION DEFAULT 0.0,
                    kdv_orani DOUBLE PRECISION DEFAULT 0.0,
                    kdv_tutari DOUBLE PRECISION DEFAULT 0.0,
                    genel_toplam DOUBLE PRECISION DEFAULT 0.0,
                    durum TEXT DEFAULT 'STOK İŞLENDİ',
                    olusturma_zamani TEXT
                )
                """
            )
            ensure_columns(
                cur,
                "stok_giris_belgeleri",
                {
                    "belge_turu": "TEXT DEFAULT 'Alış Faturası'",
                    "vade_tarihi": "TEXT",
                    "cari_id": "INTEGER",
                    "cari_unvan": "TEXT",
                    "ara_toplam": "DOUBLE PRECISION DEFAULT 0.0",
                    "kdv_orani": "DOUBLE PRECISION DEFAULT 0.0",
                    "kdv_tutari": "DOUBLE PRECISION DEFAULT 0.0",
                    "genel_toplam": "DOUBLE PRECISION DEFAULT 0.0",
                    "durum": "TEXT DEFAULT 'STOK İŞLENDİ'",
                    "olusturma_zamani": "TEXT",
                },
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stok_giris_kalemleri (
                    id SERIAL PRIMARY KEY,
                    belge_id INTEGER NOT NULL,
                    stok_id INTEGER,
                    stok_kodu TEXT,
                    stok_adi TEXT NOT NULL,
                    birim TEXT DEFAULT 'm²',
                    miktar DOUBLE PRECISION NOT NULL,
                    birim_fiyat DOUBLE PRECISION NOT NULL,
                    tutar DOUBLE PRECISION NOT NULL
                )
                """
            )
            ensure_columns(
                cur,
                "stok_giris_kalemleri",
                {
                    "stok_id": "INTEGER",
                    "stok_kodu": "TEXT",
                    "birim": "TEXT DEFAULT 'm²'",
                    "miktar": "DOUBLE PRECISION DEFAULT 0.0",
                    "birim_fiyat": "DOUBLE PRECISION DEFAULT 0.0",
                    "tutar": "DOUBLE PRECISION DEFAULT 0.0",
                },
            )
        else:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS cariler (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cari_kodu TEXT UNIQUE,
                    unvan TEXT NOT NULL,
                    grup TEXT DEFAULT 'Tedarikçi',
                    vergi_dairesi TEXT,
                    vergi_no TEXT,
                    telefon TEXT,
                    il TEXT,
                    ilce TEXT,
                    adres TEXT,
                    bakiye REAL DEFAULT 0.0
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stok_kartlari (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    stok_kodu TEXT UNIQUE,
                    stok_adi TEXT NOT NULL,
                    birim TEXT DEFAULT 'm²',
                    stok_turu TEXT DEFAULT 'Plaka',
                    miktar REAL DEFAULT 0.0,
                    alis_fiyati REAL DEFAULT 0.0,
                    satis_fiyati REAL DEFAULT 0.0
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stok_giris_belgeleri (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    belge_no TEXT UNIQUE NOT NULL,
                    belge_turu TEXT DEFAULT 'Alış Faturası',
                    islem_tarihi TEXT NOT NULL,
                    vade_tarihi TEXT,
                    cari_id INTEGER,
                    cari_unvan TEXT,
                    ara_toplam REAL DEFAULT 0.0,
                    kdv_orani REAL DEFAULT 0.0,
                    kdv_tutari REAL DEFAULT 0.0,
                    genel_toplam REAL DEFAULT 0.0,
                    durum TEXT DEFAULT 'STOK İŞLENDİ',
                    olusturma_zamani TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stok_giris_kalemleri (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    belge_id INTEGER NOT NULL,
                    stok_id INTEGER,
                    stok_kodu TEXT,
                    stok_adi TEXT NOT NULL,
                    birim TEXT DEFAULT 'm²',
                    miktar REAL NOT NULL,
                    birim_fiyat REAL NOT NULL,
                    tutar REAL NOT NULL
                )
                """
            )
    return True


def format_tr(val):
    if isinstance(val, bool):
        num = 0.0
    else:
        try:
            num = float(val or 0.0)
            if not (num == num and abs(num) != float("inf")):
                num = 0.0
        except (ValueError, TypeError):
            num = 0.0
    formatted = f"{num:,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def metni_sayiya_cevir(deger: str) -> float:
    if deger is None or isinstance(deger, bool):
        return 0.0
    ham = str(deger).strip().replace("₺", "").replace("TL", "").strip()
    if not ham:
        return 0.0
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
            return float(ham)
        if all(p.isdigit() for p in nokta_parcalar):
            return float("".join(nokta_parcalar))
    temiz = re.sub(r"[^\d]", "", ham)
    return float(temiz) if temiz else 0.0


def sayiyi_metne_cevir(sayi: float) -> str:
    if sayi is None or isinstance(sayi, bool) or float(sayi) == 0.0:
        return "0,00"
    return f"{float(sayi):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def normalize_birim(birim):
    b = str(birim or "").strip()
    if b in BIRIM_SECENEKLERI:
        return b
    b_low = tr_lower(b)
    for sec in BIRIM_SECENEKLERI:
        if tr_lower(sec) == b_low:
            return sec
    return "m²"


def _tarih_tr(iso_str):
    if not iso_str:
        return "-"
    try:
        return datetime.strptime(str(iso_str)[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return str(iso_str)


def tarih_metni_parse(tarih_str: str) -> date:
    if not tarih_str:
        return date.today()
    s = str(tarih_str).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return date.today()


def _kod_stok_kartinda_var_mi(cur, kod: str) -> bool:
    temiz = str(kod or "").strip()
    if not temiz:
        return False
    if is_postgres():
        cur.execute(
            "SELECT 1 FROM stok_kartlari WHERE LOWER(TRIM(stok_kodu)) = LOWER(TRIM(%s)) LIMIT 1",
            (temiz,),
        )
    else:
        cur.execute(
            q_sql("SELECT 1 FROM stok_kartlari WHERE LOWER(TRIM(stok_kodu)) = LOWER(TRIM(?)) LIMIT 1"),
            (temiz,),
        )
    return cur.fetchone() is not None


def _kod_stok_girisinde_var_mi(cur, kod: str, haric_belge_id: int | None = None) -> bool:
    temiz = str(kod or "").strip()
    if not temiz:
        return False
    if haric_belge_id is not None:
        if is_postgres():
            cur.execute(
                """
                SELECT 1 FROM stok_giris_belgeleri
                WHERE LOWER(TRIM(belge_no)) = LOWER(TRIM(%s)) AND id <> %s
                LIMIT 1
                """,
                (temiz, int(haric_belge_id)),
            )
        else:
            cur.execute(
                q_sql(
                    """
                    SELECT 1 FROM stok_giris_belgeleri
                    WHERE LOWER(TRIM(belge_no)) = LOWER(TRIM(?)) AND id != ?
                    LIMIT 1
                    """
                ),
                (temiz, int(haric_belge_id)),
            )
    else:
        if is_postgres():
            cur.execute(
                "SELECT 1 FROM stok_giris_belgeleri WHERE LOWER(TRIM(belge_no)) = LOWER(TRIM(%s)) LIMIT 1",
                (temiz,),
            )
        else:
            cur.execute(
                q_sql("SELECT 1 FROM stok_giris_belgeleri WHERE LOWER(TRIM(belge_no)) = LOWER(TRIM(?)) LIMIT 1"),
                (temiz,),
            )
    return cur.fetchone() is not None


def belge_no_cakisma_kaynagi(kod: str, haric_belge_id: int | None = None) -> str | None:
    temiz = str(kod or "").strip()
    if not temiz:
        return None
    with get_db_cursor() as cur:
        if _kod_stok_kartinda_var_mi(cur, temiz):
            return "stok_kartlari"
        if _kod_stok_girisinde_var_mi(cur, temiz, haric_belge_id=haric_belge_id):
            return "stok_giris_belgeleri"
    return None


def yeni_belge_no_uret():
    yil = datetime.now().year
    prefix = f"ALS-{yil}-"
    with get_db_cursor() as cur:
        cur.execute(
            q_sql("SELECT belge_no FROM stok_giris_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1"),
            (f"{prefix}%",),
        )
        row = cur.fetchone()
        son_no = 0
        if row and row["belge_no"]:
            try:
                son_no = int(str(row["belge_no"]).split("-")[-1])
            except ValueError:
                son_no = 0

        aday_no = son_no + 1
        while True:
            aday = f"{prefix}{aday_no:04d}"
            if not _kod_stok_kartinda_var_mi(cur, aday) and not _kod_stok_girisinde_var_mi(cur, aday):
                return aday
            aday_no += 1


@st.cache_data(ttl=300)
def verileri_ve_ozeti_getir():
    with get_db_cursor() as cur:
        cur.execute("SELECT id, cari_kodu, unvan, bakiye FROM cariler ORDER BY unvan ASC")
        cariler = [dict(r) for r in cur.fetchall()]

        cur.execute("SELECT id, stok_kodu, stok_adi, birim, miktar, alis_fiyati FROM stok_kartlari ORDER BY stok_adi ASC")
        stoklar = [dict(r) for r in cur.fetchall()]

        bugun_str = str(date.today())
        cur.execute(
            q_sql("SELECT COUNT(*) as adet, COALESCE(SUM(genel_toplam), 0) as toplam FROM stok_giris_belgeleri WHERE islem_tarihi = ?"),
            (bugun_str,),
        )
        bugun_row = cur.fetchone()
        bugun_adet = bugun_row["adet"] if bugun_row else 0
        bugun_toplam = float(bugun_row["toplam"] or 0.0) if bugun_row else 0.0

        cur.execute("SELECT COUNT(*) as adet, COALESCE(SUM(genel_toplam), 0) as toplam FROM stok_giris_belgeleri")
        genel_row = cur.fetchone()
        toplam_belge = genel_row["adet"] if genel_row else 0
        genel_toplam = float(genel_row["toplam"] or 0.0) if genel_row else 0.0

        cur.execute("SELECT * FROM stok_giris_belgeleri ORDER BY id DESC")
        belgeler = [dict(r) for r in cur.fetchall()]

        belge_idler = [int(r["id"]) for r in belgeler]
        kalem_haritasi = {bid: [] for bid in belge_idler}
        if belge_idler:
            placeholders = ",".join(["%s" if is_postgres() else "?"] * len(belge_idler))
            cur.execute(
                f"""
                SELECT belge_id, stok_adi, birim, miktar, birim_fiyat, tutar
                FROM stok_giris_kalemleri
                WHERE belge_id IN ({placeholders})
                ORDER BY id ASC
                """,
                tuple(belge_idler),
            )
            for k in cur.fetchall():
                kalem_haritasi[int(k["belge_id"])].append(dict(k))
        for r in belgeler:
            r["kalemler"] = kalem_haritasi.get(int(r["id"]), [])

    ozet = {
        "bugun_adet": bugun_adet,
        "bugun_toplam": bugun_toplam,
        "toplam_belge": toplam_belge,
        "genel_toplam": genel_toplam,
    }
    return cariler, stoklar, belgeler, ozet


def mobil_css_yukle():
    st.markdown(
        """
        <style>
        *, *::before, *::after {
            box-sizing: border-box !important;
        }

        html, body, .stApp {
            overflow-x: hidden !important;
            max-width: 100vw !important;
            background-color: #f4f6f8;
        }

        .main .block-container {
            padding-bottom: 5.5rem !important;
        }

        input, select, textarea {
            font-size: 16px !important;
        }

        div[data-testid="stVerticalBlock"] > div {
            gap: 0.42rem;
        }

        div[data-testid="stHorizontalBlock"] {
            display: flex !important;
            flex-wrap: nowrap !important;
            align-items: center !important;
            width: 100% !important;
            max-width: 100% !important;
            gap: 0.35rem !important;
            box-sizing: border-box !important;
        }

        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            flex: 1 1 0% !important;
            width: 0 !important;
            min-width: 0 !important;
            max-width: 100% !important;
            box-sizing: border-box !important;
        }

        div[data-testid="stHorizontalBlock"]:has(.kalem-satir) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has(.kalem-satir) > div[data-testid="stColumn"]:last-child {
            display: flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
            flex: 0 0 48px !important;
            width: 48px !important;
            min-width: 48px !important;
            max-width: 48px !important;
        }

        div[data-testid="stHorizontalBlock"]:has(.kalem-satir) > div[data-testid="column"]:last-child button,
        div[data-testid="stHorizontalBlock"]:has(.kalem-satir) > div[data-testid="stColumn"]:last-child button {
            width: 42px !important;
            min-width: 42px !important;
            max-width: 42px !important;
            height: 30px !important;
            min-height: 30px !important;
            padding: 0 !important;
            margin-left: auto !important;
        }

        div[data-testid="stTextInput"],
        div[data-testid="stDateInput"],
        div[data-testid="stSelectbox"],
        div[data-baseweb="input"],
        div[data-baseweb="select"] {
            width: 100% !important;
            max-width: 100% !important;
            min-width: 0 !important;
            box-sizing: border-box !important;
        }

        div[data-testid="stToggle"] {
            display: flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
            width: 100% !important;
        }

        div[data-testid="stToggle"] > label {
            justify-content: flex-end !important;
            margin-left: auto !important;
        }

        /* HERO ALANI */

        .sg-hero-box {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%);
            border-radius: 16px;
            padding: 14px 12px;
            color: #ffffff;
            margin-bottom: 10px;
            box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16);
            width: 100%;
            min-width: 0;
        }

        .sg-hero-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            align-items: center;
            gap: 6px;
            width: 100%;
            margin-top: 10px;
        }

        .sg-hero-col {
            text-align: center;
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 10px;
            padding: 8px 4px;
            min-width: 0;
        }

        .sg-hero-lbl {
            font-size: 10.5px;
            color: #ccfbf1;
            margin-bottom: 2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .sg-hero-val {
            font-size: 13.5px;
            font-weight: 700;
            letter-spacing: -0.2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .sg-header-bar {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 10px 14px;
            margin-bottom: 10px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
        }

        /* GENEL TOPLAM */

        .genel-toplam-kart {
            background: #ecfdf5;
            border: 1.5px solid #0f766e;
            border-radius: 11px;
            padding: 9px 12px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin: 8px 0 10px 0;
            gap: 8px;
        }

        .genel-toplam-sol {
            font-size: 0.74rem;
            color: #334155;
            line-height: 1.4;
        }

        .genel-toplam-sag {
            font-size: 1.15rem;
            font-weight: 800;
            color: #0f766e;
            white-space: nowrap;
        }

        /* FORM ALANLARI */

        div[data-testid="stTextInput"] label,
        div[data-testid="stDateInput"] label,
        div[data-testid="stSelectbox"] label {
            font-size: 0.74rem !important;
            font-weight: 600 !important;
            color: #334155 !important;
            margin-bottom: 2px !important;
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
        }

        div[data-testid="stTextInput"] input,
        div[data-testid="stDateInput"] input {
            padding: 0.38rem 0.48rem !important;
            border-radius: 8px !important;
            border: 1px solid #cbd5e1 !important;
            background-color: #ffffff !important;
            min-width: 0 !important;
        }

        div[data-baseweb="select"] > div {
            padding-left: 0.35rem !important;
            padding-right: 0.35rem !important;
            min-height: 36px !important;
            border-radius: 8px !important;
        }

        /* STOK GIRIS LISTESI: ARAMA + GORUNUM MENUSU */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_gorunum"]) > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_gorunum"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
        }

        /* BUTONLAR */

        div.stButton > button[kind="primary"],
        div.stButton > button[data-testid="stBaseButton-primary"] {
            background-color: #164e63 !important;
            border-color: #164e63 !important;
            color: #ffffff !important;
            font-weight: 700 !important;
            opacity: 1 !important;
            border-radius: 8px !important;
        }

        div.stButton > button[kind="primary"]:hover,
        div.stButton > button[data-testid="stBaseButton-primary"]:hover {
            background-color: #0f766e !important;
            border-color: #0f766e !important;
            color: #ffffff !important;
        }

        div.stButton > button[kind="secondary"],
        div.stButton > button[data-testid="stBaseButton-secondary"],
        div.stButton > button:disabled {
            background-color: #ffffff !important;
            border-color: #cbd5e1 !important;
            color: #0f172a !important;
            font-weight: 600 !important;
            opacity: 1 !important;
            border-radius: 8px !important;
        }

        div.stButton > button[kind="secondary"],
        div.stButton > button[data-testid="stBaseButton-secondary"] {
            height: 30px !important;
            min-height: 30px !important;
            padding: 0 6px !important;
            line-height: 1 !important;
        }

        div.stButton > button:disabled {
            color: #94a3b8 !important;
            cursor: not-allowed !important;
        }

        div[class*="st-key-sg_ai_btn"] button {
            height: 36px !important;
            min-height: 36px !important;
            width: 38px !important;
            min-width: 38px !important;
            max-width: 38px !important;
            padding: 0 !important;
            font-size: 18px !important;
        }
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-sg_ai_btn"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-sg_ai_btn"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 38px !important;
            width: 38px !important;
            min-width: 38px !important;
            max-width: 38px !important;
        }
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-sg_ai_btn"]) > div[data-testid="column"]:nth-child(2),
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-sg_ai_btn"]) > div[data-testid="stColumn"]:nth-child(2) {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 0 !important;
            margin-left: auto !important;
        }

        /* ALT ISLEM BUTONLARI: TEK SATIRDA ESIT GENISLIK */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_kaydet"]) {
            gap: 4px !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_kaydet"]) button {
            height: 34px !important;
            min-height: 34px !important;
            padding: 0 2px !important;
            font-size: 11px !important;
            white-space: nowrap !important;
            letter-spacing: -0.2px !important;
        }

        /* KALEM SATIRI */

        .kalem-satir {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 8px;
            padding: 5px 8px;
            font-size: 0.76rem;
            color: #1e293b;
            margin-bottom: 3px;
        }

        /* COKLU KALEM KARTI */
        [class*="st-key-sg_coklu_kalem_"] {
            background: #ffffff !important;
            border: 1px solid #cbd5e1 !important;
            border-left: 4px solid #0F8A72 !important;
            border-radius: 10px !important;
            padding: 9px 11px !important;
            margin-bottom: 6px !important;
        }
        .coklu-kalem-baslik {
            font-size: 0.86rem;
            font-weight: 700;
            color: #0f172a;
            display: inline-flex;
            align-items: center;
            gap: 6px;
            flex-wrap: wrap;
        }
        .coklu-kalem-rozet {
            font-size: 0.68rem;
            font-weight: 600;
            color: #334155;
            background: #e2e8f0;
            border-radius: 6px;
            padding: 2px 7px;
        }
        .coklu-kalem-alt {
            font-size: 0.76rem;
            color: #475569;
            margin-top: 2px;
            margin-bottom: 8px;
        }
        .coklu-kalem-tutar {
            font-weight: 700;
            color: #0f766e;
        }
        [class*="st-key-sg_coklu_kalem_"] [class*="st-key-coklu_duzenle_"] button {
            background: #ffffff !important;
            border: 1px solid #cbd5e1 !important;
            color: #0f172a !important;
            height: 32px !important;
            min-height: 32px !important;
            font-size: 0.76rem !important;
        }
        [class*="st-key-sg_coklu_kalem_"] [class*="st-key-coklu_sil_"] button {
            background: #ffffff !important;
            border: 1px solid #fecaca !important;
            color: #dc2626 !important;
            height: 32px !important;
            min-height: 32px !important;
            font-size: 0.76rem !important;
        }
        [class*="st-key-sg_coklu_kalem_"] [class*="st-key-coklu_iptal_"] button {
            background: transparent !important;
            border: 0 !important;
            box-shadow: none !important;
            color: #334155 !important;
            height: 32px !important;
            min-height: 32px !important;
            font-size: 0.76rem !important;
            text-align: right !important;
            justify-content: flex-end !important;
        }

        /* SADECE SON ALIS BELGELERI KARTLARI */
        [class*="st-key-sg_liste_kart_"] {
            background: linear-gradient(90deg,
                #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important;
            border: 1px solid #cfe2ee !important;
            border-left: 4px solid #0F8A72 !important;
            border-radius: 9px !important;
            padding: 7px 10px !important;
            min-height: 62px !important;
            margin-bottom: 5px !important;
            box-shadow: 0 2px 6px rgba(15,23,42,.04) !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"] {
            align-items: flex-start !important;
            gap: 6px !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            align-self: flex-start !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stMarkdownContainer"] p {
            margin: 0 !important;
        }
        .gecmis-kart {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
            margin: 0 !important;
        }
        .gecmis-kart > div:first-child {
            font-size: .78rem;
            height: 19px;
            line-height: 19px;
        }
        .gecmis-kart > div:nth-child(2) {
            margin-top: 6px !important;
            height: 16px;
            line-height: 16px;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-giris_kart_guncelle_"] {
            height: 19px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: flex-start !important;
            width: 100% !important;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-giris_kart_guncelle_"] button {
            height: 19px !important;
            min-height: 19px !important;
            max-height: 19px !important;
            padding: 0 !important;
            margin: 0 0 0 auto !important;
            border: 0 !important;
            box-shadow: none !important;
            background: transparent !important;
            color: #087b74 !important;
            font-size: .78rem !important;
            font-weight: 800 !important;
            line-height: 19px !important;
            white-space: nowrap !important;
            display: inline-flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
            text-align: right !important;
            width: auto !important;
            min-width: 0 !important;
            max-width: none !important;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-giris_kart_guncelle_"] button:hover {
            color: #0F8A72 !important;
            background: transparent !important;
        }
        .gecmis-tarih {
            font-size: .69rem !important;
            color: #64748b !important;
            text-align: right !important;
            width: 100% !important;
            white-space: nowrap !important;
            height: 16px !important;
            line-height: 16px !important;
            margin: 6px 0 0 !important;
        }

        /* Liste karti: tutar ile tarih ayni sag cizgide */
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:first-child,
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
            margin-left: auto !important;
            text-align: right !important;
        }
        [class*="st-key-sg_liste_kart_"] .gecmis-tarih {
            width: 100% !important;
            text-align: right !important;
        }

        /* Liste karti alt eylem satiri: Sil sola, Duzenle saga */
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_sil_"]) {
            margin-top: 3px !important;
            align-items: center !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_sil_"]) > div[data-testid="column"]:first-child,
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_sil_"]) > div[data-testid="stColumn"]:first-child {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 0 !important;
            margin-left: 0 !important;
            margin-right: auto !important;
            text-align: left !important;
        }
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_sil_"]) > div[data-testid="column"]:last-child,
        [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_liste_sil_"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 auto !important;
            width: auto !important;
            margin-left: auto !important;
            text-align: right !important;
        }

        @media screen and (max-width: 480px) {
            [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
            [class*="st-key-sg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
                flex: 0 0 112px !important;
                width: 112px !important;
                min-width: 112px !important;
                max-width: 112px !important;
            }
            [class*="st-key-sg_liste_kart_"] [class*="st-key-giris_kart_guncelle_"] button {
                font-size: .74rem !important;
                width: auto !important;
                min-width: 0 !important;
            }
        }

        /* Liste kartinda duz metin gorunumlu Sil (sol) ve Duzenle (sag) eylemleri */
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_sil_"] {
            display: flex !important;
            justify-content: flex-start !important;
            align-items: center !important;
            width: auto !important;
            margin-left: 0 !important;
            margin-right: auto !important;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_sil_"] > div,
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_sil_"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            border-radius: 0 !important;
            padding: 2px 0 !important;
            margin: 3px auto 0 0 !important;
            min-height: 22px !important;
            height: 22px !important;
            width: auto !important;
            color: #dc2626 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
            line-height: 18px !important;
            justify-content: flex-start !important;
            text-align: left !important;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_sil_"] button:hover,
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_sil_"] button:focus {
            background: transparent !important;
            border: none !important;
            color: #b91c1c !important;
            box-shadow: none !important;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_duzenle_"] {
            display: flex !important;
            justify-content: flex-end !important;
            width: auto !important;
            margin-left: auto !important;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_duzenle_"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            border-radius: 0 !important;
            padding: 2px 0 !important;
            margin: 3px 0 0 auto !important;
            min-height: 22px !important;
            height: 22px !important;
            width: auto !important;
            color: #087b74 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
            line-height: 18px !important;
            justify-content: flex-end !important;
            text-align: right !important;
        }
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_duzenle_"] button:hover,
        [class*="st-key-sg_liste_kart_"] [class*="st-key-sg_liste_duzenle_"] button:focus {
            background: transparent !important;
            border: none !important;
            color: #087b74 !important;
            box-shadow: none !important;
        }

        /* ALIS LISTESI: DETAY VE ISLEM KATLANIR PANELI */
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] {
            border: 0 !important;
            background: transparent !important;
            margin-top: 3px !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] summary {
            padding: 2px 0 !important;
            min-height: 22px !important;
            color: #087b74 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] details > div {
            padding: 4px 0 0 !important;
        }
        .sg-detay-panel {
            background: #fff;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 12px;
            color: #0f172a;
            font-size: .72rem;
            overflow-x: auto;
        }
        .sg-tablo-scroll {
            max-height: 220px !important;
            overflow-y: auto !important;
            padding: 0 8px 8px 8px !important;
            -webkit-overflow-scrolling: touch;
        }
        .sg-tablo-scroll .sg-detay-tablo th {
            position: sticky;
            top: 0;
            z-index: 2;
        }
        .sg-tablo-scroll .sg-detay-tablo th,
        .sg-tablo-scroll .sg-detay-tablo td {
            padding: 6px 6px !important;
            white-space: nowrap;
        }
        .sg-detay-baslik {display:flex; justify-content:space-between; gap:8px; font-weight:800;}
        .sg-detay-bilgi {display:flex; justify-content:space-between; gap:8px; margin-top:5px;}
        .sg-detay-cizgi {border-top:1px dashed #cbd5e1; margin:11px 0;}
        .sg-detay-tablo {width:100%; border-collapse:collapse; font-size:.70rem;}
        .sg-detay-tablo th {background:#164e63; color:#fff; padding:9px 6px; text-align:left;}
        .sg-detay-tablo td {background:#fff; border:1px solid #e2e8f0; padding:9px 6px;}
        .sg-detay-tablo th:nth-child(2), .sg-detay-tablo td:nth-child(2) {text-align:left;}
        .sg-detay-tablo th:nth-child(3), .sg-detay-tablo td:nth-child(3) {text-align:right;}
        .sg-detay-tablo th:first-child {border-radius:6px 0 0 0;}
        .sg-detay-ozet {width:75%; margin:12px 0 0 auto; border-collapse:collapse; font-size:.7rem;}
        .sg-detay-ozet td {border:1px solid #e2e8f0; padding:7px 6px;}
        .sg-detay-ozet td:last-child {text-align:right; font-weight:700;}
        .sg-detay-ozet tr:last-child td {background:#e2e8f0; font-weight:800;}

        /* SADECE LISTE ICINDEKI DETAY & ISLEM CERCEVESINI KALDIR */
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"],
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] details,
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] summary {
            border: none !important;
            box-shadow: none !important;
            outline: none !important;
            background: transparent !important;
            border-radius: 0 !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] summary {
            padding: 2px 0 !important;
            min-height: 22px !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] details > div {
            padding: 4px 0 0 !important;
        }

        /* Yalnizca giris detay buyutme butonu */
        [class*="st-key-sg_detay_buyut_"] button {
            width: 26px !important;
            min-width: 26px !important;
            max-width: 26px !important;
            height: 25px !important;
            min-height: 25px !important;
            padding: 0 !important;
            line-height: 1 !important;
            font-size: 17px !important;
            border: 1px solid #cbd5e1 !important;
            border-radius: 7px !important;
            background: #fff !important;
            color: #164e63 !important;
        }
        [class*="st-key-sg_detay_buyut_"] {display:flex !important; justify-content:flex-end !important;}
        [class*="st-key-sg_liste_kart_"] .sg-detay-tarih {
            font-size: 11px !important;
            white-space: nowrap !important;
            text-align: right !important;
            font-weight: 700 !important;
            line-height: 25px !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] {
            align-items: center !important;
            flex-wrap: nowrap !important;
            gap: 3px !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:first-child,
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important; width: auto !important; min-width: 0 !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(2),
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(2) {
            flex: 0 0 130px !important; width: 130px !important; min-width: 0 !important;
        }
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
        [class*="st-key-sg_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
            flex: 0 0 28px !important; width:28px !important; min-width:28px !important;
            max-width:28px !important; padding: 0 !important; margin-left: 0 !important;
        }

        /* Yalnizca stok girisi ust baslik satirini hizala */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) {
            display: flex !important;
            flex-wrap: nowrap !important;
            align-items: center !important;
            justify-content: space-between !important;
            gap: 4px !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="stColumn"] {
            display: flex !important;
            align-items: center !important;
            align-self: center !important;
            transform: none !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="stColumn"]:first-child {
            flex: 0 0 auto !important;
            width: auto !important;
            justify-content: flex-start !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) [data-testid="stHeading"],
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) [data-testid="stHeading"] h4 {
            margin: 0 !important;
            padding: 0 !important;
            line-height: 36px !important;
            white-space: nowrap !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="column"]:nth-child(2),
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="stColumn"]:nth-child(2) {
            flex: 0 0 auto !important;
            width: auto !important;
            margin-left: auto !important;
            justify-content: flex-end !important;
            padding-right: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) div[data-testid="stToggle"] {
            width: auto !important;
            height: 36px !important;
            margin: 0 !important;
            justify-content: flex-end !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) div[data-testid="stToggle"] > label {
            display: inline-flex !important;
            flex-direction: row !important;
            align-items: center !important;
            width: auto !important;
            height: 36px !important;
            margin: 0 !important;
            gap: 5px !important;
            white-space: nowrap !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) div[data-testid="stToggle"] label > div[data-testid="stMarkdownContainer"] {
            width: auto !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) div[data-testid="stToggle"] label p {
            display: inline-block !important;
            white-space: nowrap !important;
            margin: 0 !important;
            padding-left: 2px !important;
            transform: translateX(2px) !important;
            line-height: 36px !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 38px !important;
            width: 38px !important;
            min-width: 38px !important;
            max-width: 38px !important;
            justify-content: flex-end !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-sg_ai_btn"]) [class*="st-key-sg_ai_btn"] {
            display: flex !important;
            align-items: center !important;
            justify-content: flex-end !important;
            height: 36px !important;
            margin: 0 !important;
        }

        details summary {
            outline: none !important;
        }

        </style>
        """,
        unsafe_allow_html=True,
    )


def _sayiyi_yaziya_cevir_tr(tutar: float) -> str:
    try:
        tutar = round(float(tutar or 0.0), 2)
    except (ValueError, TypeError):
        return "Sıfır Türk Lirasıdır."

    tam = int(tutar)
    kurus = int(round((tutar - tam) * 100))

    birler = ["", "Bir", "İki", "Üç", "Dört", "Beş", "Altı", "Yedi", "Sekiz", "Dokuz"]
    onlar = ["", "On", "Yirmi", "Otuz", "Kırk", "Elli", "Altmış", "Yetmiş", "Seksen", "Doksan"]
    binler = ["", "Bin", "Milyon", "Milyar", "Trilyon"]

    def _uclu_oku(n):
        y = n // 100
        o = (n % 100) // 10
        b = n % 10
        parca = []
        if y > 0:
            parca.append("Yüz" if y == 1 else f"{birler[y]} Yüz")
        if o > 0:
            parca.append(onlar[o])
        if b > 0:
            parca.append(birler[b])
        return " ".join(parca)

    def _tam_oku(n):
        if n == 0:
            return "Sıfır"
        parcalar = []
        grup_idx = 0
        while n > 0:
            uclu = n % 1000
            if uclu > 0:
                if grup_idx == 1 and uclu == 1:
                    parcalar.append("Bin")
                else:
                    yazi = _uclu_oku(uclu)
                    parcalar.append(f"{yazi} {binler[grup_idx]}".strip())
            n //= 1000
            grup_idx += 1
        return " ".join(reversed(parcalar))

    sonuc = f"{_tam_oku(tam)} Türk Lirası"
    if kurus > 0:
        sonuc += f" {_tam_oku(kurus)} Kuruş"
    return sonuc + "dır."


def _fatura_onizleme_ac(belge_id: int):
    st.session_state["sg_onizleme_belge_id"] = int(belge_id)


def _fatura_onizleme_kapat():
    st.session_state["sg_onizleme_belge_id"] = None


def _fatura_tam_ekran_onizleme_goster(belge: dict):
    from html import escape as _esc

    cari_bilgi = {}
    if belge.get("cari_id"):
        with get_db_cursor() as cur:
            cur.execute(
                q_sql("SELECT unvan, adres, vergi_dairesi, vergi_no, telefon FROM cariler WHERE id = ?"),
                (int(belge["cari_id"]),),
            )
            row = cur.fetchone()
            if row:
                cari_bilgi = dict(row)

    cari_unvan = _esc(cari_bilgi.get("unvan") or belge.get("cari_unvan") or "-")
    cari_adres = _esc(cari_bilgi.get("adres") or "-")
    vd_vkn = " / ".join(x for x in [cari_bilgi.get("vergi_dairesi"), cari_bilgi.get("vergi_no")] if x) or "-"
    cari_tel = _esc(cari_bilgi.get("telefon") or "-")

    belge_turu_ust = _esc((belge.get("belge_turu") or "ALIŞ FATURASI").upper())
    belge_no = _esc(belge.get("belge_no") or "-")
    islem_tarihi = _esc(_tarih_tr(belge.get("islem_tarihi")))
    saat_ham = str(belge.get("olusturma_zamani") or "")
    saat_str = _esc(saat_ham[11:16] if len(saat_ham) >= 16 else "-")

    kdv_orani = float(belge.get("kdv_orani") or 0.0)
    ara_toplam = float(belge.get("ara_toplam") or 0.0)
    kdv_tutari = float(belge.get("kdv_tutari") or 0.0)
    genel_toplam = float(belge.get("genel_toplam") or 0.0)
    yazi_ile = _esc(_sayiyi_yaziya_cevir_tr(genel_toplam))

    satirlar_html = "".join(
        f'<tr>'
        f'<td>{_esc(k.get("stok_adi") or "-")}</td>'
        f'<td style="text-align:center;">{format_tr(float(k.get("miktar") or 0.0))} {_esc(k.get("birim") or "")}</td>'
        f'<td style="text-align:right;">{format_tr(float(k.get("birim_fiyat") or 0.0))} TL</td>'
        f'<td style="text-align:center;">%{format_tr(kdv_orani)}</td>'
        f'<td style="text-align:right;">{format_tr(round(float(k.get("tutar") or 0.0) * (kdv_orani / 100.0), 2))} TL</td>'
        f'<td style="text-align:right;font-weight:600;">{format_tr(float(k.get("tutar") or 0.0))} TL</td>'
        f'</tr>'
        for k in (belge.get("kalemler") or [])
    ) or '<tr><td colspan="6" style="text-align:center;">Kalem bulunamadı.</td></tr>'

    st.markdown(
        """
        <style>
        @keyframes sgSlideInRight {
            from { transform: translateX(100%); opacity: 0.4; }
            to { transform: translateX(0); opacity: 1; }
        }
        .sg-fatura-overlay {
            position: fixed !important;
            inset: 0 !important;
            left: 0 !important;
            width: 100vw !important;
            max-width: 100vw !important;
            z-index: 99990 !important;
            background: #f4f6f8 !important;
            overflow-y: auto !important;
            padding: 10px 8px 130px 8px !important;
            animation: sgSlideInRight 0.28s ease-out;
        }
        .sg-fatura-kagit {
            max-width: 960px !important;
            width: 100% !important;
            margin: 48px auto 30px auto !important;
            background: #ffffff;
            border-radius: 12px;
            padding: 14px 10px !important;
            box-shadow: 0 6px 24px rgba(15, 23, 42, 0.12);
            color: #0f172a;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }
        .sg-ft-alici-kutu {
            border: 1.5px solid #334155;
            border-radius: 10px;
            overflow: hidden;
            margin-bottom: 14px;
        }
        .sg-ft-alici-baslik {
            background: #f1f5f9;
            padding: 6px 10px;
            font-weight: 700;
            font-size: 12px;
            border-bottom: 1px solid #cbd5e1;
            color: #0f172a;
        }
        .sg-ft-alici-govde {
            padding: 8px 10px;
            font-size: 11.5px;
            line-height: 1.45;
        }
        .sg-ft-orta {
            display: flex !important;
            flex-direction: row !important;
            justify-content: space-between !important;
            align-items: center !important;
            gap: 8px !important;
            margin-bottom: 14px !important;
            flex-wrap: nowrap !important;
        }
        .sg-ft-tur {
            font-size: 16px !important;
            font-weight: 800;
            color: #0f3a47;
            letter-spacing: 0.2px;
            border-bottom: 3px solid #0f766e;
            padding-bottom: 3px;
            white-space: nowrap !important;
        }
        .sg-ft-bilgi-kutu {
            border: 1.5px solid #334155;
            border-left: 4px solid #0f766e;
            border-radius: 8px;
            padding: 6px 8px;
            font-size: 10.5px;
            line-height: 1.45;
            background: #ffffff;
            min-width: 0 !important;
            flex-shrink: 1 !important;
        }
        .sg-ft-bilgi-satir {
            display: flex !important;
            justify-content: space-between !important;
            gap: 8px !important;
            white-space: nowrap !important;
        }
        .sg-ft-bilgi-etiket {
            font-weight: 700;
            color: #1e293b;
        }
        .sg-ft-bilgi-deger {
            text-align: right;
            color: #0f172a;
        }
        .sg-ft-tablo-wrap {
            width: 100%;
            overflow-x: auto;
            margin-bottom: 14px;
        }
        .sg-ft-tablo {
            width: 100% !important;
            border-collapse: collapse;
            font-size: 9.5px !important;
            table-layout: auto !important;
        }
        .sg-ft-tablo th {
            background: #0f4c5c;
            color: #ffffff;
            padding: 6px 3px !important;
            border: 1px solid #0f4c5c;
            font-weight: 700;
            text-align: center;
            line-height: 1.2;
        }
        .sg-ft-tablo td {
            padding: 6px 3px !important;
            border: 1px solid #cbd5e1;
            color: #0f172a;
            white-space: nowrap;
        }
        .sg-ft-ozet-kutu {
            width: 58% !important;
            max-width: 310px !important;
            margin-left: auto;
            border: 1.2px solid #334155;
            border-radius: 8px;
            overflow: hidden;
            margin-bottom: 10px;
        }
        .sg-ft-ozet-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 9.8px;
        }
        .sg-ft-ozet-tablo td {
            padding: 4px 6px;
            border-bottom: 1px solid #cbd5e1;
        }
        .sg-ft-ozet-tablo td:first-child {
            text-align: right;
            color: #1e293b;
            font-weight: 500;
        }
        .sg-ft-ozet-tablo td:last-child {
            text-align: right;
            font-weight: 700;
            white-space: nowrap;
        }
        .sg-ft-ozet-tablo tr:last-child td {
            border-bottom: none;
            font-size: 11px;
            font-weight: 800;
            color: #0f766e;
            background: #f0fdfa;
        }
        .sg-ft-alt-bilgi {
            display: flex !important;
            justify-content: space-between !important;
            align-items: flex-end !important;
            gap: 8px !important;
            margin: 10px 0 14px 0 !important;
            font-size: 11px !important;
        }
        .sg-ft-aksiyonlar {
            display: grid !important;
            grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
            gap: 6px !important;
            margin-top: 10px !important;
            padding-bottom: 16px !important;
        }
        .sg-ft-btn {
            border: 1.5px solid #0f4c5c;
            border-radius: 8px;
            padding: 9px 4px !important;
            text-align: center;
            font-size: 11.5px !important;
            font-weight: 700;
            cursor: pointer;
            background: #ffffff;
            color: #0f172a;
            white-space: nowrap !important;
        }
        .sg-ft-btn-koyu {
            background: #0f4c5c;
            color: #ffffff;
        }
        div[class*="st-key-sg_onizleme_kapat"] {
            position: fixed !important;
            top: 10px !important;
            right: 10px !important;
            left: auto !important;
            width: auto !important;
            z-index: 2147483647 !important;
        }
        div[class*="st-key-sg_onizleme_kapat"] button {
            min-width: 96px !important;
            height: 34px !important;
            min-height: 34px !important;
            background: #0f4c5c !important;
            color: #ffffff !important;
            border: 1px solid #0b3a46 !important;
            border-radius: 8px !important;
            padding: 0 12px !important;
            font-size: 12px !important;
            font-weight: 700 !important;
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.22) !important;
        }
        @media screen and (min-width: 640px) {
            .sg-ft-tur { font-size: 21px !important; }
            .sg-ft-bilgi-kutu { font-size: 12px !important; padding: 8px 12px !important; }
            .sg-ft-tablo { font-size: 11.5px !important; }
            .sg-ft-tablo th, .sg-ft-tablo td { padding: 8px 6px !important; }
            .sg-ft-ozet-kutu { width: 340px !important; max-width: 340px !important; }
            .sg-ft-ozet-tablo { font-size: 11px; }
            .sg-ft-ozet-tablo td { padding: 5px 9px; }
            .sg-ft-ozet-tablo tr:last-child td { font-size: 13px; }
            .sg-ft-btn { font-size: 13px !important; padding: 11px 10px !important; }
        }
        @media print {
            div[class*="st-key-sg_onizleme_kapat"],
            .sg-ft-aksiyonlar {
                display: none !important;
            }
            .sg-fatura-overlay {
                position: static !important;
                background: #ffffff !important;
                padding: 0 !important;
            }
            .sg-fatura-kagit {
                box-shadow: none !important;
                margin: 0 !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    with st.container():
        st.button("‹ Geri Dön", key="sg_onizleme_kapat", on_click=_fatura_onizleme_kapat)

    html_icerik = (
        f'<div class="sg-fatura-overlay"><div class="sg-fatura-kagit">'
        f'<div class="sg-ft-alici-kutu">'
        f'<div class="sg-ft-alici-baslik">TEDARİKÇİ / SATICI</div>'
        f'<div class="sg-ft-alici-govde">'
        f'<div style="font-size:14.5px;font-weight:800;color:#0f172a;margin-bottom:2px;">{cari_unvan}</div>'
        f'<div>Adres: {cari_adres}</div>'
        f'<div>Vergi Dairesi / TCKN-VKN: {_esc(vd_vkn)}</div>'
        f'<div>Tel: {cari_tel}</div>'
        f'</div></div>'
        f'<div class="sg-ft-orta">'
        f'<div class="sg-ft-tur">{belge_turu_ust}</div>'
        f'<div class="sg-ft-bilgi-kutu">'
        f'<div class="sg-ft-bilgi-satir"><span class="sg-ft-bilgi-etiket">Fatura No:</span><span class="sg-ft-bilgi-deger">{belge_no}</span></div>'
        f'<div class="sg-ft-bilgi-satir"><span class="sg-ft-bilgi-etiket">Düzenleme Tarihi:</span><span class="sg-ft-bilgi-deger">{islem_tarihi}</span></div>'
        f'<div class="sg-ft-bilgi-satir"><span class="sg-ft-bilgi-etiket">Düzenleme Saati:</span><span class="sg-ft-bilgi-deger">{saat_str}</span></div>'
        f'</div></div>'
        f'<div class="sg-ft-tablo-wrap"><table class="sg-ft-tablo"><thead><tr>'
        f'<th>Mal /<br>Hizmet</th><th>Miktar</th><th>Birim<br>Fiyat</th>'
        f'<th>KDV<br>Oranı</th><th>KDV<br>Tutarı</th><th>Mal Hizmet<br>Tutarı</th>'
        f'</tr></thead><tbody>{satirlar_html}</tbody></table></div>'
        f'<div class="sg-ft-ozet-kutu"><table class="sg-ft-ozet-tablo">'
        f'<tr><td>Mal Hizmet Toplam Tutarı</td><td>{format_tr(ara_toplam)} TL</td></tr>'
        f'<tr><td>Toplam İskonto</td><td>0,00 TL</td></tr>'
        f'<tr><td>Hesaplanan KDV (%{format_tr(kdv_orani)})</td><td>{format_tr(kdv_tutari)} TL</td></tr>'
        f'<tr><td>Vergiler Dahil Toplam Tutar</td><td>{format_tr(genel_toplam)} TL</td></tr>'
        f'<tr><td style="color:#0f172a;font-weight:800;">Ödenecek Tutar</td><td>{format_tr(genel_toplam)} TL</td></tr>'
        f'</table></div>'
        f'<div class="sg-ft-alt-bilgi">'
        f'<div><b>Yalnız:</b> {yazi_ile}</div>'
        f'</div>'
        f'<div class="sg-ft-aksiyonlar">'
        f'<div class="sg-ft-btn" onclick="window.print()">🖨️ Yazdır</div>'
        f'<div class="sg-ft-btn sg-ft-btn-koyu" onclick="window.print()">⬇️ PDF İndir</div>'
        f'<div class="sg-ft-btn" onclick="if(navigator.share){{navigator.share({{title:\'{belge_no}\',text:\'{belge_turu_ust} - {format_tr(genel_toplam)} TL\'}});}}else{{alert(\'Paylaşım bu tarayıcıda desteklenmiyor.\');}}">🔗 Paylaş</div>'
        f'</div></div></div>'
    )
    st.markdown(html_icerik, unsafe_allow_html=True)


def formu_temizle_icerik():
    st.session_state["sg_belge_no"] = yeni_belge_no_uret()
    st.session_state["sg_islem_tarihi"] = date.today()
    st.session_state["sg_faturasiz"] = False
    st.session_state["sg_cari"] = ""
    st.session_state["sg_urun"] = ""
    st.session_state["sg_birim"] = "m²"
    st.session_state["sg_miktar"] = ""
    st.session_state["sg_fiyat"] = ""
    st.session_state["sg_kdv"] = ""
    st.session_state["sg_kalemler"] = []
    st.session_state["sg_secili_id"] = None
    st.session_state["sg_sil_onay_liste_id"] = None
    st.session_state["sg_duzenlenen_kalem_idx"] = None
    st.session_state["sg_kaydet_aktif"] = False


def state_baslat():
    if st.session_state.pop("sg_reset_pending", False):
        formu_temizle_icerik()

    if st.session_state.pop("sg_kalem_reset_pending", False):
        st.session_state["sg_urun"] = ""
        st.session_state["sg_miktar"] = ""
        st.session_state["sg_fiyat"] = ""

    if st.session_state.pop("sg_kalem_yukle_pending", False):
        idx = st.session_state.get("sg_duzenlenen_kalem_idx")
        kalemler = st.session_state.get("sg_kalemler", [])
        if idx is not None and 0 <= idx < len(kalemler):
            sec = kalemler[idx]
            st.session_state["sg_urun"] = baslik_harfleri_buyut(sec.get("stok_adi") or "")
            st.session_state["sg_birim"] = normalize_birim(sec.get("birim"))
            st.session_state["sg_miktar"] = sayiyi_metne_cevir(float(sec.get("miktar") or 0.0))
            st.session_state["sg_fiyat"] = sayiyi_metne_cevir(float(sec.get("birim_fiyat") or 0.0))

    if st.session_state.get("sg_m2_aktar_pending") is not None:
        st.session_state["sg_miktar"] = st.session_state.pop("sg_m2_aktar_pending")

    varsayilanlar = {
        "sg_belge_no": yeni_belge_no_uret(),
        "sg_islem_tarihi": date.today(),
        "sg_faturasiz": False,
        "sg_cari": "",
        "sg_urun": "",
        "sg_birim": "m²",
        "sg_miktar": "",
        "sg_fiyat": "",
        "sg_kdv": "",
        "sg_en": "",
        "sg_boy": "",
        "sg_adet": "",
        "sg_kalemler": [],
        "sg_ai_acik": False,
        "sg_secili_id": None,
        "sg_sil_onay_liste_id": None,
        "sg_duzenlenen_kalem_idx": None,
        "sg_kaydet_aktif": False,
        "sg_liste_acik": False,
    }
    for k, v in varsayilanlar.items():
        if k not in st.session_state:
            st.session_state[k] = v


def _kdv_iki_hane_sinirla():
    ham = re.sub(r"\D", "", str(st.session_state.get("sg_kdv") or ""))[:2]
    if ham:
        ham = str(min(99, int(ham)))
    st.session_state["sg_kdv"] = ham


def giris_belgesi_detay_getir(belge_id: int):
    with get_db_cursor() as cur:
        cur.execute(q_sql("SELECT * FROM stok_giris_belgeleri WHERE id = ?"), (int(belge_id),))
        belge = cur.fetchone()
        if not belge:
            return None, []
        cur.execute(
            q_sql(
                """
                SELECT stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                FROM stok_giris_kalemleri
                WHERE belge_id = ?
                ORDER BY id ASC
                """
            ),
            (int(belge_id),),
        )
        kalemler = [dict(r) for r in cur.fetchall()]
    return dict(belge), kalemler


def giris_belgesini_guncellemeye_al(belge_id: int):
    belge, kalemler = giris_belgesi_detay_getir(belge_id)
    if not belge:
        return
    st.session_state["sg_secili_id"] = int(belge["id"])
    st.session_state["sg_sil_onay_liste_id"] = None
    st.session_state["sg_liste_acik"] = True
    st.session_state["sg_duzenlenen_kalem_idx"] = None
    st.session_state["sg_belge_no"] = str(belge.get("belge_no") or "")
    st.session_state["sg_islem_tarihi"] = tarih_metni_parse(belge.get("islem_tarihi"))
    st.session_state["sg_cari"] = baslik_harfleri_buyut(belge.get("cari_unvan") or "")
    st.session_state["sg_faturasiz"] = str(belge.get("belge_turu") or "") != "Alış Faturası"
    st.session_state["sg_faturali_ui"] = not st.session_state["sg_faturasiz"]

    kdv_val = float(belge.get("kdv_orani") or 0.0)
    st.session_state["sg_kdv"] = str(min(99, int(kdv_val))) if kdv_val.is_integer() else str(min(99, int(round(kdv_val))))

    st.session_state["sg_kalemler"] = [
        {
            "stok_id": k.get("stok_id"),
            "stok_kodu": k.get("stok_kodu") or "",
            "stok_adi": baslik_harfleri_buyut(k.get("stok_adi") or ""),
            "birim": normalize_birim(k.get("birim")),
            "miktar": float(k.get("miktar") or 0.0),
            "birim_fiyat": float(k.get("birim_fiyat") or 0.0),
            "tutar": float(k.get("tutar") or 0.0),
        }
        for k in kalemler
    ]
    if kalemler:
        ilk = kalemler[0]
        st.session_state["sg_urun"] = baslik_harfleri_buyut(ilk.get("stok_adi") or "")
        st.session_state["sg_birim"] = normalize_birim(ilk.get("birim"))
        st.session_state["sg_miktar"] = sayiyi_metne_cevir(float(ilk.get("miktar") or 0.0))
        st.session_state["sg_fiyat"] = sayiyi_metne_cevir(float(ilk.get("birim_fiyat") or 0.0))

    if kalemler:
        st.session_state["sg_duzenlenen_kalem_idx"] = 0


def _giris_etkilerini_geri_al(cur, belge_id: int):
    cur.execute(q_sql("SELECT cari_id, genel_toplam FROM stok_giris_belgeleri WHERE id = ?"), (int(belge_id),))
    eski_belge = cur.fetchone()
    if not eski_belge:
        return
    cur.execute(q_sql("SELECT stok_id, miktar FROM stok_giris_kalemleri WHERE belge_id = ?"), (int(belge_id),))
    for k in cur.fetchall():
        if k["stok_id"]:
            cur.execute(
                q_sql("UPDATE stok_kartlari SET miktar = COALESCE(miktar, 0) - ? WHERE id = ?"),
                (float(k["miktar"] or 0.0), k["stok_id"]),
            )
    if eski_belge["cari_id"]:
        cur.execute(
            q_sql("UPDATE cariler SET bakiye = COALESCE(bakiye, 0) - ? WHERE id = ?"),
            (float(eski_belge["genel_toplam"] or 0.0), eski_belge["cari_id"]),
        )


def belge_guncelle(belge_id: int, belge_no, belge_turu, islem_tarihi, cari_unvan, kdv_orani, kalemler):
    belge_no_temiz = str(belge_no or "").strip()
    if not belge_no_temiz:
        return False, "Belge numarası boş olamaz."
    if not cari_unvan.strip():
        return False, "Tedarikçi / Cari adı girmelisiniz."
    if not kalemler:
        return False, "En az bir ürün kalemi girmelisiniz."

    cakisma = belge_no_cakisma_kaynagi(belge_no_temiz, haric_belge_id=int(belge_id))
    if cakisma == "stok_kartlari":
        return False, f"'{belge_no_temiz}' kodu stok kartlarında kayıtlı! Güncelleme yapılmadı."
    if cakisma == "stok_giris_belgeleri":
        return False, f"'{belge_no_temiz}' numarası başka bir stok giriş belgesinde kayıtlı! Güncelleme yapılmadı."

    pg = is_postgres()
    yeni_stoklar = []
    try:
        with get_db_cursor(commit=True) as cur:
            _giris_etkilerini_geri_al(cur, int(belge_id))
            cur.execute(q_sql("DELETE FROM stok_giris_kalemleri WHERE belge_id = ?"), (int(belge_id),))

            cari_temiz = baslik_harfleri_buyut(cari_unvan)
            if pg:
                cur.execute(
                    "SELECT id FROM cariler WHERE LOWER(unvan) = LOWER(%s)",
                    (cari_temiz,),
                )
            else:
                cur.execute(q_sql("SELECT id FROM cariler WHERE unvan = ?"), (cari_temiz,))
            cari_row = cur.fetchone()
            if cari_row:
                cari_id = cari_row["id"]
            else:
                cur.execute("SELECT COUNT(*) as cnt FROM cariler")
                cnt = cur.fetchone()["cnt"] + 1
                cari_kodu = f"CR-{cnt:04d}"
                if pg:
                    cur.execute(
                        """
                        INSERT INTO cariler (cari_kodu, unvan, grup, bakiye)
                        VALUES (%s, %s, 'Tedarikçi', 0.0)
                        RETURNING id
                        """,
                        (cari_kodu, cari_temiz),
                    )
                    cari_id = cur.fetchone()["id"]
                else:
                    cur.execute(
                        "INSERT INTO cariler (cari_kodu, unvan, grup, bakiye) VALUES (?, ?, 'Tedarikçi', 0.0)",
                        (cari_kodu, cari_temiz),
                    )
                    cari_id = cur.lastrowid

            ara_toplam = sum(float(k["tutar"]) for k in kalemler)
            kdv_tutari = round(ara_toplam * (float(kdv_orani) / 100.0), 2)
            genel_toplam = round(ara_toplam + kdv_tutari, 2)

            cur.execute(
                q_sql(
                    """
                    UPDATE stok_giris_belgeleri
                    SET belge_no = ?, belge_turu = ?, islem_tarihi = ?,
                        cari_id = ?, cari_unvan = ?, ara_toplam = ?,
                        kdv_orani = ?, kdv_tutari = ?, genel_toplam = ?,
                        durum = 'STOK İŞLENDİ'
                    WHERE id = ?
                    """
                ),
                (
                    belge_no_temiz,
                    belge_turu,
                    str(islem_tarihi),
                    cari_id,
                    cari_temiz,
                    ara_toplam,
                    float(kdv_orani),
                    kdv_tutari,
                    genel_toplam,
                    int(belge_id),
                ),
            )

            for k in kalemler:
                stok_ad = baslik_harfleri_buyut(k["stok_adi"])
                birim = normalize_birim(k["birim"])
                miktar = float(k["miktar"])
                fiyat = float(k["birim_fiyat"])
                tutar = float(k["tutar"])

                cur.execute(q_sql("SELECT id, stok_kodu FROM stok_kartlari WHERE stok_adi = ?"), (stok_ad,))
                stok_row = cur.fetchone()
                if stok_row:
                    stok_id = stok_row["id"]
                    stok_kodu = stok_row["stok_kodu"]
                    cur.execute(
                        q_sql(
                            """
                            UPDATE stok_kartlari
                            SET miktar = COALESCE(miktar, 0) + ?,
                                alis_fiyati = ?
                            WHERE id = ?
                            """
                        ),
                        (miktar, fiyat, stok_id),
                    )
                else:
                    cur.execute("SELECT COUNT(*) as cnt FROM stok_kartlari")
                    scnt = cur.fetchone()["cnt"] + 1
                    stok_kodu = f"STK-{scnt:04d}"
                    if pg:
                        cur.execute(
                            """
                            INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, miktar, alis_fiyati)
                            VALUES (%s, %s, %s, %s, %s) RETURNING id
                            """,
                            (stok_kodu, stok_ad, birim, miktar, fiyat),
                        )
                        stok_id = cur.fetchone()["id"]
                    else:
                        cur.execute(
                            """
                            INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, miktar, alis_fiyati)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (stok_kodu, stok_ad, birim, miktar, fiyat),
                        )
                        stok_id = cur.lastrowid
                    yeni_stoklar.append(stok_ad)

                cur.execute(
                    q_sql(
                        """
                        INSERT INTO stok_giris_kalemleri (
                            belge_id, stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """
                    ),
                    (int(belge_id), stok_id, stok_kodu, stok_ad, birim, miktar, fiyat, tutar),
                )

            cur.execute(
                q_sql("UPDATE cariler SET bakiye = COALESCE(bakiye, 0) + ? WHERE id = ?"),
                (genel_toplam, cari_id),
            )

        st.cache_data.clear()
        bilgi = f"{belge_no_temiz} numaralı belge güncellendi."
        if yeni_stoklar:
            bilgi += f" (Yeni stok kartı açıldı: {', '.join(yeni_stoklar)})"
        return True, bilgi
    except Exception as e:
        return False, f"Güncelleme hatası: {e}"


def belge_sil(belge_id: int):
    try:
        with get_db_cursor(commit=True) as cur:
            cur.execute(q_sql("SELECT belge_no FROM stok_giris_belgeleri WHERE id = ?"), (int(belge_id),))
            row = cur.fetchone()
            belge_no = row["belge_no"] if row else "Belge"
            _giris_etkilerini_geri_al(cur, int(belge_id))
            cur.execute(q_sql("DELETE FROM stok_giris_kalemleri WHERE belge_id = ?"), (int(belge_id),))
            cur.execute(q_sql("DELETE FROM stok_giris_belgeleri WHERE id = ?"), (int(belge_id),))
        st.cache_data.clear()
        return True, f"{belge_no} numaralı belge silindi."
    except Exception as e:
        return False, f"Silme hatası: {e}"


def ai_belge_analiz_et(img: Image.Image, cariler: list, stoklar: list):
    if not _GENAI_OK or genai is None or types is None:
        st.error("google-genai paketi yüklü değil. Lütfen `pip install -U google-genai` ile kurun.")
        return

    api_key = ""
    try:
        api_key = st.secrets.get("GEMINI_API_KEY", "")
    except Exception:
        api_key = os.environ.get("GEMINI_API_KEY", "")

    if not api_key:
        st.error("GEMINI_API_KEY bulunamadı. Streamlit Secrets ayarlarını kontrol edin.")
        return

    cari_adlari = [c["unvan"] for c in cariler if c.get("unvan")]
    stok_adlari = [s["stok_adi"] for s in stoklar if s.get("stok_adi")]

    try:
        with st.spinner("Belge okunuyor..."):
            client = genai.Client(api_key=api_key)

            prompt = f"""
            Sen bir ön muhasebe ve stok giriş asistanısın. Bu fatura veya fiş görselini analiz et (görsel yan veya ters duruyorsa zihninde düzeltip oku).
            SADECE geçerli bir JSON objesi döndür, başka hiçbir açıklama yazma:

            {{
                "tarih": "GG.AA.YYYY formatında işlem tarihi (yoksa boş string)",
                "belge_no": "Fatura veya fiş numarası. Türkiye e-Arşiv/e-Fatura numaraları 3 harf ve 13 rakamdan oluşan tam 16 hanelidir (Örn: GRT2026000020154). Hiçbir rakamı atlamadan tam 16 haneyi eksiksiz oku.",
                "cari": "Satıcı/Tedarikçi firma unvanı. Şu listedeki bir firmaya benziyorsa tam olarak listedeki adını yaz: {json.dumps(cari_adlari, ensure_ascii=False)}",
                "kdv": 20,
                "kalemler": [
                    {{
                        "urun": "Ürün adı. Şu listedeki bir ürüne benziyorsa tam olarak listedeki adını yaz: {json.dumps(stok_adlari, ensure_ascii=False)}",
                        "birim": "Şu seçeneklerden en uygununu seç: ['Adet', 'm²', 'm³', 'mtül', 'Kg', 'Litre', 'Paket', 'Kutu', 'Metre']",
                        "miktar": 1.0,
                        "fiyat": 0.0
                    }}
                ]
            }}
            Önemli Kurallar:
            1. Kesinlikle tahmini hesap yapma. Faturanın sağ alt özet tablosundaki değerleri kullan:
               Net KDV Hariç Tutar = (Mal Hizmet Toplam Tutarı) - (Toplam İskonto)
               'fiyat' = Net KDV Hariç Tutar / Miktar (veya KDV Hariç Toplam Tutar / Miktar).
               Örneğin: Mal Hizmet Toplam 13.882,05 ve Toplam İskonto 5.761,05 ise Net Tutar 8.121,00 olur; miktar 2,73 ise fiyat 8121.00 / 2.73 = 2974.73 olmalıdır.
            2. Ondalık sayılarda nokta (.) kullan.
            """

            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=[img, prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )

            ham_json = (response.text or "").strip()
            if not ham_json:
                raise ValueError("AI yanıtı boş döndü.")
            sonuc = json.loads(ham_json)

            if sonuc.get("tarih"):
                st.session_state["sg_islem_tarihi"] = tarih_metni_parse(sonuc["tarih"])
            if sonuc.get("belge_no"):
                st.session_state["sg_belge_no"] = str(sonuc["belge_no"]).strip()
            if sonuc.get("cari"):
                st.session_state["sg_cari"] = baslik_harfleri_buyut(sonuc["cari"])
            if sonuc.get("kdv") is not None:
                try:
                    kdv_val = str(min(99, int(float(sonuc["kdv"]))))
                    st.session_state["sg_kdv"] = kdv_val
                except (ValueError, TypeError):
                    pass

            okunan_kalemler = sonuc.get("kalemler") or []
            if len(okunan_kalemler) == 1:
                k = okunan_kalemler[0]
                st.session_state["sg_urun"] = baslik_harfleri_buyut(k.get("urun", ""))
                st.session_state["sg_birim"] = normalize_birim(k.get("birim", "m²"))
                st.session_state["sg_miktar"] = sayiyi_metne_cevir(float(k.get("miktar") or 1.0))
                st.session_state["sg_fiyat"] = sayiyi_metne_cevir(float(k.get("fiyat") or 0.0))
            elif len(okunan_kalemler) > 1:
                yeni_liste = []
                for k in okunan_kalemler:
                    ad = baslik_harfleri_buyut(k.get("urun", ""))
                    if not ad:
                        continue
                    birim = normalize_birim(k.get("birim", "m²"))
                    miktar = float(k.get("miktar") or 1.0)
                    fiyat = float(k.get("fiyat") or 0.0)
                    yeni_liste.append(
                        {
                            "stok_adi": ad,
                            "birim": birim,
                            "miktar": miktar,
                            "birim_fiyat": fiyat,
                            "tutar": round(miktar * fiyat, 2),
                        }
                    )
                if yeni_liste:
                    st.session_state["sg_kalemler"] = yeni_liste

            st.session_state["sg_ai_acik"] = False
            st.toast("Belge okundu ve alanlar dolduruldu!", icon="✅")
            st.rerun()

    except Exception as e:
        st.error(f"Belge okuma hatası: {e}")


def belge_kaydet(belge_no, belge_turu, islem_tarihi, cari_unvan, kdv_orani, kalemler):
    belge_no_temiz = str(belge_no or "").strip()
    if not belge_no_temiz:
        return False, "Belge numarası boş olamaz."
    if not cari_unvan.strip():
        return False, "Tedarikçi / Cari adı girmelisiniz."
    if not kalemler:
        return False, "En az bir ürün kalemi girmelisiniz."

    cakisma = belge_no_cakisma_kaynagi(belge_no_temiz)
    if cakisma == "stok_kartlari":
        yeni_kod = yeni_belge_no_uret()
        return False, f"'{belge_no_temiz}' kodu stok kartlarında zaten kayıtlı! Kayıt yapılmadı. Önerilen yeni kod: {yeni_kod}"
    if cakisma == "stok_giris_belgeleri":
        yeni_kod = yeni_belge_no_uret()
        return False, f"'{belge_no_temiz}' fiş/fatura numarası stok girişlerinde zaten kayıtlı! Kayıt yapılmadı. Önerilen yeni kod: {yeni_kod}"

    pg = is_postgres()
    yeni_stoklar = []
    try:
        with get_db_cursor(commit=True) as cur:
            cari_temiz = baslik_harfleri_buyut(cari_unvan)
            if pg:
                cur.execute(
                    "SELECT id FROM cariler WHERE LOWER(unvan) = LOWER(%s)",
                    (cari_temiz,),
                )
            else:
                cur.execute(q_sql("SELECT id FROM cariler WHERE unvan = ?"), (cari_temiz,))
            cari_row = cur.fetchone()
            if cari_row:
                cari_id = cari_row["id"]
            else:
                cur.execute("SELECT COUNT(*) as cnt FROM cariler")
                cnt = cur.fetchone()["cnt"] + 1
                cari_kodu = f"CR-{cnt:04d}"
                if pg:
                    cur.execute(
                        """
                        INSERT INTO cariler (cari_kodu, unvan, grup, bakiye)
                        VALUES (%s, %s, 'Tedarikçi', 0.0)
                        RETURNING id
                        """,
                        (cari_kodu, cari_temiz),
                    )
                    cari_id = cur.fetchone()["id"]
                else:
                    cur.execute(
                        "INSERT INTO cariler (cari_kodu, unvan, grup, bakiye) VALUES (?, ?, 'Tedarikçi', 0.0)",
                        (cari_kodu, cari_temiz),
                    )
                    cari_id = cur.lastrowid

            ara_toplam = sum(float(k["tutar"]) for k in kalemler)
            kdv_tutari = round(ara_toplam * (float(kdv_orani) / 100.0), 2)
            genel_toplam = round(ara_toplam + kdv_tutari, 2)
            simdi_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            if pg:
                cur.execute(
                    """
                    INSERT INTO stok_giris_belgeleri (
                        belge_no, belge_turu, islem_tarihi, vade_tarihi,
                        cari_id, cari_unvan, ara_toplam, kdv_orani,
                        kdv_tutari, genel_toplam, durum, olusturma_zamani
                    ) VALUES (%s, %s, %s, NULL, %s, %s, %s, %s, %s, %s, 'STOK İŞLENDİ', %s)
                    RETURNING id
                    """,
                    (
                        belge_no_temiz,
                        belge_turu,
                        str(islem_tarihi),
                        cari_id,
                        cari_temiz,
                        ara_toplam,
                        float(kdv_orani),
                        kdv_tutari,
                        genel_toplam,
                        simdi_str,
                    ),
                )
                belge_id = cur.fetchone()["id"]
            else:
                cur.execute(
                    """
                    INSERT INTO stok_giris_belgeleri (
                        belge_no, belge_turu, islem_tarihi, vade_tarihi,
                        cari_id, cari_unvan, ara_toplam, kdv_orani,
                        kdv_tutari, genel_toplam, durum, olusturma_zamani
                    ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, 'STOK İŞLENDİ', ?)
                    """,
                    (
                        belge_no_temiz,
                        belge_turu,
                        str(islem_tarihi),
                        cari_id,
                        cari_temiz,
                        ara_toplam,
                        float(kdv_orani),
                        kdv_tutari,
                        genel_toplam,
                        simdi_str,
                    ),
                )
                belge_id = cur.lastrowid

            for k in kalemler:
                stok_ad = baslik_harfleri_buyut(k["stok_adi"])
                birim = normalize_birim(k["birim"])
                miktar = float(k["miktar"])
                fiyat = float(k["birim_fiyat"])
                tutar = float(k["tutar"])

                cur.execute(q_sql("SELECT id, stok_kodu FROM stok_kartlari WHERE stok_adi = ?"), (stok_ad,))
                stok_row = cur.fetchone()
                if stok_row:
                    stok_id = stok_row["id"]
                    stok_kodu = stok_row["stok_kodu"]
                    cur.execute(
                        q_sql(
                            """
                            UPDATE stok_kartlari
                            SET miktar = COALESCE(miktar, 0) + ?,
                                alis_fiyati = ?
                            WHERE id = ?
                            """
                        ),
                        (miktar, fiyat, stok_id),
                    )
                else:
                    cur.execute("SELECT COUNT(*) as cnt FROM stok_kartlari")
                    scnt = cur.fetchone()["cnt"] + 1
                    stok_kodu = f"STK-{scnt:04d}"
                    if pg:
                        cur.execute(
                            """
                            INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, miktar, alis_fiyati)
                            VALUES (%s, %s, %s, %s, %s) RETURNING id
                            """,
                            (stok_kodu, stok_ad, birim, miktar, fiyat),
                        )
                        stok_id = cur.fetchone()["id"]
                    else:
                        cur.execute(
                            """
                            INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, miktar, alis_fiyati)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (stok_kodu, stok_ad, birim, miktar, fiyat),
                        )
                        stok_id = cur.lastrowid
                    yeni_stoklar.append(stok_ad)

                cur.execute(
                    q_sql(
                        """
                        INSERT INTO stok_giris_kalemleri (
                            belge_id, stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """
                    ),
                    (belge_id, stok_id, stok_kodu, stok_ad, birim, miktar, fiyat, tutar),
                )

            cur.execute(
                q_sql("UPDATE cariler SET bakiye = COALESCE(bakiye, 0) + ? WHERE id = ?"),
                (genel_toplam, cari_id),
            )

        st.cache_data.clear()
        bilgi = f"{belge_no_temiz} numaralı belge başarıyla kaydedildi."
        if yeni_stoklar:
            bilgi += f" (Yeni stok kartı açıldı: {', '.join(yeni_stoklar)})"
        return True, bilgi
    except Exception as e:
        return False, f"Kayıt hatası: {e}"


def _sg_belge_detay_html(b):
    from html import escape
    esc = lambda v: escape(str(v if v is not None else ""))
    tur = esc((b.get("belge_turu") or "Alış Faturası").upper())
    tarih = esc(_tarih_tr(b.get("islem_tarihi")))
    vade = esc(_tarih_tr(b.get("vade_tarihi")))
    no = esc(b.get("belge_no") or "-")
    cari = esc(b.get("cari_unvan") or "-")
    durum = esc(b.get("durum") or "")
    satirlar = "".join(
        f'<tr><td><b>{esc(k.get("stok_adi") or "-")}</b></td>'
        f'<td>{format_tr(k.get("miktar"))} {esc(k.get("birim") or "")} × ₺ {format_tr(k.get("birim_fiyat"))}</td>'
        f'<td>₺ {format_tr(k.get("tutar"))}</td></tr>'
        for k in (b.get("kalemler") or [])
    ) or '<tr><td colspan="3">Kalem bulunamadı.</td></tr>'
    return f"""
    <div class="sg-detay-panel">
      <div class="sg-detay-baslik"><span>{tur}</span><span>İşlem: {tarih}</span></div>
      <div class="sg-detay-bilgi"><span>Belge No: <b>{no}</b></span><span>Vade: <b>{vade}</b></span></div>
      <div class="sg-detay-bilgi"><span>Cari: <b>{cari}</b></span><span style="color:#0f766e"><b>{durum}</b></span></div>
      <div class="sg-detay-cizgi"></div>
      <table class="sg-detay-tablo"><thead><tr><th>Ürün / Kalem</th><th>Miktar × Fiyat</th><th>Tutar</th></tr></thead><tbody>{satirlar}</tbody></table>
      <table class="sg-detay-ozet"><tbody>
        <tr><td>Ara Toplam</td><td>₺ {format_tr(b.get('ara_toplam'))}</td></tr>
        <tr><td>KDV (%{format_tr(b.get('kdv_orani'))})</td><td>₺ {format_tr(b.get('kdv_tutari'))}</td></tr>
        <tr><td>Genel Toplam</td><td>₺ {format_tr(b.get('genel_toplam'))}</td></tr>
      </tbody></table>
    </div>"""


if hasattr(st, "dialog"):
    @st.dialog("Belge Kalemleri & Detayı")
    def _sg_detay_dialog(belge):
        st.markdown(_sg_belge_detay_html(belge), unsafe_allow_html=True)


def giris_canli_para_formati_aktif_et():
    components.html(
        r"""
        <script>
        (function() {
            const win = window.parent;
            const doc = win.document;
            const olcuEtiketleri = ["En (cm)", "Boy (cm)", "Adet"];

            function etiketMetni(input) {
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                return (lbl?.textContent || lbl?.innerText || "").trim();
            }

            function olcuKutusuMu(input) {
                const t = etiketMetni(input);
                return olcuEtiketleri.some(h => t.includes(h));
            }

            function kdvKutusuMu(input) {
                return etiketMetni(input).includes("KDV");
            }

            function trSayiCevir(val) {
                const ham = String(val || "").trim();
                if (!ham) return 0;
                if (ham.includes(",")) {
                    const [tam, kurus] = ham.split(",", 2);
                    const tamNum = (tam.replace(/\D/g, "") || "0");
                    const kurusNum = (kurus.replace(/\D/g, "") || "0").slice(0, 2).padEnd(2, "0");
                    return parseFloat(`${tamNum}.${kurusNum}`) || 0;
                }
                const noktaParcalar = ham.split(".");
                if (noktaParcalar.length === 2 && /^\d{1,2}$/.test(noktaParcalar[1]) && !ham.endsWith(".")) {
                    return parseFloat(ham) || 0;
                }
                const temiz = ham.replace(/\D/g, "");
                return parseFloat(temiz || "0") || 0;
            }

            function formatTrJs(num) {
                const n = Number.isFinite(num) ? num : 0;
                return n.toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
            }

            function kutuBul(etiketParca) {
                const inputs = doc.querySelectorAll('div[data-testid="stTextInput"] input');
                for (const inp of inputs) {
                    if (etiketMetni(inp).includes(etiketParca)) return inp;
                }
                return null;
            }

            function canliToplamGuncelle() {
                const kart = doc.querySelector(".genel-toplam-kart");
                if (!kart) return;
                if (doc.querySelectorAll('[class*="st-key-sg_coklu_kalem_"]').length > 0) return;

                const miktarInp = kutuBul("Miktar");
                const fiyatInp = kutuBul("Alış Fiyat");
                const kdvInp = kutuBul("KDV");
                if (!miktarInp || !fiyatInp) return;

                const miktar = trSayiCevir(miktarInp.value);
                const fiyat = trSayiCevir(fiyatInp.value);
                const kdvRakam = kdvInp ? String(kdvInp.value || "").replace(/\D/g, "").slice(0, 2) : "";
                const kdvOran = kdvRakam ? Math.min(99, parseInt(kdvRakam, 10)) : 0;

                const araToplam = Math.round(miktar * fiyat * 100) / 100;
                const kdvTutar = Math.round(araToplam * (kdvOran / 100) * 100) / 100;
                const genelToplam = Math.round((araToplam + kdvTutar) * 100) / 100;

                const sol = kart.querySelector(".genel-toplam-sol");
                const sag = kart.querySelector(".genel-toplam-sag");

                if (sol) {
                    const yeniHtml =
                        `Ara Toplam: <b>${formatTrJs(araToplam)} ₺</b><br/>` +
                        `KDV (%${kdvOran}): <b>${formatTrJs(kdvTutar)} ₺</b>`;
                    if (sol.innerHTML !== yeniHtml) {
                        sol.innerHTML = yeniHtml;
                    }
                }
                if (sag) {
                    const yeniSag = `${formatTrJs(genelToplam)} ₺`;
                    if (sag.textContent !== yeniSag) {
                        sag.textContent = yeniSag;
                    }
                }
            }

            function nativeInputSet(input, value) {
                const proto = win.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) {
                    setter.call(input, value);
                } else {
                    input.value = value;
                }
                if (input._valueTracker) {
                    input._valueTracker.setValue("");
                }
                input.dispatchEvent(new win.Event("input", { bubbles: true }));
            }

            function degeriFormatla(rawVal, blurTamamla = false, sadeceIkiRakam = false) {
                if (sadeceIkiRakam) {
                    const rakam = String(rawVal || "").replace(/\D/g, "").slice(0, 2);
                    if (!rakam) return "";
                    return String(Math.min(99, parseInt(rakam, 10)));
                }

                let val = String(rawVal || "").replace(/[^0-9.,]/g, "");
                if (!val) return "";

                const virgulIndex = val.lastIndexOf(",");
                if (virgulIndex !== -1) {
                    const tamKisim = val.slice(0, virgulIndex);
                    let kurusRakam = val.slice(virgulIndex + 1).replace(/\D/g, "").slice(0, 2);
                    let safRakam = tamKisim.replace(/\D/g, "");
                    if (safRakam.length > 1 && safRakam.startsWith("0")) {
                        safRakam = safRakam.replace(/^0+/, "") || "0";
                    }
                    const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                    if (blurTamamla) {
                        if (!safRakam && !kurusRakam) return "";
                        const tamNet = formatliTam || "0";
                        const kurusNet = kurusRakam.padEnd(2, "0");
                        return tamNet + "," + kurusNet;
                    }
                    return (safRakam || kurusRakam) ? ((formatliTam || "0") + "," + kurusRakam) : "0,";
                }

                const noktaParcalar = val.split(".");
                if (noktaParcalar.length === 2 && /^\d{1,2}$/.test(noktaParcalar[1]) && !val.endsWith(".")) {
                    const tamRakam = (noktaParcalar[0].replace(/\D/g, "").replace(/^0+/, "") || "0")
                        .replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                    const kurusNet = blurTamamla ? noktaParcalar[1].padEnd(2, "0") : noktaParcalar[1];
                    return tamRakam + "," + kurusNet;
                }

                let safRakam = val.replace(/\D/g, "");
                if (!safRakam) return "";
                if (safRakam.length > 1 && safRakam.startsWith("0")) {
                    safRakam = safRakam.replace(/^0+/, "") || "0";
                }
                const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                return blurTamamla ? (formatliTam + ",00") : formatliTam;
            }

            function formatlaKutuyu(input, blurTamamla = false, sadeceIkiRakam = false) {
                if (!input || input.dataset.sgFormatYaziyor === "1") return;
                const eskiDeger = input.value;
                const yeniDeger = degeriFormatla(eskiDeger, blurTamamla, sadeceIkiRakam);

                if (eskiDeger !== yeniDeger) {
                    input.dataset.sgFormatYaziyor = "1";
                    const eskiUzunluk = eskiDeger.length;
                    const imlec = typeof input.selectionStart === "number" ? input.selectionStart : yeniDeger.length;
                    nativeInputSet(input, yeniDeger);
                    try {
                        if (typeof input.setSelectionRange === "function") {
                            const yeniPos = Math.max(0, Math.min(imlec + (yeniDeger.length - eskiUzunluk), yeniDeger.length));
                            input.setSelectionRange(yeniPos, yeniPos);
                        }
                    } catch (_) {}
                    win.setTimeout(() => { delete input.dataset.sgFormatYaziyor; }, 0);
                }
                canliToplamGuncelle();
            }

            function kdvSinirlaBeforeInput(e) {
                const inp = e.target;
                if (!kdvKutusuMu(inp)) return;
                if (e.inputType && e.inputType.startsWith("delete")) return;
                const eklenen = (e.data || "").replace(/\D/g, "");
                const seciliUzunluk = Math.abs((inp.selectionEnd || 0) - (inp.selectionStart || 0));
                const mevcutRakam = String(inp.value || "").replace(/\D/g, "").length;
                if (mevcutRakam - seciliUzunluk + eklenen.length > 2) {
                    e.preventDefault();
                }
            }

            function kutulariHazirla() {
                const kutular = doc.querySelectorAll('div[data-testid="stTextInput"] input');
                kutular.forEach(input => {
                    const etiket = etiketMetni(input);
                    const kdvMi = etiket.includes("KDV");
                    const sayisalMi = input.placeholder === "0,00" || kdvMi || etiket.includes("Miktar") || etiket.includes("Alış Fiyat");
                    if (!sayisalMi) return;

                    input.setAttribute("inputmode", kdvMi ? "numeric" : "decimal");
                    input.style.textOverflow = "clip";
                    if (kdvMi) {
                        input.setAttribute("maxlength", "2");
                    } else {
                        input.removeAttribute("maxlength");
                    }
                });
                canliToplamGuncelle();
            }

            if (!win.__sgParaKurulu) {
                win.__sgParaKurulu = true;

                doc.addEventListener("beforeinput", kdvSinirlaBeforeInput, true);

                doc.addEventListener("input", function(e) {
                    if (!e || e.isTrusted === false) return;
                    const inp = e.target;
                    if (!inp || inp.tagName !== "INPUT") return;
                    const etiket = etiketMetni(inp);
                    const kdvMi = etiket.includes("KDV");
                    const sayisalMi = inp.placeholder === "0,00" || kdvMi || etiket.includes("Miktar") || etiket.includes("Alış Fiyat");
                    if (!sayisalMi) return;
                    formatlaKutuyu(inp, false, kdvMi);
                }, true);

                doc.addEventListener("change", function(e) {
                    const inp = e.target;
                    if (!inp || inp.tagName !== "INPUT") return;
                    const etiket = etiketMetni(inp);
                    const kdvMi = etiket.includes("KDV");
                    const olcu = olcuKutusuMu(inp);
                    const sayisalMi = inp.placeholder === "0,00" || kdvMi || etiket.includes("Miktar") || etiket.includes("Alış Fiyat");
                    if (!sayisalMi) return;
                    formatlaKutuyu(inp, !kdvMi && olcu, kdvMi);
                }, true);

                doc.addEventListener("blur", function(e) {
                    const inp = e.target;
                    if (!inp || inp.tagName !== "INPUT") return;
                    const etiket = etiketMetni(inp);
                    const kdvMi = etiket.includes("KDV");
                    const olcu = olcuKutusuMu(inp);
                    const sayisalMi = inp.placeholder === "0,00" || kdvMi || etiket.includes("Miktar") || etiket.includes("Alış Fiyat");
                    if (!sayisalMi) return;
                    formatlaKutuyu(inp, !kdvMi && olcu, kdvMi);
                }, true);
            }

            kutulariHazirla();
            win.requestAnimationFrame(canliToplamGuncelle);
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def giris_oneri_ve_sayisal_format_aktif_et(cariler, stoklar):
    cari_veri = [
        {"ad": str(c.get("unvan") or ""), "kod": str(c.get("cari_kodu") or "")}
        for c in cariler if c.get("unvan")
    ]
    stok_veri = [
        {"ad": str(s.get("stok_adi") or ""), "kod": str(s.get("stok_kodu") or ""),
         "birim": normalize_birim(s.get("birim"))}
        for s in stoklar if s.get("stok_adi")
    ]
    veri = json.dumps({"cari": cari_veri, "stok": stok_veri}, ensure_ascii=False).replace("<", "\\u003c")
    html = r"""
<script>
(function () {
  const win = window.parent;
  const doc = win.document;
  const veri = __VERI__;
  const sahip = '__sg_oneri_durum__';
  if (win[sahip]?.temizle) win[sahip].temizle();
    const kontrol = new AbortController();
    const durum = {veri, bagli:false, gozlemci:null, temizle: () => {
      kontrol.abort();
      durum.gozlemci?.disconnect();
      doc.getElementById('giris-oneri-aktif')?.remove();
    }};
    win[sahip] = durum;
  durum.veri = veri;

  if (!doc.getElementById('giris-oneri-stil')) {
    const stil = doc.createElement('style');
    stil.id = 'giris-oneri-stil';
    stil.textContent = `.giris-oneri-menu {position:fixed;z-index:99998;background:#2c3e50;border:1px solid #4a587f;border-radius:10px;box-shadow:0 12px 28px #0f172a50;max-height:240px;overflow-y:auto;padding:4px 0;box-sizing:border-box}
    .giris-oneri-satir {display:block;width:100%;padding:8px 12px;border:0;border-bottom:1px solid #ffffff18;background:transparent;color:#fff;text-align:left;cursor:pointer;font:12.5px sans-serif}
    .giris-oneri-satir:hover,.giris-oneri-satir:focus {background:#164e63;outline:2px solid #80d0dd}
    .giris-oneri-alt {display:block;color:#cbd5e1;font-size:11px;margin-top:2px}`;
    doc.head.appendChild(stil);
  }

  const wrap = el => el && el.closest && el.closest('div[data-testid="stTextInput"]');
  const etiket = el => {
    const w = wrap(el);
    if (!w) return '';
    const lbl = w.querySelector('label');
    return (lbl?.textContent || lbl?.innerText || '').trim();
  };

  function turBul(el) {
    if (!el || el.tagName !== 'INPUT') return null;
    if (el.dataset && (el.dataset.sgTur === 'cari' || el.dataset.sgTur === 'stok')) {
      return el.dataset.sgTur;
    }
    const t = etiket(el);
    let bul = null;
    if (t.includes('Tedarikçi') || t.includes('Cari')) bul = 'cari';
    else if (t.includes('Ürün Adı')) bul = 'stok';
    if (bul && el.dataset) el.dataset.sgTur = bul;
    return bul;
  }

  function kucuk(v) {return String(v || '').replace(/İ/g,'i').replace(/I/g,'ı').toLocaleLowerCase('tr-TR');}
  const kisaltmalar = {
    'a.ş': 'A.Ş.', 'a.ş.': 'A.Ş.', 'a.s': 'A.Ş.', 'a.s.': 'A.Ş.',
    'aş': 'A.Ş.', 'as': 'A.Ş.',
    'ltd': 'Ltd.', 'ltd.': 'Ltd.',
    'şti': 'Şti.', 'şti.': 'Şti.', 'sti': 'Şti.', 'sti.': 'Şti.',
    'koop': 'Koop.', 'koop.': 'Koop.',
    'san': 'San.', 'san.': 'San.',
    'tic': 'Tic.', 'tic.': 'Tic.'
  };
  function trBuyutKelime(kelime) {
    if (!kelime) return '';
    const k = kucuk(kelime);
    if (Object.prototype.hasOwnProperty.call(kisaltmalar, k)) return kisaltmalar[k];
    const ilk = k[0];
    let ilkBuyuk = ilk.toLocaleUpperCase('tr-TR');
    if (ilk === 'i') ilkBuyuk = 'İ';
    else if (ilk === 'ı') ilkBuyuk = 'I';
    return ilkBuyuk + k.slice(1);
  }
  function baslikHarfleriBuyutCanli(metin) {
    const sondaBosluk = /\s$/.test(metin) ? ' ' : '';
    const temiz = String(metin || '').replace(/\s+/g, ' ').trimStart();
    if (!temiz) return '';
    return temiz.trimEnd().split(' ').map(p => p.split('-').map(trBuyutKelime).join('-')).join(' ') + sondaBosluk;
  }

  function nativeDegerYaz(el, value, olayTetikle) {
    const proto = win.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    if (setter) setter.call(el, value);
    else el.value = value;
    if (el._valueTracker) el._valueTracker.setValue('');
    if (olayTetikle) {
      el.dispatchEvent(new win.Event('input', { bubbles: true }));
      el.dispatchEvent(new win.Event('change', { bubbles: true }));
    }
  }

  function kapat() { doc.getElementById('giris-oneri-aktif')?.remove(); }

  function oneriGoster(el) {
    kapat();
    const t = turBul(el);
    if (!t) return;
    const q = kucuk(el.value).trim();
    const kaynak = (durum.veri && durum.veri[t]) || [];
    const list = q
      ? kaynak.filter(x => kucuk(x.ad).includes(q) || kucuk(x.kod).includes(q)).slice(0, 8)
      : kaynak.slice(0, 6);
    if (!list.length) return;

    const r = el.getBoundingClientRect();
    if (!r.width && !r.height) return;

    const menu = doc.createElement('div');
    menu.id = 'giris-oneri-aktif';
    menu.className = 'giris-oneri-menu';
    const vw = doc.documentElement.clientWidth || win.innerWidth;
    const w = Math.min(Math.max(r.width, 240), vw - 16);
    menu.style.width = w + 'px';
    menu.style.left = Math.max(8, Math.min(r.left, vw - w - 8)) + 'px';
    menu.style.top = (r.bottom + 4) + 'px';

    for (const x of list) {
      const b = doc.createElement('button');
      b.type = 'button';
      b.className = 'giris-oneri-satir';
      const title = doc.createElement('strong');
      title.textContent = x.ad;
      const sub = doc.createElement('span');
      sub.className = 'giris-oneri-alt';
      sub.textContent = t === 'stok' ? [x.kod, x.birim].filter(Boolean).join(' • ') : (x.kod || 'Cari Kart');
      b.append(title, sub);
      b.addEventListener('pointerdown', e => e.preventDefault());
      b.addEventListener('click', () => {
        nativeDegerYaz(el, baslikHarfleriBuyutCanli(x.ad), true);
        if (t === 'stok' && x.birim) {
          const alan = Array.from(doc.querySelectorAll('[data-testid="stSelectbox"]'))
            .find(a => a.querySelector('label')?.textContent?.includes('Birim'));
          const kutu = alan?.querySelector('input');
          if (kutu && kutu.value !== x.birim) {
            kutu.focus();
            win.setTimeout(() => {
              const secenek = Array.from(doc.querySelectorAll('[role="option"]'))
                .find(o => o.textContent.trim() === x.birim);
              if (secenek) secenek.click();
            }, 50);
          }
        }
        kapat();
      });
      menu.appendChild(b);
    }
    doc.body.appendChild(menu);
  }

  function kutulariTaraVeBagla() {
    const inputs = doc.querySelectorAll('div[data-testid="stTextInput"] input');
    inputs.forEach(el => {
        turBul(el);
    });
  }

  if (!durum.bagli) {
    durum.bagli = true;

    doc.addEventListener('focusin', e => {
      const el = e.target;
      if (turBul(el)) {
        win.requestAnimationFrame(() => oneriGoster(el));
      }
    }, {capture: true, signal: kontrol.signal});

    doc.addEventListener('input', e => {
      const el = e.target;
      const t = turBul(el);
      if (!t || !e.isTrusted) return;
      if ((e.inputType || '').startsWith('delete') || e.inputType === 'historyUndo') {
        kapat();
        return;
      }
      const onceki = el.value;
      const yeni = baslikHarfleriBuyutCanli(onceki);
      if (yeni !== onceki) {
        const bas = typeof el.selectionStart === 'number' ? el.selectionStart : yeni.length;
        const son = typeof el.selectionEnd === 'number' ? el.selectionEnd : yeni.length;
        const fark = yeni.length - onceki.length;
        nativeDegerYaz(el, yeni, false);
        try {
          el.setSelectionRange(Math.max(0, bas + fark), Math.max(0, son + fark));
        } catch (_) {}
      }
      oneriGoster(el);
    }, {capture: true, signal: kontrol.signal});

    doc.addEventListener('focusout', e => {
      const el = e.target;
      if (turBul(el)) {
        const yeni = baslikHarfleriBuyutCanli(el.value);
        if (yeni && yeni !== el.value) nativeDegerYaz(el, yeni, true);
        win.setTimeout(() => {
          if (!doc.getElementById('giris-oneri-aktif')?.contains(doc.activeElement)) kapat();
        }, 160);
      }
    }, {capture: true, signal: kontrol.signal});

    doc.addEventListener('pointerdown', e => {
      const menu = doc.getElementById('giris-oneri-aktif');
      if (menu && !menu.contains(e.target) && !turBul(e.target)) kapat();
    }, {capture: true, signal: kontrol.signal});

    win.addEventListener('scroll', kapat, {capture: true, signal: kontrol.signal});

    if (doc.body && win.MutationObserver) {
      durum.gozlemci = new win.MutationObserver(() => kutulariTaraVeBagla());
      durum.gozlemci.observe(doc.body, { childList: true, subtree: true });
    }
  }

  kutulariTaraVeBagla();
  win.requestAnimationFrame(kutulariTaraVeBagla);
  win.setTimeout(kutulariTaraVeBagla, 250);
})();
</script>
""".replace('__VERI__', veri)
    components.html(html, height=0, width=0)


@st.dialog("Stok Giriş İşlem Sonucu")
def sg_kayit_sonuc_dialog():
    from html import escape
    sonuc = st.session_state.get("sg_kayit_sonucu")
    if not sonuc:
        return
    basarili = bool(sonuc.get("ok"))
    renk = "#0f766e" if basarili else "#b91c1c"
    arka = "#ecfdf5" if basarili else "#fef2f2"
    simge = "✓" if basarili else "!"
    baslik = escape(str(sonuc.get("baslik") or ("Kayıt Başarıyla Tamamlandı" if basarili else "Kayıt Tamamlanamadı")))
    mesaj = escape(str(sonuc.get("mesaj") or ""))
    belge = escape(str(sonuc.get("belge_no") or ""))
    st.markdown(
        f"""<div style="text-align:center;padding:12px 6px 16px;">
        <div style="display:grid;place-items:center;width:60px;height:60px;margin:0 auto 12px;
        border-radius:50%;background:{arka};color:{renk};font-size:34px;font-weight:800;">{simge}</div>
        <div style="font-size:19px;font-weight:800;color:{renk};">{baslik}</div>
        <div style="margin-top:10px;font-size:13px;color:#475569;overflow-wrap:anywhere;">{mesaj}</div>
        {f'<div style="margin-top:14px;padding:10px;border-radius:9px;background:#f1f5f9;color:#0f172a;font-size:13px;">Belge No: <b>{belge}</b></div>' if basarili and belge else ''}
        </div>""".replace("\n", ""),
        unsafe_allow_html=True,
    )
    if st.button("Tamam", type="primary", width="stretch", key="sg_sonuc_tamam"):
        st.session_state["sg_kayit_sonucu"] = None
        if basarili:
            st.session_state["sg_reset_pending"] = True
        st.rerun()


def sg_duzenleme_kalem_sec(idx):
    eski_idx = st.session_state.get("sg_duzenlenen_kalem_idx")
    kalemler = st.session_state.get("sg_kalemler", [])
    if eski_idx is not None and 0 <= eski_idx < len(kalemler):
        ad = str(st.session_state.get("sg_urun") or "").strip()
        miktar = metni_sayiya_cevir(st.session_state.get("sg_miktar"))
        fiyat = metni_sayiya_cevir(st.session_state.get("sg_fiyat"))
        if ad and miktar > 0:
            kalemler[eski_idx] = {
                **kalemler[eski_idx],
                "stok_adi": baslik_harfleri_buyut(ad),
                "birim": st.session_state.get("sg_birim", "m²"),
                "miktar": miktar,
                "birim_fiyat": fiyat,
                "tutar": round(miktar * fiyat, 2),
            }
    st.session_state["sg_duzenlenen_kalem_idx"] = idx
    st.session_state["sg_kalem_yukle_pending"] = True


def _sg_urun_birim_esitle():
    ad = tr_lower(str(st.session_state.get("sg_urun") or "").strip())
    if not ad:
        return
    for stok in st.session_state.get("_sg_stok_birim_listesi", []):
        if ad == tr_lower(stok.get("stok_adi") or "") or (
            stok.get("stok_kodu") and ad == tr_lower(stok["stok_kodu"])
        ):
            st.session_state["sg_birim"] = normalize_birim(stok.get("birim"))
            return


def stok_giris_sayfasi():
    init_db()
    mobil_css_yukle()
    state_baslat()
    cariler, stoklar, belgeler, ozet = verileri_ve_ozeti_getir()
    st.session_state["_sg_stok_birim_listesi"] = stoklar
    onizleme_id = st.session_state.get("sg_onizleme_belge_id")
    if onizleme_id is not None:
        secili_belge = next((x for x in belgeler if int(x.get("id")) == int(onizleme_id)), None)
        if secili_belge:
            _fatura_tam_ekran_onizleme_goster(secili_belge)
            return
        st.session_state["sg_onizleme_belge_id"] = None

    secili_id = st.session_state.get("sg_secili_id")
    duzenleme_aktif = bool(secili_id)

    if not duzenleme_aktif:
        mevcut_no = str(st.session_state.get("sg_belge_no") or "").strip()
        if not mevcut_no or belge_no_cakisma_kaynagi(mevcut_no) is not None:
            st.session_state["sg_belge_no"] = yeni_belge_no_uret()
            st.rerun()

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">📥 Stok Girişi / Alış Faturası &amp; Fiş</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Tedarikçi alımları ve stok giriş hareketleri</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{ozet['toplam_belge']}<br><span style="font-size:10px; font-weight:400;">Belge</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün Giriş</div><div class="sg-hero-val">₺ {format_tr(ozet['bugun_toplam'])}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Belge Adedi</div><div class="sg-hero-val">{ozet['toplam_belge']}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Genel Toplam</div><div class="sg-hero-val">₺ {format_tr(ozet['genel_toplam'])}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar">
<span style="font-weight:700; color:#0f172a;">🧾 Belge Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Belge No</span>
</div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        c_head, c_tog, c_cam = st.columns([1.25, 1.5, 0.28], gap="small")
        with c_head:
            st.markdown("#### ✏️ Düzenleme" if duzenleme_aktif else "#### Stok Girişi")
        with c_tog:
            faturali_giris = st.toggle(
                "Faturalı Giriş" if st.session_state.get("sg_faturali_ui", False) else "Faturasız Giriş",
                key="sg_faturali_ui",
            )
        with c_cam:
            if st.button("📷", key="sg_ai_btn", help="Fatura / Fiş Tara (AI)", width="content"):
                st.session_state["sg_ai_acik"] = not st.session_state["sg_ai_acik"]

        if st.session_state.get("sg_ai_acik"):
            if not _GENAI_OK:
                st.warning("AI belge tarama için `google-genai` paketi kurulu değil (`pip install -U google-genai`).")
            yuklenen_dosya = st.file_uploader(
                "Fatura veya fiş fotoğrafı seçin",
                type=["png", "jpg", "jpeg", "webp"],
                key="sg_ai_dosya",
            )
            if yuklenen_dosya is not None:
                if st.button("Belgeyi Oku ve Doldur", type="primary", width="stretch"):
                    with Image.open(yuklenen_dosya) as img:
                        ai_belge_analiz_et(img.copy(), cariler, stoklar)

        c1, c2 = st.columns(2, gap="small")
        with c1:
            belge_no = st.text_input("Fiş / Fatura No", key="sg_belge_no")
        with c2:
            islem_tarihi = st.date_input("İşlem Tarihi", key="sg_islem_tarihi", format="DD.MM.YYYY")

        col_mus, col_urn = st.columns(2, gap="small")
        with col_mus:
            cari_unvan = st.text_input("Tedarikçi / Cari", key="sg_cari", placeholder="")
        with col_urn:
            urun_adi = st.text_input("Ürün Adı", key="sg_urun", placeholder="", on_change=_sg_urun_birim_esitle)

        with st.expander("📐 Ölçü Gir (Opsiyonel - En × Boy × Adet)", expanded=False):
            m1, m2, m3 = st.columns(3, gap="small")
            with m1:
                en_str = st.text_input("En (cm)", placeholder="0,00", key="sg_en")
            with m2:
                boy_str = st.text_input("Boy (cm)", placeholder="0,00", key="sg_boy")
            with m3:
                adet_str = st.text_input("Adet", placeholder="0,00", key="sg_adet")
            en_val = metni_sayiya_cevir(en_str)
            boy_val = metni_sayiya_cevir(boy_str)
            adet_val = metni_sayiya_cevir(adet_str)
            hesaplanan_m2 = round((en_val / 100.0) * (boy_val / 100.0) * adet_val, 2)
            st.caption(f"Hesaplanan Alan: **{sayiyi_metne_cevir(hesaplanan_m2)} m²**")
            if st.button("Hesaplanan m² Değerini Miktara Aktar", width="stretch", key="sg_m2_aktar"):
                st.session_state["sg_m2_aktar_pending"] = sayiyi_metne_cevir(hesaplanan_m2)
                st.rerun()

        u1, u2, u3, u4 = st.columns([1.0, 0.95, 1.15, 1.0], gap="small")
        with u1:
            miktar_str = st.text_input("Miktar", placeholder="0,00", key="sg_miktar")
        with u2:
            birim = st.selectbox("Birim", options=BIRIM_SECENEKLERI, key="sg_birim")
        with u3:
            fiyat_str = st.text_input("Alış Fiyat(₺)", placeholder="0,00", key="sg_fiyat")
        with u4:
            kdv_str = st.text_input(
                "KDV (%)",
                placeholder="00",
                max_chars=2,
                disabled=not faturali_giris,
                key="sg_kdv",
                on_change=_kdv_iki_hane_sinirla,
            )

        duzen_idx = st.session_state.get("sg_duzenlenen_kalem_idx")
        if not duzenleme_aktif:
            kalem_buton_etiketi = "Kalemi Güncelle" if duzen_idx is not None else "Kalem Ekle"
            if st.button(kalem_buton_etiketi, type="primary", width="stretch", key="sg_kalem_ekle", disabled=duzenleme_aktif and duzen_idx is None):
                m_val = metni_sayiya_cevir(miktar_str)
                f_val = metni_sayiya_cevir(fiyat_str)
                if not urun_adi.strip():
                    st.warning("Önce ürün adı girin.")
                elif m_val <= 0:
                    st.warning("Miktar 0'dan büyük olmalıdır.")
                else:
                    eslesen_stok = next((s for s in stoklar if tr_lower(s.get("stok_adi") or "") == tr_lower(urun_adi.strip())), None)
                    kayit_birimi = normalize_birim(eslesen_stok.get("birim")) if eslesen_stok else birim
                    yeni_kalem = {
                        "stok_adi": baslik_harfleri_buyut(urun_adi),
                        "birim": kayit_birimi,
                        "miktar": m_val,
                        "birim_fiyat": f_val,
                        "tutar": round(m_val * f_val, 2),
                    }
                    if duzen_idx is not None and 0 <= duzen_idx < len(st.session_state["sg_kalemler"]):
                        st.session_state["sg_kalemler"][duzen_idx] = yeni_kalem
                        st.session_state["sg_duzenlenen_kalem_idx"] = None
                    else:
                        st.session_state["sg_kalemler"].append(yeni_kalem)
                    st.session_state["sg_kaydet_aktif"] = True
                    st.session_state["sg_kalem_reset_pending"] = True
                    st.rerun()

        kalemler = list(st.session_state.get("sg_kalemler", []))
        if len(kalemler) == 1:
            idx, k = 0, kalemler[0]
            g_miktar = metni_sayiya_cevir(miktar_str) if duzenleme_aktif else float(k.get("miktar") or 0.0)
            g_fiyat = metni_sayiya_cevir(fiyat_str) if duzenleme_aktif else float(k.get("birim_fiyat") or 0.0)
            g_tutar = round(g_miktar * g_fiyat, 2)
            ks1, ks2 = st.columns([6.5, 1], gap="small")
            with ks1:
                st.markdown(
                    f"""
                    <div class="kalem-satir">
                        <b>{idx + 1}. {baslik_harfleri_buyut(urun_adi) or k['stok_adi']}</b><br/>
                        {format_tr(g_miktar)} {birim} × {format_tr(g_fiyat)} ₺ = <b>{format_tr(g_tutar)} ₺</b>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            with ks2:
                st.markdown('<div class="kalem-sil-wrap">', unsafe_allow_html=True)
                if st.button("🗑️", key=f"sil_kalem_{idx}"):
                    st.session_state["sg_kalemler"].pop(idx)
                    st.session_state["sg_duzenlenen_kalem_idx"] = None
                    st.rerun()
                st.markdown('</div>', unsafe_allow_html=True)
        elif len(kalemler) > 1:
            aktif_form_idx = duzen_idx if duzen_idx is not None else 0
            for idx, k in enumerate(kalemler):
                aktif_kalem = duzen_idx == idx
                with st.container(border=True, key=f"sg_coklu_kalem_{idx}"):
                    rozet = '<span class="coklu-kalem-rozet">Düzenleniyor</span>' if aktif_kalem else ""
                    st.markdown(
                        f"""
                        <div class="coklu-kalem-baslik">{idx + 1}. {k['stok_adi']} {rozet}</div>
                        <div class="coklu-kalem-alt">
                            {format_tr(k['miktar'])} {k['birim']} × {format_tr(k['birim_fiyat'])} ₺ =
                            <span class="coklu-kalem-tutar">{format_tr(k['tutar'])} ₺</span>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                    if idx != aktif_form_idx:
                        ba1, ba2, ba3 = st.columns([1.2, 1.0, 1.2], gap="small")
                        with ba1:
                            st.button("Düzenle", key=f"coklu_duzenle_{idx}", width="stretch",
                                      on_click=sg_duzenleme_kalem_sec, args=(idx,))
                        with ba2:
                            if st.button("Sil", key=f"coklu_sil_{idx}", width="stretch"):
                                st.session_state["sg_kalemler"].pop(idx)
                                if duzen_idx == idx:
                                    st.session_state["sg_duzenlenen_kalem_idx"] = None
                                elif duzen_idx is not None and idx < duzen_idx:
                                    st.session_state["sg_duzenlenen_kalem_idx"] = duzen_idx - 1
                                st.rerun()
                        with ba3:
                            if duzen_idx is not None and st.button("İptal", key=f"coklu_iptal_{idx}", width="stretch"):
                                st.session_state["sg_duzenlenen_kalem_idx"] = None
                                st.session_state["sg_kalem_reset_pending"] = True
                                st.rerun()

        aktif_kalemler = list(kalemler)
        m_anlik = metni_sayiya_cevir(miktar_str)
        f_anlik = metni_sayiya_cevir(fiyat_str)

        if duzenleme_aktif and len(aktif_kalemler) == 1 and duzen_idx is None:
            if urun_adi.strip() and m_anlik > 0:
                aktif_kalemler = [
                    {
                        **aktif_kalemler[0],
                        "stok_adi": baslik_harfleri_buyut(urun_adi) or aktif_kalemler[0]["stok_adi"],
                        "birim": birim,
                        "miktar": m_anlik,
                        "birim_fiyat": f_anlik,
                        "tutar": round(m_anlik * f_anlik, 2),
                    }
                ]
        elif duzen_idx is not None and 0 <= duzen_idx < len(aktif_kalemler):
            aktif_kalemler[duzen_idx] = {
                **aktif_kalemler[duzen_idx],
                "stok_adi": baslik_harfleri_buyut(urun_adi) or aktif_kalemler[duzen_idx]["stok_adi"],
                "birim": birim,
                "miktar": m_anlik,
                "birim_fiyat": f_anlik,
                "tutar": round(m_anlik * f_anlik, 2),
            }
        elif not aktif_kalemler:
            if m_anlik > 0 or f_anlik > 0:
                aktif_kalemler.append(
                    {
                        "stok_adi": baslik_harfleri_buyut(urun_adi) or "Taslak Kalem",
                        "birim": birim,
                        "miktar": m_anlik,
                        "birim_fiyat": f_anlik,
                        "tutar": round(m_anlik * f_anlik, 2),
                    }
                )

        kdv_oran = min(99.0, metni_sayiya_cevir(kdv_str)) if faturali_giris else 0.0
        ara_toplam = sum(float(x["tutar"]) for x in aktif_kalemler)
        kdv_tutar = round(ara_toplam * (kdv_oran / 100.0), 2)
        genel_toplam = round(ara_toplam + kdv_tutar, 2)

        st.markdown(
            f"""
            <div class="genel-toplam-kart">
                <div class="genel-toplam-sol">
                    Ara Toplam: <b>{format_tr(ara_toplam)} ₺</b><br/>
                    KDV (%{format_tr(kdv_oran)}): <b>{format_tr(kdv_tutar)} ₺</b>
                </div>
                <div class="genel-toplam-sag">{format_tr(genel_toplam)} ₺</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        belge_turu = "Alış Faturası" if faturali_giris else "Faturasız Alış"
        b1, b2, b3 = st.columns(3, gap="small")
        with b1:
            if st.button("Kaydet", type="primary", disabled=duzenleme_aktif or (not st.session_state.get("sg_kaydet_aktif", False)), width="stretch", key="sg_kaydet"):
                st.session_state["sg_kaydet_aktif"] = False
                belge_no_temiz = str(belge_no or "").strip()
                ok, mesaj = belge_kaydet(belge_no_temiz, belge_turu, islem_tarihi, cari_unvan, kdv_oran, kalemler)
                kayit_id = None
                if ok:
                    with get_db_cursor() as cur:
                        cur.execute(q_sql("SELECT id FROM stok_giris_belgeleri WHERE belge_no = ? ORDER BY id DESC LIMIT 1"), (belge_no_temiz,))
                        row = cur.fetchone()
                        if row:
                            kayit_id = int(row["id"])
                st.session_state["sg_kayit_sonucu"] = {
                    "ok": ok, "mesaj": mesaj, "belge_no": belge_no_temiz if ok else "",
                    "belge_id": kayit_id,
                }
                st.rerun()
        with b2:
            if st.button("Düzenle", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, width="stretch", key="sg_duzenle"):
                if not urun_adi.strip() or (duzen_idx is not None and m_anlik <= 0):
                    st.error("Düzenlenen kalemin ürün adı ve sıfırdan büyük miktarı olmalıdır.")
                    st.stop()
                ok, mesaj = belge_guncelle(int(secili_id), belge_no, belge_turu, islem_tarihi, cari_unvan, kdv_oran, aktif_kalemler)
                st.session_state["sg_kayit_sonucu"] = {
                    "ok": ok, "mesaj": mesaj,
                    "baslik": "Belge Güncellendi" if ok else "İşlem Tamamlanamadı",
                }
                st.rerun()
        with b3:
            if st.button("Temizle", type="secondary", width="stretch", key="sg_temizle"):
                st.session_state["sg_reset_pending"] = True
                st.rerun()

    if belgeler:
        def _sg_liste_acik_tut():
            st.session_state["sg_liste_acik"] = True

        with st.expander(
            f"📋 Stok Giriş Listesi ({ozet['toplam_belge']} Kayıt)",
            expanded=bool(st.session_state.get("sg_liste_acik", False)),
        ):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="sg_liste_arama",
                    on_change=_sg_liste_acik_tut,
                )

            with col_menu:
                gorunum_secimi = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="sg_liste_gorunum",
                    on_change=_sg_liste_acik_tut,
                )

            filtre_q = tr_lower(arama_metni.strip())
            if filtre_q:
                gosterilen_belgeler = [
                    b for b in belgeler
                    if filtre_q in tr_lower(b.get("cari_unvan", ""))
                    or filtre_q in tr_lower(b.get("belge_no", ""))
                    or filtre_q in tr_lower(b.get("belge_turu", ""))
                    or filtre_q in tr_lower(_tarih_tr(b.get("islem_tarihi")))
                    or any(
                        filtre_q in tr_lower(k.get("stok_adi", ""))
                        for k in (b.get("kalemler") or [])
                    )
                ]
            else:
                gosterilen_belgeler = belgeler

            if not gosterilen_belgeler:
                st.markdown(
                    """<div class="sd-bos-durum" style="background:#f8fafc;border:1px dashed #cbd5e1;border-radius:14px;padding:1.5rem 1rem;text-align:center;color:#475569;margin-top:0.5rem;"><div style="font-size:1.4rem;margin-bottom:0.35rem;">📦</div><div style="font-weight:700;color:#1e293b;font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem;color:#64748b;margin-top:0.2rem;">Arama veya filtre kriterlerine uygun stok kaydı mevcut değil.</div></div>""",
                    unsafe_allow_html=True,
                )
            elif gorunum_secimi == "ÖzelTablo":
                ozet_tablo_satirlari = [
                    {
                        "Ünvan": str(b.get("cari_unvan") or "-"),
                        "Belge/Fiş": str(b.get("belge_no") or "-"),
                        "Tarih": _tarih_tr(b.get("islem_tarihi")),
                        "Tür": str(b.get("belge_turu") or "-"),
                        "Ara Toplam": format_tr(b.get("ara_toplam", 0.0)),
                        "KDV": format_tr(b.get("kdv_tutari", 0.0)),
                        "Genel Toplam": format_tr(b.get("genel_toplam", 0.0)),
                        "Durum": str(b.get("durum") or "-"),
                    }
                    for b in gosterilen_belgeler
                ]
                st.dataframe(
                    ozet_tablo_satirlari,
                    width="stretch",
                    hide_index=True,
                    key="sg_ozet_tablo_df",
                )
            else:
                liste_yuksekligi = 420 if len(gosterilen_belgeler) > 4 else "content"
                with st.container(height=liste_yuksekligi, border=False):
                    for b in gosterilen_belgeler:
                        b_id = int(b.get("id"))
                        aktif_kart = secili_id is not None and int(secili_id) == b_id
                        cari_ad = b.get("cari_unvan", "-")
                        belge_no = b.get("belge_no", "-")
                        belge_tur = b.get("belge_turu", "")
                        tarih_str = _tarih_tr(b.get("islem_tarihi"))
                        genel_top_b = b.get("genel_toplam", 0)

                        with st.container(border=True, key=f"sg_liste_kart_{b_id}"):
                            col_kart, col_ok = st.columns([4.8, 1.7], gap="small")
                            with col_kart:
                                st.markdown(
                                    f"""
                                    <div class="gecmis-kart" style="{'background:#f0fdfa; border-radius:8px;' if aktif_kart else ''}">
                                        <div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;">
                                            <b>{cari_ad}</b>
                                        </div>
                                        <div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">
                                            {belge_no} • {belge_tur}
                                        </div>
                                    </div>
                                    """,
                                    unsafe_allow_html=True,
                                )
                            with col_ok:
                                st.button(
                                    f"{format_tr(genel_top_b)} ₺ ›",
                                    key=f"giris_kart_guncelle_{b_id}",
                                    on_click=_fatura_onizleme_ac,
                                    args=(b_id,),
                                    help="Fatura önizlemesini tam ekran aç",
                                    width="content",
                                )

                                st.markdown(
                                    f'<div class="gecmis-tarih">{tarih_str}</div>',
                                    unsafe_allow_html=True,
                                )
                            eylem_sol, eylem_sag = st.columns([1, 1], gap="small")
                            with eylem_sol:
                                if st.button(
                                    "🗑 Sil",
                                    key=f"sg_liste_sil_{b_id}",
                                    help="Bu kaydı sil",
                                    width="content",
                                ):
                                    st.session_state["sg_liste_acik"] = True
                                    st.session_state["sg_sil_onay_liste_id"] = b_id
                                    st.rerun()
                            with eylem_sag:
                                st.button(
                                    "›  Düzenle",
                                    key=f"sg_liste_duzenle_{b_id}",
                                    help="Bu kaydı düzenle",
                                    width="content",
                                    on_click=giris_belgesini_guncellemeye_al,
                                    args=(b_id,),
                                )

                            if st.session_state.get("sg_sil_onay_liste_id") == b_id:
                                st.warning(f"**{belge_no}** belgesini silmek istediğinize emin misiniz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"conf_liste_sg_{b_id}", use_container_width=True):
                                        st.session_state["sg_liste_acik"] = True
                                        st.session_state["sg_sil_onay_liste_id"] = None
                                        ok, mesaj = belge_sil(b_id)
                                        if ok:
                                            if st.session_state.get("sg_secili_id") == b_id:
                                                st.session_state["sg_reset_pending"] = True
                                            st.toast(mesaj, icon="🗑️")
                                            st.rerun()
                                        else:
                                            st.error(mesaj)
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"canc_liste_sg_{b_id}", use_container_width=True):
                                        st.session_state["sg_liste_acik"] = True
                                        st.session_state["sg_sil_onay_liste_id"] = None
                                        st.rerun()

    if st.session_state.get("sg_kayit_sonucu") is not None:
        sg_kayit_sonuc_dialog()
    giris_canli_para_formati_aktif_et()
    giris_oneri_ve_sayisal_format_aktif_et(cariler, stoklar)


def fatura_giris_ekrani_bileseni(*args, **kwargs):
    return stok_giris_sayfasi()


def render(*args, **kwargs):
    return stok_giris_sayfasi()


def main(*args, **kwargs):
    return stok_giris_sayfasi()


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Girişi", layout="centered")
    stok_giris_sayfasi()
