import sqlite3
from datetime import datetime
import streamlit as st

DB_PATH = "muhasebe_stok.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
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
            bakiye REAL DEFAULT 0.0,
            created_at TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS tahsilatlar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            makbuz_no TEXT UNIQUE,
            tarih TEXT NOT NULL,
            cari_id INTEGER,
            cari_unvan TEXT NOT NULL,
            odeme_yontemi TEXT NOT NULL,
            tutar REAL NOT NULL,
            aciklama TEXT,
            created_at TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS kasa_hareketleri (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarih TEXT NOT NULL,
            islem_turu TEXT NOT NULL,
            kanal TEXT NOT NULL,
            cari_unvan TEXT,
            referans_no TEXT,
            aciklama TEXT,
            tutar REAL NOT NULL,
            created_at TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def format_tl(val: float) -> str:
    val = float(val or 0.0)
    formatted = f"{val:,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def parse_tutar(raw: str) -> float:
    if not raw:
        return 0.0
    s = str(raw).strip().replace("₺", "").replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def sonraki_makbuz_no() -> str:
    yil = datetime.now().strftime("%Y")
    prefix = f"THS-{yil}-"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT makbuz_no FROM tahsilatlar WHERE makbuz_no LIKE ? ORDER BY id DESC LIMIT 1", (f"{prefix}%",))
    row = cur.fetchone()
    conn.close()
    if row and row["makbuz_no"]:
        try:
            son_sayi = int(row["makbuz_no"].split("-")[-1])
            return f"{prefix}{son_sayi + 1:04d}"
        except ValueError:
            pass
    return f"{prefix}0001"


def odeme_yontemi_to_kanal(yontem: str) -> str:
    if "Nakit" in yontem:
        return "Nakit"
    if "Havale" in yontem or "EFT" in yontem:
        return "Banka / Havale"
    if "Kredi" in yontem or "POS" in yontem:
        return "POS / Kredi Kartı"
    return "Çek / Senet"


def tahsilat_modulu_bileseni():
    init_db()

    st.markdown(
        """
        <style>
        .ths-title { font-size: 1.38rem; font-weight: 800; color: #162129; margin: 4px 0 12px 0; }
        .ths-hero { background: linear-gradient(135deg, #1b5263 0%, #24677b 100%); border-radius: 14px; padding: 14px 16px; color: #ffffff; display: flex; justify-content: space-between; align-items: center; gap: 8px; box-shadow: 0 4px 14px rgba(27,82,99,0.18); margin-bottom: 14px; }
        .ths-hero-col { flex: 1; }
        .ths-hero-lbl { font-size: 0.74rem; color: #cce4eb; margin-bottom: 3px; font-weight: 500; }
        .ths-hero-val { font-size: 1.05rem; font-weight: 800; color: #ffffff; letter-spacing: -0.2px; }
        .ths-section-hdr { font-size: 1.05rem; font-weight: 800; color: #162129; margin: 14px 0 8px 0; }
        .ths-card { background: #ffffff; border: 1px solid #e1e8ed; border-radius: 14px; padding: 12px 13px; box-shadow: 0 2px 6px rgba(15,23,42,0.04); margin-bottom: 10px; }
        .ths-badge-nakit { display: inline-block; background: #16a34a; color: #ffffff; font-size: 0.68rem; font-weight: 800; padding: 3px 8px; border-radius: 6px; letter-spacing: 0.3px; margin-bottom: 6px; }
        .ths-badge-havale { display: inline-block; background: #0284c7; color: #ffffff; font-size: 0.68rem; font-weight: 800; padding: 3px 8px; border-radius: 6px; letter-spacing: 0.3px; margin-bottom: 6px; }
        .ths-badge-kart { display: inline-block; background: #7c3aed; color: #ffffff; font-size: 0.68rem; font-weight: 800; padding: 3px 8px; border-radius: 6px; letter-spacing: 0.3px; margin-bottom: 6px; }
        .ths-badge-cek { display: inline-block; background: #d97706; color: #ffffff; font-size: 0.68rem; font-weight: 800; padding: 3px 8px; border-radius: 6px; letter-spacing: 0.3px; margin-bottom: 6px; }
        .ths-cari { font-size: 0.96rem; font-weight: 800; color: #162129; line-height: 1.25; }
        .ths-sub { font-size: 0.78rem; color: #5b6b79; margin: 2px 0 8px 0; }
        .ths-pill-green { display: inline-block; background: #dcfce7; color: #15803d; font-size: 0.80rem; font-weight: 800; padding: 4px 10px; border-radius: 8px; }
        .ths-pill-blue { display: inline-block; background: #e0f2fe; color: #0369a1; font-size: 0.80rem; font-weight: 800; padding: 4px 10px; border-radius: 8px; }
        div[data-testid="stFormSubmitButton"] button { background-color: #1b5263 !important; color: #ffffff !important; border: none !important; border-radius: 10px !important; font-weight: 700 !important; padding: 0.62rem 1rem !important; width: 100% !important; }
        div[data-testid="stFormSubmitButton"] button:hover { background-color: #143f4d !important; color: #ffffff !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    conn = get_connection()
    cur = conn.cursor()

    bugun_str = datetime.now().strftime("%d.%m.%Y")

    cur.execute("SELECT COALESCE(SUM(tutar), 0) AS toplam FROM tahsilatlar")
    toplam_tahsilat = float(cur.fetchone()["toplam"] or 0.0)

    cur.execute("SELECT COALESCE(SUM(tutar), 0) AS bugun FROM tahsilatlar WHERE tarih = ?", (bugun_str,))
    bugun_tahsilat = float(cur.fetchone()["bugun"] or 0.0)

    cur.execute("SELECT COALESCE(SUM(bakiye), 0) AS alacak FROM cariler WHERE bakiye > 0")
    bekleyen_alacak = float(cur.fetchone()["alacak"] or 0.0)

    cur.execute("SELECT id, cari_kodu, ticari_unvan, bakiye FROM cariler ORDER BY ticari_unvan ASC")
    cariler = cur.fetchall()
    conn.close()

    st.markdown('<div class="ths-title">Tahsilat İşlemleri</div>', unsafe_allow_html=True)

    st.markdown(
        f'<div class="ths-hero"><div class="ths-hero-col"><div class="ths-hero-lbl">Toplam Tahsilat:</div><div class="ths-hero-val">₺ {format_tl(toplam_tahsilat)}</div></div><div class="ths-hero-col"><div class="ths-hero-lbl">Bugün:</div><div class="ths-hero-val">₺ {format_tl(bugun_tahsilat)}</div></div><div class="ths-hero-col"><div class="ths-hero-lbl">Bekleyen Alacak:</div><div class="ths-hero-val">₺ {format_tl(bekleyen_alacak)}</div></div></div>',
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        st.markdown('<div class="ths-section-hdr" style="margin-top:0;">Yeni Tahsilat Kaydı</div>', unsafe_allow_html=True)
        with st.form("yeni_tahsilat_form", clear_on_submit=True):
            c1, c2 = st.columns(2)
            with c1:
                makbuz_no = st.text_input("Makbuz No", value=sonraki_makbuz_no())
            with c2:
                tarih_dt = st.date_input("Tarih", value=datetime.now(), format="DD.MM.YYYY")

            c3, c4 = st.columns(2)
            with c3:
                cari_secenekleri = ["— Cari Seçin / Serbest —"]
                cari_map = {}
                for c in cariler:
                    bakiye_val = float(c["bakiye"] or 0.0)
                    etiket = f"{c['ticari_unvan']} (Alacak: ₺ {format_tl(bakiye_val)})"
                    cari_secenekleri.append(etiket)
                    cari_map[etiket] = (c["id"], c["ticari_unvan"])
                secilen_cari_etiket = st.selectbox("Cari Hesap Seçin", options=cari_secenekleri)
                serbest_cari = ""
                if secilen_cari_etiket == "— Cari Seçin / Serbest —":
                    serbest_cari = st.text_input("Veya Müşteri / Ünvan Yazın", placeholder="Örn: Ahmet Yılmaz")
            with c4:
                odeme_yontemi = st.selectbox(
                    "Ödeme Yöntemi",
                    options=["Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"],
                )

            tutar_str = st.text_input("Tutar (₺)", placeholder="Örn: 6.200,00")
            aciklama = st.text_input("Açıklama", placeholder="Tahsilat açıklaması (opsiyonel)")

            kaydet_btn = st.form_submit_button("Tahsilatı Kaydet", use_container_width=True)

            if kaydet_btn:
                tutar_val = parse_tutar(tutar_str)
                if secilen_cari_etiket in cari_map:
                    cari_id, cari_unvan = cari_map[secilen_cari_etiket]
                else:
                    cari_id = None
                    cari_unvan = serbest_cari.strip()

                if not cari_unvan:
                    st.warning("Lütfen bir cari hesap seçin veya müşteri adı yazın.")
                elif tutar_val <= 0:
                    st.warning("Lütfen 0'dan büyük geçerli bir tahsilat tutarı girin.")
                else:
                    tarih_str = tarih_dt.strftime("%d.%m.%Y")
                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    kanal = odeme_yontemi_to_kanal(odeme_yontemi)
                    makbuz_temiz = makbuz_no.strip() or sonraki_makbuz_no()

                    conn = get_connection()
                    cur = conn.cursor()
                    try:
                        cur.execute(
                            """
                            INSERT INTO tahsilatlar (makbuz_no, tarih, cari_id, cari_unvan, odeme_yontemi, tutar, aciklama, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (makbuz_temiz, tarih_str, cari_id, cari_unvan, odeme_yontemi, tutar_val, aciklama.strip(), now_str),
                        )
                        if cari_id is not None:
                            cur.execute(
                                "UPDATE cariler SET bakiye = COALESCE(bakiye, 0) - ? WHERE id = ?",
                                (tutar_val, cari_id),
                            )
                        cur.execute(
                            """
                            INSERT INTO kasa_hareketleri (tarih, islem_turu, kanal, cari_unvan, referans_no, aciklama, tutar, created_at)
                            VALUES (?, 'GİRİŞ', ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                tarih_str,
                                kanal,
                                cari_unvan,
                                f"Tahsilat - {makbuz_temiz}",
                                aciklama.strip() or f"{odeme_yontemi} Tahsilat",
                                tutar_val,
                                now_str,
                            ),
                        )
                        conn.commit()
                        st.success(f"{cari_unvan} için ₺ {format_tl(tutar_val)} tahsilat kaydedildi.")
                        st.rerun()
                    except sqlite3.IntegrityError:
                        st.error("Bu makbuz numarası zaten kayıtlı. Lütfen makbuz numarasını yenileyin.")
                    finally:
                        conn.close()

    st.markdown('<div class="ths-section-hdr">Son Tahsilatlar</div>', unsafe_allow_html=True)

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM tahsilatlar ORDER BY id DESC LIMIT 20")
    son_kayitlar = cur.fetchall()
    conn.close()

    if not son_kayitlar:
        st.info("Henüz kayıtlı tahsilat bulunmuyor. Yukarıdaki formdan ilk tahsilat makbuzunu oluşturabilirsiniz.")
    else:
        for i in range(0, len(son_kayitlar), 2):
            cols = st.columns(2)
            for idx, col in enumerate(cols):
                if i + idx >= len(son_kayitlar):
                    break
                kayit = son_kayitlar[i + idx]
                yontem = kayit["odeme_yontemi"]
                if "Nakit" in yontem:
                    badge_cls = "ths-badge-nakit"
                    pill_cls = "ths-pill-green"
                elif "Havale" in yontem or "EFT" in yontem:
                    badge_cls = "ths-badge-havale"
                    pill_cls = "ths-pill-blue"
                elif "Kredi" in yontem:
                    badge_cls = "ths-badge-kart"
                    pill_cls = "ths-pill-blue"
                else:
                    badge_cls = "ths-badge-cek"
                    pill_cls = "ths-pill-green"

                with col:
                    st.markdown(
                        f'<div class="ths-card"><span class="{badge_cls}">{yontem.upper()}</span><div class="ths-cari">{kayit["cari_unvan"]}</div><div class="ths-sub">{kayit["makbuz_no"]} • {kayit["tarih"]}</div><div class="{pill_cls}">₺ {format_tl(kayit["tutar"])} Alacak</div></div>',
                        unsafe_allow_html=True,
                    )
                    if st.button("Sil", key=f"del_ths_{kayit['id']}", use_container_width=True):
                        conn = get_connection()
                        cur = conn.cursor()
                        if kayit["cari_id"] is not None:
                            cur.execute(
                                "UPDATE cariler SET bakiye = COALESCE(bakiye, 0) + ? WHERE id = ?",
                                (float(kayit["tutar"]), kayit["cari_id"]),
                            )
                        cur.execute(
                            "DELETE FROM kasa_hareketleri WHERE referans_no = ?",
                            (f"Tahsilat - {kayit['makbuz_no']}",),
                        )
                        cur.execute("DELETE FROM tahsilatlar WHERE id = ?", (kayit["id"],))
                        conn.commit()
                        conn.close()
                        st.rerun()


if __name__ == "__main__":
    st.set_page_config(page_title="Tahsilat İşlemleri", page_icon="💰", layout="centered")
    tahsilat_modulu_bileseni()
