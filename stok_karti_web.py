import re
import sqlite3
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

DB_PATH = "stok_takip.db"
BIRIM_SECENEKLERI = ["Adet", "m²", "m³", "mtül", "Kg", "Litre", "Paket", "Kutu", "Metre"]


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS stok_kartlari (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stok_kodu TEXT UNIQUE,
            stok_adi TEXT,
            birim TEXT,
            kategori TEXT,
            alis_fiyati REAL DEFAULT 0.0,
            satis_fiyati REAL DEFAULT 0.0,
            miktar REAL DEFAULT 0.0,
            kritik_stok REAL DEFAULT 0.0
        )
    """)
    mevcut_sutunlar = [row[1] for row in conn.execute("PRAGMA table_info(stok_kartlari)").fetchall()]
    gerekli_sutunlar = {
        "kategori": "TEXT DEFAULT 'Genel'",
        "alis_fiyati": "REAL DEFAULT 0.0",
        "satis_fiyati": "REAL DEFAULT 0.0",
        "miktar": "REAL DEFAULT 0.0",
        "kritik_stok": "REAL DEFAULT 0.0",
        "birim": "TEXT DEFAULT 'Adet'"
    }
    for sutun, tip in gerekli_sutunlar.items():
        if sutun not in mevcut_sutunlar:
            conn.execute(f"ALTER TABLE stok_kartlari ADD COLUMN {sutun} {tip}")
    conn.commit()
    return conn


def verileri_getir():
    conn = get_connection()
    df = pd.read_sql_query("SELECT * FROM stok_kartlari ORDER BY id DESC", conn)
    conn.close()
    for alt_isim in ["stok_turu", "tur", "grup"]:
        if alt_isim in df.columns and "kategori" not in df.columns:
            df["kategori"] = df[alt_isim]
    if "kategori" not in df.columns:
        df["kategori"] = "Genel"
    df["kategori"] = df["kategori"].fillna("Genel").replace("", "Genel")
    return df


def otomatik_kod_uret(df):
    if df.empty or "stok_kodu" not in df.columns:
        return "STK-0001"
    sayilar = []
    for kod in df["stok_kodu"].dropna():
        m = re.search(r"(\d+)$", str(kod))
        if m:
            sayilar.append(int(m.group(1)))
    yeni_no = (max(sayilar) + 1) if sayilar else (len(df) + 1)
    return f"STK-{yeni_no:04d}"


def metni_sayiya_cevir(deger: str) -> float:
    if not deger or not str(deger).strip():
        return 0.0
    deger = str(deger).strip()
    eslesme = re.match(r"^([\d.]+)[.,](\d{1,2})$", deger)
    if eslesme:
        tam_kisim = eslesme.group(1).replace(".", "")
        kurus_kisim = eslesme.group(2)
        return float(f"{tam_kisim}.{kurus_kisim}")
    temiz = re.sub(r"[^\d]", "", deger)
    return float(temiz) if temiz else 0.0


def sayiyi_metne_cevir(sayi: float) -> str:
    if sayi is None or float(sayi) == 0.0:
        return "0,00"
    return f"{float(sayi):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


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
        observer.observe(doc.body, { childList: true, subtree: true });
        </script>
        """,
        height=0,
        width=0,
    )


