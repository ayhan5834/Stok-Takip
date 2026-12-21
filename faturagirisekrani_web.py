import os
import re
import json
import sqlite3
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
    """SQLite '?' yer tutucularını PostgreSQL/Supabase '%s' formatına dönüştürür."""
    if is_postgres():
        return sql.replace("?", "%s")
    return sql


def get_connection():
    if is_postgres():
        if psycopg is None:
            raise RuntimeError("psycopg paketi yüklü değil. requirements.txt içine psycopg[binary] ekleyin.")
        url = get_database_url()
        conn = psycopg.connect(url, row_factory=dict_row)
        return conn
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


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


def init_db():
    conn = get_connection()
    cur = conn.cursor()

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
                "bakiye": "REAL DEFAULT 0.0",
            },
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
        ensure_columns(
            cur,
            "stok_kartlari",
            {
                "stok_kodu": "TEXT",
                "birim": "TEXT DEFAULT 'm²'",
                "stok_turu": "TEXT DEFAULT 'Plaka'",
                "miktar": "REAL DEFAULT 0.0",
                "alis_fiyati": "REAL DEFAULT 0.0",
                "satis_fiyati": "REAL DEFAULT 0.0",
            },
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
        ensure_columns(
            cur,
            "stok_giris_belgeleri",
            {
                "belge_turu": "TEXT DEFAULT 'Alış Faturası'",
                "vade_tarihi": "TEXT",
                "cari_id": "INTEGER",
                "cari_unvan": "TEXT",
                "ara_toplam": "REAL DEFAULT 0.0",
                "kdv_orani": "REAL DEFAULT 0.0",
                "kdv_tutari": "REAL DEFAULT 0.0",
                "genel_toplam": "REAL DEFAULT 0.0",
                "durum": "TEXT DEFAULT 'STOK İŞLENDİ'",
                "olusturma_zamani": "TEXT",
            },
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
        ensure_columns(
            cur,
            "stok_giris_kalemleri",
            {
                "stok_id": "INTEGER",
                "stok_kodu": "TEXT",
                "birim": "TEXT DEFAULT 'm²'",
                "miktar": "REAL DEFAULT 0.0",
                "birim_fiyat": "REAL DEFAULT 0.0",
                "tutar": "REAL DEFAULT 0.0",
            },
        )

    conn.commit()
    conn.close()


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


def yeni_belge_no_uret():
    conn = get_connection()
    cur = conn.cursor()
    yil = datetime.now().year
    prefix = f"ALS-{yil}-"
    cur.execute(
        q_sql("SELECT belge_no FROM stok_giris_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1"),
        (f"{prefix}%",),
    )
    row = cur.fetchone()
    conn.close()
    if row and row["belge_no"]:
        try:
            son_no = int(row["belge_no"].split("-")[-1])
            return f"{prefix}{son_no + 1:04d}"
        except ValueError:
            pass
    return f"{prefix}0001"


def verileri_ve_ozeti_getir():
    conn = get_connection()
    cur = conn.cursor()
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
    conn.close()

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
            gap: 0.45rem;
        }
        /* Petrol & Zümrüt Yeşili Üst Özet Kartı */
        .alis-ozet-kart {
            background: linear-gradient(135deg, #134E56 0%, #0F8A72 100%);
            border-radius: 16px;
            padding: 14px 16px;
            color: #ffffff;
            margin-bottom: 10px;
            box-shadow: 0 4px 14px rgba(19, 78, 86, 0.22);
        }
        .alis-ozet-ust {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 12px;
        }
        .alis-ozet-baslik {
            font-size: 1.05rem;
            font-weight: 700;
            margin: 0;
            color: #ffffff;
            line-height: 1.25;
        }
        .alis-ozet-alt {
            font-size: 0.76rem;
            color: rgba(255, 255, 255, 0.85);
            margin-top: 2px;
        }
        .alis-rozet {
            background: rgba(255, 255, 255, 0.16);
            border: 1px solid rgba(255, 255, 255, 0.22);
            border-radius: 10px;
            padding: 5px 10px;
            text-align: center;
            min-width: 54px;
            font-size: 0.72rem;
            line-height: 1.2;
        }
        .alis-rozet b {
            display: block;
            font-size: 0.95rem;
        }
        .alis-metrik-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 8px;
        }
        .alis-metrik-kutu {
            background: rgba(255, 255, 255, 0.13);
            border-radius: 10px;
            padding: 8px 6px;
            text-align: center;
        }
        .alis-metrik-etiket {
            font-size: 0.68rem;
            color: rgba(255, 255, 255, 0.85);
            margin-bottom: 2px;
        }
        .alis-metrik-deger {
            font-size: 0.88rem;
            font-weight: 700;
            color: #ffffff;
        }
        /* Kompakt etiket ve kutu düzeni */
        div[data-testid="stTextInput"] label,
        div[data-testid="stDateInput"] label,
        div[data-testid="stSelectbox"] label {
            font-size: 0.78rem !important;
            font-weight: 600 !important;
            color: #334155 !important;
            margin-bottom: 2px !important;
            white-space: nowrap !important;
        }
        div[data-testid="stTextInput"] input,
        div[data-testid="stDateInput"] input {
            padding: 0.42rem 0.6rem !important;
            border-radius: 9px !important;
            border: 1px solid #cbd5e1 !important;
            background-color: #ffffff !important;
        }
        /* Öne Çıkan Genel Toplam Kutusu */
        .genel-toplam-kart {
            background: #ecfdf5;
            border: 1.5px solid #0F8A72;
            border-radius: 12px;
            padding: 10px 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin: 6px 0;
        }
        .genel-toplam-sol {
            font-size: 0.75rem;
            color: #334155;
            line-height: 1.35;
        }
        .genel-toplam-sag {
            font-size: 1.15rem;
            font-weight: 800;
            color: #134E56;
        }
        /* Liste ve geçmiş kartları */
        .kalem-satir {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 9px;
            padding: 7px 10px;
            font-size: 0.8rem;
            color: #1e293b;
            margin-bottom: 4px;
        }
        .gecmis-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #0F8A72;
            border-radius: 10px;
            padding: 9px 12px;
            margin-bottom: 6px;
        }
        /* Mobil yan yana kolonların alt alta düşmesini engelle */
        div[data-testid="stHorizontalBlock"] {
            flex-wrap: nowrap !important;
            gap: 0.4rem !important;
        }
        div[data-testid="stHorizontalBlock"] > div[data-testid="column"] {
            min-width: 0 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def state_baslat():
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
                model="gemini-3.5-flash-lite",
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

    conn = get_connection()
    cur = conn.cursor()
    pg = is_postgres()
    try:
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
                        INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, miktar, alis_fiyati, satis_fiyati)
                        VALUES (%s, %s, %s, %s, %s, 0.0)
                        RETURNING id
                        """,
                        (stok_kodu, stok_ad, birim, miktar, fiyat),
                    )
                    stok_id = cur.fetchone()["id"]
                else:
                    cur.execute(
                        """
                        INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, miktar, alis_fiyati, satis_fiyati)
                        VALUES (?, ?, ?, ?, ?, 0.0)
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

        conn.commit()
        return True, f"Belge ({belge_no}) Supabase veritabanına kaydedildi."
    except Exception as exc:
        conn.rollback()
        err_msg = str(exc)
        if "unique" in err_msg.lower() or "duplicate" in err_msg.lower():
            return False, "Bu belge numarası zaten kayıtlı!"
        return False, f"Kayıt hatası: {exc}"
    finally:
        conn.close()


