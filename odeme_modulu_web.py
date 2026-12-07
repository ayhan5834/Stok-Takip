import streamlit as st
import sqlite3
from datetime import datetime
import re

DB_NAME = "muhasebe.db"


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


def format_tl(val):
    try:
        v = float(val or 0)
    except Exception:
        v = 0.0
    s = f"{v:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def parse_tl(text):
    if text is None:
        return 0.0
    s = str(text).strip()
    if not s:
        return 0.0
    s = re.sub(r"[^0-9.,]", "", s)
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts[-1]) == 3:
            s = "".join(parts)
    try:
        return float(s)
    except Exception:
        return 0.0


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

    if cari_id:
        cur.execute("UPDATE cariler SET bakiye = COALESCE(bakiye, 0) + ? WHERE id = ?", (tutar, cari_id))

    kanal = kanal_eslestir(odeme_yontemi)
    cur.execute("""
        INSERT INTO kasa_hareketleri (tarih, islem_turu, kanal, cari_unvan, referans_no, tutar, aciklama)
        VALUES (?, 'ÇIKIŞ', ?, ?, ?, ?, ?)
    """, (tarih, kanal, cari_unvan, makbuz_no, tutar, aciklama or f"Ödeme - {makbuz_no}"))

    conn.commit()
    conn.close()


