import os
import re
import sqlite3
from datetime import datetime
import streamlit as st
import streamlit.components.v1 as components

DB_NAME = "muhasebe.db"
STOK_WEB_DB_PATH = "stok_takip.db"
MUHASEBE_STOK_DB_PATH = "muhasebe_stok.db"


def get_connection():
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS cariler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cari_kodu TEXT UNIQUE,
            grubu TEXT DEFAULT 'GENEL',
            ticari_unvan TEXT NOT NULL,
            yetkili_kisi TEXT,
            vergi_dairesi TEXT,
            vergi_no TEXT,
            telefon TEXT,
            eposta TEXT,
            il TEXT,
            ilce TEXT,
            mahalle TEXT,
            cadde TEXT,
            sokak TEXT,
            kapi_no TEXT,
            bakiye REAL DEFAULT 0.0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS odemeler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            makbuz_no TEXT UNIQUE,
            tarih TEXT NOT NULL,
            cari_id INTEGER,
            cari_unvan TEXT NOT NULL,
            odeme_yontemi TEXT NOT NULL,
            tutar REAL NOT NULL,
            aciklama TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS kasa_hareketleri (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarih TEXT NOT NULL,
            islem_turu TEXT NOT NULL,
            kanal TEXT NOT NULL,
            cari_unvan TEXT,
            referans_no TEXT,
            tutar REAL NOT NULL,
            aciklama TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()


def _tablodan_carileri_cek(db_dosyasi, tablo_adi):
    if not db_dosyasi or not os.path.exists(db_dosyasi):
        return []
    conn = sqlite3.connect(db_dosyasi, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    tablo = cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (tablo_adi,),
    ).fetchone()
    if not tablo:
        conn.close()
        return []

    sutunlar = {row[1] for row in cur.execute(f"PRAGMA table_info({tablo_adi})").fetchall()}
    unvan_col = next(
        (c for c in ["unvan", "ticari_unvan", "musteri_adi", "cari_adi", "ad"] if c in sutunlar),
        None,
    )
    if not unvan_col:
        conn.close()
        return []

    yetkili_col = next(
        (c for c in ["yetkili", "yetkili_kisi", "yetkili_adi", "ilgili_kisi", "sorumlu"] if c in sutunlar),
        None,
    )
    kod_col = "cari_kodu" if "cari_kodu" in sutunlar else None
    bakiye_col = "bakiye" if "bakiye" in sutunlar else None

    sec_parcalari = [
        "id",
        f"COALESCE({kod_col}, '') AS cari_kodu" if kod_col else "'' AS cari_kodu",
        f"COALESCE({unvan_col}, '') AS unvan",
        f"COALESCE({yetkili_col}, '') AS yetkili" if yetkili_col else "'' AS yetkili",
        f"COALESCE({bakiye_col}, 0.0) AS bakiye" if bakiye_col else "0.0 AS bakiye",
    ]
    cur.execute(
        f"""
        SELECT {", ".join(sec_parcalari)}
        FROM {tablo_adi}
        WHERE {unvan_col} IS NOT NULL AND TRIM({unvan_col}) != ''
        ORDER BY {unvan_col} ASC
        """
    )
    kayitlar = []
    for r in cur.fetchall():
        unvan_temiz = str(r["unvan"] or "").strip()
        yetkili_temiz = str(r["yetkili"] or "").strip()
        hedef_isim = yetkili_temiz if yetkili_temiz else unvan_temiz
        kayitlar.append(
            {
                "id": r["id"],
                "cari_kodu": str(r["cari_kodu"] or "").strip(),
                "unvan": unvan_temiz,
                "yetkili": yetkili_temiz,
                "hedef_isim": hedef_isim,
                "bakiye": float(r["bakiye"] or 0.0),
            }
        )
    conn.close()
    return kayitlar


def get_musteri_carileri_web():
    aday_kaynaklar = [
        (STOK_WEB_DB_PATH, "mustericarileri_web"),
        (MUHASEBE_STOK_DB_PATH, "mustericarileri_web"),
        (DB_NAME, "mustericarileri_web"),
        (STOK_WEB_DB_PATH, "musteri_carileri"),
        (STOK_WEB_DB_PATH, "cariler"),
        (DB_NAME, "cariler"),
    ]
    for db_dosyasi, tablo_adi in aday_kaynaklar:
        kayitlar = _tablodan_carileri_cek(db_dosyasi, tablo_adi)
        if kayitlar:
            return kayitlar
    return []


def _cari_bakiyesini_guncelle(cari_id, cari_unvan, tutar_val, isaret=1.0):
    if cari_id is None and not cari_unvan:
        return
    degisim = isaret * float(tutar_val or 0.0)
    aday_kaynaklar = [
        (STOK_WEB_DB_PATH, "mustericarileri_web"),
        (MUHASEBE_STOK_DB_PATH, "mustericarileri_web"),
        (DB_NAME, "mustericarileri_web"),
        (STOK_WEB_DB_PATH, "musteri_carileri"),
        (STOK_WEB_DB_PATH, "cariler"),
        (DB_NAME, "cariler"),
    ]
    for db_dosyasi, tablo_adi in aday_kaynaklar:
        if not db_dosyasi or not os.path.exists(db_dosyasi):
            continue
        conn = sqlite3.connect(db_dosyasi, check_same_thread=False)
        cur = conn.cursor()
        tablo = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (tablo_adi,),
        ).fetchone()
        if tablo:
            sutunlar = {row[1] for row in cur.execute(f"PRAGMA table_info({tablo_adi})").fetchall()}
            if "bakiye" in sutunlar:
                unvan_col = next(
                    (c for c in ["unvan", "ticari_unvan", "musteri_adi", "cari_adi", "ad"] if c in sutunlar),
                    None,
                )
                if cari_id is not None and unvan_col:
                    cur.execute(
                        f"UPDATE {tablo_adi} SET bakiye = COALESCE(bakiye, 0.0) + ? WHERE id = ? OR {unvan_col} = ?",
                        (degisim, cari_id, cari_unvan),
                    )
                elif cari_id is not None:
                    cur.execute(
                        f"UPDATE {tablo_adi} SET bakiye = COALESCE(bakiye, 0.0) + ? WHERE id = ?",
                        (degisim, cari_id),
                    )
                elif unvan_col and cari_unvan:
                    cur.execute(
                        f"UPDATE {tablo_adi} SET bakiye = COALESCE(bakiye, 0.0) + ? WHERE {unvan_col} = ?",
                        (degisim, cari_unvan),
                    )
                conn.commit()
        conn.close()