def formu_temizle():
    st.session_state["sg_belge_no"] = yeni_belge_no_uret()
    st.session_state["sg_islem_tarihi"] = date.today()
    st.session_state["sg_cari"] = ""
    st.session_state["sg_urun"] = ""
    st.session_state["sg_birim"] = "m²"
    st.session_state["sg_miktar"] = "0,00"
    st.session_state["sg_fiyat"] = "0,00"
    st.session_state["sg_kdv"] = "20"
    st.session_state["sg_kalemler"] = []


def fatura_giris_ekrani_bileseni():
    init_db()
    mobil_css_yukle()
    state_baslat()
    cariler, stoklar, belgeler, ozet = verileri_ve_ozeti_getir()

    # 1. ÜST ÖZET KARTI
    st.markdown(
        f"""
        <div class="alis-ozet-kart">
            <div class="alis-ozet-ust">
                <div>
                    <div class="alis-ozet-baslik">📥 Stok Giriş / Alış Faturası &amp; Fiş</div>
                    <div class="alis-ozet-alt">Alış belgesi girişi, stok artışı ve tedarikçi hareketleri</div>
                </div>
                <div class="alis-rozet">
                    <b>{ozet['toplam_belge']}</b>
                    Belge
                </div>
            </div>
            <div class="alis-metrik-grid">
                <div class="alis-metrik-kutu">
                    <div class="alis-metrik-etiket">Bugün Alış</div>
                    <div class="alis-metrik-deger">₺ {format_tr(ozet['bugun_toplam'])}</div>
                </div>
                <div class="alis-metrik-kutu">
                    <div class="alis-metrik-etiket">Belge Adedi</div>
                    <div class="alis-metrik-deger">{ozet['bugun_adet']}</div>
                </div>
                <div class="alis-metrik-kutu">
                    <div class="alis-metrik-etiket">Genel Toplam</div>
                    <div class="alis-metrik-deger">₺ {format_tr(ozet['genel_toplam'])}</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 2. BELGE BİLGİLERİ ŞERİDİ + KOMPAKT KAMERA & OTOMATİK NO BUTONLARI
    s1, s2, s3 = st.columns([2.2, 1.3, 1.5])
    with s1:
        st.markdown(
            '<div style="padding-top:6px; font-size:0.85rem; font-weight:700; color:#1e293b;">📄 Belge Bilgileri</div>',
            unsafe_allow_html=True,
        )
    with s2:
        if st.button("📷 AI Tara", use_container_width=True, key="btn_ai_tara_toggle"):
            st.session_state["sg_ai_acik"] = not st.session_state["sg_ai_acik"]
            st.rerun()
    with s3:
        if st.button("✨ Yeni No", use_container_width=True, key="btn_oto_no"):
            st.session_state["sg_belge_no"] = yeni_belge_no_uret()
            st.rerun()

    # Sadece 📷 AI Tara butonuna basıldığında açılan kompakt tarama paneli
    if st.session_state.get("sg_ai_acik"):
        with st.container(border=True):
            gorsel = st.file_uploader(
                "Fatura / Fiş Fotoğrafı Çek veya Seç",
                type=["jpg", "jpeg", "png", "webp"],
                key="sg_ai_file",
            )
            if gorsel is not None:
                img = Image.open(gorsel)
                c_ok, c_kapat = st.columns([3, 1])
                with c_ok:
                    if st.button("✨ Belgeyi Oku ve Doldur", type="primary", use_container_width=True):
                        ai_belge_analiz_et(img, cariler, stoklar)
                with c_kapat:
                    if st.button("Kapat", use_container_width=True):
                        st.session_state["sg_ai_acik"] = False
                        st.rerun()

    # 3. BAŞLIK VE FATURASIZ ALIŞ ANAHTARI
    h_sol, h_sag = st.columns([1.3, 1.2])
    with h_sol:
        st.markdown(
            '<div style="font-size:1.25rem; font-weight:800; color:#0f172a; padding-top:2px;">Stok Girişi</div>',
            unsafe_allow_html=True,
        )
    with h_sag:
        faturasiz = st.toggle("Faturasız Alış", key="sg_faturasiz")

    # 4. BELGE / FİŞ NO VE İŞLEM TARİHİ (Vade tarihi yok)
    c_no, c_tar = st.columns([1.15, 1])
    with c_no:
        st.text_input("Belge / Fiş No", key="sg_belge_no")
    with c_tar:
        st.date_input("İşlem Tarihi", key="sg_islem_tarihi", format="DD.MM.YYYY")

    # 5. TEDARİKÇİ / CARİ VE ÜRÜN ADI
    c_cari, c_urun = st.columns(2)
    with c_cari:
        st.text_input("Tedarikçi / Cari", key="sg_cari", placeholder="Firma adı...")
    with c_urun:
        st.text_input("Ürün Adı", key="sg_urun", placeholder="Ürün adı...")

    # Kayıtlı Cari / Stok Hızlı Seçim
    with st.expander("🔍 Kayıtlı Cari veya Stok Kartından Seç", expanded=False):
        sel_c1, sel_c2 = st.columns(2)
        with sel_c1:
            sec_cari = st.selectbox("Kayıtlı Cari", [""] + [c["unvan"] for c in cariler], key="sg_sel_cari")
            if sec_cari and sec_cari != st.session_state["sg_cari"]:
                st.session_state["sg_cari"] = sec_cari
                st.rerun()
        with sel_c2:
            sec_stok = st.selectbox("Kayıtlı Stok", [""] + [s["stok_adi"] for s in stoklar], key="sg_sel_stok")
            if sec_stok and sec_stok != st.session_state["sg_urun"]:
                st.session_state["sg_urun"] = sec_stok
                for s in stoklar:
                    if s["stok_adi"] == sec_stok:
                        st.session_state["sg_birim"] = normalize_birim(s.get("birim", "m²"))
                        if s.get("alis_fiyati"):
                            st.session_state["sg_fiyat"] = sayiyi_metne_cevir(s["alis_fiyati"])
                        break
                st.rerun()

    # 6. ÖLÇÜ GİR (OPSİYONEL - EN x BOY x ADET)
    with st.expander("📐 Ölçü Gir (Opsiyonel - En × Boy × Adet)", expanded=False):
        o1, o2, o3, o4 = st.columns([1, 1, 0.9, 1])
        with o1:
            st.text_input("En (cm)", key="sg_en")
        with o2:
            st.text_input("Boy (cm)", key="sg_boy")
        with o3:
            st.text_input("Adet", key="sg_adet")
        with o4:
            st.markdown("<div style='height:22px'></div>", unsafe_allow_html=True)
            if st.button("Hesapla", use_container_width=True, key="btn_olcu_hesapla"):
                en_v = metni_sayiya_cevir(st.session_state["sg_en"])
                boy_v = metni_sayiya_cevir(st.session_state["sg_boy"])
                adet_v = metni_sayiya_cevir(st.session_state["sg_adet"]) or 1.0
                if en_v > 0 and boy_v > 0:
                    m2 = round((en_v / 100.0) * (boy_v / 100.0) * adet_v, 2)
                    st.session_state["sg_miktar"] = sayiyi_metne_cevir(m2)
                    st.session_state["sg_birim"] = "m²"
                    st.rerun()

    # 7. MİKTAR | BİRİM | ALIŞ FİYATI(₺) | KDV (%)
    m1, m2, m3, m4 = st.columns([1.05, 0.95, 1.15, 0.85])
    with m1:
        st.text_input("Miktar", key="sg_miktar")
    with m2:
        st.selectbox("Birim", BIRIM_SECENEKLERI, key="sg_birim")
    with m3:
        st.text_input("Alış Fiyatı(₺)", key="sg_fiyat")
    with m4:
        st.text_input("KDV (%)", key="sg_kdv")

    # Çoklu Kalem Ekleme Butonu
    if st.button("➕ Satırı Belge Kalemlerine Ekle", use_container_width=True, key="btn_satir_ekle"):
        u_ad = baslik_harfleri_buyut(st.session_state["sg_urun"])
        m_val = metni_sayiya_cevir(st.session_state["sg_miktar"])
        f_val = metni_sayiya_cevir(st.session_state["sg_fiyat"])
        if not u_ad:
            st.warning("Önce ürün adı girin.")
        elif m_val <= 0:
            st.warning("Miktar 0'dan büyük olmalıdır.")
        else:
            st.session_state["sg_kalemler"].append(
                {
                    "stok_adi": u_ad,
                    "birim": st.session_state["sg_birim"],
                    "miktar": m_val,
                    "birim_fiyat": f_val,
                    "tutar": round(m_val * f_val, 2),
                }
            )
            st.session_state["sg_urun"] = ""
            st.session_state["sg_miktar"] = "0,00"
            st.session_state["sg_fiyat"] = "0,00"
            st.rerun()

    # Eklenmiş Kalemler Varsa Listele
    if st.session_state["sg_kalemler"]:
        for idx, item in enumerate(st.session_state["sg_kalemler"]):
            kl_sol, kl_sag = st.columns([5, 1])
            with kl_sol:
                st.markdown(
                    f"""
                    <div class="kalem-satir">
                        <b>{idx + 1}. {item['stok_adi']}</b> · {format_tr(item['miktar'])} {item['birim']} × {format_tr(item['birim_fiyat'])} ₺ = <b>{format_tr(item['tutar'])} ₺</b>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with kl_sag:
                if st.button("🗑️", key=f"sg_sil_{idx}"):
                    st.session_state["sg_kalemler"].pop(idx)
                    st.rerun()

    # 8. TUTAR HESAPLAMA VE ÖNE ÇIKAN TOPLAM KUTUSU
    ara_toplam = sum(float(k["tutar"]) for k in st.session_state["sg_kalemler"])
    if ara_toplam == 0 and st.session_state["sg_urun"].strip():
        m_tek = metni_sayiya_cevir(st.session_state["sg_miktar"])
        f_tek = metni_sayiya_cevir(st.session_state["sg_fiyat"])
        ara_toplam = round(m_tek * f_tek, 2)

    kdv_oran = 0.0 if faturasiz else metni_sayiya_cevir(st.session_state["sg_kdv"])
    kdv_tutar = round(ara_toplam * (kdv_oran / 100.0), 2)
    genel_tutar = round(ara_toplam + kdv_tutar, 2)

    st.markdown(
        f"""
        <div class="genel-toplam-kart">
            <div class="genel-toplam-sol">
                Ara Toplam: <b>{format_tr(ara_toplam)} ₺</b><br/>
                KDV (%{int(kdv_oran)}): <b>{format_tr(kdv_tutar)} ₺</b>
            </div>
            <div class="genel-toplam-sag">
                {format_tr(genel_tutar)} ₺
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 9. KAYDET VE TEMİZLE BUTONLARI
    btn_kaydet, btn_temizle = st.columns([2, 1])
    with btn_kaydet:
        if st.button("💾 Stok Girişini Kaydet", type="primary", use_container_width=True, key="btn_sg_kaydet"):
            aktif_kalemler = list(st.session_state["sg_kalemler"])
            if not aktif_kalemler and st.session_state["sg_urun"].strip():
                m_tek = metni_sayiya_cevir(st.session_state["sg_miktar"])
                f_tek = metni_sayiya_cevir(st.session_state["sg_fiyat"])
                if m_tek > 0:
                    aktif_kalemler.append(
                        {
                            "stok_adi": baslik_harfleri_buyut(st.session_state["sg_urun"]),
                            "birim": st.session_state["sg_birim"],
                            "miktar": m_tek,
                            "birim_fiyat": f_tek,
                            "tutar": round(m_tek * f_tek, 2),
                        }
                    )

            belge_turu = "Faturasız Alış" if faturasiz else "Alış Faturası"
            ok, msg = belge_kaydet(
                st.session_state["sg_belge_no"],
                belge_turu,
                st.session_state["sg_islem_tarihi"],
                st.session_state["sg_cari"],
                kdv_oran,
                aktif_kalemler,
            )
            if ok:
                st.success(msg)
                formu_temizle()
                st.rerun()
            else:
                st.error(msg)

    with btn_temizle:
        if st.button("🧹 Temizle", use_container_width=True, key="btn_sg_temizle"):
            formu_temizle()
            st.rerun()

    # 10. AÇILIR/KAPANIR GEÇMİŞ ALIŞ BELGELERİ LİSTESİ
    with st.expander("📋 Kayıtlı Stok Giriş Belgeleri", expanded=False):
        arama = st.text_input("Belge No veya Tedarikçi Ara", key="sg_gecmis_arama")
        filtreli = [
            b for b in belgeler
            if not arama.strip()
            or tr_lower(arama) in tr_lower(b.get("belge_no", ""))
            or tr_lower(arama) in tr_lower(b.get("cari_unvan", ""))
        ]
        if not filtreli:
            st.info("Kayıtlı alış belgesi bulunamadı.")
        else:
            for b in filtreli[:15]:
                st.markdown(
                    f"""
                    <div class="gecmis-kart">
                        <div style="display:flex; justify-content:space-between; font-weight:700; font-size:0.85rem; color:#134E56;">
                            <span>{b['belge_no']}</span>
                            <span>{format_tr(b['genel_toplam'])} ₺</span>
                        </div>
                        <div style="font-size:0.8rem; color:#334155; margin-top:2px;">{b['cari_unvan'] or '-'}</div>
                        <div style="font-size:0.72rem; color:#64748b; margin-top:2px;">
                            Tarih: {_tarih_tr(b['islem_tarihi'])} · {b.get('belge_turu', 'Alış Faturası')}
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )


def main():
    fatura_giris_ekrani_bileseni()


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Giriş", page_icon="📥", layout="centered")
    main()
