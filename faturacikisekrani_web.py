import os
import sqlite3
from datetime import date, datetime, timedelta
import streamlit as st

DB_PATH = "stok_takip.db"


def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_columns(cur, table_name, columns_dict):
    cur.execute(f"PRAGMA table_info({table_name})")
    existing = {row[1] for row in cur.fetchall()}
    for col_name, col_def in columns_dict.items():
        if col_name not in existing:
            cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cariler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cari_kodu TEXT UNIQUE,
            unvan TEXT NOT NULL,
            grup TEXT DEFAULT 'Müşteri',
            vergi_dairesi TEXT,
            vergi_no TEXT,
            telefon TEXT,
            il TEXT,
            ilce TEXT,
            adres TEXT,
            bakiye REAL DEFAULT 0.0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    _ensure_columns(
        cur,
        "cariler",
        {
            "cari_kodu": "TEXT",
            "unvan": "TEXT",
            "grup": "TEXT DEFAULT 'Müşteri'",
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
            stok_turu TEXT DEFAULT 'Plaka / Mermer',
            miktar REAL DEFAULT 0.0,
            alis_fiyati REAL DEFAULT 0.0,
            satis_fiyati REAL DEFAULT 0.0,
            kritik_seviye REAL DEFAULT 5.0,
            aciklama TEXT
        )
        """
    )
    _ensure_columns(
        cur,
        "stok_kartlari",
        {
            "stok_kodu": "TEXT",
            "stok_adi": "TEXT",
            "birim": "TEXT DEFAULT 'm²'",
            "stok_turu": "TEXT DEFAULT 'Plaka / Mermer'",
            "miktar": "REAL DEFAULT 0.0",
            "alis_fiyati": "REAL DEFAULT 0.0",
            "satis_fiyati": "REAL DEFAULT 0.0",
            "kritik_seviye": "REAL DEFAULT 5.0",
            "aciklama": "TEXT",
        },
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS stok_cikis_belgeleri (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            belge_no TEXT UNIQUE,
            belge_turu TEXT DEFAULT 'Satış Faturası',
            cari_id INTEGER,
            cari_unvan TEXT,
            islem_tarihi TEXT,
            vade_tarihi TEXT,
            faturasiz INTEGER DEFAULT 0,
            ara_toplam REAL DEFAULT 0.0,
            kdv_orani REAL DEFAULT 20.0,
            kdv_tutari REAL DEFAULT 0.0,
            genel_toplam REAL DEFAULT 0.0,
            aciklama TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    _ensure_columns(
        cur,
        "stok_cikis_belgeleri",
        {
            "belge_no": "TEXT",
            "belge_turu": "TEXT DEFAULT 'Satış Faturası'",
            "cari_id": "INTEGER",
            "cari_unvan": "TEXT",
            "islem_tarihi": "TEXT",
            "vade_tarihi": "TEXT",
            "faturasiz": "INTEGER DEFAULT 0",
            "ara_toplam": "REAL DEFAULT 0.0",
            "kdv_orani": "REAL DEFAULT 20.0",
            "kdv_tutari": "REAL DEFAULT 0.0",
            "genel_toplam": "REAL DEFAULT 0.0",
            "aciklama": "TEXT",
        },
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS stok_cikis_kalemleri (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            belge_id INTEGER,
            stok_id INTEGER,
            stok_kodu TEXT,
            stok_adi TEXT,
            birim TEXT,
            miktar REAL DEFAULT 0.0,
            birim_fiyat REAL DEFAULT 0.0,
            tutar REAL DEFAULT 0.0
        )
        """
    )
    _ensure_columns(
        cur,
        "stok_cikis_kalemleri",
        {
            "belge_id": "INTEGER",
            "stok_id": "INTEGER",
            "stok_kodu": "TEXT",
            "stok_adi": "TEXT",
            "birim": "TEXT",
            "miktar": "REAL DEFAULT 0.0",
            "birim_fiyat": "REAL DEFAULT 0.0",
            "tutar": "REAL DEFAULT 0.0",
        },
    )

    cur.execute("SELECT COUNT(*) FROM cariler")
    if cur.fetchone()[0] == 0:
        cur.executemany(
            """
            INSERT INTO cariler (cari_kodu, unvan, grup, vergi_dairesi, vergi_no, telefon, il, ilce, adres, bakiye)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("CR-0001", "Ahmet Yılmaz", "Müşteri", "Maltepe", "1234567890", "0532 111 22 33", "İstanbul", "Maltepe", "Bağdat Cad. No:45", 14250.0),
                ("CR-0002", "Kaya İnşaat & Yapı", "Müşteri", "Kartal", "9876543210", "0533 444 55 66", "İstanbul", "Kartal", "Cevizli Mah. Sanayi Sok. No:12", 8400.0),
            ],
        )

    cur.execute("SELECT COUNT(*) FROM stok_kartlari")
    if cur.fetchone()[0] == 0:
        cur.executemany(
            """
            INSERT INTO stok_kartlari (stok_kodu, stok_adi, birim, stok_turu, miktar, alis_fiyati, satis_fiyati, kritik_seviye)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("MT-001", "Mermer Tezgah 60x120", "m²", "Mermer", 48.0, 2800.0, 4500.0, 10.0),
                ("GP-002", "Granit Plaka 60x120", "m²", "Granit", 36.0, 1800.0, 3200.0, 8.0),
                ("PS-003", "Porselen Tezgah 120x240", "m²", "Porselen", 24.0, 3400.0, 5600.0, 5.0),
            ],
        )

    conn.commit()
    conn.close()


