import sqlite3
import datetime
import streamlit as st
from pathlib import Path

DB_PATH = str(Path(__file__).resolve().parent / "stok_takip.db")


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _eksik_sutunlari_tamamla(cur, tablo_adi, gerekli_sutunlar):
    cur.execute(f"PRAGMA table_info({tablo_adi})")
    mevcut = {row[1] for row in cur.fetchall()}
    for sutun_adi, sutun_tipi in gerekli_sutunlar.items():
        if sutun_adi not in mevcut:
            cur.execute(f"ALTER TABLE {tablo_adi} ADD COLUMN {sutun_adi} {sutun_tipi}")


def init_db():
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS kasa_hareketleri (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarih TEXT,
            islem_turu TEXT,
            odeme_kanali TEXT DEFAULT 'Nakit Kasa',
            tutar REAL DEFAULT 0,
            ilgili_kisi TEXT,
            aciklama TEXT,
            belge_no TEXT,
            olusturma_zamani TEXT
        )
    """)

    _eksik_sutunlari_tamamla(
        cur,
        "kasa_hareketleri",
        {
            "tarih": "TEXT",
            "islem_turu": "TEXT",
            "odeme_kanali": "TEXT DEFAULT 'Nakit Kasa'",
            "tutar": "REAL DEFAULT 0",
            "ilgili_kisi": "TEXT",
            "aciklama": "TEXT",
            "belge_no": "TEXT",
            "olusturma_zamani": "TEXT",
        },
    )

    cur.execute("PRAGMA table_info(kasa_hareketleri)")
    mevcut_sutunlar = {row[1] for row in cur.fetchall()}
    if "kanal" in mevcut_sutunlar:
        cur.execute("""
            UPDATE kasa_hareketleri
            SET odeme_kanali = COALESCE(NULLIF(kanal, ''), 'Nakit Kasa')
            WHERE odeme_kanali IS NULL OR odeme_kanali = ''
        """)


    conn.commit()
    conn.close()


def _parse_tutar(deger_str):
    if deger_str is None:
        return 0.0
    temiz = str(deger_str).strip().replace("₺", "").replace(" ", "")
    if not temiz:
        return 0.0
    if "," in temiz and "." in temiz:
        if temiz.rfind(",") > temiz.rfind("."):
            temiz = temiz.replace(".", "").replace(",", ".")
        else:
            temiz = temiz.replace(",", "")
    elif "," in temiz:
        temiz = temiz.replace(",", ".")
    try:
        return float(temiz)
    except ValueError:
        return -1.0


def _fmt_tl(tutar):
    try:
        val = float(tutar or 0.0)
    except (ValueError, TypeError):
        val = 0.0
    s = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"₺ {s}"


def _kanal_normalize(kanal_raw):
    k = str(kanal_raw or "").strip().lower()
    if "banka" in k or "havale" in k or "eft" in k:
        return "Banka / Havale"
    if "pos" in k or "kredi" in k or "kart" in k:
        return "POS / Kredi Kartı"
    if "çek" in k or "cek" in k or "senet" in k:
        return "Çek / Senet"
    return "Nakit Kasa"


def _islem_yonu_normalize(tur_raw):
    t = str(tur_raw or "").strip().replace("İ", "i").replace("I", "ı").lower()
    if "çıkış" in t or "cikis" in t or "ödeme" in t or "odeme" in t or "gider" in t:
        return "Çıkış"
    return "Giriş"


def _tarih_normalize_iso(tarih_raw):
    s = str(tarih_raw or "").strip()
    if not s:
        return ""
    if "." in s and len(s) == 10:
        parcalar = s.split(".")
        if len(parcalar) == 3 and len(parcalar[2]) == 4:
            return f"{parcalar[2]}-{parcalar[1].zfill(2)}-{parcalar[0].zfill(2)}"
    return s[:10]


def _tarih_gosterim(tarih_raw):
    s = str(tarih_raw or "").strip()
    if not s:
        return "-"
    if "-" in s and len(s) >= 10:
        p = s[:10].split("-")
        if len(p) == 3 and len(p[0]) == 4:
            return f"{p[2]}.{p[1]}.{p[0]}"
    return s


def _kasa_hareketlerini_getir():
    conn = get_connection()
    cur = conn.cursor()

    hareketler = []

    cur.execute("SELECT * FROM kasa_hareketleri ORDER BY id DESC")
    for r in cur.fetchall():
        row = dict(r)
        hareketler.append({
            "kaynak": "kasa",
            "id": row.get("id"),
            "tarih_iso": _tarih_normalize_iso(row.get("tarih")),
            "tarih_goster": _tarih_gosterim(row.get("tarih")),
            "yon": _islem_yonu_normalize(row.get("islem_turu")),
            "kanal": _kanal_normalize(row.get("kanal") or row.get("odeme_kanali") or row.get("odeme_yontemi")),
            "tutar": float(row.get("tutar") or 0.0),
            "ilgili": row.get("ilgili_kisi") or row.get("cari_unvan") or "-",
            "aciklama": row.get("aciklama") or "",
            "belge_no": row.get("referans_no") or row.get("belge_no") or "",
        })

    # Tahsilat tablosu varsa ve kasa_hareketleri içine yazılmamış kayıtlar varsa dahil et
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='tahsilatlar'")
    if cur.fetchone():
        mevcut_belgeler = {str(h["belge_no"]).strip().upper() for h in hareketler if h["belge_no"]}
        cur.execute("SELECT * FROM tahsilatlar ORDER BY id DESC")
        for r in cur.fetchall():
            row = dict(r)
            bno = row.get("makbuz_no") or row.get("belge_no") or f"THS-{row.get('id')}"
            if str(bno).strip().upper() not in mevcut_belgeler:
                hareketler.append({
                    "kaynak": "tahsilat",
                    "id": row.get("id"),
                    "tarih_iso": _tarih_normalize_iso(row.get("tarih")),
                    "tarih_goster": _tarih_gosterim(row.get("tarih")),
                    "yon": "Giriş",
                    "kanal": _kanal_normalize(row.get("odeme_yontemi") or row.get("kanal")),
                    "tutar": float(row.get("tutar") or 0.0),
                    "ilgili": row.get("cari_unvan") or row.get("unvan") or "-",
                    "aciklama": row.get("aciklama") or "Tahsilat",
                    "belge_no": bno,
                })

    # Ödeme tablosu varsa ve kasa_hareketleri içine yazılmamış kayıtlar varsa dahil et
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='odemeler'")
    if cur.fetchone():
        mevcut_belgeler = {str(h["belge_no"]).strip().upper() for h in hareketler if h["belge_no"]}
        cur.execute("SELECT * FROM odemeler ORDER BY id DESC")
        for r in cur.fetchall():
            row = dict(r)
            bno = row.get("makbuz_no") or row.get("belge_no") or f"ODM-{row.get('id')}"
            if str(bno).strip().upper() not in mevcut_belgeler:
                hareketler.append({
                    "kaynak": "odeme",
                    "id": row.get("id"),
                    "tarih_iso": _tarih_normalize_iso(row.get("tarih")),
                    "tarih_goster": _tarih_gosterim(row.get("tarih")),
                    "yon": "Çıkış",
                    "kanal": _kanal_normalize(row.get("odeme_yontemi") or row.get("kanal")),
                    "tutar": float(row.get("tutar") or 0.0),
                    "ilgili": row.get("cari_unvan") or row.get("unvan") or "-",
                    "aciklama": row.get("aciklama") or "Ödeme",
                    "belge_no": bno,
                })

    conn.close()
    hareketler.sort(key=lambda x: (x["tarih_iso"], x["id"] or 0), reverse=True)
    return hareketler


def _css_yukle():
    st.markdown(
        """
        <style>
        .kasa-baslik {
            font-size: 1.55rem;
            font-weight: 800;
            color: #143642;
            margin: 0.2rem 0 0.7rem 0;
            letter-spacing: -0.02em;
        }
        .kasa-hero {
            background: linear-gradient(135deg, #1b4d5c 0%, #245f70 100%);
            border-radius: 14px;
            padding: 14px 10px;
            color: #ffffff;
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 6px;
            box-shadow: 0 4px 14px rgba(27, 77, 92, 0.18);
            margin-bottom: 12px;
        }
        .kasa-hero-item {
            text-align: center;
            padding: 2px 4px;
            border-right: 1px solid rgba(255, 255, 255, 0.18);
        }
        .kasa-hero-item:last-child {
            border-right: none;
        }
        .kasa-hero-lbl {
            font-size: 0.74rem;
            color: #d9edf2;
            margin-bottom: 3px;
            font-weight: 500;
        }
        .kasa-hero-val {
            font-size: 0.96rem;
            font-weight: 800;
            color: #ffffff;
            white-space: nowrap;
        }
        .kanal-grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 10px;
            margin-bottom: 14px;
        }
        .kanal-kart {
            background: #ffffff;
            border-radius: 12px;
            padding: 12px 12px 12px 14px;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.06);
            border: 1px solid #e6edf0;
        }
        .kanal-nakit { border-left: 5px solid #16a34a; }
        .kanal-banka { border-left: 5px solid #2563eb; }
        .kanal-pos   { border-left: 5px solid #7c3aed; }
        .kanal-cek   { border-left: 5px solid #ea580c; }
        .kanal-baslik {
            font-size: 0.78rem;
            font-weight: 600;
            color: #475569;
            margin-bottom: 4px;
        }
        .kanal-tutar {
            font-size: 1.02rem;
            font-weight: 800;
            color: #0f172a;
        }
        .hareket-kart {
            background: #ffffff;
            border-radius: 12px;
            padding: 11px 12px;
            border: 1px solid #e6edf0;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
            margin-bottom: 8px;
        }
        .rozet-giris {
            display: inline-block;
            background: #dcfce7;
            color: #15803d;
            font-size: 0.68rem;
            font-weight: 700;
            padding: 2px 7px;
            border-radius: 6px;
        }
        .rozet-cikis {
            display: inline-block;
            background: #fee2e2;
            color: #b91c1c;
            font-size: 0.68rem;
            font-weight: 700;
            padding: 2px 7px;
            border-radius: 6px;
        }
        .hareket-kisi {
            font-size: 0.9rem;
            font-weight: 700;
            color: #1e293b;
            margin: 5px 0 2px 0;
        }
        .hareket-alt {
            font-size: 0.74rem;
            color: #64748b;
            margin-bottom: 6px;
        }
        .hareket-tutar-giris {
            font-size: 0.94rem;
            font-weight: 800;
            color: #15803d;
        }
        .hareket-tutar-cikis {
            font-size: 0.94rem;
            font-weight: 800;
            color: #b91c1c;
        }
        div[data-testid="stButton"] > button[kind="primary"] {
            background-color: #1b4d5c !important;
            border-color: #1b4d5c !important;
            color: #ffffff !important;
            font-weight: 700 !important;
            border-radius: 10px !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def kasa_durumu_bileseni():
    init_db()
    _css_yukle()

    if "kasa_pending_reset" not in st.session_state:
        st.session_state["kasa_pending_reset"] = False

    if st.session_state["kasa_pending_reset"]:
        st.session_state["kasa_tutar_input"] = ""
        st.session_state["kasa_kisi_input"] = ""
        st.session_state["kasa_aciklama_input"] = ""
        st.session_state["kasa_pending_reset"] = False

    st.markdown('<div class="kasa-baslik">Kasa Durumu</div>', unsafe_allow_html=True)

    hareketler = _kasa_hareketlerini_getir()
    bugun_iso = datetime.date.today().isoformat()

    kanal_bakiyeleri = {
        "Nakit Kasa": 0.0,
        "Banka / Havale": 0.0,
        "POS / Kredi Kartı": 0.0,
        "Çek / Senet": 0.0,
    }
    bugun_giris = 0.0
    bugun_cikis = 0.0

    for h in hareketler:
        tutar = float(h["tutar"] or 0.0)
        kanal = h["kanal"]
        if h["yon"] == "Giriş":
            kanal_bakiyeleri[kanal] = kanal_bakiyeleri.get(kanal, 0.0) + tutar
            if h["tarih_iso"] == bugun_iso:
                bugun_giris += tutar
        else:
            kanal_bakiyeleri[kanal] = kanal_bakiyeleri.get(kanal, 0.0) - tutar
            if h["tarih_iso"] == bugun_iso:
                bugun_cikis += tutar

    toplam_kasa = sum(kanal_bakiyeleri.values())

    hero_html = (
        f'<div class="kasa-hero">'
        f'<div class="kasa-hero-item"><div class="kasa-hero-lbl">Toplam Kasa:</div><div class="kasa-hero-val">{_fmt_tl(toplam_kasa)}</div></div>'
        f'<div class="kasa-hero-item"><div class="kasa-hero-lbl">Bugün Giriş:</div><div class="kasa-hero-val">{_fmt_tl(bugun_giris)}</div></div>'
        f'<div class="kasa-hero-item"><div class="kasa-hero-lbl">Bugün Çıkış:</div><div class="kasa-hero-val">{_fmt_tl(bugun_cikis)}</div></div>'
        f'</div>'
    )
    st.markdown(hero_html, unsafe_allow_html=True)

    kanallar_html = (
        f'<div class="kanal-grid">'
        f'<div class="kanal-kart kanal-nakit"><div class="kanal-baslik">Nakit Kasa</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["Nakit Kasa"])}</div></div>'
        f'<div class="kanal-kart kanal-banka"><div class="kanal-baslik">Banka / Havale</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["Banka / Havale"])}</div></div>'
        f'<div class="kanal-kart kanal-pos"><div class="kanal-baslik">POS / Kredi Kartı</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["POS / Kredi Kartı"])}</div></div>'
        f'<div class="kanal-kart kanal-cek"><div class="kanal-baslik">Çek / Senet</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["Çek / Senet"])}</div></div>'
        f'</div>'
    )
    st.markdown(kanallar_html, unsafe_allow_html=True)

    with st.expander("➕ Manuel Kasa Giriş / Çıkış Ekle", expanded=False):
        c1, c2 = st.columns(2)
        with c1:
            islem_turu = st.selectbox("İşlem Türü", ["Giriş", "Çıkış"], key="kasa_yon_sel")
            tarih_sec = st.date_input("Tarih", value=datetime.date.today(), format="DD.MM.YYYY", key="kasa_tarih_input")
            ilgili_kisi = st.text_input("İlgili Kişi / Firma", placeholder="Örn: Ahmet Yılmaz", key="kasa_kisi_input")
        with c2:
            odeme_kanali = st.selectbox(
                "Kasa / Ödeme Kanalı",
                ["Nakit Kasa", "Banka / Havale", "POS / Kredi Kartı", "Çek / Senet"],
                key="kasa_kanal_sel",
            )
            tutar_str = st.text_input("Tutar (₺)", placeholder="Örn: 6.200,00", key="kasa_tutar_input")
            aciklama = st.text_input("Açıklama / Belge No", placeholder="Örn: Tahsilat - THS-20", key="kasa_aciklama_input")

        if st.button("Kasa Hareketini Kaydet", type="primary", key="kasa_kaydet_btn"):
            tutar_val = _parse_tutar(tutar_str)
            if tutar_val <= 0:
                st.warning("Lütfen geçerli bir tutar girin.")
            else:
                conn = get_connection()
                cur = conn.cursor()
                simdi = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cur.execute(
                    """
                    INSERT INTO kasa_hareketleri (tarih, islem_turu, odeme_kanali, tutar, ilgili_kisi, aciklama, belge_no, olusturma_zamani)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tarih_sec.isoformat(),
                        islem_turu,
                        odeme_kanali,
                        tutar_val,
                        ilgili_kisi.strip() or "Genel Kasa İşlemi",
                        aciklama.strip() or f"Manuel {islem_turu}",
                        f"KSA-{int(datetime.datetime.now().timestamp())}",
                        simdi,
                    ),
                )
                conn.commit()
                conn.close()
                st.session_state["kasa_pending_reset"] = True
                st.success("Kasa hareketi kaydedildi.")
                st.rerun()

    st.markdown("#### Son Kasa Hareketleri")

    f1, f2 = st.columns([2, 1])
    with f1:
        arama = st.text_input("Hareket ara...", placeholder="Kişi, açıklama veya kanal...", label_visibility="collapsed", key="kasa_arama_input")
    with f2:
        yon_filtre = st.selectbox("Yön", ["Tümü", "Giriş", "Çıkış"], label_visibility="collapsed", key="kasa_yon_filtre")

    filtrelenmis = []
    q = arama.strip().lower()
    for h in hareketler:
        if yon_filtre != "Tümü" and h["yon"] != yon_filtre:
            continue
        if q:
            metin = f"{h['ilgili']} {h['aciklama']} {h['kanal']} {h['belge_no']}".lower()
            if q not in metin:
                continue
        filtrelenmis.append(h)

    if not filtrelenmis:
        st.info("Gösterilecek kasa hareketi bulunamadı.")
    else:
        for idx in range(0, min(len(filtrelenmis), 30), 2):
            cols = st.columns(2)
            for col_idx in range(2):
                if idx + col_idx >= min(len(filtrelenmis), 30):
                    break
                item = filtrelenmis[idx + col_idx]
                with cols[col_idx]:
                    rozet_cls = "rozet-giris" if item["yon"] == "Giriş" else "rozet-cikis"
                    tutar_cls = "hareket-tutar-giris" if item["yon"] == "Giriş" else "hareket-tutar-cikis"
                    isaret = "+" if item["yon"] == "Giriş" else "-"
                    kanal_kisa = item["kanal"].split(" / ")[0].upper()
                    yon_ust = item["yon"].upper()
                    kart_html = (
                        f'<div class="hareket-kart">'
                        f'<span class="{rozet_cls}">{yon_ust} • {kanal_kisa}</span>'
                        f'<div class="hareket-kisi">{item["ilgili"]}</div>'
                        f'<div class="hareket-alt">{item["tarih_goster"]} • {item["aciklama"] or item["belge_no"]}</div>'
                        f'<div class="{tutar_cls}">{isaret}{_fmt_tl(item["tutar"])}</div>'
                        f'</div>'
                    )
                    st.markdown(kart_html, unsafe_allow_html=True)
                    if item["kaynak"] == "kasa" and item["id"] is not None and not (str(item.get("belge_no") or "").startswith(("ODM-", "THS-"))):
                        if st.button("Sil", key=f"kasa_sil_{item['id']}", use_container_width=True):
                            conn = get_connection()
                            cur = conn.cursor()
                            cur.execute("DELETE FROM kasa_hareketleri WHERE id = ?", (item["id"],))
                            conn.commit()
                            conn.close()
                            st.rerun()


def main():
    st.set_page_config(page_title="Kasa Durumu", layout="centered")
    kasa_durumu_bileseni()


if __name__ == "__main__":
    main()
