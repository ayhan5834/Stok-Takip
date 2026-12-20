import os
from pathlib import Path
import sqlite3
from datetime import datetime, date, timedelta
import streamlit as st

DB_PATH = str(Path(__file__).resolve().parent / "stok_takip.db")


def _get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(cur, table_name):
    row = cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _get_cols(cur, table_name):
    if not _table_exists(cur, table_name):
        return set()
    rows = cur.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {r[1] for r in rows}


def _parse_date(val):
    if not val:
        return None
    s = str(val).strip()
    if not s or s == "-":
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    return None


def _fmt_tl(amount):
    val = float(amount or 0.0)
    sign = "-" if val < 0 else ""
    abs_val = abs(val)
    formatted = f"{abs_val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}{formatted} ₺"


def _fmt_tl_signed(amount):
    val = float(amount or 0.0)
    sign = "+" if val > 0 else ("-" if val < 0 else "+")
    abs_val = abs(val)
    formatted = f"{abs_val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}{formatted} ₺"


def _safe_float(val):
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("₺", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _pick_first(d, keys, default=None):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def _verileri_yukle():
    """Tek ortak cari bakiyesinden borc/alacak hesapla; nakit hareketlerini tekrar dusme."""
    bugun = date.today()
    yedi_gun_sonra = bugun + timedelta(days=7)
    if not os.path.exists(DB_PATH):
        return [], []

    conn = _get_conn()
    try:
        cur = conn.cursor()
        if not _table_exists(cur, "cariler"):
            return [], []
        borc_kayitlari, alacak_kayitlari = [], []
        # Vade tarihleri bilgi amaclidir; tahsilat/odeme belirli faturaya bagli
        # olmadigindan fatura bazinda odenmis tutar atamasi yapilmaz.
        vade_haritasi = {}
        for tablo in ("stok_giris_belgeleri", "stok_cikis_belgeleri",
                      "alis_faturalari", "satis_faturalari"):
            if not _table_exists(cur, tablo):
                continue
            kolonlar = _get_cols(cur, tablo)
            if "cari_id" not in kolonlar:
                continue
            for r in cur.execute(f'SELECT * FROM "{tablo}"').fetchall():
                d = dict(r)
                cid = d.get("cari_id")
                if cid is None:
                    continue
                vade = _parse_date(_pick_first(d, ["vade_tarihi", "vade", "son_odeme_tarihi"]))
                if vade is not None:
                    yon = "BORC" if tablo in ("stok_giris_belgeleri", "alis_faturalari") else "ALACAK"
                    vade_haritasi.setdefault((cid, yon), []).append(vade)

        for r in cur.execute('SELECT * FROM "cariler"').fetchall():
            d = dict(r)
            cid = d.get("id")
            bakiye = round(_safe_float(d.get("bakiye")), 2)
            if abs(bakiye) < 0.01:
                continue
            tip = "ALACAK" if bakiye > 0 else "BORC"
            unvan = str(_pick_first(d, ["ticari_unvan", "unvan", "cari_unvan", "ad"], f"Cari #{cid}")).strip()
            vade_listesi = vade_haritasi.get((cid, tip), [])
            vade = min(vade_listesi) if vade_listesi else None
            # Vadesiz carileri bugun vadeli varsayip yanlis uyarma.
            gecmis = vade is not None and vade < bugun
            yaklasiyor = vade is not None and bugun <= vade <= yedi_gun_sonra
            kayit = {
                "tip": tip, "belge_no": str(_pick_first(d, ["cari_kodu"], f"CR-{cid}")),
                "unvan": unvan, "tarih": bugun, "vade": vade,
                "toplam": abs(bakiye), "kalan": abs(bakiye),
                "aciklama": "Cari net bakiye (fatura, ödeme ve tahsilat sonrası)",
                "vadesi_gecmis": gecmis, "yedi_gun_icinde": yaklasiyor,
            }
            (alacak_kayitlari if bakiye > 0 else borc_kayitlari).append(kayit)

        borc_kayitlari.sort(key=lambda x: x["vade"] or date.max)
        alacak_kayitlari.sort(key=lambda x: x["vade"] or date.max)
        return borc_kayitlari, alacak_kayitlari
    finally:
        conn.close()


def finansal_durum_bileseni():
    st.markdown(
        """
        <style>
        .fd-header-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin: 4px 0 10px 0;
        }
        .fd-title {
            font-size: 1.25rem;
            font-weight: 800;
            color: #162a33;
            margin: 0;
        }
        .fd-hero {
            background: linear-gradient(135deg, #1b4d5c 0%, #236173 100%);
            border-radius: 14px;
            padding: 16px 18px;
            color: #ffffff;
            margin-bottom: 12px;
            box-shadow: 0 4px 12px rgba(27, 77, 92, 0.18);
        }
        .fd-hero-top {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 4px;
        }
        .fd-hero-lbl {
            font-size: 0.85rem;
            color: #d9eef2;
            font-weight: 600;
        }
        .fd-badge {
            background: rgba(255, 255, 255, 0.16);
            color: #ffffff;
            font-size: 0.72rem;
            font-weight: 700;
            padding: 3px 10px;
            border-radius: 20px;
            letter-spacing: 0.4px;
        }
        .fd-hero-val {
            font-size: 1.65rem;
            font-weight: 800;
            color: #ffffff;
            margin: 2px 0 6px 0;
        }
        .fd-hero-sub {
            font-size: 0.78rem;
            color: #d9eef2;
        }
        .fd-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 10px;
            margin-bottom: 12px;
        }
        .fd-stat-card {
            background: #ffffff;
            border-radius: 12px;
            padding: 12px 14px;
            border: 1px solid #e2e8f0;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }
        .fd-stat-red { border-left: 4px solid #dc2626; }
        .fd-stat-green { border-left: 4px solid #16a34a; }
        .fd-stat-orange { border-left: 4px solid #ea580c; }
        .fd-stat-blue { border-left: 4px solid #0284c7; }
        .fd-stat-lbl {
            font-size: 0.78rem;
            color: #475569;
            font-weight: 600;
            margin-bottom: 4px;
        }
        .fd-stat-val-red { font-size: 1.08rem; font-weight: 800; color: #dc2626; }
        .fd-stat-val-green { font-size: 1.08rem; font-weight: 800; color: #16a34a; }
        .fd-stat-val-orange { font-size: 1.08rem; font-weight: 800; color: #ea580c; }
        .fd-stat-val-blue { font-size: 1.08rem; font-weight: 800; color: #0284c7; }
        .fd-item-card {
            background: #ffffff;
            border-radius: 12px;
            padding: 12px 14px;
            border: 1px solid #e2e8f0;
            margin-bottom: 9px;
            box-shadow: 0 2px 5px rgba(15, 23, 42, 0.03);
        }
        .fd-item-row {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 8px;
        }
        .fd-item-title {
            font-size: 0.96rem;
            font-weight: 800;
            color: #0f172a;
            margin-bottom: 3px;
        }
        .fd-item-meta {
            font-size: 0.78rem;
            color: #64748b;
        }
        .fd-pill-red {
            background: #fee2e2;
            color: #b91c1c;
            font-size: 0.72rem;
            font-weight: 700;
            padding: 2px 8px;
            border-radius: 6px;
            display: inline-block;
            margin-top: 4px;
        }
        .fd-pill-green {
            background: #dcfce7;
            color: #15803d;
            font-size: 0.72rem;
            font-weight: 700;
            padding: 2px 8px;
            border-radius: 6px;
            display: inline-block;
            margin-top: 4px;
        }
        .fd-pill-warn {
            background: #ffedd5;
            color: #c2410c;
            font-size: 0.7rem;
            font-weight: 700;
            padding: 2px 7px;
            border-radius: 6px;
            margin-left: 6px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    col_t, col_b = st.columns([3, 1.3])
    with col_t:
        st.markdown('<div class="fd-title">💼 Finansal Durum & Vade</div>', unsafe_allow_html=True)
    with col_b:
        if st.button("🔄 Yenile", key="fd_yenile_btn", use_container_width=True):
            st.rerun()

    borc_kayitlari, alacak_kayitlari = _verileri_yukle()

    toplam_borc = sum(x["kalan"] for x in borc_kayitlari)
    toplam_alacak = sum(x["kalan"] for x in alacak_kayitlari)
    net_pozisyon = toplam_alacak - toplam_borc

    vadesi_gecmis_borc = sum(x["kalan"] for x in borc_kayitlari if x["vadesi_gecmis"])
    yedi_gun_odenecek = sum(x["kalan"] for x in borc_kayitlari if x["yedi_gun_icinde"] or x["vadesi_gecmis"])
    yedi_gun_tahsilat = sum(x["kalan"] for x in alacak_kayitlari if x["yedi_gun_icinde"] or x["vadesi_gecmis"])
    yedi_gun_net = yedi_gun_tahsilat - yedi_gun_odenecek

    if net_pozisyon > 0.01:
        durum_rozet = "ALACAKLI"
    elif net_pozisyon < -0.01:
        durum_rozet = "BORÇLU"
    else:
        durum_rozet = "DENGEDE"

    hero_html = (
        f'<div class="fd-hero">'
        f'<div class="fd-hero-top">'
        f'<span class="fd-hero-lbl">Net Finansal Pozisyon</span>'
        f'<span class="fd-badge">{durum_rozet}</span>'
        f'</div>'
        f'<div class="fd-hero-val">{_fmt_tl_signed(net_pozisyon)}</div>'
        f'<div class="fd-hero-sub">7 Gün İçinde Ödenecek: <b>{_fmt_tl(yedi_gun_odenecek)}</b> • Tahsilat: <b>{_fmt_tl(yedi_gun_tahsilat)}</b></div>'
        f'</div>'
    )
    st.markdown(hero_html, unsafe_allow_html=True)

    grid_html = (
        f'<div class="fd-grid">'
        f'<div class="fd-stat-card fd-stat-red">'
        f'<div class="fd-stat-lbl">Toplam Borcum</div>'
        f'<div class="fd-stat-val-red">{_fmt_tl(toplam_borc)}</div>'
        f'</div>'
        f'<div class="fd-stat-card fd-stat-green">'
        f'<div class="fd-stat-lbl">Toplam Alacağım</div>'
        f'<div class="fd-stat-val-green">{_fmt_tl(toplam_alacak)}</div>'
        f'</div>'
        f'<div class="fd-stat-card fd-stat-orange">'
        f'<div class="fd-stat-lbl">Vadesi Geçmiş Borç</div>'
        f'<div class="fd-stat-val-orange">{_fmt_tl(vadesi_gecmis_borc)}</div>'
        f'</div>'
        f'<div class="fd-stat-card fd-stat-blue">'
        f'<div class="fd-stat-lbl">7 Gün Net Nakit Etkisi</div>'
        f'<div class="fd-stat-val-blue">{_fmt_tl_signed(yedi_gun_net)}</div>'
        f'</div>'
        f'</div>'
    )
    st.markdown(grid_html, unsafe_allow_html=True)

    c1, c2 = st.columns([1.4, 1])
    with c1:
        arama = st.text_input(
            "Firma / Fiş / Açıklama Ara",
            placeholder="Ünvan veya fiş no...",
            key="fd_arama_input",
        ).strip().lower()
    with c2:
        vade_filtre = st.selectbox(
            "Vade Filtresi",
            ["Tümü", "Vadesi Geçmiş", "7 Gün İçinde", "Bugün Vadeli"],
            key="fd_vade_filtre",
        )

    bugun = date.today()

    def _filtrele(liste):
        sonuc = []
        for item in liste:
            if arama:
                metin = f"{item['unvan']} {item['belge_no']} {item['aciklama']}".lower()
                if arama not in metin:
                    continue
            if vade_filtre == "Vadesi Geçmiş" and not item["vadesi_gecmis"]:
                continue
            if vade_filtre == "7 Gün İçinde" and not item["yedi_gun_icinde"]:
                continue
            if vade_filtre == "Bugün Vadeli" and item["vade"] != bugun:
                continue
            sonuc.append(item)
        return sonuc

    f_borclar = _filtrele(borc_kayitlari)
    f_alacaklar = _filtrele(alacak_kayitlari)
    f_takvim = sorted(f_borclar + f_alacaklar, key=lambda x: x["vade"] or date.max)

    tab1, tab2, tab3 = st.tabs([
        f"🔴 Borçlarım ({len(f_borclar)})",
        f"🟢 Alacaklarım ({len(f_alacaklar)})",
        f"📅 Vade Takvimi ({len(f_takvim)})",
    ])

    def _kart_ciz(kayitlar, bos_mesaj):
        if not kayitlar:
            st.info(bos_mesaj)
            return
        for k in kayitlar:
            is_borc = k["tip"] == "BORC"
            tutar_renk = "#dc2626" if is_borc else "#16a34a"
            rozet_cls = "fd-pill-red" if is_borc else "fd-pill-green"
            rozet_txt = "BORÇ • ÖDENECEK" if is_borc else "ALACAK • TAHSİL EDİLECEK"
            vade_uyari = '<span class="fd-pill-warn">VADESİ GEÇMİŞ</span>' if k["vadesi_gecmis"] else ""
            vade_fmt = k["vade"].strftime("%d.%m.%Y") if k["vade"] else "Vade belirtilmedi"
            tarih_fmt = k["tarih"].strftime("%d.%m.%Y")

            card = (
                f'<div class="fd-item-card">'
                f'<div class="fd-item-row">'
                f'<div>'
                f'<div class="fd-item-title">{k["unvan"]}{vade_uyari}</div>'
                f'<div class="fd-item-meta">📄 {k["belge_no"]} • İşlem: {tarih_fmt} • Vade: <b>{vade_fmt}</b></div>'
                f'<div class="fd-item-meta">{k["aciklama"]}</div>'
                f'<span class="{rozet_cls}">{rozet_txt}</span>'
                f'</div>'
                f'<div style="text-align:right; white-space:nowrap;">'
                f'<div style="font-size:1.05rem; font-weight:800; color:{tutar_renk};">{_fmt_tl(k["kalan"])}</div>'
                f'<div style="font-size:0.72rem; color:#64748b;">Toplam: {_fmt_tl(k["toplam"])}</div>'
                f'</div>'
                f'</div>'
                f'</div>'
            )
            st.markdown(card, unsafe_allow_html=True)

    with tab1:
        _kart_ciz(f_borclar, "Filtreye uygun borç kaydı bulunamadı.")

    with tab2:
        _kart_ciz(f_alacaklar, "Filtreye uygun alacak kaydı bulunamadı.")

    with tab3:
        _kart_ciz(f_takvim, "Vade takviminde kayıt bulunamadı.")


def main():
    st.set_page_config(page_title="Finansal Durum & Vade", layout="centered")
    finansal_durum_bileseni()


if __name__ == "__main__":
    main()
