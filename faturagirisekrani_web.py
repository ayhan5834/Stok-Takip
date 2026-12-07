import os
import sqlite3
from datetime import date, datetime, timedelta
import streamlit as st

DB_PATH = "stok_takip.db"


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
            belge_turu TEXT DEFAULT 'İrsaliye',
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
            "belge_turu": "TEXT DEFAULT 'İrsaliye'",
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


def parse_tr_float(text, default=0.0):
    if text is None:
        return default
    if isinstance(text, (int, float)):
        return float(text)
    cleaned = str(text).strip().replace("₺", "").replace(" ", "")
    if not cleaned:
        return default
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return default


def sonraki_belge_no(irsaliyeli=True):
    prefix = "IRS" if irsaliyeli else "ALS"
    yil = date.today().year
    like_pattern = f"{prefix}-{yil}-%"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT belge_no FROM stok_giris_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1",
        (like_pattern,),
    )
    row = cur.fetchone()
    conn.close()
    sira = 1
    if row and row["belge_no"]:
        parts = str(row["belge_no"]).split("-")
        if len(parts) == 3 and parts[2].isdigit():
            sira = int(parts[2]) + 1
    return f"{prefix}-{yil}-{sira:04d}"


def get_cariler():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, COALESCE(cari_kodu, '') AS cari_kodu, unvan,
               COALESCE(grup, 'Tedarikçi') AS grup, COALESCE(bakiye, 0.0) AS bakiye
        FROM cariler
        ORDER BY CASE WHEN COALESCE(grup, '') LIKE '%Tedarik%' THEN 0 ELSE 1 END, unvan ASC
        """
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def get_stoklar():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, COALESCE(stok_kodu, '') AS stok_kodu, stok_adi,
               COALESCE(birim, 'm²') AS birim, COALESCE(miktar, 0.0) AS miktar,
               COALESCE(alis_fiyati, 0.0) AS alis_fiyati
        FROM stok_kartlari
        ORDER BY stok_adi ASC
        """
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def get_ozet_ve_gecmis():
    bugun_str = date.today().strftime("%Y-%m-%d")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT COALESCE(SUM(genel_toplam), 0.0) FROM stok_giris_belgeleri WHERE islem_tarihi = ?",
        (bugun_str,),
    )
    bugun_giris = float(cur.fetchone()[0] or 0.0)

    cur.execute("SELECT COUNT(*), COALESCE(SUM(genel_toplam), 0.0) FROM stok_giris_belgeleri")
    row_all = cur.fetchone()
    belge_adedi = int(row_all[0] or 0)
    genel_toplam = float(row_all[1] or 0.0)

    cur.execute(
        """
        SELECT id, belge_no, belge_turu, islem_tarihi, cari_unvan, genel_toplam, durum
        FROM stok_giris_belgeleri
        ORDER BY id DESC
        LIMIT 8
        """
    )
    son_belgeler = [dict(r) for r in cur.fetchall()]
    conn.close()
    return bugun_giris, belge_adedi, genel_toplam, son_belgeler