def format_tl(val):
    try:
        v = float(val or 0)
    except Exception:
        v = 0.0
    s = f"{v:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def parse_tl(text):
    if not text or not str(text).strip():
        return 0.0
    deger = str(text).strip()
    eslesme = re.match(r"^([\d.]+)[.,](\d{1,2})$", deger)
    if eslesme:
        tam_kisim = eslesme.group(1).replace(".", "")
        kurus_kisim = eslesme.group(2)
        return float(f"{tam_kisim}.{kurus_kisim}")
    temiz = re.sub(r"[^\d]", "", deger)
    return float(temiz) if temiz else 0.0


def sonraki_makbuz_no():
    yil = datetime.now().year
    prefix = f"ODM-{yil}-"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT makbuz_no FROM odemeler WHERE makbuz_no LIKE ?", (f"{prefix}%",))
    rows = cur.fetchall()
    conn.close()
    max_num = 0
    for r in rows:
        mno = r["makbuz_no"] or ""
        m = re.search(r"(\d+)$", mno)
        if m:
            n = int(m.group(1))
            if n > max_num:
                max_num = n
    return f"{prefix}{max_num + 1:04d}"


def kanal_eslestir(yontem):
    y = (yontem or "").lower()
    if "nakit" in y:
        return "Nakit Kasa"
    if "havale" in y or "eft" in y or "banka" in y:
        return "Banka / Havale"
    if "kredi" in y or "pos" in y or "kart" in y:
        return "POS / Kredi Kartı"
    return "Çek / Senet"


def odeme_kaydet(makbuz_no, tarih, cari_id, cari_unvan, odeme_yontemi, tutar, aciklama):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO odemeler (makbuz_no, tarih, cari_id, cari_unvan, odeme_yontemi, tutar, aciklama)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (makbuz_no, tarih, cari_id, cari_unvan, odeme_yontemi, tutar, aciklama))

    kanal = kanal_eslestir(odeme_yontemi)
    cur.execute("""
        INSERT INTO kasa_hareketleri (tarih, islem_turu, kanal, cari_unvan, referans_no, tutar, aciklama)
        VALUES (?, 'ÇIKIŞ', ?, ?, ?, ?, ?)
    """, (tarih, kanal, cari_unvan, makbuz_no, tutar, aciklama or f"Ödeme - {makbuz_no}"))

    conn.commit()
    conn.close()
    _cari_bakiyesini_guncelle(cari_id, cari_unvan, tutar, isaret=1.0)


