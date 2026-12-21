import os
import re
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
import streamlit as st
from PIL import Image
from google import genai
from google.genai import types

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

try:
    from psycopg_pool import ConnectionPool
except ImportError:
    ConnectionPool = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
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
    return " ".join(tr_capitalize_word(parca) for parca in temiz.split(" "))


def get_database_url() -> str:
    url = ""
    try:
        url = st.secrets.get("DATABASE_URL", "")
    except Exception:
        url = ""
    if not url:
        url = os.environ.get("DATABASE_URL", "")
    return str(url or "").strip()


def is_postgres() -> bool:
    url = get_database_url()
    return bool(url and (url.startswith("postgres://") or url.startswith("postgresql://")))


def q_sql(sql: str) -> str:
    if is_postgres():
        return sql.replace("?", "%s")
    return sql


@st.cache_resource
def get_pg_pool():
    url = get_database_url()
    if ConnectionPool is not None and url:
        return ConnectionPool(
            url,
            min_size=1,
            max_size=5,
            kwargs={"row_factory": dict_row, "prepare_threshold": None},
        )
    return None


@contextmanager
def get_db_cursor(commit=False):
    if is_postgres():
        if psycopg is None:
            raise RuntimeError("psycopg paketi yüklü değil. requirements.txt içine psycopg[binary] ekleyin.")
        pool = get_pg_pool()
        if pool is not None:
            with pool.connection() as conn:
                with conn.cursor() as cur:
                    yield cur
                if commit:
                    conn.commit()
        else:
            conn = psycopg.connect(get_database_url(), row_factory=dict_row, prepare_threshold=None)
            try:
                with conn.cursor() as cur:
                    yield cur
                if commit:
                    conn.commit()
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
    try:
        num = float(val or 0.0)
    except (ValueError, TypeError):
        num = 0.0
    formatted = f"{num:,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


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
        if all(p.isdigit() for p in nokta_parcalar):
            return float("".join(nokta_parcalar))
    temiz = re.sub(r"[^\d]", "", ham)
    return float(temiz) if temiz else 0.0


def sayiyi_metne_cevir(sayi: float) -> str:
    if sayi is None or float(sayi) == 0.0:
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