def belgeyi_veritabanina_kaydet(
    belge_no,
    irsaliyeli,
    islem_tarihi,
    vade_tarihi,
    cari_id,
    cari_unvan,
    kalemler,
    kdv_orani,
):
    ara_toplam = sum(float(k["tutar"]) for k in kalemler)
    kdv_tutari = round(ara_toplam * (kdv_orani / 100.0), 2)
    genel_toplam = round(ara_toplam + kdv_tutari, 2)
    belge_turu = "İrsaliye" if irsaliyeli else "Alış Faturası"

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO stok_giris_belgeleri (
                belge_no, belge_turu, islem_tarihi, vade_tarihi,
                cari_id, cari_unvan, ara_toplam, kdv_orani,
                kdv_tutari, genel_toplam, durum, olusturma_zamani
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'STOK İŞLENDİ', ?)
            """,
            (
                belge_no,
                belge_turu,
                islem_tarihi.strftime("%Y-%m-%d"),
                vade_tarihi.strftime("%Y-%m-%d"),
                cari_id,
                cari_unvan,
                round(ara_toplam, 2),
                kdv_orani,
                kdv_tutari,
                genel_toplam,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        belge_id = cur.lastrowid

        for k in kalemler:
            cur.execute(
                """
                INSERT INTO stok_giris_kalemleri (
                    belge_id, stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    belge_id,
                    k["stok_id"],
                    k["stok_kodu"],
                    k["stok_adi"],
                    k["birim"],
                    float(k["miktar"]),
                    float(k["birim_fiyat"]),
                    float(k["tutar"]),
                ),
            )
            if k["stok_id"]:
                cur.execute(
                    """
                    UPDATE stok_kartlari
                    SET miktar = COALESCE(miktar, 0.0) + ?,
                        alis_fiyati = ?
                    WHERE id = ?
                    """,
                    (float(k["miktar"]), float(k["birim_fiyat"]), k["stok_id"]),
                )

        if cari_id:
            cur.execute(
                "UPDATE cariler SET bakiye = COALESCE(bakiye, 0.0) - ? WHERE id = ?",
                (genel_toplam, cari_id),
            )

        conn.commit()
        return True, f"{belge_no} başarıyla kaydedildi ve stoklara işlendi."
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, f"{belge_no} belge numarası zaten kayıtlı. Lütfen yeni numara girin."
    except Exception as exc:
        conn.rollback()
        return False, f"Kayıt sırasında hata oluştu: {exc}"
    finally:
        conn.close()


