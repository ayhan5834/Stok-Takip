import os
import re
import json
import sqlite3
from datetime import date, datetime
import streamlit as st
from PIL import Image
from google import genai
from google.genai import types

st.set_page_config(
    page_title="Stok Giriş ve AI Fatura Okuyucu",
    page_icon="📦",
    layout="centered",
    initial_sidebar_state="collapsed",
)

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


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_columns(cur, table_name, expected_cols):
    cur.execute(f"PRAGMA table_info({table_name})")
    existing = {row[1] for row in cur.fetchall()}
    for col_name, col_def in expected_cols.items():
        if col_name not in existing:
            cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


def init_db():
    conn = get_connection()
    cur = conn.cursor()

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
        "SELECT belge_no FROM stok_giris_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1",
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


def verileri_getir():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, cari_kodu, unvan, bakiye FROM cariler ORDER BY unvan ASC")
    cariler = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT id, stok_kodu, stok_adi, birim, miktar, alis_fiyati FROM stok_kartlari ORDER BY stok_adi ASC")
    stoklar = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT * FROM stok_giris_belgeleri ORDER BY id DESC LIMIT 50")
    belgeler = [dict(r) for r in cur.fetchall()]
    conn.close()
    return cariler, stoklar, belgeler


def css_yukle():
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1rem;
            padding-bottom: 5rem;
            max-width: 720px;
        }
        input, select, textarea {
            font-size: 16px !important;
        }
        .ust-baslik {
            background: linear-gradient(135deg, #134E56 0%, #0F8A72 100%);
            color: white;
            padding: 14px 18px;
            border-radius: 12px;
            margin-bottom: 14px;
            box-shadow: 0 4px 12px rgba(19, 78, 86, 0.2);
        }
        .ust-baslik h3 {
            margin: 0;
            font-size: 1.15rem;
            font-weight: 700;
            color: white;
        }
        .ust-baslik p {
            margin: 2px 0 0 0;
            font-size: 0.82rem;
            opacity: 0.9;
        }
        .toplam-kutu {
            background-color: #f0fdf4;
            border: 1.5px solid #0F8A72;
            border-radius: 10px;
            padding: 12px 15px;
            margin-top: 8px;
            margin-bottom: 12px;
        }
        .fatura-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #134E56;
            border-radius: 10px;
            padding: 10px 14px;
            margin-bottom: 8px;
            box-shadow: 0 1px 4px rgba(0,0,0,0.04);
        }
        div[data-testid="stHorizontalBlock"] button {
            font-size: 12px !important;
            padding: 0.35rem 0.5rem !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def state_baslat():
    varsayilanlar = {
        "belge_no_input": yeni_belge_no_uret(),
        "belge_turu_input": "Alış Faturası",
        "islem_tarihi_input": date.today(),
        "vade_tarihi_input": date.today(),
        "cari_input": "",
        "urun_input": "",
        "birim_input": "m²",
        "miktar_input": "1,00",
        "fiyat_input": "0,00",
        "kdv_input": 20,
        "kalemler": [],
    }
    for k, v in varsayilanlar.items():
        if k not in st.session_state:
            st.session_state[k] = v


def yapay_zeka_fatura_okuyucu(cariler: list, stoklar: list):
    cari_adlari = [c["unvan"] for c in cariler if c.get("unvan")]
    stok_adlari = [s["stok_adi"] for s in stoklar if s.get("stok_adi")]

    with st.expander("📸 Kamera / Fatura & Fiş AI Okuyucu", expanded=False):
        kaynak = st.radio(
            "Görüntü Kaynağı",
            ["Dosya / Telefon Kamerası", "Canlı Web Kamera"],
            horizontal=True,
            label_visibility="collapsed",
        )

        gorsel_dosya = None
        if kaynak == "Dosya / Telefon Kamerası":
            gorsel_dosya = st.file_uploader(
                "Fatura veya Fiş Fotoğrafı Çek / Seç",
                type=["jpg", "jpeg", "png", "webp"],
                key="ai_fatura_uploader",
            )
        else:
            gorsel_dosya = st.camera_input("Faturayı Kameraya Göster", key="ai_camera_input")

        if gorsel_dosya is not None:
            img = Image.open(gorsel_dosya)
            st.image(img, caption="Yüklenen Belge Önizlemesi", use_container_width=True)

            if st.button("Yapay Zeka ile Belgeyi Oku ve Doldur", type="primary", use_container_width=True):
                api_key = ""
                try:
                    api_key = st.secrets.get("GEMINI_API_KEY", "")
                except Exception:
                    api_key = os.environ.get("GEMINI_API_KEY", "")

                if not api_key:
                    st.error("GEMINI_API_KEY bulunamadı. Lütfen .streamlit/secrets.toml dosyasına ekleyin.")
                    return

                try:
                    with st.spinner("Yapay zeka fatura bilgilerini ayrıştırıyor..."):
                        client = genai.Client(api_key=api_key)

                        prompt = f"""
                        Sen bir ön muhasebe ve stok giriş asistanısın. Bu fatura veya fiş görselini analiz et.
                        SADECE geçerli bir JSON objesi döndür, başka hiçbir açıklama yazma:

                        {{
                            "tarih": "GG.AA.YYYY formatında fatura tarihi (yoksa boş string)",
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
                            st.session_state["islem_tarihi_input"] = tarih_metni_parse(sonuc["tarih"])
                            st.session_state["vade_tarihi_input"] = st.session_state["islem_tarihi_input"]

                        if sonuc.get("belge_no"):
                            st.session_state["belge_no_input"] = str(sonuc["belge_no"]).strip()

                        if sonuc.get("cari"):
                            st.session_state["cari_input"] = baslik_harfleri_buyut(sonuc["cari"])

                        if sonuc.get("kdv") is not None:
                            try:
                                kdv_val = int(float(sonuc["kdv"]))
                                if kdv_val in (0, 1, 10, 20):
                                    st.session_state["kdv_input"] = kdv_val
                            except (ValueError, TypeError):
                                pass

                        okunan_kalemler = sonuc.get("kalemler") or []
                        if len(okunan_kalemler) == 1:
                            k = okunan_kalemler[0]
                            st.session_state["urun_input"] = baslik_harfleri_buyut(k.get("urun", ""))
                            st.session_state["birim_input"] = normalize_birim(k.get("birim", "m²"))
                            st.session_state["miktar_input"] = sayiyi_metne_cevir(float(k.get("miktar") or 1.0))
                            st.session_state["fiyat_input"] = sayiyi_metne_cevir(float(k.get("fiyat") or 0.0))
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
                                st.session_state["kalemler"] = yeni_liste

                        st.success("Belge başarıyla okundu ve form alanlarına aktarıldı!")
                        st.rerun()

                except Exception as e:
                    st.error(f"Belge okuma sırasında hata oluştu: {e}")


def belge_kaydet(belge_no, belge_turu, islem_tarihi, vade_tarihi, cari_unvan, kdv_orani, kalemler):
    if not belge_no.strip():
        return False, "Belge numarası boş olamaz."
    if not cari_unvan.strip():
        return False, "Tedarikçi / Cari unvanı girmelisiniz."
    if not kalemler:
        return False, "En az bir stok kalemi eklemelisiniz."

    conn = get_connection()
    cur = conn.cursor()
    try:
        cari_temiz = baslik_harfleri_buyut(cari_unvan)
        cur.execute("SELECT id FROM cariler WHERE unvan = ?", (cari_temiz,))
        cari_row = cur.fetchone()
        if cari_row:
            cari_id = cari_row["id"]
        else:
            cur.execute("SELECT COUNT(*) as cnt FROM cariler")
            cnt = cur.fetchone()["cnt"] + 1
            cari_kodu = f"CR-{cnt:04d}"
            cur.execute(
                "INSERT INTO cariler (cari_kodu, unvan, grup, bakiye) VALUES (?, ?, 'Tedarikçi', 0.0)",
                (cari_kodu, cari_temiz),
            )
            cari_id = cur.lastrowid

        ara_toplam = sum(float(k["tutar"]) for k in kalemler)
        kdv_tutari = round(ara_toplam * (float(kdv_orani) / 100.0), 2)
        genel_toplam = round(ara_toplam + kdv_tutari, 2)

        cur.execute(
            """
            INSERT INTO stok_giris_belgeleri (
                belge_no, belge_turu, islem_tarihi, vade_tarihi,
                cari_id, cari_unvan, ara_toplam, kdv_orani,
                kdv_tutari, genel_toplam, durum, olusturma_zamani
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'STOK İŞLENDİ', ?)
            """,
            (
                belge_no.strip(),
                belge_turu,
                str(islem_tarihi),
                str(vade_tarihi),
                cari_id,
                cari_temiz,
                ara_toplam,
                float(kdv_orani),
                kdv_tutari,
                genel_toplam,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        belge_id = cur.lastrowid

        for k in kalemler:
            stok_ad = baslik_harfleri_buyut(k["stok_adi"])
            birim = normalize_birim(k["birim"])
            miktar = float(k["miktar"])
            fiyat = float(k["birim_fiyat"])
            tutar = float(k["tutar"])

            cur.execute("SELECT id, stok_kodu FROM stok_kartlari WHERE stok_adi = ?", (stok_ad,))
            stok_row = cur.fetchone()
            if stok_row:
                stok_id = stok_row["id"]
                stok_kodu = stok_row["stok_kodu"]
                cur.execute(
                    """
                    UPDATE stok_kartlari
                    SET miktar = COALESCE(miktar, 0) + ?,
                        alis_fiyati = ?
                    WHERE id = ?
                    """,
                    (miktar, fiyat, stok_id),
                )
            else:
                cur.execute("SELECT COUNT(*) as cnt FROM stok_kartlari")
                scnt = cur.fetchone()["cnt"] + 1
                stok_kodu = f"STK-{scnt:04d}"
                cur.execute(
                    """
                    INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, miktar, alis_fiyati, satis_fiyati)
                    VALUES (?, ?, ?, ?, ?, 0.0)
                    """,
                    (stok_kodu, stok_ad, birim, miktar, fiyat),
                )
                stok_id = cur.lastrowid

            cur.execute(
                """
                INSERT INTO stok_giris_kalemleri (
                    belge_id, stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (belge_id, stok_id, stok_kodu, stok_ad, birim, miktar, fiyat, tutar),
            )

        cur.execute(
            "UPDATE cariler SET bakiye = COALESCE(bakiye, 0) + ? WHERE id = ?",
            (genel_toplam, cari_id),
        )

        conn.commit()
        return True, f"Belge ({belge_no}) kaydedildi ve stoklar güncellendi."
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, "Bu belge numarası zaten kayıtlı!"
    except Exception as exc:
        conn.rollback()
        return False, f"Kayıt hatası: {exc}"
    finally:
        conn.close()