def stok_karti_bileseni():
    st.markdown("""
<style>

*{
    box-sizing:border-box !important;
}

.stApp{
    background-color:#f4f6f8;
    overflow-x:hidden !important;
}

.stk-banner{
    background:linear-gradient(135deg,#164e63 0%,#0f766e 100%);
    color:white;
    padding:18px;
    border-radius:16px;
    margin-bottom:14px;
    box-shadow:0 4px 12px rgba(15,118,110,0.16);
}

.stk-stat-grid{
    display:grid;
    grid-template-columns:repeat(3,minmax(0,1fr));
    gap:8px;
    margin-top:12px;
}

.stk-stat-box{
    background:rgba(255,255,255,.12);
    border:1px solid rgba(255,255,255,.18);
    border-radius:10px;
    padding:10px 6px;
    text-align:center;
    min-width:0;
}

.stk-stat-label{
    font-size:11px;
    color:#ccfbf1;
}

.stk-stat-val{
    font-size:16px;
    font-weight:700;
    margin-top:2px;
}

.stk-header-bar{
    background:#ffffff;
    border:1px solid #e2e8f0;
    border-radius:12px;
    padding:12px 14px;
    margin-bottom:12px;
    display:flex;
    justify-content:space-between;
    align-items:center;
    box-shadow:0 1px 3px rgba(0,0,0,.04);
}

div.stButton > button[kind="primary"]{
    background-color:#164e63;
    border-color:#164e63;
    color:#ffffff;
    font-weight:700;
}

div.stButton > button[kind="primary"]:hover{
    background-color:#0f766e;
    border-color:#0f766e;
}

.ozet-tablo-wrap{
    width:100%;
    overflow-x:auto;
    border-radius:12px;
    border:1px solid #e2e8f0;
    background:white;
    margin-top:8px;
    box-shadow:0 2px 8px rgba(0,0,0,.05);
    -webkit-overflow-scrolling:touch;
}

.ozet-tablo{
    width:100%;
    border-collapse:collapse;
    font-size:13px;
}

.ozet-tablo thead tr{
    background-color:#164e63;
    color:#ffffff;
    text-align:left;
}

.ozet-tablo th,
.ozet-tablo td{
    padding:10px 12px;
    border-bottom:1px solid #f1f5f9;
    white-space:nowrap;
    color:#1e293b;
}

.ozet-tablo th{
    color:#ffffff;
}

.ozet-tablo tbody tr:nth-child(even){
    background-color:#f8fafc;
}

.ozet-tablo tbody tr:hover{
    background-color:#f0fdfa;
}

.num-col{
    text-align:right !important;
    font-variant-numeric:tabular-nums;
}

.mobil-kart{
    background:white;
    border:1px solid #e2e8f0;
    border-left:5px solid #0f766e;
    border-radius:12px;
    padding:12px 14px;
    margin-bottom:10px;
    box-shadow:0 2px 6px rgba(0,0,0,.04);
}

.kat-rozet{
    background:#e0f2fe;
    color:#0369a1;
    font-size:11px;
    font-weight:700;
    padding:3px 10px;
    border-radius:99px;
}

/* iPhone 13 - 390px */
@media screen and (max-width:430px){

    div.stButton > button{
        font-size:11px !important;
        padding:8px 4px !important;
    }

}

@media screen and (max-width:430px){

    html,
    body,
    .stApp{
        overflow-x:hidden !important;
    }

    .main .block-container{
        width:100% !important;
        max-width:100% !important;
        padding-left:6px !important;
        padding-right:6px !important;
        padding-top:10px !important;
    }


    div[data-testid="stTextInput"],
    div[data-testid="stSelectbox"],
    div[data-baseweb="select"],
    div[data-baseweb="input"],
    input{
        min-width:0 !important;
        max-width:100% !important;
        width:100% !important;
    }

    div[data-testid="stTextInput"] input{
        font-size:12px !important;
        padding-left:6px !important;
        padding-right:6px !important;
    }

    div[data-testid="stSelectbox"] div[data-baseweb="select"] > div{
        font-size:12px !important;
    }

    .stk-banner{
        padding:10px !important;
        border-radius:10px !important;
        margin-bottom:8px !important;
    }

    .stk-stat-grid{
        gap:4px !important;
    }

    .stk-stat-box{
        padding:6px 2px !important;
    }

    .stk-stat-label{
        font-size:8px !important;
    }

    .stk-stat-val{
        font-size:11px !important;
    }

    .stk-header-bar{
        padding:8px !important;
        gap:4px !important;
        font-size:11px !important;
    }

    div.stButton,
    div.stButton > button{
        width:100% !important;
    }

    div.stButton > button{
        min-width:0 !important;
        font-size:9px !important;
        padding:6px 2px !important;
        line-height:1.1 !important;
        white-space:nowrap !important;
    }

    .mobil-kart{
        padding:8px !important;
        margin-bottom:6px !important;
    }

    .mobil-kart span,
    .mobil-kart div{
        font-size:11px !important;
    }

    .kat-rozet{
        font-size:9px !important;
        padding:2px 6px !important;
    }

    .ozet-tablo{
        min-width:390px !important;
        width:100% !important;
        font-size:10px !important;
    }

    .ozet-tablo th,
    .ozet-tablo td{
        padding:5px 6px !important;
    }
}

</style>
""", unsafe_allow_html=True)

    df_all = verileri_getir()

    if "form_rev" not in st.session_state:
        st.session_state["form_rev"] = 0
    if "secili_id" not in st.session_state:
        st.session_state["secili_id"] = None

    rev = st.session_state["form_rev"]
    k_ad = f"stk_adi_input_{rev}"
    k_kod = f"stk_kodu_input_{rev}"
    k_birim = f"stk_birim_input_{rev}"
    k_kat = f"stk_kat_input_{rev}"
    k_alis = f"stk_alis_input_{rev}"
    k_satis = f"stk_satis_input_{rev}"
    k_kritik = f"stk_kritik_input_{rev}"

    if k_alis not in st.session_state:
        st.session_state[k_alis] = "0,00"
    if k_satis not in st.session_state:
        st.session_state[k_satis] = "0,00"
    if k_kritik not in st.session_state:
        st.session_state[k_kritik] = "5,00"

    def formu_hazirla(row_dict=None):
        st.session_state["form_rev"] += 1
        yeni_rev = st.session_state["form_rev"]
        if not row_dict:
            st.session_state["secili_id"] = None
            st.session_state[f"stk_adi_input_{yeni_rev}"] = ""
            st.session_state[f"stk_kodu_input_{yeni_rev}"] = ""
            st.session_state[f"stk_birim_input_{yeni_rev}"] = "Adet"
            st.session_state[f"stk_kat_input_{yeni_rev}"] = ""
            st.session_state[f"stk_alis_input_{yeni_rev}"] = "0,00"
            st.session_state[f"stk_satis_input_{yeni_rev}"] = "0,00"
            st.session_state[f"stk_kritik_input_{yeni_rev}"] = "5,00"
        else:
            st.session_state["secili_id"] = int(row_dict["id"])
            st.session_state[f"stk_adi_input_{yeni_rev}"] = str(row_dict.get("stok_adi") or "")
            st.session_state[f"stk_kodu_input_{yeni_rev}"] = str(row_dict.get("stok_kodu") or "")
            birim_val = str(row_dict.get("birim") or "Adet")
            st.session_state[f"stk_birim_input_{yeni_rev}"] = birim_val if birim_val in BIRIM_SECENEKLERI else "Adet"
            st.session_state[f"stk_kat_input_{yeni_rev}"] = str(row_dict.get("kategori") or "")
            st.session_state[f"stk_alis_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("alis_fiyati", 0.0))
            st.session_state[f"stk_satis_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("satis_fiyati", 0.0))
            st.session_state[f"stk_kritik_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("kritik_stok", 5.0))

    toplam_kart = len(df_all)
    stok_turu_sayisi = df_all["kategori"].nunique() if not df_all.empty else 0
    toplam_miktar = df_all["miktar"].sum() if not df_all.empty else 0.0

    st.markdown(
f"""<div class="stk-banner">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">📦 Stok Kartı Yönetimi</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Ürün tanımlama, otomatik kod üretimi ve katalog</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{toplam_kart}<br><span style="font-size:10px; font-weight:400;">Kart</span>
</div>
</div>
<div class="stk-stat-grid">
<div class="stk-stat-box">
<div class="stk-stat-label">Toplam Kart</div>
<div class="stk-stat-val">{toplam_kart}</div>
</div>
<div class="stk-stat-box">
<div class="stk-stat-label">Stok Türü</div>
<div class="stk-stat-val">{stok_turu_sayisi}</div>
</div>
<div class="stk-stat-box">
<div class="stk-stat-label">Toplam Miktar</div>
<div class="stk-stat-val">{toplam_miktar:,.0f}</div>
</div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
"""<div class="stk-header-bar">
<span style="font-weight:700; color:#0f172a;">🏷️ Stok Kartı Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Kod Aktif</span>
</div>""",
        unsafe_allow_html=True,
    )

    if "_bildirim" in st.session_state and st.session_state["_bildirim"]:
        tur_msg, icerik_msg = st.session_state["_bildirim"]
        st.session_state["_bildirim"] = None
        if tur_msg == "success":
            st.success(icerik_msg)
        elif tur_msg == "warning":
            st.warning(icerik_msg)
        elif tur_msg == "error":
            st.error(icerik_msg)

    with st.container(border=True):
        c_sol, c_sag = st.columns(2)
        with c_sol:
            stok_kodu = st.text_input("Stok Kodu", placeholder="", key=k_kod)
            birim = st.selectbox("Birim", BIRIM_SECENEKLERI, key=k_birim)
        with c_sag:
            stok_adi = st.text_input("Stok Adı *", placeholder="", key=k_ad)
            kategori = st.text_input("Stok Türü / Kategori", placeholder="", key=k_kat)

        with st.expander("⚙️ Fiyat & Kritik Stok Seviyesi (Opsiyonel)", expanded=False):
            f_col1, f_col2, f_col3 = st.columns(3)
            with f_col1:
                alis_str = st.text_input("Alış Fiyatı (₺)", placeholder="0,00", key=k_alis)
            with f_col2:
                satis_str = st.text_input("Satış Fiyatı (₺)", placeholder="0,00", key=k_satis)
            with f_col3:
                kritik_str = st.text_input("Kritik Uyarı", placeholder="0,00", key=k_kritik)

        guncelle_pasif = st.session_state["secili_id"] is None

        satir1_col1, satir1_col2 = st.columns(2)
        satir2_col1, satir2_col2 = st.columns(2)

        # 1. SATIR
        with satir1_col1:
            if st.button("💾 Kaydet", type="primary", use_container_width=True):
                ad_temiz = (stok_adi or "").strip()
                kod_girilen = (stok_kodu or "").strip()
                kat_kayit = (kategori or "").strip() or "Genel"
                if not ad_temiz:
                    st.error("Lütfen Stok Adı giriniz.")
                else:
                    conn = get_connection()
                    try:
                        if kod_girilen:
                            kod_kayit = kod_girilen
                            conn.execute("""
                                INSERT INTO stok_kartlari
                                (stok_kodu, stok_adi, birim, kategori, alis_fiyati, satis_fiyati, miktar, kritik_stok)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """, (
                                kod_kayit,
                                ad_temiz,
                                birim,
                                kat_kayit,
                                metni_sayiya_cevir(alis_str),
                                metni_sayiya_cevir(satis_str),
                                0.0,
                                metni_sayiya_cevir(kritik_str)
                            ))
                        else:
                            kod_kayit = otomatik_kod_uret(df_all)
                            eklendi = False
                            for _ in range(20):
                                try:
                                    conn.execute("""
                                        INSERT INTO stok_kartlari
                                        (stok_kodu, stok_adi, birim, kategori, alis_fiyati, satis_fiyati, miktar, kritik_stok)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                    """, (
                                        kod_kayit,
                                        ad_temiz,
                                        birim,
                                        kat_kayit,
                                        metni_sayiya_cevir(alis_str),
                                        metni_sayiya_cevir(satis_str),
                                        0.0,
                                        metni_sayiya_cevir(kritik_str)
                                    ))
                                    eklendi = True
                                    break
                                except sqlite3.IntegrityError:
                                    m = re.search(r"(\d+)$", kod_kayit)
                                    yeni_s = (int(m.group(1)) + 1) if m else 1
                                    kod_kayit = f"STK-{yeni_s:04d}"
                            if not eklendi:
                                raise sqlite3.IntegrityError("Otomatik kod çakışması")

                        conn.commit()
                        st.session_state["_bildirim"] = (
                            "success",
                            f"'{ad_temiz}' ({kod_kayit}) kaydedildi!"
                        )
                        formu_hazirla(None)
                        st.rerun()

                    except sqlite3.IntegrityError:
                        st.error("Bu stok kodu zaten kayıtlı!")
                    except Exception as exc:
                        st.error(f"Kayıt eklenirken hata oluştu: {exc}")
                    finally:
                        conn.close()

        with satir1_col2:
            if st.button(
                "✏️ Güncelle",
                disabled=guncelle_pasif,
                use_container_width=True
            ):
                ad_temiz = (stok_adi or "").strip()
                kod_temiz = (stok_kodu or "").strip()
                if not ad_temiz:
                    st.error("Lütfen Stok Adı giriniz.")
                else:
                    conn = get_connection()
                    try:
                        if not kod_temiz:
                            kod_temiz = otomatik_kod_uret(df_all)
                        conn.execute("""
                            UPDATE stok_kartlari
                            SET stok_kodu=?,
                                stok_adi=?,
                                birim=?,
                                kategori=?,
                                alis_fiyati=?,
                                satis_fiyati=?,
                                kritik_stok=?
                            WHERE id=?
                        """, (
                            kod_temiz,
                            ad_temiz,
                            birim,
                            (kategori or "").strip() or "Genel",
                            metni_sayiya_cevir(alis_str),
                            metni_sayiya_cevir(satis_str),
                            metni_sayiya_cevir(kritik_str),
                            st.session_state["secili_id"]
                        ))

                        conn.commit()
                        st.session_state["_bildirim"] = (
                            "success",
                            "Stok kartı güncellendi!"
                        )

                        formu_hazirla(None)
                        st.rerun()

                    except sqlite3.IntegrityError:
                        st.error(
                            "Bu stok kodu başka bir kayıt tarafından kullanılıyor!"
                        )
                    except Exception as exc:
                        st.error(f"Güncelleme sırasında hata oluştu: {exc}")
                    finally:
                        conn.close()

        # 2. SATIR
        with satir2_col1:
            if st.button(
                "🗑️ Sil",
                disabled=guncelle_pasif,
                use_container_width=True
            ):
                conn = get_connection()
                try:
                    conn.execute(
                        "DELETE FROM stok_kartlari WHERE id=?",
                        (st.session_state["secili_id"],)
                    )
                    conn.commit()
                    st.session_state["_bildirim"] = (
                        "warning",
                        "Kayıt silindi."
                    )
                    formu_hazirla(None)
                    st.rerun()
                finally:
                    conn.close()

        with satir2_col2:
            st.button(
                "🧹 Temizle",
                on_click=formu_hazirla,
                args=(None,),
                use_container_width=True
            )

    st.markdown(
"""<div class="stk-header-bar" style="margin-top:12px;">
<span style="font-weight:700; color:#0f172a;">📋 Stok Kartı Listesi & Hızlı İşlem</span>
</div>""",
        unsafe_allow_html=True,
    )

    if df_all.empty:
        st.info("Henüz kayıtlı stok kartı bulunmuyor. Yukarıdaki formdan ilk ürün kartınızı ekleyebilirsiniz.")
    else:
        arama = st.text_input("Ara", placeholder="", label_visibility="collapsed")

        filtre_col1, filtre_col2 = st.columns(2)
        with filtre_col1:
            mevcut_turler = ["Tüm Türler"] + sorted(df_all["kategori"].unique().tolist())
            secilen_tur = st.selectbox("Stok Türü", mevcut_turler)
        with filtre_col2:
            gorunum_turu = st.selectbox("Görünüm Türü", ["Mobil Kartlar", "Özet Tablo"])

        df_filt = df_all.copy()
        if arama.strip():
            q = arama.strip().lower()
            df_filt = df_filt[
                df_filt["stok_adi"].str.lower().str.contains(q, na=False) |
                df_filt["stok_kodu"].str.lower().str.contains(q, na=False)
            ]
        if secilen_tur != "Tüm Türler":
            df_filt = df_filt[df_filt["kategori"] == secilen_tur]

        st.caption(f"Gösterilen kayıt: {len(df_filt)} / {len(df_all)}")

        if df_filt.empty:
            st.info("Gösterilecek stok kartı bulunamadı.")
        elif gorunum_turu == "Mobil Kartlar":
            for _, r in df_filt.iterrows():
                st.markdown(
f"""<div class="mobil-kart">
<div style="display:flex; justify-content:space-between; align-items:center;">
<span style="font-weight:700; font-size:15px; color:#0f172a;">{r['stok_adi']}</span>
<span class="kat-rozet">{r['kategori']}</span>
</div>
<div style="font-size:12px; color:#64748b; margin-bottom:8px;">{r['stok_kodu']}</div>
<div style="font-size:12px; color:#334155; display:flex; flex-wrap:wrap; gap:10px;">
<span>📦 Birim: <strong>{r['birim']}</strong></span>
<span>📊 Mevcut: <strong>{r['miktar']:,.2f}</strong></span>
<span>🏷️ Alış: <strong>{r['alis_fiyati']:,.2f} ₺</strong></span>
<span>💰 Satış: <strong>{r['satis_fiyati']:,.2f} ₺</strong></span>
</div>
</div>""",
                    unsafe_allow_html=True,
                )
                st.button(
                    f"✏️ Düzenle ({r['stok_kodu']})",
                    key=f"duzenle_btn_{r['id']}_{rev}",
                    on_click=formu_hazirla,
                    args=(r.to_dict(),),
                    use_container_width=True
                )
        else:
            satirlar_html = "".join(
                f"<tr><td><strong>{r['stok_adi']}</strong><br><span style=\"font-size:11px;color:#64748b;\">{r['stok_kodu']}</span></td>"
                f"<td>{r['kategori']}</td>"
                f"<td class=\"num-col\">{r['miktar']:,.2f} {r['birim']}</td>"
                f"<td class=\"num-col\">{r['alis_fiyati']:,.2f} ₺</td>"
                f"<td class=\"num-col\"><strong>{r['satis_fiyati']:,.2f} ₺</strong></td></tr>"
                for _, r in df_filt.iterrows()
            )
            st.markdown(
f"""<div class="ozet-tablo-wrap">
<table class="ozet-tablo">
<thead>
<tr>
<th>Ürün / Kod</th>
<th>Tür</th>
<th class="num-col">Mevcut</th>
<th class="num-col">Alış</th>
<th class="num-col">Satış</th>
</tr>
</thead>
<tbody>
{satirlar_html}
</tbody>
</table>
</div>""",
                unsafe_allow_html=True,
            )
            secenekler = {f"{r['stok_kodu']} - {r['stok_adi']}": r.to_dict() for _, r in df_filt.iterrows()}
            secilen_etiket = st.selectbox("Düzenlemek için stok seçin", ["— Stok Kartı Seçin —"] + list(secenekler.keys()))
            if secilen_etiket != "— Stok Kartı Seçin —":
                st.button(
                    "📌 Seçili Kaydı Forma Aktar",
                    on_click=formu_hazirla,
                    args=(secenekler[secilen_etiket],),
                    use_container_width=True
                )

    canli_para_formati_aktif_et()


if __name__ == "__main__":
    st.set_page_config(
        page_title="STOK TAKİP PROGRAMI",
        layout="wide",
        initial_sidebar_state="collapsed"
    )
    stok_karti_bileseni()