def fmt_tl(val):
    try:
        num = float(val or 0.0)
    except Exception:
        num = 0.0
    s = f"{num:,.2f}"
    s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"₺ {s}"


def parse_tr_float(text, default=0.0):
    if text is None:
        return default
    if isinstance(text, (int, float)):
        return float(text)
    cleaned = str(text).strip().replace("₺", "").replace(" ", "")
    if not cleaned:
        return default
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except Exception:
        return default


def sonraki_cikis_belge_no(faturasiz=False):
    prefix = "FIS" if faturasiz else "STS"
    yil = date.today().year
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT belge_no FROM stok_cikis_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1",
        (f"{prefix}-{yil}-%",),
    )
    row = cur.fetchone()
    conn.close()
    if row and row["belge_no"]:
        try:
            son_sayi = int(row["belge_no"].split("-")[-1])
            return f"{prefix}-{yil}-{son_sayi + 1:04d}"
        except Exception:
            pass
    return f"{prefix}-{yil}-0001"


def _apply_pending_cikis_state():
    if "cikis_pending_faturasiz" in st.session_state:
        st.session_state["cikis_faturasiz_toggle"] = st.session_state.pop("cikis_pending_faturasiz")
    if "cikis_pending_belge_no" in st.session_state:
        st.session_state["cikis_belge_no_input"] = st.session_state.pop("cikis_pending_belge_no")
    if "cikis_pending_miktar" in st.session_state:
        st.session_state["cikis_miktar_input"] = st.session_state.pop("cikis_pending_miktar")
    if "cikis_pending_fiyat" in st.session_state:
        st.session_state["cikis_fiyat_input"] = st.session_state.pop("cikis_pending_fiyat")
    if "cikis_pending_aciklama" in st.session_state:
        st.session_state["cikis_aciklama_input"] = st.session_state.pop("cikis_pending_aciklama")