def apply_styles():
    st.markdown(
        """
        <style>
        .sg-hero-box {
            background: linear-gradient(135deg, #0b4f5c 0%, #12697a 100%);
            border-radius: 16px;
            padding: 14px 12px;
            color: #ffffff;
            margin-bottom: 14px;
            box-shadow: 0 4px 14px rgba(11, 79, 92, 0.18);
        }
        .sg-hero-grid {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
        }
        .sg-hero-col {
            flex: 1;
            text-align: center;
            border-right: 1px solid rgba(255,255,255,0.2);
            padding: 0 4px;
        }
        .sg-hero-col:last-child {
            border-right: none;
        }
        .sg-hero-lbl {
            font-size: 11px;
            opacity: 0.88;
            margin-bottom: 3px;
        }
        .sg-hero-val {
            font-size: 15px;
            font-weight: 700;
            letter-spacing: -0.2px;
        }
        .sg-total-strip {
            background: #e9f2f4;
            border: 1px solid #c5dce0;
            border-radius: 10px;
            padding: 9px 12px;
            font-size: 12.5px;
            font-weight: 600;
            color: #0b4f5c;
            text-align: center;
            margin: 10px 0 12px 0;
        }
        .sg-hist-card {
            background: #ffffff;
            border: 1px solid #e1e8ec;
            border-radius: 14px;
            padding: 12px;
            margin-bottom: 10px;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }
        .sg-badge-ok {
            display: inline-block;
            background: #22a06b;
            color: #ffffff;
            font-size: 10.5px;
            font-weight: 700;
            padding: 3px 9px;
            border-radius: 999px;
            margin-bottom: 6px;
        }
        .sg-hist-no {
            font-size: 13px;
            font-weight: 700;
            color: #1e293b;
        }
        .sg-hist-sub {
            font-size: 12px;
            color: #475569;
            margin-top: 2px;
        }
        .sg-hist-amt {
            font-size: 14px;
            font-weight: 800;
            color: #0b4f5c;
            margin-top: 4px;
        }
        .sg-item-row {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 8px 10px;
            margin-bottom: 6px;
            font-size: 12.5px;
            color: #1e293b;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def fatura_giris_ekrani_bileseni():
    init_db()
    apply_styles()

    if "giris_kalemler" not in st.session_state:
        st.session_state["giris_kalemler"] = []
    if "giris_irsaliyeli" not in st.session_state:
        st.session_state["giris_irsaliyeli"] = True
    if "giris_belge_no_input" not in st.session_state:
        st.session_state["giris_belge_no_input"] = sonraki_belge_no(True)
    if "giris_miktar_input" not in st.session_state:
        st.session_state["giris_miktar_input"] = "1,00"
    if "giris_fiyat_input" not in st.session_state:
        st.session_state["giris_fiyat_input"] = "0,00"
    if "giris_son_stok_id" not in st.session_state:
        st.session_state["giris_son_stok_id"] = None

    # Bekleyen state guncellemelerini widget'lar olusturulmadan ONCE uygula
    if "giris_pending_belge_no" in st.session_state:
        st.session_state["giris_belge_no_input"] = st.session_state.pop("giris_pending_belge_no")
    if "giris_pending_miktar" in st.session_state:
        st.session_state["giris_miktar_input"] = st.session_state.pop("giris_pending_miktar")
    if "giris_pending_fiyat" in st.session_state:
        st.session_state["giris_fiyat_input"] = st.session_state.pop("giris_pending_fiyat")

    if "giris_bildirim" in st.session_state:
        tur, mesaj = st.session_state.pop("giris_bildirim")
        if tur == "ok":
            st.success(mesaj)
        else:
            st.error(mesaj)

    bugun_giris, belge_adedi, genel_toplam, son_belgeler = get_ozet_ve_gecmis()

    st.markdown("### Stok Giriş / İrsaliye & Alış Faturası")
    st.markdown(
        f'<div class="sg-hero-box"><div class="sg-hero-grid">'
        f'<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün Giriş:</div><div class="sg-hero-val">₺ {format_tr(bugun_giris)}</div></div>'
        f'<div class="sg-hero-col"><div class="sg-hero-lbl">Belge Adedi:</div><div class="sg-hero-val">{belge_adedi}</div></div>'
        f'<div class="sg-hero-col"><div class="sg-hero-lbl">Genel Toplam:</div><div class="sg-hero-val">₺ {format_tr(genel_toplam)}</div></div>'
        f'</div></div>',
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        c_head, c_tog = st.columns([1.45, 1.0])
        with c_head:
            st.markdown("#### Yeni Stok Girişi / İrsaliye")
        with c_tog:
            onceki_mod = st.session_state["giris_irsaliyeli"]
            yeni_mod = st.toggle("İrsaliyeli Giriş", value=onceki_mod, key="giris_irsaliye_toggle")
            if yeni_mod != onceki_mod:
                st.session_state["giris_irsaliyeli"] = yeni_mod
                st.session_state["giris_pending_belge_no"] = sonraki_belge_no(yeni_mod)
                st.rerun()

        c1, c2 = st.columns(2)
        with c1:
            belge_no = st.text_input("Belge / İrsaliye No", key="giris_belge_no_input")
        with c2:
            islem_tarihi = st.date_input("İşlem Tarihi", value=date.today(), format="DD.MM.YYYY", key="giris_islem_tar")

        c3, c4 = st.columns(2)
        with c3:
            vade_tarihi = st.date_input(
                "Vade Tarihi",
                value=date.today() + timedelta(days=15),
                format="DD.MM.YYYY",
                key="giris_vade_tar",
            )
        with c4:
            kdv_secenek = [0, 10, 20]
            varsayilan_idx = 0 if st.session_state["giris_irsaliyeli"] else 2
            kdv_orani = st.selectbox(
                "KDV Oranı (%)",
                options=kdv_secenek,
                index=varsayilan_idx,
                format_func=lambda x: f"%{x} {'(İrsaliye)' if x == 0 else ''}".strip(),
                key="giris_kdv_sec",
            )

        cariler = get_cariler()
        cari_secenekleri = ["— Tedarikçi / Cari Seçin —"] + [
            f"{c['unvan']} ({'Borç' if c['bakiye'] < 0 else 'Bakiye'}: ₺ {format_tr(abs(c['bakiye']))})"
            for c in cariler
        ]
        secili_cari_idx = st.selectbox(
            "Tedarikçi / Cari Seçin",
            options=range(len(cari_secenekleri)),
            format_func=lambda i: cari_secenekleri[i],
            key="giris_cari_sec",
        )
        secili_cari = cariler[secili_cari_idx - 1] if secili_cari_idx > 0 else None

        stoklar = get_stoklar()
        if not stoklar:
            st.warning("Kayıtlı stok kartı bulunamadı. Önce Stok Kartı Ekle ekranından ürün tanımlayın.")
            secili_stok = None
        else:
            stok_etiketleri = [
                f"{s['stok_adi']} (Mevcut: {format_tr(s['miktar'])} {s['birim']})" for s in stoklar
            ]
            secili_stok_idx = st.selectbox(
                "Ürün / Stok Seçin",
                options=range(len(stoklar)),
                format_func=lambda i: stok_etiketleri[i],
                key="giris_stok_sec",
            )
            secili_stok = stoklar[secili_stok_idx]
            if st.session_state["giris_son_stok_id"] != secili_stok["id"]:
                st.session_state["giris_son_stok_id"] = secili_stok["id"]
                if float(secili_stok["alis_fiyati"] or 0.0) > 0:
                    st.session_state["giris_pending_fiyat"] = format_tr(secili_stok["alis_fiyati"])
                    st.rerun()

        with st.expander("📐 m² Ölçü Hesaplayıcı (En × Boy × Adet)"):
            m1, m2, m3 = st.columns(3)
            with m1:
                en_cm = st.number_input("En (cm)", min_value=0.0, value=60.0, step=5.0, key="giris_en_cm")
            with m2:
                boy_cm = st.number_input("Boy (cm)", min_value=0.0, value=120.0, step=5.0, key="giris_boy_cm")
            with m3:
                plaka_adet = st.number_input("Plaka Adedi", min_value=1, value=10, step=1, key="giris_plaka_adet")
            hesaplanan_m2 = round((en_cm / 100.0) * (boy_cm / 100.0) * plaka_adet, 2)
            st.caption(f"Hesaplanan Alan: **{format_tr(hesaplanan_m2)} m²**")
            if st.button("Hesaplanan m² Değerini Miktara Aktar", use_container_width=True, key="giris_m2_aktar"):
                st.session_state["giris_pending_miktar"] = format_tr(hesaplanan_m2)
                st.rerun()

        birim_etiket = secili_stok["birim"] if secili_stok else "m²"
        k1, k2 = st.columns(2)
        with k1:
            miktar_str = st.text_input(f"Miktar ({birim_etiket})", key="giris_miktar_input")
        with k2:
            fiyat_str = st.text_input("Birim Alış Fiyatı (₺)", key="giris_fiyat_input")

        if st.button("+ Kalem Ekle", type="primary", use_container_width=True, key="giris_kalem_ekle_btn"):
            if not secili_stok:
                st.error("Lütfen geçerli bir stok kartı seçin.")
            else:
                miktar_val = parse_tr_float(miktar_str, 0.0)
                fiyat_val = parse_tr_float(fiyat_str, 0.0)
                if miktar_val <= 0:
                    st.error("Miktar sıfırdan büyük olmalıdır.")
                else:
                    tutar_val = round(miktar_val * fiyat_val, 2)
                    st.session_state["giris_kalemler"].append(
                        {
                            "stok_id": secili_stok["id"],
                            "stok_kodu": secili_stok["stok_kodu"],
                            "stok_adi": secili_stok["stok_adi"],
                            "birim": secili_stok["birim"],
                            "miktar": miktar_val,
                            "birim_fiyat": fiyat_val,
                            "tutar": tutar_val,
                        }
                    )
                    st.session_state["giris_pending_miktar"] = "1,00"
                    st.rerun()

        kalemler = st.session_state["giris_kalemler"]
        if kalemler:
            st.markdown("**Belge Kalemleri**")
            for idx, klm in enumerate(kalemler):
                rk1, rk2 = st.columns([4.5, 1.0])
                with rk1:
                    st.markdown(
                        f'<div class="sg-item-row"><b>{klm["stok_adi"]}</b><br>'
                        f'{format_tr(klm["miktar"])} {klm["birim"]} × ₺ {format_tr(klm["birim_fiyat"])} = '
                        f'<b>₺ {format_tr(klm["tutar"])}</b></div>',
                        unsafe_allow_html=True,
                    )
                with rk2:
                    if st.button("Sil", key=f"giris_klm_sil_{idx}", use_container_width=True):
                        st.session_state["giris_kalemler"].pop(idx)
                        st.rerun()

        ara_toplam = sum(float(k["tutar"]) for k in kalemler)
        kdv_tutari = round(ara_toplam * (kdv_orani / 100.0), 2)
        belge_genel_toplam = round(ara_toplam + kdv_tutari, 2)

        st.markdown(
            f'<div class="sg-total-strip">'
            f'Ara Toplam: ₺ {format_tr(ara_toplam)} | KDV (%{kdv_orani}): ₺ {format_tr(kdv_tutari)} | '
            f'Genel Toplam: ₺ {format_tr(belge_genel_toplam)}'
            f'</div>',
            unsafe_allow_html=True,
        )

        b1, b2 = st.columns(2)
        with b1:
            if st.button("Girişi Kaydet", type="primary", use_container_width=True, key="giris_kaydet_btn"):
                temiz_belge_no = str(belge_no or "").strip()
                if not temiz_belge_no:
                    st.error("Belge / İrsaliye numarası boş bırakılamaz.")
                elif not kalemler:
                    st.error("Kaydetmek için en az bir stok kalemi ekleyin.")
                else:
                    ok, msg = belgeyi_veritabanina_kaydet(
                        belge_no=temiz_belge_no,
                        irsaliyeli=st.session_state["giris_irsaliyeli"],
                        islem_tarihi=islem_tarihi,
                        vade_tarihi=vade_tarihi,
                        cari_id=secili_cari["id"] if secili_cari else None,
                        cari_unvan=secili_cari["unvan"] if secili_cari else "Genel Tedarikçi",
                        kalemler=kalemler,
                        kdv_orani=kdv_orani,
                    )
                    if ok:
                        st.session_state["giris_kalemler"] = []
                        st.session_state["giris_pending_belge_no"] = sonraki_belge_no(
                            st.session_state["giris_irsaliyeli"]
                        )
                        st.session_state["giris_bildirim"] = ("ok", msg)
                        st.rerun()
                    else:
                        st.error(msg)
        with b2:
            if st.button("Temizle", use_container_width=True, key="giris_temizle_btn"):
                st.session_state["giris_kalemler"] = []
                st.session_state["giris_pending_miktar"] = "1,00"
                st.session_state["giris_pending_belge_no"] = sonraki_belge_no(
                    st.session_state["giris_irsaliyeli"]
                )
                st.rerun()

    st.markdown("#### Son Stok Girişleri")
    if not son_belgeler:
        st.info("Henüz kaydedilmiş stok girişi veya alış faturası bulunmuyor.")
    else:
        for i in range(0, len(son_belgeler), 2):
            cols = st.columns(2)
            for j in range(2):
                if i + j < len(son_belgeler):
                    b = son_belgeler[i + j]
                    with cols[j]:
                        st.markdown(
                            f'<div class="sg-hist-card">'
                            f'<span class="sg-badge-ok">{b["durum"]}</span>'
                            f'<div class="sg-hist-no">{b["belge_no"]}</div>'
                            f'<div class="sg-hist-sub">• {b["cari_unvan"] or "Genel Tedarikçi"}</div>'
                            f'<div class="sg-hist-amt">• ₺ {format_tr(b["genel_toplam"])}</div>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Giriş / İrsaliye", layout="centered")
    fatura_giris_ekrani_bileseni()