@st.cache_data(ttl=300)
def yeni_belge_no_uret():
    yil = datetime.now().year
    prefix = f"ALS-{yil}-"
    with get_db_cursor() as cur:
        cur.execute(
            q_sql("SELECT belge_no FROM stok_giris_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1"),
            (f"{prefix}%",),
        )
        row = cur.fetchone()
    if row and row["belge_no"]:
        try:
            son_no = int(row["belge_no"].split("-")[-1])
            return f"{prefix}{son_no + 1:04d}"
        except ValueError:
            pass
    return f"{prefix}0001"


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

        cur.execute("SELECT * FROM stok_giris_belgeleri ORDER BY id DESC LIMIT 40")
        belgeler = [dict(r) for r in cur.fetchall()]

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
        /* Mobil tam ekran uyumu ve zoom engelleme */
        input, select, textarea {
            font-size: 16px !important;
        }
        div[data-testid="stVerticalBlock"] > div {
            gap: 0.42rem;
        }
        /* YATAY KAYDIRMA (OVERFLOW) KESİN ENGELLEYİCİ */
        div[data-testid="stHorizontalBlock"] {
            display: flex !important;
            flex-wrap: nowrap !important;
            width: 100% !important;
            max-width: 100% !important;
            gap: 0.32rem !important;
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
        /* Petrol & Zümrüt Yeşili Üst Özet Kartı */
        .alis-ozet-kart {
            background: linear-gradient(135deg, #134E56 0%, #0F8A72 100%);
            border-radius: 15px;
            padding: 13px 14px;
            color: #ffffff;
            margin-bottom: 8px;
            box-shadow: 0 4px 12px rgba(19, 78, 86, 0.2);
        }
        .alis-ozet-ust {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 10px;
        }
        .alis-ozet-baslik {
            font-size: 0.98rem;
            font-weight: 700;
            margin: 0;
            color: #ffffff;
            line-height: 1.25;
        }
        .alis-ozet-alt {
            font-size: 0.72rem;
            color: rgba(255, 255, 255, 0.85);
            margin-top: 2px;
        }
        .alis-rozet {
            background: rgba(255, 255, 255, 0.16);
            border: 1px solid rgba(255, 255, 255, 0.22);
            border-radius: 10px;
            padding: 4px 9px;
            text-align: center;
            min-width: 48px;
            font-size: 0.68rem;
            line-height: 1.2;
        }
        .alis-rozet b {
            display: block;
            font-size: 0.9rem;
        }
        .alis-metrik-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 6px;
        }
        .alis-metrik-kutu {
            background: rgba(255, 255, 255, 0.13);
            border-radius: 9px;
            padding: 7px 4px;
            text-align: center;
        }
        .alis-metrik-etiket {
            font-size: 0.65rem;
            color: rgba(255, 255, 255, 0.85);
            margin-bottom: 2px;
        }
        .alis-metrik-deger {
            font-size: 0.82rem;
            font-weight: 700;
            color: #ffffff;
        }
        /* Kompakt etiket ve kutu düzeni */
        div[data-testid="stTextInput"] label,
        div[data-testid="stDateInput"] label,
        div[data-testid="stSelectbox"] label {
            font-size: 0.72rem !important;
            font-weight: 600 !important;
            color: #334155 !important;
            margin-bottom: 2px !important;
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
        }
        div[data-testid="stTextInput"] input,
        div[data-testid="stDateInput"] input {
            padding: 0.36rem 0.42rem !important;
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
        .stButton > button {
            padding: 0.3rem 0.4rem !important;
            font-size: 0.76rem !important;
            font-weight: 700 !important;
            border-radius: 8px !important;
            white-space: nowrap !important;
        }
        /* Öne Çıkan Genel Toplam Kutusu */
        .genel-toplam-kart {
            background: #ecfdf5;
            border: 1.5px solid #0F8A72;
            border-radius: 11px;
            padding: 9px 12px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin: 5px 0;
        }
        .genel-toplam-sol {
            font-size: 0.72rem;
            color: #334155;
            line-height: 1.35;
        }
        .genel-toplam-sag {
            font-size: 1.1rem;
            font-weight: 800;
            color: #134E56;
        }
        .kalem-satir {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 8px;
            padding: 6px 9px;
            font-size: 0.76rem;
            color: #1e293b;
            margin-bottom: 4px;
        }
        .gecmis-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #0F8A72;
            border-radius: 9px;
            padding: 8px 10px;
            margin-bottom: 5px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def formu_temizle_icerik():
    st.session_state["sg_belge_no"] = yeni_belge_no_uret()
    st.session_state["sg_islem_tarihi"] = date.today()
    st.session_state["sg_cari"] = ""
    st.session_state["sg_urun"] = ""
    st.session_state["sg_birim"] = "m²"
    st.session_state["sg_miktar"] = "0,00"
    st.session_state["sg_fiyat"] = "0,00"
    st.session_state["sg_kdv"] = "20"
    st.session_state["sg_kalemler"] = []


def state_baslat():
    if st.session_state.pop("sg_reset_pending", False):
        formu_temizle_icerik()

    varsayilanlar = {
        "sg_belge_no": yeni_belge_no_uret(),
        "sg_islem_tarihi": date.today(),
        "sg_faturasiz": False,
        "sg_cari": "",
        "sg_urun": "",
        "sg_birim": "m²",
        "sg_miktar": "0,00",
        "sg_fiyat": "0,00",
        "sg_kdv": "20",
        "sg_en": "0,00",
        "sg_boy": "0,00",
        "sg_adet": "1",
        "sg_kalemler": [],
        "sg_ai_acik": False,
    }
    for k, v in varsayilanlar.items():
        if k not in st.session_state:
            st.session_state[k] = v


def ai_belge_analiz_et(img: Image.Image, cariler: list, stoklar: list):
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
            Sen bir ön muhasebe ve stok giriş asistanısın. Bu fatura veya fiş görselini analiz et.
            SADECE geçerli bir JSON objesi döndür, başka hiçbir açıklama yazma:

            {{
                "tarih": "GG.AA.YYYY formatında işlem tarihi (yoksa boş string)",
                "belge_no": "Fatura veya fiş numarası (yoksa boş string)",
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
            Not: Fiyat KDV hariç birim alış fiyatı olmalıdır. Ondalık sayılarda nokta kullan.
            """

            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[img, prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )

            sonuc = json.loads(response.text)

            if sonuc.get("tarih"):
                st.session_state["sg_islem_tarihi"] = tarih_metni_parse(sonuc["tarih"])
            if sonuc.get("belge_no"):
                st.session_state["sg_belge_no"] = str(sonuc["belge_no"]).strip()
            if sonuc.get("cari"):
                st.session_state["sg_cari"] = baslik_harfleri_buyut(sonuc["cari"])
            if sonuc.get("kdv") is not None:
                try:
                    kdv_val = str(int(float(sonuc["kdv"])))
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
    if not belge_no.strip():
        return False, "Belge numarası boş olamaz."
    if not cari_unvan.strip():
        return False, "Tedarikçi / Cari adı girmelisiniz."
    if not kalemler:
        return False, "En az bir ürün kalemi girmelisiniz."

    pg = is_postgres()
    try:
        with get_db_cursor(commit=True) as cur:
            cari_temiz = baslik_harfleri_buyut(cari_unvan)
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
                        "INSERT INTO cariler (cari_kodu, unvan, grup, bakiye) VALUES (%s, %s, 'Tedarikçi', 0.0) RETURNING id",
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
                        belge_no.strip(),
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
                        belge_no.strip(),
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
        return True, f"{belge_no} numaralı belge başarıyla kaydedildi."
    except Exception as e:
        return False, f"Kayıt hatası: {e}"


def stok_giris_sayfasi():
    init_db()
    mobil_css_yukle()
    state_baslat()
    cariler, stoklar, belgeler, ozet = verileri_ve_ozeti_getir()

    st.markdown(
        f"""
        <div class="alis-ozet-kart">
            <div class="alis-ozet-ust">
                <div>
                    <div class="alis-ozet-baslik">Alış Faturası & Stok Girişi</div>
                    <div class="alis-ozet-alt">Tedarikçi alımları ve stok giriş hareketleri</div>
                </div>
                <div class="alis-rozet">
                    Belge
                    <b>{ozet['toplam_belge']}</b>
                </div>
            </div>
            <div class="alis-metrik-grid">
                <div class="alis-metrik-kutu">
                    <div class="alis-metrik-etiket">Bugün Adet</div>
                    <div class="alis-metrik-deger">{ozet['bugun_adet']}</div>
                </div>
                <div class="alis-metrik-kutu">
                    <div class="alis-metrik-etiket">Bugün Tutar</div>
                    <div class="alis-metrik-deger">{format_tr(ozet['bugun_toplam'])} ₺</div>
                </div>
                <div class="alis-metrik-kutu">
                    <div class="alis-metrik-etiket">Toplam Alış</div>
                    <div class="alis-metrik-deger">{format_tr(ozet['genel_toplam'])} ₺</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    c_ai, c_fat = st.columns([1.2, 1])
    with c_ai:
        if st.button("📷 Fatura / Fiş Tara (AI)", use_container_width=True):
            st.session_state["sg_ai_acik"] = not st.session_state["sg_ai_acik"]
    with c_fat:
        faturasiz = st.checkbox("Faturasız Giriş", key="sg_faturasiz")

    if st.session_state.get("sg_ai_acik"):
        yuklenen_dosya = st.file_uploader(
            "Fatura veya fiş fotoğrafı seçin",
            type=["png", "jpg", "jpeg", "webp"],
            key="sg_ai_dosya",
        )
        if yuklenen_dosya is not None:
            img = Image.open(yuklenen_dosya)
            if st.button("Belgeyi Oku ve Doldur", type="primary", use_container_width=True):
                ai_belge_analiz_et(img, cariler, stoklar)

    c1, c2 = st.columns(2)
    with c1:
        belge_no = st.text_input("Belge No", key="sg_belge_no")
    with c2:
        islem_tarihi = st.date_input("İşlem Tarihi", key="sg_islem_tarihi", format="DD.MM.YYYY")

    cari_listesi = [c["unvan"] for c in cariler if c.get("unvan")]
    if cari_listesi:
        secilen_cari = st.selectbox(
            "Kayıtlı Tedarikçi Seç (veya aşağıya yeni yaz)",
            options=[""] + cari_listesi,
            index=0,
            key="sg_cari_sec",
        )
        if secilen_cari and st.session_state["sg_cari"] != secilen_cari:
            st.session_state["sg_cari"] = secilen_cari

    cari_unvan = st.text_input("Tedarikçi / Cari Adı", key="sg_cari", placeholder="Firma ünvanı yazın...")

    stok_listesi = [s["stok_adi"] for s in stoklar if s.get("stok_adi")]
    if stok_listesi:
        secilen_stok = st.selectbox(
            "Kayıtlı Ürün Seç (veya aşağıya yeni yaz)",
            options=[""] + stok_listesi,
            index=0,
            key="sg_stok_sec",
        )
        if secilen_stok and st.session_state["sg_urun"] != secilen_stok:
            st.session_state["sg_urun"] = secilen_stok
            bulunan = next((s for s in stoklar if s["stok_adi"] == secilen_stok), None)
            if bulunan:
                st.session_state["sg_birim"] = normalize_birim(bulunan.get("birim", "m²"))
                if float(bulunan.get("alis_fiyati") or 0) > 0:
                    st.session_state["sg_fiyat"] = sayiyi_metne_cevir(float(bulunan["alis_fiyati"]))

    urun_adi = st.text_input("Ürün / Malzeme Adı", key="sg_urun", placeholder="Örn: Spider Bej Plaka")

    u1, u2, u3, u4 = st.columns([1.05, 1.05, 1.15, 0.75])
    with u1:
        birim = st.selectbox("Birim", options=BIRIM_SECENEKLERI, key="sg_birim")
    with u2:
        miktar_str = st.text_input("Miktar", key="sg_miktar")
    with u3:
        fiyat_str = st.text_input("Birim Fiyat", key="sg_fiyat")
    with u4:
        kdv_str = st.text_input("KDV %", key="sg_kdv")

    if st.button("+ Listeye Kalem Ekle", use_container_width=True):
        m_val = metni_sayiya_cevir(miktar_str)
        f_val = metni_sayiya_cevir(fiyat_str)
        if not urun_adi.strip():
            st.warning("Önce ürün adı girin.")
        elif m_val <= 0:
            st.warning("Miktar 0'dan büyük olmalıdır.")
        else:
            st.session_state["sg_kalemler"].append(
                {
                    "stok_adi": baslik_harfleri_buyut(urun_adi),
                    "birim": birim,
                    "miktar": m_val,
                    "birim_fiyat": f_val,
                    "tutar": round(m_val * f_val, 2),
                }
            )
            st.session_state["sg_urun"] = ""
            st.session_state["sg_miktar"] = "0,00"
            st.session_state["sg_fiyat"] = "0,00"
            st.rerun()

    kalemler = list(st.session_state.get("sg_kalemler", []))
    if kalemler:
        for idx, k in enumerate(kalemler):
            ks1, ks2 = st.columns([4.2, 1])
            with ks1:
                st.markdown(
                    f"""
                    <div class="kalem-satir">
                        <b>{idx + 1}. {k['stok_adi']}</b><br/>
                        {format_tr(k['miktar'])} {k['birim']} × {format_tr(k['birim_fiyat'])} ₺ = <b>{format_tr(k['tutar'])} ₺</b>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with ks2:
                if st.button("Sil", key=f"sil_kalem_{idx}", use_container_width=True):
                    st.session_state["sg_kalemler"].pop(idx)
                    st.rerun()

    aktif_kalemler = list(kalemler)
    if not aktif_kalemler and urun_adi.strip():
        m_tek = metni_sayiya_cevir(miktar_str)
        f_tek = metni_sayiya_cevir(fiyat_str)
        if m_tek > 0:
            aktif_kalemler.append(
                {
                    "stok_adi": baslik_harfleri_buyut(urun_adi),
                    "birim": birim,
                    "miktar": m_tek,
                    "birim_fiyat": f_tek,
                    "tutar": round(m_tek * f_tek, 2),
                }
            )

    try:
        kdv_oran = float(str(kdv_str or "0").replace(",", "."))
    except ValueError:
        kdv_oran = 0.0

    ara_toplam = sum(float(x["tutar"]) for x in aktif_kalemler)
    kdv_tutar = round(ara_toplam * (kdv_oran / 100.0), 2)
    genel_toplam = round(ara_toplam + kdv_tutar, 2)

    st.markdown(
        f"""
        <div class="genel-toplam-kart">
            <div class="genel-toplam-sol">
                Ara Toplam: <b>{format_tr(ara_toplam)} ₺</b><br/>
                KDV (%{int(kdv_oran)}): <b>{format_tr(kdv_tutar)} ₺</b>
            </div>
            <div class="genel-toplam-sag">{format_tr(genel_toplam)} ₺</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    b1, b2 = st.columns([2.2, 1])
    with b1:
        if st.button("BELGEYİ KAYDET", type="primary", use_container_width=True):
            belge_turu = "Faturasız Alış" if faturasiz else "Alış Faturası"
            ok, mesaj = belge_kaydet(belge_no, belge_turu, islem_tarihi, cari_unvan, kdv_oran, aktif_kalemler)
            if ok:
                st.success(mesaj)
                st.session_state["sg_reset_pending"] = True
                st.rerun()
            else:
                st.error(mesaj)
    with b2:
        if st.button("Temizle", use_container_width=True):
            st.session_state["sg_reset_pending"] = True
            st.rerun()

    if belgeler:
        st.markdown("##### Son Alış Belgeleri")
        for b in belgeler[:10]:
            st.markdown(
                f"""
                <div class="gecmis-kart">
                    <div style="display:flex; justify-content:space-between; font-size:0.78rem;">
                        <b>{b.get('cari_unvan', '-')}</b>
                        <b style="color:#134E56;">{format_tr(b.get('genel_toplam', 0))} ₺</b>
                    </div>
                    <div style="display:flex; justify-content:space-between; font-size:0.7rem; color:#64748b; margin-top:2px;">
                        <span>{b.get('belge_no', '-')} • {b.get('belge_turu', '')}</span>
                        <span>{_tarih_tr(b.get('islem_tarihi'))}</span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )


# mobil_ana_ekran.py uyumluluk sarmalayıcıları
def fatura_giris_ekrani_bileseni(*args, **kwargs):
    return stok_giris_sayfasi()


def render(*args, **kwargs):
    return stok_giris_sayfasi()


def main(*args, **kwargs):
    return stok_giris_sayfasi()


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Girişi", layout="centered")
    stok_giris_sayfasi()