def _inject_css():
    st.markdown(
        """
        <style>
        .cikis-hero {
            background: linear-gradient(135deg, #164e63 0%, #0f3d4c 100%);
            border-radius: 16px;
            padding: 14px 12px;
            color: #ffffff;
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 8px;
            margin-bottom: 14px;
            box-shadow: 0 4px 14px rgba(15, 61, 76, 0.16);
        }
        .cikis-hero-item {
            text-align: center;
            border-right: 1px solid rgba(255, 255, 255, 0.16);
            padding: 0 4px;
        }
        .cikis-hero-item:last-child {
            border-right: none;
        }
        .cikis-hero-label {
            font-size: 11px;
            color: #cbd5e1;
            margin-bottom: 3px;
            font-weight: 500;
        }
        .cikis-hero-val {
            font-size: 15px;
            font-weight: 800;
            color: #ffffff;
            white-space: nowrap;
        }
        .cikis-total-bar {
            background: #f1f5f9;
            border: 1px solid #cbd5e1;
            border-radius: 10px;
            padding: 9px 10px;
            text-align: center;
            font-size: 12px;
            font-weight: 700;
            color: #0f172a;
            margin: 8px 0 10px 0;
        }
        .cikis-kalem-row {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #164e63;
            border-radius: 10px;
            padding: 8px 10px;
            margin-bottom: 6px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 12.5px;
        }
        .cikis-son-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 14px;
            padding: 11px 12px;
            margin-bottom: 10px;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }
        .cikis-badge-ok {
            display: inline-block;
            background: #dcfce7;
            color: #15803d;
            font-size: 10px;
            font-weight: 800;
            padding: 2px 8px;
            border-radius: 6px;
            margin-bottom: 5px;
            letter-spacing: 0.3px;
        }
        .cikis-badge-fis {
            display: inline-block;
            background: #fef3c7;
            color: #b45309;
            font-size: 10px;
            font-weight: 800;
            padding: 2px 8px;
            border-radius: 6px;
            margin-bottom: 5px;
            letter-spacing: 0.3px;
        }
        .cikis-card-meta {
            font-size: 12px;
            color: #334155;
            font-weight: 600;
            margin-bottom: 3px;
        }
        .cikis-card-amt {
            font-size: 14px;
            font-weight: 800;
            color: #0f172a;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def fatura_cikis_ekrani_bileseni():
    init_db()
    _inject_css()

    if "cikis_kalemler" not in st.session_state:
        st.session_state["cikis_kalemler"] = []
    if "cikis_last_faturasiz" not in st.session_state:
        st.session_state["cikis_last_faturasiz"] = False
    if "cikis_belge_no_input" not in st.session_state:
        st.session_state["cikis_belge_no_input"] = sonraki_cikis_belge_no(False)
    if "cikis_miktar_input" not in st.session_state:
        st.session_state["cikis_miktar_input"] = "1,00"
    if "cikis_fiyat_input" not in st.session_state:
        st.session_state["cikis_fiyat_input"] = "0,00"
    if "cikis_last_stok_id" not in st.session_state:
        st.session_state["cikis_last_stok_id"] = None

    _apply_pending_cikis_state()

    conn = get_conn()
    cur = conn.cursor()

    bugun_str = date.today().strftime("%Y-%m-%d")
    cur.execute(
        "SELECT COALESCE(SUM(genel_toplam), 0) FROM stok_cikis_belgeleri WHERE islem_tarihi = ?",
        (bugun_str,),
    )
    bugun_satis = float(cur.fetchone()[0] or 0.0)

    cur.execute("SELECT COUNT(*), COALESCE(SUM(genel_toplam), 0) FROM stok_cikis_belgeleri")
    row_ozet = cur.fetchone()
    fatura_adedi = int(row_ozet[0] or 0)
    genel_satis_toplam = float(row_ozet[1] or 0.0)

    cur.execute("SELECT id, cari_kodu, unvan, grup, bakiye FROM cariler ORDER BY unvan ASC")
    cariler = cur.fetchall()

    cur.execute("SELECT id, stok_kodu, stok_adi, birim, miktar, satis_fiyati FROM stok_kartlari ORDER BY stok_adi ASC")
    stoklar = cur.fetchall()

    cur.execute("SELECT * FROM stok_cikis_belgeleri ORDER BY id DESC LIMIT 10")
    son_belgeler = cur.fetchall()
    conn.close()

    st.markdown("### Stok Satış / Fatura Çıkış")

    st.markdown(
        f'<div class="cikis-hero">'
        f'<div class="cikis-hero-item"><div class="cikis-hero-label">Bugün Satış:</div><div class="cikis-hero-val">{fmt_tl(bugun_satis)}</div></div>'
        f'<div class="cikis-hero-item"><div class="cikis-hero-label">Fatura Adedi:</div><div class="cikis-hero-val">{fatura_adedi}</div></div>'
        f'<div class="cikis-hero-item"><div class="cikis-hero-label">Genel Toplam:</div><div class="cikis-hero-val">{fmt_tl(genel_satis_toplam)}</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        top_c1, top_c2 = st.columns([1.45, 1])
        with top_c1:
            st.markdown("#### Yeni Satış Faturası")
        with top_c2:
            faturasiz = st.toggle("Faturasız Satış", key="cikis_faturasiz_toggle")

        if faturasiz != st.session_state["cikis_last_faturasiz"]:
            st.session_state["cikis_last_faturasiz"] = faturasiz
            st.session_state["cikis_pending_belge_no"] = sonraki_cikis_belge_no(faturasiz)
            st.rerun()

        b_c1, b_c2 = st.columns(2)
        with b_c1:
            belge_no = st.text_input("Fatura / Fiş No", key="cikis_belge_no_input")
        with b_c2:
            islem_tarihi = st.date_input("İşlem Tarihi", value=date.today(), format="DD.MM.YYYY", key="cikis_islem_tarihi")

        vade_c1, vade_c2 = st.columns(2)
        with vade_c1:
            vade_tarihi = st.date_input(
                "Vade Tarihi",
                value=date.today() + timedelta(days=15),
                format="DD.MM.YYYY",
                key="cikis_vade_tarihi",
            )
        with vade_c2:
            kdv_orani = 0 if faturasiz else st.selectbox("KDV Oranı (%)", [20, 10, 1, 0], index=0, key="cikis_kdv_sec")

        cari_secenekleri = ["— Müşteri / Cari Seçin —"] + [
            f"{c['unvan']} (Alacak: {fmt_tl(c['bakiye'])})" for c in cariler
        ]
        secili_cari_label = st.selectbox("Cari Hesap (Müşteri)", cari_secenekleri, key="cikis_cari_sec")
        secili_cari = None
        if secili_cari_label != "— Müşteri / Cari Seçin —":
            idx_c = cari_secenekleri.index(secili_cari_label) - 1
            secili_cari = cariler[idx_c]

        stok_secenekleri = [
            f"{s['stok_adi']} (Stok: {s['miktar']:g} {s['birim']})" for s in stoklar
        ]
        s_c1, s_c2 = st.columns([1.45, 1])
        with s_c1:
            if stok_secenekleri:
                secili_stok_label = st.selectbox("Ürün / Stok Seçin", stok_secenekleri, key="cikis_stok_sec")
                secili_stok = stoklar[stok_secenekleri.index(secili_stok_label)]
            else:
                secili_stok = None
                st.warning("Kayıtlı stok kartı bulunamadı.")

        if secili_stok is not None and st.session_state["cikis_last_stok_id"] != secili_stok["id"]:
            st.session_state["cikis_last_stok_id"] = secili_stok["id"]
            st.session_state["cikis_pending_fiyat"] = f"{float(secili_stok['satis_fiyati'] or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            st.rerun()

        with s_c2:
            st.markdown("<div style='height: 27px;'></div>", unsafe_allow_html=True)
            with st.popover("📐 m² Ölçü Hesaplayıcı", use_container_width=True):
                en_cm = st.number_input("En (cm)", min_value=0.0, value=60.0, step=5.0, key="cikis_calc_en")
                boy_cm = st.number_input("Boy (cm)", min_value=0.0, value=120.0, step=5.0, key="cikis_calc_boy")
                plaka_adet = st.number_input("Adet", min_value=1, value=1, step=1, key="cikis_calc_adet")
                hesaplanan_m2 = round((en_cm * boy_cm * plaka_adet) / 10000.0, 2)
                st.info(f"Hesaplanan Alan: **{hesaplanan_m2:.2f} m²**")
                if st.button("Miktara Aktar", type="primary", use_container_width=True, key="cikis_calc_apply"):
                    st.session_state["cikis_pending_miktar"] = f"{hesaplanan_m2:.2f}".replace(".", ",")
                    st.rerun()

        birim_etiketi = secili_stok["birim"] if secili_stok else "m²"
        m_c1, m_c2 = st.columns(2)
        with m_c1:
            miktar_str = st.text_input(f"Miktar ({birim_etiketi})", key="cikis_miktar_input")
        with m_c2:
            birim_fiyat_str = st.text_input("Birim Fiyat (₺)", key="cikis_fiyat_input")

        if st.button("＋ Kalem Ekle", type="primary", use_container_width=True, key="cikis_kalem_ekle_btn"):
            if secili_stok is None:
                st.error("Lütfen önce bir ürün seçin.")
            else:
                m_val = parse_tr_float(miktar_str, 0.0)
                f_val = parse_tr_float(birim_fiyat_str, 0.0)
                if m_val <= 0:
                    st.error("Miktar 0'dan büyük olmalıdır.")
                else:
                    satir_tutar = round(m_val * f_val, 2)
                    st.session_state["cikis_kalemler"].append(
                        {
                            "stok_id": secili_stok["id"],
                            "stok_kodu": secili_stok["stok_kodu"],
                            "stok_adi": secili_stok["stok_adi"],
                            "birim": secili_stok["birim"],
                            "miktar": m_val,
                            "birim_fiyat": f_val,
                            "tutar": satir_tutar,
                        }
                    )
                    st.session_state["cikis_pending_miktar"] = "1,00"
                    st.rerun()

        if st.session_state["cikis_kalemler"]:
            for idx, k in enumerate(st.session_state["cikis_kalemler"]):
                kc1, kc2 = st.columns([5, 1])
                with kc1:
                    st.markdown(
                        f'<div class="cikis-kalem-row">'
                        f'<span><b>{k["stok_adi"]}</b><br><small>{k["miktar"]:g} {k["birim"]} × {fmt_tl(k["birim_fiyat"])}</small></span>'
                        f'<span><b>{fmt_tl(k["tutar"])}</b></span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with kc2:
                    if st.button("🗑️", key=f"cikis_del_item_{idx}"):
                        st.session_state["cikis_kalemler"].pop(idx)
                        st.rerun()

        aciklama = st.text_input("Açıklama (Opsiyonel)", placeholder="Sevkiyat veya sipariş notu...", key="cikis_aciklama_input")

        ara_toplam = sum(item["tutar"] for item in st.session_state["cikis_kalemler"])
        if ara_toplam == 0 and secili_stok is not None:
            m_onizleme = parse_tr_float(miktar_str, 0.0)
            f_onizleme = parse_tr_float(birim_fiyat_str, 0.0)
            ara_toplam = round(m_onizleme * f_onizleme, 2)

        kdv_tutari = 0.0 if faturasiz else round(ara_toplam * (kdv_orani / 100.0), 2)
        genel_toplam = round(ara_toplam + kdv_tutari, 2)
        kdv_etiket = "KDV (%0 - Fiş)" if faturasiz else f"KDV (%{kdv_orani})"

        st.markdown(
            f'<div class="cikis-total-bar">'
            f'Ara Toplam: {fmt_tl(ara_toplam)} &nbsp;|&nbsp; {kdv_etiket}: {fmt_tl(kdv_tutari)} &nbsp;|&nbsp; Genel Toplam: {fmt_tl(genel_toplam)}'
            f'</div>',
            unsafe_allow_html=True,
        )

        btn_c1, btn_c2 = st.columns(2)
        with btn_c1:
            kaydet_tiklandi = st.button("Faturayı Kaydet", type="primary", use_container_width=True, key="cikis_kaydet_btn")
        with btn_c2:
            temizle_tiklandi = st.button("Temizle", use_container_width=True, key="cikis_temizle_btn")

        if temizle_tiklandi:
            st.session_state["cikis_kalemler"] = []
            st.session_state["cikis_pending_belge_no"] = sonraki_cikis_belge_no(faturasiz)
            st.session_state["cikis_pending_miktar"] = "1,00"
            st.session_state["cikis_pending_aciklama"] = ""
            st.rerun()

        if kaydet_tiklandi:
            kaydedilecek_kalemler = list(st.session_state["cikis_kalemler"])
            if not kaydedilecek_kalemler and secili_stok is not None:
                m_val = parse_tr_float(miktar_str, 0.0)
                f_val = parse_tr_float(birim_fiyat_str, 0.0)
                if m_val > 0:
                    kaydedilecek_kalemler.append(
                        {
                            "stok_id": secili_stok["id"],
                            "stok_kodu": secili_stok["stok_kodu"],
                            "stok_adi": secili_stok["stok_adi"],
                            "birim": secili_stok["birim"],
                            "miktar": m_val,
                            "birim_fiyat": f_val,
                            "tutar": round(m_val * f_val, 2),
                        }
                    )

            if not kaydedilecek_kalemler:
                st.error("Kaydetmek için en az bir satış kalemi girmelisiniz.")
            else:
                son_ara = round(sum(x["tutar"] for x in kaydedilecek_kalemler), 2)
                son_kdv = 0.0 if faturasiz else round(son_ara * (kdv_orani / 100.0), 2)
                son_genel = round(son_ara + son_kdv, 2)
                belge_turu = "Faturasız Satış Fişi" if faturasiz else "Satış Faturası"
                final_belge_no = (belge_no or "").strip() or sonraki_cikis_belge_no(faturasiz)
                cari_id = secili_cari["id"] if secili_cari else None
                cari_unvan = secili_cari["unvan"] if secili_cari else "Perakende Müşteri"

                try:
                    conn = get_conn()
                    cur = conn.cursor()
                    cur.execute("SELECT COUNT(*) FROM stok_cikis_belgeleri WHERE belge_no = ?", (final_belge_no,))
                    if cur.fetchone()[0] > 0:
                        final_belge_no = sonraki_cikis_belge_no(faturasiz)

                    cur.execute(
                        """
                        INSERT INTO stok_cikis_belgeleri
                        (belge_no, belge_turu, cari_id, cari_unvan, islem_tarihi, vade_tarihi, faturasiz, ara_toplam, kdv_orani, kdv_tutari, genel_toplam, aciklama)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            final_belge_no,
                            belge_turu,
                            cari_id,
                            cari_unvan,
                            islem_tarihi.strftime("%Y-%m-%d"),
                            vade_tarihi.strftime("%Y-%m-%d"),
                            1 if faturasiz else 0,
                            son_ara,
                            0 if faturasiz else kdv_orani,
                            son_kdv,
                            son_genel,
                            aciklama,
                        ),
                    )
                    belge_id = cur.lastrowid

                    for klm in kaydedilecek_kalemler:
                        cur.execute(
                            """
                            INSERT INTO stok_cikis_kalemleri
                            (belge_id, stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                belge_id,
                                klm["stok_id"],
                                klm["stok_kodu"],
                                klm["stok_adi"],
                                klm["birim"],
                                klm["miktar"],
                                klm["birim_fiyat"],
                                klm["tutar"],
                            ),
                        )
                        cur.execute(
                            "UPDATE stok_kartlari SET miktar = COALESCE(miktar, 0) - ? WHERE id = ?",
                            (klm["miktar"], klm["stok_id"]),
                        )

                    if cari_id is not None:
                        cur.execute(
                            "UPDATE cariler SET bakiye = COALESCE(bakiye, 0) + ? WHERE id = ?",
                            (son_genel, cari_id),
                        )

                    conn.commit()
                    conn.close()

                    st.session_state["cikis_kalemler"] = []
                    st.session_state["cikis_pending_belge_no"] = sonraki_cikis_belge_no(faturasiz)
                    st.session_state["cikis_pending_miktar"] = "1,00"
                    st.session_state["cikis_pending_aciklama"] = ""
                    st.success(f"{final_belge_no} numaralı satış belgesi kaydedildi ve stok/cari bakiyeleri güncellendi.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Kayıt sırasında hata oluştu: {exc}")

    st.markdown("#### Son Satış Faturaları")
    if not son_belgeler:
        st.info("Henüz kayıtlı satış faturası veya fişi bulunmuyor.")
    else:
        for i in range(0, len(son_belgeler), 2):
            cols = st.columns(2)
            for j in range(2):
                if i + j < len(son_belgeler):
                    b = son_belgeler[i + j]
                    badge_cls = "cikis-badge-fis" if int(b["faturasiz"] or 0) == 1 else "cikis-badge-ok"
                    badge_txt = "FİŞ • ONAYLANDI" if int(b["faturasiz"] or 0) == 1 else "ONAYLANDI"
                    with cols[j]:
                        st.markdown(
                            f'<div class="cikis-son-card">'
                            f'<div class="{badge_cls}">{badge_txt}</div>'
                            f'<div class="cikis-card-meta">{b["belge_no"]} • {b["cari_unvan"]}</div>'
                            f'<div class="cikis-card-amt">{fmt_tl(b["genel_toplam"])}</div>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                        if st.button("Belgeyi Sil", key=f"cikis_del_doc_{b['id']}", use_container_width=True):
                            conn = get_conn()
                            cur = conn.cursor()
                            cur.execute("SELECT stok_id, miktar FROM stok_cikis_kalemleri WHERE belge_id = ?", (b["id"],))
                            for eski_k in cur.fetchall():
                                cur.execute(
                                    "UPDATE stok_kartlari SET miktar = COALESCE(miktar, 0) + ? WHERE id = ?",
                                    (eski_k["miktar"], eski_k["stok_id"]),
                                )
                            if b["cari_id"] is not None:
                                cur.execute(
                                    "UPDATE cariler SET bakiye = COALESCE(bakiye, 0) - ? WHERE id = ?",
                                    (b["genel_toplam"], b["cari_id"]),
                                )
                            cur.execute("DELETE FROM stok_cikis_kalemleri WHERE belge_id = ?", (b["id"],))
                            cur.execute("DELETE FROM stok_cikis_belgeleri WHERE id = ?", (b["id"],))
                            conn.commit()
                            conn.close()
                            st.rerun()


if __name__ == "__main__":
    fatura_cikis_ekrani_bileseni()
