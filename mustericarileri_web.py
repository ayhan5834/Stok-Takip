import os
import sqlite3
import pandas as pd
import streamlit as st

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stok_takip.db")


def _get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


def _normalize_text(val):
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() == "none" else s


def _get_table_columns(c):
    return {row[1]: row for row in c.execute("PRAGMA table_info(cariler)").fetchall()}


def init_cari_db():
    conn = _get_conn()
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS cariler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cari_kodu TEXT UNIQUE,
            grubu TEXT DEFAULT 'GENEL',
            ticari_unvan TEXT NOT NULL,
            unvan TEXT,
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
        """
    )
    mevcut_sutunlar = _get_table_columns(c)
    gerekli_sutunlar = {
        "cari_kodu": "TEXT",
        "grubu": "TEXT DEFAULT 'GENEL'",
        "ticari_unvan": "TEXT",
        "unvan": "TEXT",
        "yetkili_kisi": "TEXT",
        "vergi_dairesi": "TEXT",
        "vergi_no": "TEXT",
        "telefon": "TEXT",
        "eposta": "TEXT",
        "il": "TEXT",
        "ilce": "TEXT",
        "mahalle": "TEXT",
        "cadde": "TEXT",
        "sokak": "TEXT",
        "kapi_no": "TEXT",
        "bakiye": "REAL DEFAULT 0.0",
    }
    for sutun, tip in gerekli_sutunlar.items():
        if sutun not in mevcut_sutunlar:
            c.execute(f"ALTER TABLE cariler ADD COLUMN {sutun} {tip}")

    mevcut_sutunlar = _get_table_columns(c)

    # 'None' metnine dönüşmüş değerleri temizle
    c.execute(
        "UPDATE cariler SET ticari_unvan = '' WHERE LOWER(TRIM(COALESCE(ticari_unvan, ''))) = 'none'"
    )
    if "unvan" in mevcut_sutunlar:
        c.execute(
            "UPDATE cariler SET unvan = '' WHERE LOWER(TRIM(COALESCE(unvan, ''))) = 'none'"
        )
        c.execute(
            """
            UPDATE cariler
            SET unvan = COALESCE(NULLIF(TRIM(ticari_unvan), ''), '')
            WHERE unvan IS NULL OR TRIM(unvan) = ''
            """
        )
        c.execute(
            """
            UPDATE cariler
            SET ticari_unvan = COALESCE(NULLIF(TRIM(unvan), ''), '')
            WHERE ticari_unvan IS NULL OR TRIM(ticari_unvan) = ''
            """
        )

    conn.commit()
    conn.close()


def _generate_next_code_from_cursor(c):
    c.execute("SELECT cari_kodu FROM cariler WHERE cari_kodu IS NOT NULL")
    rows = c.fetchall()
    used_nums = set()
    used_codes = set()
    max_num = 0
    for row in rows:
        kod = _normalize_text(row[0])
        if kod:
            used_codes.add(kod.upper())
        rakamlar = "".join(filter(str.isdigit, kod))
        if rakamlar:
            try:
                n = int(rakamlar)
                used_nums.add(n)
                if n > max_num:
                    max_num = n
            except Exception:
                pass

    aday = max_num + 1
    while True:
        aday_kod = f"CR-{aday:04d}"
        if aday not in used_nums and aday_kod.upper() not in used_codes:
            return aday_kod
        aday += 1


def get_next_cari_kodu():
    conn = _get_conn()
    c = conn.cursor()
    try:
        return _generate_next_code_from_cursor(c)
    finally:
        conn.close()


def get_all_cariler():
    conn = _get_conn()
    df = pd.read_sql_query("SELECT * FROM cariler ORDER BY id DESC", conn)
    conn.close()
    if not df.empty:
        if "ticari_unvan" not in df.columns and "unvan" in df.columns:
            df["ticari_unvan"] = df["unvan"]
        elif "ticari_unvan" in df.columns and "unvan" in df.columns:
            df["ticari_unvan"] = df.apply(
                lambda r: _normalize_text(r.get("ticari_unvan")) or _normalize_text(r.get("unvan")),
                axis=1,
            )
    return df


def add_cari(
    cari_kodu,
    grubu,
    ticari_unvan,
    yetkili_kisi,
    vergi_dairesi,
    vergi_no,
    telefon,
    eposta,
    il,
    ilce,
    mahalle,
    cadde,
    sokak,
    kapi_no,
):
    conn = _get_conn()
    c = conn.cursor()
    try:
        unvan_temiz = _normalize_text(ticari_unvan)
        if not unvan_temiz:
            return False, "Lütfen Ticari Ünvan alanını doldurun."

        mevcut_sutunlar = _get_table_columns(c)
        has_unvan = "unvan" in mevcut_sutunlar
        has_ticari_unvan = "ticari_unvan" in mevcut_sutunlar

        kod_adayi = _normalize_text(cari_kodu) or _generate_next_code_from_cursor(c)
        last_err = None

        for _ in range(100):
            try:
                alan_degerleri = {
                    "cari_kodu": kod_adayi,
                    "grubu": _normalize_text(grubu) or "GENEL",
                    "yetkili_kisi": _normalize_text(yetkili_kisi),
                    "vergi_dairesi": _normalize_text(vergi_dairesi),
                    "vergi_no": _normalize_text(vergi_no),
                    "telefon": _normalize_text(telefon),
                    "eposta": _normalize_text(eposta),
                    "il": _normalize_text(il),
                    "ilce": _normalize_text(ilce),
                    "mahalle": _normalize_text(mahalle),
                    "cadde": _normalize_text(cadde),
                    "sokak": _normalize_text(sokak),
                    "kapi_no": _normalize_text(kapi_no),
                    "bakiye": 0.0,
                }
                if has_ticari_unvan:
                    alan_degerleri["ticari_unvan"] = unvan_temiz
                if has_unvan:
                    alan_degerleri["unvan"] = unvan_temiz

                kolon_adlari = [k for k in alan_degerleri.keys() if k in mevcut_sutunlar]
                placeholders = ", ".join(["?"] * len(kolon_adlari))
                kolon_sql = ", ".join(kolon_adlari)
                params = [alan_degerleri[k] for k in kolon_adlari]

                c.execute(
                    f"INSERT INTO cariler ({kolon_sql}) VALUES ({placeholders})",
                    params,
                )
                conn.commit()
                return True, f"Cari hesap başarıyla kaydedildi. (Cari Kodu: {kod_adayi})"
            except sqlite3.IntegrityError as e:
                last_err = str(e)
                if "UNIQUE" in last_err.upper() or "cari_kodu" in last_err.lower():
                    kod_adayi = _generate_next_code_from_cursor(c)
                else:
                    return False, f"Kayıt kısıtlaması hatası: {last_err}"
        return False, f"Otomatik cari kodu üretilemedi! ({last_err or 'Bilinmeyen çakışma'})"
    except Exception as e:
        return False, f"Hata oluştu: {e}"
    finally:
        conn.close()


def update_cari(
    cari_id,
    cari_kodu,
    grubu,
    ticari_unvan,
    yetkili_kisi,
    vergi_dairesi,
    vergi_no,
    telefon,
    eposta,
    il,
    ilce,
    mahalle,
    cadde,
    sokak,
    kapi_no,
):
    conn = _get_conn()
    c = conn.cursor()
    try:
        unvan_temiz = _normalize_text(ticari_unvan)
        if not unvan_temiz:
            return False, "Lütfen Ticari Ünvan alanını doldurun."

        mevcut_sutunlar = _get_table_columns(c)
        has_unvan = "unvan" in mevcut_sutunlar
        has_ticari_unvan = "ticari_unvan" in mevcut_sutunlar

        guncel_alanlar = {
            "cari_kodu": _normalize_text(cari_kodu),
            "grubu": _normalize_text(grubu) or "GENEL",
            "yetkili_kisi": _normalize_text(yetkili_kisi),
            "vergi_dairesi": _normalize_text(vergi_dairesi),
            "vergi_no": _normalize_text(vergi_no),
            "telefon": _normalize_text(telefon),
            "eposta": _normalize_text(eposta),
            "il": _normalize_text(il),
            "ilce": _normalize_text(ilce),
            "mahalle": _normalize_text(mahalle),
            "cadde": _normalize_text(cadde),
            "sokak": _normalize_text(sokak),
            "kapi_no": _normalize_text(kapi_no),
        }
        if has_ticari_unvan:
            guncel_alanlar["ticari_unvan"] = unvan_temiz
        if has_unvan:
            guncel_alanlar["unvan"] = unvan_temiz

        kolon_adlari = [k for k in guncel_alanlar.keys() if k in mevcut_sutunlar]
        set_sql = ", ".join([f"{k}=?" for k in kolon_adlari])
        params = [guncel_alanlar[k] for k in kolon_adlari] + [cari_id]

        c.execute(f"UPDATE cariler SET {set_sql} WHERE id=?", params)
        conn.commit()
        return True, "Cari hesap güncellendi."
    except sqlite3.IntegrityError as e:
        err_msg = str(e)
        if "UNIQUE" in err_msg.upper() or "cari_kodu" in err_msg.lower():
            return False, "Bu cari kodu başka bir kayıtta kullanılıyor!"
        return False, f"Güncelleme kısıtlaması hatası: {err_msg}"
    except Exception as e:
        return False, f"Güncelleme hatası: {e}"
    finally:
        conn.close()


def delete_cari(cari_id):
    conn = _get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM cariler WHERE id=?", (cari_id,))
    conn.commit()
    conn.close()


def format_tl(val):
    try:
        v = float(val)
    except Exception:
        v = 0.0
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"₺ {s}"


def cari_hesaplar_bileseni():
    init_cari_db()

    st.markdown(
        """
        <style>
        .cari-hero-box {
            background: linear-gradient(135deg, #164e59 0%, #1d6370 100%);
            border-radius: 16px;
            padding: 18px 16px;
            color: #ffffff;
            margin-bottom: 14px;
            box-shadow: 0 6px 18px rgba(22, 78, 89, 0.22);
        }
        .cari-hero-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 8px;
            text-align: center;
        }
        .cari-hero-item {
            padding: 4px;
        }
        .cari-hero-label {
            font-size: 13px;
            color: #d2eaee;
            font-weight: 600;
            margin-bottom: 4px;
        }
        .cari-hero-val {
            font-size: 26px;
            font-weight: 800;
            color: #ffffff;
            line-height: 1.1;
        }
        .form-sec-title {
            font-size: 13px;
            font-weight: 800;
            color: #164e59;
            margin: 10px 0 6px 0;
            letter-spacing: 0.2px;
        }
        div[data-testid="stForm"] label {
            white-space: nowrap !important;
            font-size: 12.5px !important;
        }
        div[data-testid="stForm"] div[data-baseweb="select"] > div {
            min-width: 0 !important;
        }
        div[data-testid="stForm"] div[data-baseweb="select"] span {
            white-space: nowrap !important;
            overflow: visible !important;
            text-overflow: clip !important;
            font-size: 12.5px !important;
        }
        .cari-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 14px;
            padding: 12px 13px;
            margin-bottom: 10px;
            box-shadow: 0 3px 10px rgba(15, 23, 42, 0.05);
        }
        .badge-musteri {
            display: inline-block;
            background: #278046;
            color: #ffffff;
            font-size: 10px;
            font-weight: 800;
            padding: 3px 9px;
            border-radius: 6px;
            letter-spacing: 0.4px;
            margin-bottom: 7px;
        }
        .badge-tedarikci {
            display: inline-block;
            background: #b5891d;
            color: #ffffff;
            font-size: 10px;
            font-weight: 800;
            padding: 3px 9px;
            border-radius: 6px;
            letter-spacing: 0.4px;
            margin-bottom: 7px;
        }
        .badge-genel {
            display: inline-block;
            background: #164e59;
            color: #ffffff;
            font-size: 10px;
            font-weight: 800;
            padding: 3px 9px;
            border-radius: 6px;
            letter-spacing: 0.4px;
            margin-bottom: 7px;
        }
        .cari-title {
            font-size: 15px;
            font-weight: 800;
            color: #0f172a;
            margin-bottom: 3px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .cari-loc {
            font-size: 12.5px;
            color: #475569;
            margin-bottom: 8px;
        }
        .bal-alacak {
            display: inline-block;
            background: #e6f4ea;
            color: #1e6e3a;
            font-size: 12px;
            font-weight: 800;
            padding: 4px 8px;
            border-radius: 6px;
        }
        .bal-borc {
            display: inline-block;
            background: #fce8e6;
            color: #b3261e;
            font-size: 12px;
            font-weight: 800;
            padding: 4px 8px;
            border-radius: 6px;
        }
        .bal-notr {
            display: inline-block;
            background: #f1f5f9;
            color: #475569;
            font-size: 12px;
            font-weight: 700;
            padding: 4px 8px;
            border-radius: 6px;
        }
        div[data-testid="stFormSubmitButton"] > button {
            background-color: #164e59 !important;
            color: #ffffff !important;
            border: none !important;
            border-radius: 10px !important;
            font-weight: 700 !important;
            padding: 0.55rem 1rem !important;
        }
        div[data-testid="stFormSubmitButton"] > button:hover {
            background-color: #113d46 !important;
            color: #ffffff !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    df = get_all_cariler()
    toplam_cari = len(df)
    musteri_sayisi = int((df["grubu"].fillna("").str.upper() == "MÜŞTERİ").sum()) if not df.empty else 0
    tedarikci_sayisi = int((df["grubu"].fillna("").str.upper() == "TEDARİKÇİ").sum()) if not df.empty else 0

    st.markdown(
        f"""
        <div class="cari-hero-box">
            <div class="cari-hero-grid">
                <div class="cari-hero-item">
                    <div class="cari-hero-label">Toplam Cari:</div>
                    <div class="cari-hero-val">{toplam_cari}</div>
                </div>
                <div class="cari-hero-item">
                    <div class="cari-hero-label">Müşteri:</div>
                    <div class="cari-hero-val">{musteri_sayisi}</div>
                </div>
                <div class="cari-hero-item">
                    <div class="cari-hero-label">Tedarikçi:</div>
                    <div class="cari-hero-val">{tedarikci_sayisi}</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if "edit_cari_id" not in st.session_state:
        st.session_state.edit_cari_id = None

    edit_row = None
    if st.session_state.edit_cari_id is not None and not df.empty:
        matched = df[df["id"] == st.session_state.edit_cari_id]
        if not matched.empty:
            edit_row = matched.iloc[0]

    otomatik_kod = get_next_cari_kodu()

    expander_label = "✏️ Cari Hesabı Düzenle" if edit_row is not None else "Yeni Cari Hesap Ekle"
    with st.expander(expander_label, expanded=True):
        with st.form("cari_kayit_formu", clear_on_submit=(edit_row is None)):
            st.markdown('<div class="form-sec-title">1. Temel Bilgiler</div>', unsafe_allow_html=True)
            t1_a, t1_b = st.columns([1, 1], gap="small")
            with t1_a:
                default_kod = _normalize_text(edit_row["cari_kodu"]) if edit_row is not None else otomatik_kod
                st.text_input("Cari Kodu", value=default_kod or otomatik_kod, disabled=True)
            with t1_b:
                gruplar = ["MÜŞTERİ", "TEDARİKÇİ", "GENEL"]
                edit_grp = _normalize_text(edit_row["grubu"]).upper() if edit_row is not None else ""
                def_grp_idx = gruplar.index(edit_grp) if edit_grp in gruplar else 0
                grubu = st.selectbox("Grubu", gruplar, index=def_grp_idx)

            u1_a, u1_b = st.columns([1.2, 1], gap="small")
            with u1_a:
                edit_unvan_val = (
                    _normalize_text(edit_row.get("ticari_unvan")) or _normalize_text(edit_row.get("unvan"))
                    if edit_row is not None
                    else ""
                )
                ticari_unvan = st.text_input(
                    "Ticari Ünvan *",
                    value=edit_unvan_val,
                    placeholder="Firma veya kişi adı",
                )
            with u1_b:
                yetkili_kisi = st.text_input(
                    "Yetkili Kişi",
                    value=_normalize_text(edit_row["yetkili_kisi"]) if edit_row is not None else "",
                )

            st.markdown('<div class="form-sec-title">2. Vergi & İletişim</div>', unsafe_allow_html=True)
            v1_a, v1_b = st.columns([1, 1], gap="small")
            with v1_a:
                vergi_dairesi = st.text_input(
                    "Vergi Dairesi",
                    value=_normalize_text(edit_row["vergi_dairesi"]) if edit_row is not None else "",
                )
            with v1_b:
                vergi_no = st.text_input(
                    "Vergi No / TCKN",
                    value=_normalize_text(edit_row["vergi_no"]) if edit_row is not None else "",
                )

            i1_a, i1_b = st.columns([1, 1], gap="small")
            with i1_a:
                telefon = st.text_input(
                    "Telefon",
                    value=_normalize_text(edit_row["telefon"]) if edit_row is not None else "",
                )
            with i1_b:
                eposta = st.text_input(
                    "E-Posta",
                    value=_normalize_text(edit_row["eposta"]) if edit_row is not None else "",
                )

            st.markdown('<div class="form-sec-title">3. Açık Adres Bilgileri</div>', unsafe_allow_html=True)
            a1, a2, a3 = st.columns([1.05, 0.95, 1.2], gap="small")
            with a1:
                iller = [
                    "İl Seçiniz",
                    "İstanbul",
                    "Ankara",
                    "İzmir",
                    "Bursa",
                    "Antalya",
                    "Adana",
                    "Konya",
                    "Gaziantep",
                    "Kocaeli",
                    "Mersin",
                    "Diğer",
                ]
                def_il = _normalize_text(edit_row["il"]) if edit_row is not None else ""
                il_idx = iller.index(def_il) if def_il in iller else 0
                il_secim = st.selectbox("İl", iller, index=il_idx)
                il = "" if il_secim == "İl Seçiniz" else il_secim
            with a2:
                ilce = st.text_input(
                    "İlçe",
                    value=_normalize_text(edit_row["ilce"]) if edit_row is not None else "",
                )
            with a3:
                mahalle_cadde_val = ""
                if edit_row is not None:
                    parts = [
                        _normalize_text(p)
                        for p in [edit_row["mahalle"], edit_row["cadde"], edit_row["sokak"], edit_row["kapi_no"]]
                    ]
                    mahalle_cadde_val = " ".join([p for p in parts if p])
                mahalle_cadde = st.text_input("Mahalle/Cadde", value=mahalle_cadde_val)

            btn_label = "Değişiklikleri Güncelle" if edit_row is not None else "Cari Hesabı Kaydet"
            submitted = st.form_submit_button(btn_label, use_container_width=True)

            if submitted:
                if not _normalize_text(ticari_unvan):
                    st.error("Lütfen Ticari Ünvan alanını doldurun.")
                else:
                    if edit_row is not None:
                        ok, msg = update_cari(
                            int(edit_row["id"]),
                            _normalize_text(edit_row["cari_kodu"]) or get_next_cari_kodu(),
                            grubu,
                            ticari_unvan,
                            yetkili_kisi,
                            vergi_dairesi,
                            vergi_no,
                            telefon,
                            eposta,
                            il,
                            ilce,
                            mahalle_cadde,
                            "",
                            "",
                            "",
                        )
                        if ok:
                            st.session_state.edit_cari_id = None
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
                    else:
                        ok, msg = add_cari(
                            "",
                            grubu,
                            ticari_unvan,
                            yetkili_kisi,
                            vergi_dairesi,
                            vergi_no,
                            telefon,
                            eposta,
                            il,
                            ilce,
                            mahalle_cadde,
                            "",
                            "",
                            "",
                        )
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)

        if edit_row is not None:
            if st.button("Düzenlemeyi İptal Et", use_container_width=True):
                st.session_state.edit_cari_id = None
                st.rerun()

    st.markdown("**Kayıtlı Cariler**")
    s_col1, s_col2 = st.columns([2.1, 1], gap="small")
    with s_col1:
        arama = st.text_input(
            "Cari Ara",
            placeholder="Ünvan, cari kodu, telefon, il veya ilçe...",
            label_visibility="collapsed",
        )
    with s_col2:
        grup_filtre = st.selectbox(
            "Grup Filtresi",
            ["Tümü", "MÜŞTERİ", "TEDARİKÇİ", "GENEL"],
            label_visibility="collapsed",
        )

    filtered_df = df.copy()
    if not filtered_df.empty:
        if grup_filtre != "Tümü":
            filtered_df = filtered_df[filtered_df["grubu"].fillna("").str.upper() == grup_filtre]
        if arama.strip():
            q = arama.strip().lower()
            mask = (
                filtered_df["ticari_unvan"].fillna("").str.lower().str.contains(q)
                | filtered_df["cari_kodu"].fillna("").str.lower().str.contains(q)
                | filtered_df["telefon"].fillna("").str.lower().str.contains(q)
                | filtered_df["il"].fillna("").str.lower().str.contains(q)
                | filtered_df["ilce"].fillna("").str.lower().str.contains(q)
            )
            filtered_df = filtered_df[mask]

    if filtered_df.empty:
        st.info("Kayıtlı cari hesap bulunamadı. Yukarıdaki formdan yeni cari ekleyebilirsiniz.")
    else:
        rows = list(filtered_df.iterrows())
        for i in range(0, len(rows), 2):
            cols = st.columns(2, gap="small")
            for j in range(2):
                if i + j < len(rows):
                    _, r = rows[i + j]
                    with cols[j]:
                        grp = _normalize_text(r["grubu"]).upper() or "GENEL"
                        if grp == "MÜŞTERİ":
                            badge_cls = "badge-musteri"
                        elif grp == "TEDARİKÇİ":
                            badge_cls = "badge-tedarikci"
                        else:
                            badge_cls = "badge-genel"

                        unvan_goster = (
                            _normalize_text(r.get("ticari_unvan"))
                            or _normalize_text(r.get("unvan"))
                            or "İsimsiz Cari"
                        )
                        il_goster = _normalize_text(r["il"])
                        ilce_goster = _normalize_text(r["ilce"])
                        konum = il_goster or ilce_goster or "Belirtilmedi"

                        bakiye = float(r["bakiye"] or 0.0)
                        if bakiye > 0:
                            bal_html = f'<span class="bal-alacak">{format_tl(bakiye)} Alacak</span>'
                        elif bakiye < 0:
                            bal_html = f'<span class="bal-borc">{format_tl(bakiye)} Borç</span>'
                        else:
                            bal_html = '<span class="bal-notr">₺ 0,00 Bakiye</span>'

                        st.markdown(
                            f"""
                            <div class="cari-card">
                                <span class="{badge_cls}">{grp}</span>
                                <div class="cari-title" title="{unvan_goster}">{unvan_goster}</div>
                                <div class="cari-loc">📍 {konum}</div>
                                {bal_html}
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                        act1, act2 = st.columns(2, gap="small")
                        with act1:
                            if st.button("✏️", key=f"ed_c_{r['id']}", help="Düzenle", use_container_width=True):
                                st.session_state.edit_cari_id = int(r["id"])
                                st.rerun()
                        with act2:
                            if st.button("🗑️", key=f"del_c_{r['id']}", help="Sil", use_container_width=True):
                                delete_cari(int(r["id"]))
                                st.rerun()


musteri_carileri_bileseni = cari_hesaplar_bileseni


if __name__ == "__main__":
    st.set_page_config(page_title="Cari Hesaplar", layout="centered")
    musteri_carileri_bileseni()