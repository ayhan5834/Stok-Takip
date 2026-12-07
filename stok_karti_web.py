import re
import sqlite3
from datetime import datetime
import pandas as pd
import streamlit as st


DB_PATH = "stok_takip.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_stok_karti_db():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS stok_kartlari (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stok_kodu TEXT UNIQUE NOT NULL,
            stok_adi TEXT NOT NULL,
            birim TEXT DEFAULT 'Adet',
            stok_turu TEXT DEFAULT 'Genel',
            kritik_seviye REAL DEFAULT 5,
            alis_fiyati REAL DEFAULT 0,
            satis_fiyati REAL DEFAULT 0,
            mevcut_stok REAL DEFAULT 0,
            olusturma_tarihi TEXT
        )
        """
    )
    mevcut_kolonlar = {row[1] for row in cur.execute("PRAGMA table_info(stok_kartlari)").fetchall()}
    ek_kolonlar = {
        "birim": "TEXT DEFAULT 'Adet'",
        "stok_turu": "TEXT DEFAULT 'Genel'",
        "kritik_seviye": "REAL DEFAULT 5",
        "alis_fiyati": "REAL DEFAULT 0",
        "satis_fiyati": "REAL DEFAULT 0",
        "mevcut_stok": "REAL DEFAULT 0",
        "olusturma_tarihi": "TEXT",
    }
    for kolon, tip in ek_kolonlar.items():
        if kolon not in mevcut_kolonlar:
            cur.execute(f"ALTER TABLE stok_kartlari ADD COLUMN {kolon} {tip}")
    conn.commit()
    conn.close()


def otomatik_stok_kodu_uret(stok_adi: str) -> str:
    temiz = re.sub(r"[^A-Za-z0-9ÇĞİÖŞÜçğıöşü\s]", "", (stok_adi or "").strip())
    tr_map = str.maketrans("ÇĞİÖŞÜçğıöşü", "CGIOSUCGIOSU")
    temiz = temiz.translate(tr_map).upper()
    kelimeler = [k for k in temiz.split() if k]
    if not kelimeler:
        on_ek = "STK"
    elif len(kelimeler) == 1:
        on_ek = (kelimeler[0][:3]).ljust(3, "X")
    else:
        on_ek = "".join(k[0] for k in kelimeler[:3]).ljust(3, "X")

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM stok_kartlari")
    adet = cur.fetchone()[0] + 1
    while True:
        aday = f"{on_ek}-{adet:04d}"
        cur.execute("SELECT 1 FROM stok_kartlari WHERE stok_kodu = ?", (aday,))
        if not cur.fetchone():
            conn.close()
            return aday
        adet += 1


def stok_kartlarini_getir():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, stok_kodu, stok_adi,
               COALESCE(birim, 'Adet') AS birim,
               COALESCE(stok_turu, 'Genel') AS stok_turu,
               COALESCE(kritik_seviye, 5) AS kritik_seviye,
               COALESCE(alis_fiyati, 0) AS alis_fiyati,
               COALESCE(satis_fiyati, 0) AS satis_fiyati,
               COALESCE(mevcut_stok, 0) AS mevcut_stok,
               COALESCE(olusturma_tarihi, '') AS olusturma_tarihi
        FROM stok_kartlari
        ORDER BY id DESC
        """
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def stok_karti_kaydet(stok_kodu, stok_adi, birim, stok_turu, kritik_seviye=5.0, alis_fiyati=0.0, satis_fiyati=0.0):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id FROM stok_kartlari WHERE stok_kodu = ?", (stok_kodu.strip(),))
    if cur.fetchone():
        conn.close()
        return False, f"'{stok_kodu}' stok kodu zaten kayıtlı!"
    cur.execute(
        """
        INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, stok_turu, kritik_seviye, alis_fiyati, satis_fiyati, mevcut_stok, olusturma_tarihi)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            stok_kodu.strip().upper(),
            stok_adi.strip(),
            birim.strip() or "Adet",
            stok_turu.strip() or "Genel",
            float(kritik_seviye or 0),
            float(alis_fiyati or 0),
            float(satis_fiyati or 0),
            datetime.now().strftime("%d.%m.%Y %H:%M"),
        ),
    )
    conn.commit()
    conn.close()
    return True, f"✅ '{stok_adi.strip()}' ({stok_kodu.strip().upper()}) başarıyla kaydedildi."


def stok_karti_guncelle(kayit_id, stok_kodu, stok_adi, birim, stok_turu, kritik_seviye=5.0, alis_fiyati=0.0, satis_fiyati=0.0):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id FROM stok_kartlari WHERE stok_kodu = ? AND id != ?", (stok_kodu.strip().upper(), kayit_id))
    if cur.fetchone():
        conn.close()
        return False, f"'{stok_kodu}' kodu başka bir üründe kullanılıyor!"
    cur.execute(
        """
        UPDATE stok_kartlari
        SET stok_kodu = ?, stok_adi = ?, birim = ?, stok_turu = ?, kritik_seviye = ?, alis_fiyati = ?, satis_fiyati = ?
        WHERE id = ?
        """,
        (
            stok_kodu.strip().upper(),
            stok_adi.strip(),
            birim.strip() or "Adet",
            stok_turu.strip() or "Genel",
            float(kritik_seviye or 0),
            float(alis_fiyati or 0),
            float(satis_fiyati or 0),
            kayit_id,
        ),
    )
    conn.commit()
    conn.close()
    return True, f"✏️ '{stok_adi.strip()}' kartı güncellendi."


def stok_karti_sil(kayit_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM stok_kartlari WHERE id = ?", (kayit_id,))
    conn.commit()
    conn.close()


def _format_tl(tutar: float) -> str:
    return f"{tutar:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " ₺"


def _stok_karti_css():
    st.markdown(
        """
        <style>
        .stk-hero {
            background: linear-gradient(135deg, #0f3d4c 0%, #155e75 60%, #0e7490 100%);
            border-radius: 18px;
            padding: 16px 18px;
            color: #ffffff;
            box-shadow: 0 8px 22px rgba(15, 61, 76, 0.22);
            margin-bottom: 14px;
        }
        .stk-hero-top {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 10px;
        }
        .stk-hero-title {
            font-size: 1.15rem;
            font-weight: 800;
            letter-spacing: -0.01em;
            margin: 0;
        }
        .stk-hero-sub {
            font-size: 0.78rem;
            color: #bae6fd;
            margin: 2px 0 0 0;
        }
        .stk-hero-badge {
            background: rgba(255, 255, 255, 0.16);
            border: 1px solid rgba(255, 255, 255, 0.28);
            border-radius: 999px;
            padding: 4px 10px;
            font-size: 0.74rem;
            font-weight: 700;
            color: #f0f9ff;
        }
        .stk-kpi-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 8px;
        }
        .stk-kpi-box {
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 12px;
            padding: 8px 10px;
            text-align: center;
        }
        .stk-kpi-lbl {
            font-size: 0.68rem;
            color: #cbd5e1;
            display: block;
            margin-bottom: 2px;
        }
        .stk-kpi-val {
            font-size: 1.02rem;
            font-weight: 800;
            color: #ffffff;
        }
        .stk-section-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 16px;
            padding: 14px 15px;
            box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
            margin-bottom: 12px;
        }
        .stk-section-hdr {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 8px;
            padding-bottom: 6px;
            border-bottom: 1px solid #f1f5f9;
        }
        .stk-section-title {
            font-size: 0.94rem;
            font-weight: 800;
            color: #0f172a;
        }
        .stk-edit-pill {
            background: #fef3c7;
            color: #92400e;
            border: 1px solid #fcd34d;
            border-radius: 999px;
            padding: 2px 9px;
            font-size: 0.72rem;
            font-weight: 700;
        }
        .stk-item-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #0e7490;
            border-radius: 14px;
            padding: 11px 13px;
            margin-bottom: 8px;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.03);
        }
        .stk-item-top {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 8px;
        }
        .stk-item-name {
            font-size: 0.94rem;
            font-weight: 800;
            color: #0f172a;
            line-height: 1.25;
        }
        .stk-item-code {
            display: inline-block;
            background: #f1f5f9;
            color: #334155;
            font-family: monospace;
            font-size: 0.74rem;
            font-weight: 700;
            padding: 2px 7px;
            border-radius: 6px;
            margin-top: 3px;
        }
        .stk-cat-badge {
            background: #e0f2fe;
            color: #0369a1;
            font-size: 0.71rem;
            font-weight: 700;
            padding: 3px 8px;
            border-radius: 999px;
            white-space: nowrap;
        }
        .stk-item-meta {
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
            margin-top: 8px;
            padding-top: 7px;
            border-top: 1px dashed #e2e8f0;
            font-size: 0.78rem;
            color: #475569;
        }
        .stk-item-meta b {
            color: #0f172a;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _formu_temizle():
    st.session_state["stk_edit_id"] = None
    st.session_state["stk_kodu_input"] = ""
    st.session_state["stk_adi_input"] = ""
    st.session_state["stk_birim_input"] = "Adet"
    st.session_state["stk_turu_input"] = ""
    st.session_state["stk_kritik_input"] = 5.0
    st.session_state["stk_alis_input"] = 0.0
    st.session_state["stk_satis_input"] = 0.0
    st.session_state["stk_son_otomatik_ad"] = ""


def _kaydi_forma_yukle(kayit: dict):
    st.session_state["stk_edit_id"] = kayit["id"]
    st.session_state["stk_kodu_input"] = kayit["stok_kodu"]
    st.session_state["stk_adi_input"] = kayit["stok_adi"]
    birim_listesi = ["Adet", "Kg", "Gr", "Litre", "Metre", "m²", "m³", "Kutu", "Paket", "Koli", "Takım", "Çift"]
    st.session_state["stk_birim_input"] = kayit["birim"] if kayit["birim"] in birim_listesi else "Adet"
    st.session_state["stk_turu_input"] = kayit["stok_turu"] or ""
    st.session_state["stk_kritik_input"] = float(kayit.get("kritik_seviye") or 5.0)
    st.session_state["stk_alis_input"] = float(kayit.get("alis_fiyati") or 0.0)
    st.session_state["stk_satis_input"] = float(kayit.get("satis_fiyati") or 0.0)
    st.session_state["stk_son_otomatik_ad"] = kayit["stok_adi"]


def stok_karti_ekle_bileseni():
    init_stok_karti_db()
    _stok_karti_css()

    if "stk_edit_id" not in st.session_state:
        _formu_temizle()

    kayitlar = stok_kartlarini_getir()
    toplam_kart = len(kayitlar)
    kategori_sayisi = len({(k["stok_turu"] or "Genel").strip() for k in kayitlar}) if kayitlar else 0
    toplam_miktar = sum(float(k.get("mevcut_stok") or 0) for k in kayitlar)

    st.markdown(
        f"""
        <div class="stk-hero">
            <div class="stk-hero-top">
                <div>
                    <p class="stk-hero-title">📦 Stok Kartı Yönetimi</p>
                    <p class="stk-hero-sub">Ürün tanımlama, otomatik kod üretimi ve katalog</p>
                </div>
                <span class="stk-hero-badge">{toplam_kart} Kart</span>
            </div>
            <div class="stk-kpi-grid">
                <div class="stk-kpi-box">
                    <span class="stk-kpi-lbl">Toplam Kart</span>
                    <span class="stk-kpi-val">{toplam_kart}</span>
                </div>
                <div class="stk-kpi-box">
                    <span class="stk-kpi-lbl">Stok Türü</span>
                    <span class="stk-kpi-val">{kategori_sayisi}</span>
                </div>
                <div class="stk-kpi-box">
                    <span class="stk-kpi-lbl">Toplam Miktar</span>
                    <span class="stk-kpi-val">{toplam_miktar:,.0f}</span>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    edit_id = st.session_state.get("stk_edit_id")
    mod_rozet = (
        f'<span class="stk-edit-pill">✏️ Düzenleme Modu (ID: {edit_id})</span>'
        if edit_id
        else '<span style="font-size:0.74rem;color:#0e7490;font-weight:700;">✨ Otomatik Kod Aktif</span>'
    )
    st.markdown(
        f"""
        <div class="stk-section-card">
            <div class="stk-section-hdr">
                <span class="stk-section-title">🏷️ Stok Kartı Bilgileri</span>
                {mod_rozet}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_ad, col_kod = st.columns([1.35, 1])
    with col_ad:
        stok_adi = st.text_input(
            "Stok Adı *",
            key="stk_adi_input",
            placeholder="Örn: Kablosuz Barkod Okuyucu",
        )

    if (
        not edit_id
        and stok_adi.strip()
        and stok_adi.strip() != st.session_state.get("stk_son_otomatik_ad", "")
        and not st.session_state.get("stk_kodu_input", "").strip()
    ):
        st.session_state["stk_kodu_input"] = otomatik_stok_kodu_uret(stok_adi)
        st.session_state["stk_son_otomatik_ad"] = stok_adi.strip()

    with col_kod:
        stok_kodu = st.text_input(
            "Stok Kodu",
            key="stk_kodu_input",
            placeholder="Otomatik üretilir",
        )

    birim_secenekleri = ["Adet", "Kg", "Gr", "Litre", "Metre", "m²", "m³", "Kutu", "Paket", "Koli", "Takım", "Çift"]
    col_birim, col_tur = st.columns([1, 1.35])
    with col_birim:
        birim = st.selectbox("Birim", birim_secenekleri, key="stk_birim_input")
    with col_tur:
        stok_turu = st.text_input(
            "Stok Türü / Kategori",
            key="stk_turu_input",
            placeholder="Örn: Elektronik, Gıda, Hırdavat",
        )

    with st.expander("⚙️ Fiyat & Kritik Stok Seviyesi (Opsiyonel)", expanded=False):
        c_alis, c_satis, c_kritik = st.columns(3)
        with c_alis:
            alis_fiyati = st.number_input("Alış Fiyatı (₺)", min_value=0.0, step=1.0, key="stk_alis_input")
        with c_satis:
            satis_fiyati = st.number_input("Satış Fiyatı (₺)", min_value=0.0, step=1.0, key="stk_satis_input")
        with c_kritik:
            kritik_seviye = st.number_input("Kritik Uyarı", min_value=0.0, step=1.0, key="stk_kritik_input")

    b1, b2, b3, b4 = st.columns(4)
    with b1:
        kaydet_tiklandi = st.button("💾 Kaydet", use_container_width=True, type="primary", disabled=bool(edit_id))
    with b2:
        guncelle_tiklandi = st.button("✏️ Güncelle", use_container_width=True, disabled=not bool(edit_id))
    with b3:
        sil_tiklandi = st.button("🗑️ Sil", use_container_width=True, disabled=not bool(edit_id))
    with b4:
        temizle_tiklandi = st.button("🧹 Temizle", use_container_width=True)

    if temizle_tiklandi:
        _formu_temizle()
        st.rerun()

    if kaydet_tiklandi:
        if not stok_adi.strip():
            st.error("⚠️ Lütfen zorunlu olan **Stok Adı** alanını doldurun.")
        else:
            nihai_kod = stok_kodu.strip().upper() or otomatik_stok_kodu_uret(stok_adi)
            ok, mesaj = stok_karti_kaydet(
                nihai_kod,
                stok_adi,
                birim,
                stok_turu or "Genel",
                kritik_seviye,
                alis_fiyati,
                satis_fiyati,
            )
            if ok:
                st.success(mesaj)
                _formu_temizle()
                st.rerun()
            else:
                st.error(mesaj)

    if guncelle_tiklandi and edit_id:
        if not stok_adi.strip() or not stok_kodu.strip():
            st.error("⚠️ Stok Kodu ve Stok Adı boş bırakılamaz.")
        else:
            ok, mesaj = stok_karti_guncelle(
                edit_id,
                stok_kodu,
                stok_adi,
                birim,
                stok_turu or "Genel",
                kritik_seviye,
                alis_fiyati,
                satis_fiyati,
            )
            if ok:
                st.success(mesaj)
                _formu_temizle()
                st.rerun()
            else:
                st.error(mesaj)

    if sil_tiklandi and edit_id:
        stok_karti_sil(edit_id)
        st.warning("🗑️ Seçili stok kartı kalıcı olarak silindi.")
        _formu_temizle()
        st.rerun()

    st.markdown(
        """
        <div class="stk-section-card" style="margin-top:8px;">
            <div class="stk-section-hdr">
                <span class="stk-section-title">📋 Stok Kartı Listesi & Hızlı İşlem</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not kayitlar:
        st.info("Henüz kayıtlı stok kartı bulunmuyor. Yukarıdaki formdan ilk ürün kartınızı ekleyebilirsiniz.")
        return

    c_ara, c_tur_filtre = st.columns([1.4, 1])
    with c_ara:
        arama = st.text_input("Stok Ara", placeholder="Ürün adı veya stok kodu...", label_visibility="collapsed")
    with c_tur_filtre:
        turler = ["Tüm Türler"] + sorted({(k["stok_turu"] or "Genel").strip() for k in kayitlar})
        secili_tur = st.selectbox("Tür Filtresi", turler, label_visibility="collapsed")

    filtrelenen = []
    q = arama.strip().lower()
    for k in kayitlar:
        tur_val = (k["stok_turu"] or "Genel").strip()
        if secili_tur != "Tüm Türler" and tur_val != secili_tur:
            continue
        if q and q not in k["stok_adi"].lower() and q not in k["stok_kodu"].lower():
            continue
        filtrelenen.append(k)

    secenek_map = {f"{k['stok_kodu']} — {k['stok_adi']} ({k['birim']})": k for k in kayitlar}
    c_sec, c_aktar = st.columns([1.6, 1])
    with c_sec:
        secilen_etiket = st.selectbox(
            "Düzenlemek veya Silmek İçin Kayıt Seçin",
            ["— Stok Kartı Seçin —"] + list(secenek_map.keys()),
            label_visibility="collapsed",
        )
    with c_aktar:
        if st.button("📌 Seçili Kaydı Forma Aktar", use_container_width=True):
            if secilen_etiket in secenek_map:
                _kaydi_forma_yukle(secenek_map[secilen_etiket])
                st.rerun()
            else:
                st.warning("Lütfen listeden bir stok kartı seçin.")

    st.caption(f"Gösterilen kayıt: **{len(filtrelenen)}** / {toplam_kart}")

    for k in filtrelenen:
        alis_txt = _format_tl(float(k.get("alis_fiyati") or 0))
        satis_txt = _format_tl(float(k.get("satis_fiyati") or 0))
        miktar = float(k.get("mevcut_stok") or 0)
        st.markdown(
            f"""
            <div class="stk-item-card">
                <div class="stk-item-top">
                    <div>
                        <div class="stk-item-name">{k['stok_adi']}</div>
                        <span class="stk-item-code">{k['stok_kodu']}</span>
                    </div>
                    <span class="stk-cat-badge">{k['stok_turu'] or 'Genel'}</span>
                </div>
                <div class="stk-item-meta">
                    <span>📦 Birim: <b>{k['birim']}</b></span>
                    <span>📊 Mevcut: <b>{miktar:,.2f}</b></span>
                    <span>🏷️ Alış: <b>{alis_txt}</b></span>
                    <span>💰 Satış: <b>{satis_txt}</b></span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if st.button(f"✏️ Düzenle ({k['stok_kodu']})", key=f"stk_edit_btn_{k['id']}", use_container_width=True):
            _kaydi_forma_yukle(k)
            st.rerun()

    df_export = pd.DataFrame(filtrelenen)[
        ["stok_kodu", "stok_adi", "birim", "stok_turu", "mevcut_stok", "alis_fiyati", "satis_fiyati", "kritik_seviye"]
    ]
    df_export.columns = [
        "Stok Kodu",
        "Stok Adı",
        "Birim",
        "Stok Türü",
        "Mevcut Stok",
        "Alış Fiyatı",
        "Satış Fiyatı",
        "Kritik Seviye",
    ]
    csv_bytes = df_export.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="📥 Stok Listesini CSV İndir",
        data=csv_bytes,
        file_name=f"stok_kartlari_{datetime.now().strftime('%Y%m%d')}.csv",
        mime="text/csv",
        use_container_width=True,
    )


stok_karti_bileseni = stok_karti_ekle_bileseni


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Kartı Yönetimi", page_icon="📦", layout="centered")
    stok_karti_bileseni()