def odeme_sil(odeme_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM odemeler WHERE id = ?", (odeme_id,))
    row = cur.fetchone()
    if row:
        _cari_bakiyesini_guncelle(row["cari_id"], row["cari_unvan"], row["tutar"], isaret=-1.0)
        if row["makbuz_no"]:
            cur.execute("DELETE FROM kasa_hareketleri WHERE referans_no = ? AND islem_turu = 'ÇIKIŞ'", (row["makbuz_no"],))
        cur.execute("DELETE FROM odemeler WHERE id = ?", (odeme_id,))
    conn.commit()
    conn.close()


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

            const kurusMatch = val.match(/([.,])(\d{0,2})$/);
            if (kurusMatch) {
                const ayrac = kurusMatch[1];
                const rakamlar = kurusMatch[2];
                const oncesi = val.slice(0, val.length - kurusMatch[0].length);
                if (ayrac === ',' || rakamlar.length < 3) {
                    tamKisim = oncesi;
                    kurusKismi = ',' + rakamlar;
                }
            }

            let safRakam = tamKisim.replace(/\D/g, '');
            if (safRakam.length > 1 && safRakam.startsWith('0')) {
                safRakam = safRakam.replace(/^0+/, '') || '0';
            }
            const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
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


def inject_odeme_css():
    st.markdown("""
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
.odm-title {
    font-size: 1.38rem;
    font-weight: 800;
    color: #162129;
    margin: 4px 0 12px 0;
}
.odm-hero {
    background: linear-gradient(135deg, #1b5263 0%, #24677b 100%);
    border-radius: 14px;
    padding: 14px 12px;
    color: #ffffff;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    box-shadow: 0 4px 14px rgba(27,82,99,0.18);
    margin-bottom: 14px;
}
.odm-hero-col {
    flex: 1;
    min-width: 0;
    text-align: center;
}
.odm-hero-lbl {
    font-size: 0.72rem;
    color: #cce4eb;
    margin-bottom: 3px;
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.odm-hero-val {
    font-size: 0.98rem;
    font-weight: 800;
    color: #ffffff;
    letter-spacing: -0.2px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.odm-sec-head {
    font-size: 1.05rem;
    font-weight: 800;
    color: #162129;
    margin: 14px 0 8px 0;
}
.odm-card {
    background: #ffffff;
    border: 1px solid #e1e8ed;
    border-radius: 14px;
    padding: 12px 13px;
    box-shadow: 0 2px 6px rgba(15,23,42,0.04);
    margin-bottom: 10px;
    min-width: 0;
}
.odm-badge {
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
.odm-badge-havale { background: #0284c7; }
.odm-badge-nakit { background: #16a34a; }
.odm-badge-kart { background: #7c3aed; }
.odm-badge-cek { background: #d97706; }
.odm-name {
    font-size: 0.96rem;
    font-weight: 800;
    color: #162129;
    line-height: 1.25;
    word-break: break-word;
}
.odm-sub {
    font-size: 0.78rem;
    color: #5b6b79;
    margin: 2px 0 8px 0;
    word-break: break-word;
}
.odm-amt-pill {
    display: inline-block;
    background: #fee2e2;
    color: #b91c1c;
    font-size: 0.80rem;
    font-weight: 800;
    padding: 4px 10px;
    border-radius: 8px;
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
    background-color: #1b5263 !important;
    color: #ffffff !important;
    border: none !important;
    border-radius: 10px !important;
    font-weight: 700 !important;
    padding: 0.62rem 1rem !important;
    width: 100% !important;
}
div[data-testid="stButton"] > button[kind="primary"]:hover,
div[data-testid="stButton"] > button[data-testid="stBaseButton-primary"]:hover {
    background-color: #143f4d !important;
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
    .odm-title { font-size: 1.15rem !important; }
    .odm-hero { padding: 10px 8px !important; border-radius: 12px !important; gap: 4px !important; }
    .odm-hero-lbl { font-size: 0.62rem !important; }
    .odm-hero-val { font-size: 0.78rem !important; }
    .odm-card { padding: 9px 10px !important; border-radius: 11px !important; }
    .odm-name { font-size: 0.82rem !important; }
    .odm-sub { font-size: 0.68rem !important; }
    .odm-amt-pill { font-size: 0.70rem !important; padding: 3px 7px !important; }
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
""", unsafe_allow_html=True)


def badge_class_for(yontem):
    y = (yontem or "").lower()
    if "nakit" in y:
        return "odm-badge-nakit"
    if "havale" in y or "eft" in y:
        return "odm-badge-havale"
    if "kredi" in y or "kart" in y:
        return "odm-badge-kart"
    return "odm-badge-cek"


def odeme_modulu_bileseni():
    init_db()
    inject_odeme_css()

    if "odm_form_rev" not in st.session_state:
        st.session_state["odm_form_rev"] = 0
    if "odm_onceki_cari" not in st.session_state:
        st.session_state["odm_onceki_cari"] = "— Cari Seçin —"

    rev = st.session_state["odm_form_rev"]
    k_makbuz = f"odm_makbuz_{rev}"
    k_tarih = f"odm_tarih_{rev}"
    k_cari = f"odm_cari_sec_{rev}"
    k_musteri = f"odm_musteri_unvan_{rev}"
    k_yontem = f"odm_odeme_yontemi_{rev}"
    k_tutar = f"odm_tutar_{rev}"
    k_aciklama = f"odm_aciklama_{rev}"

    if k_makbuz not in st.session_state:
        st.session_state[k_makbuz] = sonraki_makbuz_no()
    if k_tarih not in st.session_state:
        st.session_state[k_tarih] = datetime.now()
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

    if "_odm_bildirim" in st.session_state and st.session_state["_odm_bildirim"]:
        tur_msg, icerik_msg = st.session_state.pop("_odm_bildirim")
        if tur_msg == "success":
            st.success(icerik_msg)
        elif tur_msg == "warning":
            st.warning(icerik_msg)
        else:
            st.error(icerik_msg)

    bugun_str = datetime.now().strftime("%d.%m.%Y")

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("SELECT COALESCE(SUM(tutar), 0) AS toplam FROM odemeler")
    toplam_odeme = float(cur.fetchone()["toplam"] or 0.0)

    cur.execute("SELECT COALESCE(SUM(tutar), 0) AS bugun FROM odemeler WHERE tarih = ?", (bugun_str,))
    bugun_odeme = float(cur.fetchone()["bugun"] or 0.0)

    cur.execute("SELECT COALESCE(SUM(ABS(bakiye)), 0) AS borc FROM cariler WHERE bakiye < 0")
    kalan_borc = float(cur.fetchone()["borc"] or 0.0)

    cur.execute("SELECT * FROM odemeler ORDER BY id DESC LIMIT 20")
    odemeler = cur.fetchall()
    conn.close()

    cariler = get_musteri_carileri_web()

    st.markdown('<div class="odm-title">Ödeme İşlemleri</div>', unsafe_allow_html=True)

    hero_html = f'<div class="odm-hero"><div class="odm-hero-col"><div class="odm-hero-lbl">Toplam Ödeme:</div><div class="odm-hero-val">₺ {format_tl(toplam_odeme)}</div></div><div class="odm-hero-col"><div class="odm-hero-lbl">Bugün:</div><div class="odm-hero-val">₺ {format_tl(bugun_odeme)}</div></div><div class="odm-hero-col"><div class="odm-hero-lbl">Kalan Borç:</div><div class="odm-hero-val">₺ {format_tl(kalan_borc)}</div></div></div>'
    st.markdown(hero_html, unsafe_allow_html=True)

    with st.container(border=True):
        st.markdown('<div class="odm-sec-head" style="margin-top:0;">Yeni Ödeme Kaydı</div>', unsafe_allow_html=True)

        c1, c2 = st.columns(2, gap="small")
        with c1:
            makbuz_no = st.text_input("Makbuz No", key=k_makbuz)
        with c2:
            tarih_dt = st.date_input("Tarih", format="DD.MM.YYYY", key=k_tarih)

        c3, c4 = st.columns(2, gap="small")
        with c3:
            cari_secenekleri = ["— Cari Seçin —"]
            cari_map = {}
            for c in cariler:
                etiket = c["unvan"]
                if etiket not in cari_map:
                    cari_secenekleri.append(etiket)
                    cari_map[etiket] = c

            secilen_cari_etiket = st.selectbox("Cari Hesap", options=cari_secenekleri, key=k_cari)
            if secilen_cari_etiket != st.session_state["odm_onceki_cari"]:
                st.session_state["odm_onceki_cari"] = secilen_cari_etiket
                if secilen_cari_etiket in cari_map:
                    st.session_state[k_musteri] = cari_map[secilen_cari_etiket]["hedef_isim"]
                else:
                    st.session_state[k_musteri] = ""
                st.rerun()

        with c4:
            musteri_unvan = st.text_input("Müşteri / Ünvan", placeholder="", key=k_musteri)

        c5, c6 = st.columns(2, gap="small")
        with c5:
            odeme_yontemi = st.selectbox(
                "Ödeme Yöntemi",
                options=["Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"],
                key=k_yontem,
            )
        with c6:
            tutar_str = st.text_input("Tutar (₺)", placeholder="0,00", key=k_tutar)

        aciklama = st.text_input("Açıklama (Opsiyonel)", placeholder="", key=k_aciklama)

        kaydet_btn = st.button("Ödemeyi Kaydet", type="primary", use_container_width=True, key=f"odm_kaydet_{rev}")

        if kaydet_btn:
            tutar_val = parse_tl(tutar_str)
            secili_cari_obj = cari_map.get(secilen_cari_etiket)
            yazilan_isim = (musteri_unvan or "").strip()

            if yazilan_isim:
                cari_unvan = yazilan_isim
                cari_id = secili_cari_obj["id"] if secili_cari_obj else None
            elif secili_cari_obj:
                cari_unvan = secili_cari_obj["hedef_isim"]
                cari_id = secili_cari_obj["id"]
            else:
                cari_unvan = ""
                cari_id = None

            if not cari_unvan:
                st.warning("Lütfen bir cari hesap seçin veya müşteri / ünvan yazın.")
            elif tutar_val <= 0:
                st.warning("Lütfen 0'dan büyük geçerli bir ödeme tutarı girin.")
            else:
                tarih_str = tarih_dt.strftime("%d.%m.%Y")
                makbuz_temiz = (makbuz_no or "").strip() or sonraki_makbuz_no()
                try:
                    odeme_kaydet(
                        makbuz_no=makbuz_temiz,
                        tarih=tarih_str,
                        cari_id=cari_id,
                        cari_unvan=cari_unvan,
                        odeme_yontemi=odeme_yontemi,
                        tutar=tutar_val,
                        aciklama=(aciklama or "").strip()
                    )
                    yeni_rev = st.session_state["odm_form_rev"] + 1
                    st.session_state["odm_form_rev"] = yeni_rev
                    st.session_state["odm_onceki_cari"] = "— Cari Seçin —"
                    st.session_state[f"odm_makbuz_{yeni_rev}"] = sonraki_makbuz_no()
                    st.session_state[f"odm_tarih_{yeni_rev}"] = datetime.now()
                    st.session_state[f"odm_cari_sec_{yeni_rev}"] = "— Cari Seçin —"
                    st.session_state[f"odm_musteri_unvan_{yeni_rev}"] = ""
                    st.session_state[f"odm_odeme_yontemi_{yeni_rev}"] = "Nakit"
                    st.session_state[f"odm_tutar_{yeni_rev}"] = "0,00"
                    st.session_state[f"odm_aciklama_{yeni_rev}"] = ""
                    st.session_state["_odm_bildirim"] = (
                        "success",
                        f"{cari_unvan} için ₺ {format_tl(tutar_val)} ödeme kaydedildi.",
                    )
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("Bu makbuz numarası zaten kayıtlı. Lütfen sayfayı yenileyip tekrar deneyin.")

    st.markdown('<div class="odm-sec-head" style="margin-top:0.85rem;">Son Ödemeler</div>', unsafe_allow_html=True)

    if not odemeler:
        st.info("Henüz kayıtlı ödeme işlemi bulunmuyor. Yukarıdaki formdan ilk ödemenizi kaydedebilirsiniz.")
    else:
        for i in range(0, len(odemeler), 2):
            cols = st.columns(2, gap="small")
            for j in range(2):
                if i + j < len(odemeler):
                    item = odemeler[i + j]
                    b_cls = badge_class_for(item["odeme_yontemi"])
                    yontem_txt = (item["odeme_yontemi"] or "NAKİT").upper()
                    unvan_txt = item["cari_unvan"] or "-"
                    makbuz_txt = item["makbuz_no"] or "-"
                    tutar_txt = format_tl(item["tutar"])
                    card_html = f'<div class="odm-card"><span class="odm-badge {b_cls}">{yontem_txt}</span><div class="odm-name">{unvan_txt}</div><div class="odm-sub">Makbuz: {makbuz_txt}</div><span class="odm-amt-pill">₺ {tutar_txt} Borç</span></div>'
                    with cols[j]:
                        st.markdown(card_html, unsafe_allow_html=True)
                        if st.button("Sil", key=f"del_odm_{item['id']}", use_container_width=True):
                            odeme_sil(item["id"])
                            st.rerun()

    canli_para_formati_aktif_et()


def main():
    st.set_page_config(page_title="Ödeme İşlemleri", page_icon="💸", layout="centered")
    odeme_modulu_bileseni()


if __name__ == "__main__":
    main()