def odeme_sil(odeme_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM odemeler WHERE id = ?", (odeme_id,))
    row = cur.fetchone()
    if row:
        if row["cari_id"]:
            cur.execute("UPDATE cariler SET bakiye = COALESCE(bakiye, 0) - ? WHERE id = ?", (row["tutar"], row["cari_id"]))
        if row["makbuz_no"]:
            cur.execute("DELETE FROM kasa_hareketleri WHERE referans_no = ? AND islem_turu = 'ÇIKIŞ'", (row["makbuz_no"],))
        cur.execute("DELETE FROM odemeler WHERE id = ?", (odeme_id,))
    conn.commit()
    conn.close()


def inject_odeme_css():
    st.markdown("""
<style>
.odm-title {
    font-size: 1.45rem;
    font-weight: 800;
    color: #0f172a;
    margin: 0.1rem 0 0.7rem 0;
    letter-spacing: -0.02em;
}
.odm-hero {
    background: linear-gradient(135deg, #134e5e 0%, #1d5b68 100%);
    border-radius: 16px;
    padding: 15px 12px;
    color: #ffffff;
    box-shadow: 0 8px 20px rgba(19, 78, 94, 0.18);
    margin-bottom: 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
}
.odm-hero-col {
    flex: 1;
    text-align: center;
    padding: 0 4px;
}
.odm-hero-col:not(:last-child) {
    border-right: 1px solid rgba(255, 255, 255, 0.16);
}
.odm-hero-lbl {
    font-size: 0.72rem;
    color: #cbd5e1;
    font-weight: 500;
    margin-bottom: 3px;
}
.odm-hero-val {
    font-size: 0.98rem;
    font-weight: 800;
    color: #ffffff;
    white-space: nowrap;
}
.odm-sec-head {
    font-size: 1.12rem;
    font-weight: 800;
    color: #0f172a;
    margin: 0.4rem 0 0.55rem 0;
}
div[data-testid="stForm"] {
    background: #ffffff;
    border-radius: 18px;
    padding: 14px 14px 16px 14px;
    border: 1px solid #e2e8f0;
    box-shadow: 0 6px 18px rgba(15, 23, 42, 0.05);
}
div[data-testid="stForm"] .stButton > button,
div[data-testid="stFormSubmitButton"] > button {
    background: linear-gradient(135deg, #134e5e 0%, #1b6575 100%) !important;
    color: #ffffff !important;
    border: none !important;
    border-radius: 12px !important;
    font-weight: 700 !important;
    padding: 0.62rem 1rem !important;
    width: 100% !important;
    box-shadow: 0 4px 12px rgba(19, 78, 94, 0.22) !important;
}
.odm-card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 16px;
    padding: 13px 13px 11px 13px;
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.04);
    margin-bottom: 8px;
}
.odm-badge {
    display: inline-block;
    font-size: 0.68rem;
    font-weight: 800;
    letter-spacing: 0.03em;
    padding: 3px 9px;
    border-radius: 7px;
    color: #ffffff;
    margin-bottom: 7px;
    text-transform: uppercase;
}
.odm-badge-havale { background: #4a90d9; }
.odm-badge-nakit { background: #1e9e63; }
.odm-badge-kart { background: #7c3aed; }
.odm-badge-cek { background: #d97706; }
.odm-name {
    font-size: 0.96rem;
    font-weight: 800;
    color: #0f172a;
    line-height: 1.25;
    margin-bottom: 2px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.odm-sub {
    font-size: 0.76rem;
    color: #64748b;
    margin-bottom: 8px;
}
.odm-amt-pill {
    display: inline-block;
    background: #e06c6c;
    color: #ffffff;
    font-size: 0.80rem;
    font-weight: 800;
    padding: 4px 10px;
    border-radius: 8px;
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

    bugun_str = datetime.now().strftime("%d.%m.%Y")

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("SELECT COALESCE(SUM(tutar), 0) AS toplam FROM odemeler")
    toplam_odeme = float(cur.fetchone()["toplam"] or 0.0)

    cur.execute("SELECT COALESCE(SUM(tutar), 0) AS bugun FROM odemeler WHERE tarih = ?", (bugun_str,))
    bugun_odeme = float(cur.fetchone()["bugun"] or 0.0)

    cur.execute("SELECT COALESCE(SUM(ABS(bakiye)), 0) AS borc FROM cariler WHERE bakiye < 0")
    kalan_borc = float(cur.fetchone()["borc"] or 0.0)

    cur.execute("SELECT id, cari_kodu, ticari_unvan, grubu, COALESCE(bakiye, 0) AS bakiye FROM cariler ORDER BY ticari_unvan ASC")
    cariler = cur.fetchall()

    cur.execute("SELECT * FROM odemeler ORDER BY id DESC LIMIT 20")
    odemeler = cur.fetchall()
    conn.close()

    st.markdown('<div class="odm-title">Ödeme İşlemleri</div>', unsafe_allow_html=True)

    hero_html = f'<div class="odm-hero"><div class="odm-hero-col"><div class="odm-hero-lbl">Toplam Ödeme:</div><div class="odm-hero-val">₺ {format_tl(toplam_odeme)}</div></div><div class="odm-hero-col"><div class="odm-hero-lbl">Bugün:</div><div class="odm-hero-val">₺ {format_tl(bugun_odeme)}</div></div><div class="odm-hero-col"><div class="odm-hero-lbl">Kalan Borç:</div><div class="odm-hero-val">₺ {format_tl(kalan_borc)}</div></div></div>'
    st.markdown(hero_html, unsafe_allow_html=True)

    st.markdown('<div class="odm-sec-head">Yeni Ödeme Kaydı</div>', unsafe_allow_html=True)

    cari_secenekleri = ["— Tedarikçi / Cari Seçin —"]
    cari_map = {}
    for c in cariler:
        b = float(c["bakiye"] or 0.0)
        if b < 0:
            durum = f"Borç: ₺ {format_tl(abs(b))}"
        elif b > 0:
            durum = f"Alacak: ₺ {format_tl(b)}"
        else:
            durum = "Bakiye: ₺ 0,00"
        etiket = f"{c['ticari_unvan']} ({durum})"
        cari_secenekleri.append(etiket)
        cari_map[etiket] = dict(c)

    varsayilan_makbuz = sonraki_makbuz_no()

    with st.form("yeni_odeme_formu", clear_on_submit=True):
        c1, c2 = st.columns(2)
        with c1:
            makbuz_no = st.text_input("Makbuz No", value=varsayilan_makbuz)
            secilen_cari = st.selectbox("Tedarikçi/Cari Hesap Seçin", options=cari_secenekleri)
            tutar_str = st.text_input("Tutar (₺)", placeholder="Örn: 3.450,00")
        with c2:
            tarih_str = st.text_input("Tarih", value=bugun_str)
            odeme_yontemi = st.selectbox(
                "Ödeme Yöntemi",
                options=["Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"]
            )
            aciklama = st.text_input("Açıklama", placeholder="Ödeme açıklaması...")

        kaydet_btn = st.form_submit_button("Ödemeyi Kaydet")

        if kaydet_btn:
            tutar_val = parse_tl(tutar_str)
            if secilen_cari == "— Tedarikçi / Cari Seçin —":
                st.warning("Lütfen bir tedarikçi veya cari hesap seçin.")
            elif tutar_val <= 0:
                st.warning("Lütfen 0'dan büyük geçerli bir tutar girin.")
            else:
                secili = cari_map[secilen_cari]
                try:
                    odeme_kaydet(
                        makbuz_no=makbuz_no.strip() or sonraki_makbuz_no(),
                        tarih=tarih_str.strip() or bugun_str,
                        cari_id=secili["id"],
                        cari_unvan=secili["ticari_unvan"],
                        odeme_yontemi=odeme_yontemi,
                        tutar=tutar_val,
                        aciklama=aciklama.strip()
                    )
                    st.success(f"{secili['ticari_unvan']} için ₺ {format_tl(tutar_val)} ödeme kaydedildi.")
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("Bu makbuz numarası zaten kayıtlı. Lütfen sayfayı yenileyip tekrar deneyin.")

    st.markdown('<div class="odm-sec-head" style="margin-top:0.85rem;">Son Ödemeler</div>', unsafe_allow_html=True)

    if not odemeler:
        st.info("Henüz kayıtlı ödeme işlemi bulunmuyor. Yukarıdaki formdan ilk ödemenizi kaydedebilirsiniz.")
    else:
        for i in range(0, len(odemeler), 2):
            cols = st.columns(2)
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


def main():
    st.set_page_config(page_title="Ödeme İşlemleri", page_icon="💸", layout="centered")
    odeme_modulu_bileseni()


if __name__ == "__main__":
    main()