def formu_temizle():
    st.session_state["belge_no_input"] = yeni_belge_no_uret()
    st.session_state["islem_tarihi_input"] = date.today()
    st.session_state["vade_tarihi_input"] = date.today()
    st.session_state["cari_input"] = ""
    st.session_state["urun_input"] = ""
    st.session_state["birim_input"] = "m²"
    st.session_state["miktar_input"] = "1,00"
    st.session_state["fiyat_input"] = "0,00"
    st.session_state["kdv_input"] = 20
    st.session_state["kalemler"] = []


def main():
    init_db()
    css_yukle()
    state_baslat()
    cariler, stoklar, belgeler = verileri_getir()

    st.markdown(
        """
        <div class="ust-baslik">
            <h3>Stok Giriş ve Alış Faturası</h3>
            <p>AI Kamera / Belge Okuyucu Destekli</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    yapay_zeka_fatura_okuyucu(cariler, stoklar)

    c1, c2 = st.columns([2, 1])
    with c1:
        st.text_input("Fiş / Fatura No", key="belge_no_input")
    with c2:
        st.selectbox(
            "Belge Türü",
            ["Alış Faturası", "İrsaliye", "Perakende Fişi", "Depo Girişi"],
            key="belge_turu_input",
        )

    t1, t2 = st.columns(2)
    with t1:
        st.date_input("İşlem Tarihi", key="islem_tarihi_input", format="DD.MM.YYYY")
    with t2:
        st.date_input("Vade Tarihi", key="vade_tarihi_input", format="DD.MM.YYYY")

    cari_secenekleri = [""] + [c["unvan"] for c in cariler]
    secili_cari = st.selectbox(
        "Kayıtlı Tedarikçi Seç (Opsiyonel)",
        cari_secenekleri,
        index=0,
    )
    if secili_cari and secili_cari != st.session_state["cari_input"]:
        st.session_state["cari_input"] = secili_cari

    st.text_input("Tedarikçi / Cari Unvanı", key="cari_input", placeholder="Firma adı yazın veya AI ile okutun")

    st.divider()
    st.markdown("**Stok Kalemi Ekle**")

    stok_secenekleri = [""] + [s["stok_adi"] for s in stoklar]
    secili_stok = st.selectbox(
        "Kayıtlı Stok Kartı Seç (Opsiyonel)",
        stok_secenekleri,
        index=0,
    )
    if secili_stok and secili_stok != st.session_state["urun_input"]:
        st.session_state["urun_input"] = secili_stok
        for s in stoklar:
            if s["stok_adi"] == secili_stok:
                st.session_state["birim_input"] = normalize_birim(s.get("birim", "m²"))
                if s.get("alis_fiyati"):
                    st.session_state["fiyat_input"] = sayiyi_metne_cevir(s["alis_fiyati"])
                break

    st.text_input("Ürün Adı", key="urun_input", placeholder="Örn: Granit Plaka 60x120")

    k1, k2, k3 = st.columns(3)
    with k1:
        st.text_input("Miktar", key="miktar_input")
    with k2:
        st.selectbox("Birim", BIRIM_SECENEKLERI, key="birim_input")
    with k3:
        st.text_input("Alış Fiyatı (TL)", key="fiyat_input")

    if st.button("Listeye Kalem Ekle", use_container_width=True):
        urun_ad = baslik_harfleri_buyut(st.session_state["urun_input"])
        miktar_val = metni_sayiya_cevir(st.session_state["miktar_input"])
        fiyat_val = metni_sayiya_cevir(st.session_state["fiyat_input"])
        if not urun_ad:
            st.warning("Lütfen ürün adı girin.")
        elif miktar_val <= 0:
            st.warning("Miktar 0'dan büyük olmalıdır.")
        else:
            st.session_state["kalemler"].append(
                {
                    "stok_adi": urun_ad,
                    "birim": st.session_state["birim_input"],
                    "miktar": miktar_val,
                    "birim_fiyat": fiyat_val,
                    "tutar": round(miktar_val * fiyat_val, 2),
                }
            )
            st.session_state["urun_input"] = ""
            st.session_state["miktar_input"] = "1,00"
            st.session_state["fiyat_input"] = "0,00"
            st.rerun()

    if st.session_state["kalemler"]:
        st.markdown("**Belge Kalemleri**")
        for idx, item in enumerate(st.session_state["kalemler"]):
            col_info, col_del = st.columns([5, 1])
            with col_info:
                st.markdown(
                    f"**{idx + 1}. {item['stok_adi']}** — "
                    f"{format_tr(item['miktar'])} {item['birim']} × "
                    f"{format_tr(item['birim_fiyat'])} ₺ = **{format_tr(item['tutar'])} ₺**"
                )
            with col_del:
                if st.button("Sil", key=f"del_kalem_{idx}"):
                    st.session_state["kalemler"].pop(idx)
                    st.rerun()

    kdv_col1, kdv_col2 = st.columns([1, 2])
    with kdv_col1:
        st.selectbox("KDV (%)", [0, 1, 10, 20], key="kdv_input")

    ara_toplam = sum(float(k["tutar"]) for k in st.session_state["kalemler"])
    if ara_toplam == 0 and st.session_state["urun_input"].strip():
        m_tek = metni_sayiya_cevir(st.session_state["miktar_input"])
        f_tek = metni_sayiya_cevir(st.session_state["fiyat_input"])
        ara_toplam = round(m_tek * f_tek, 2)

    kdv_tutari = round(ara_toplam * (st.session_state["kdv_input"] / 100.0), 2)
    genel_toplam = round(ara_toplam + kdv_tutari, 2)

    with kdv_col2:
        st.markdown(
            f"""
            <div class="toplam-kutu">
                <div style="font-size:0.85rem; color:#334155;">Ara Toplam: <b>{format_tr(ara_toplam)} ₺</b> | KDV: <b>{format_tr(kdv_tutari)} ₺</b></div>
                <div style="font-size:1.1rem; color:#134E56; font-weight:700; margin-top:4px;">Genel Toplam: {format_tr(genel_toplam)} ₺</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    b1, b2 = st.columns(2)
    with b1:
        if st.button("Belgeyi Kaydet", type="primary", use_container_width=True):
            aktif_kalemler = list(st.session_state["kalemler"])
            if not aktif_kalemler and st.session_state["urun_input"].strip():
                m_tek = metni_sayiya_cevir(st.session_state["miktar_input"])
                f_tek = metni_sayiya_cevir(st.session_state["fiyat_input"])
                if m_tek > 0:
                    aktif_kalemler.append(
                        {
                            "stok_adi": baslik_harfleri_buyut(st.session_state["urun_input"]),
                            "birim": st.session_state["birim_input"],
                            "miktar": m_tek,
                            "birim_fiyat": f_tek,
                            "tutar": round(m_tek * f_tek, 2),
                        }
                    )

            basarili, mesaj = belge_kaydet(
                st.session_state["belge_no_input"],
                st.session_state["belge_turu_input"],
                st.session_state["islem_tarihi_input"],
                st.session_state["vade_tarihi_input"],
                st.session_state["cari_input"],
                st.session_state["kdv_input"],
                aktif_kalemler,
            )
            if basarili:
                st.success(mesaj)
                formu_temizle()
                st.rerun()
            else:
                st.error(mesaj)

    with b2:
        if st.button("Formu Temizle", use_container_width=True):
            formu_temizle()
            st.rerun()

    st.divider()
    with st.expander("Son Stok Giriş Belgeleri", expanded=False):
        arama = st.text_input("Belge No veya Cari Ara", key="belge_arama_input")
        filtreli = [
            b for b in belgeler
            if not arama.strip()
            or tr_lower(arama) in tr_lower(b.get("belge_no", ""))
            or tr_lower(arama) in tr_lower(b.get("cari_unvan", ""))
        ]
        if not filtreli:
            st.info("Kayıtlı stok giriş belgesi bulunamadı.")
        else:
            for b in filtreli[:15]:
                st.markdown(
                    f"""
                    <div class="fatura-kart">
                        <div style="display:flex; justify-content:space-between; font-weight:700; color:#134E56;">
                            <span>{b['belge_no']}</span>
                            <span>{format_tr(b['genel_toplam'])} ₺</span>
                        </div>
                        <div style="font-size:0.85rem; color:#334155; margin-top:3px;">{b['cari_unvan'] or '-'}</div>
                        <div style="font-size:0.78rem; color:#64748b; margin-top:2px;">
                            İşlem: {_tarih_tr(b['islem_tarihi'])} | Vade: {_tarih_tr(b['vade_tarihi'])}
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )


def fatura_giris_ekrani_bileseni():
    main()

if __name__ == "__main__":
    main()
