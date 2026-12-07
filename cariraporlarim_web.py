import io
import sqlite3
from datetime import datetime
import pandas as pd
import streamlit as st

DB_PATH = "stok_takip.db"


def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cariler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cari_kodu TEXT,
            unvan TEXT,
            grup TEXT DEFAULT 'Müşteri',
            vergi_dairesi TEXT,
            vergi_no TEXT,
            telefon TEXT,
            il TEXT,
            ilce TEXT,
            adres TEXT,
            bakiye REAL DEFAULT 0
        )
        """
    )
    cur.execute("PRAGMA table_info(cariler)")
    mevcut = {r["name"] for r in cur.fetchall()}
    ek_sutunlar = {
        "cari_kodu": "TEXT",
        "unvan": "TEXT",
        "grup": "TEXT DEFAULT 'Müşteri'",
        "bakiye": "REAL DEFAULT 0",
        "il": "TEXT",
        "telefon": "TEXT",
    }
    for sutun, tip in ek_sutunlar.items():
        if sutun not in mevcut:
            cur.execute(f"ALTER TABLE cariler ADD COLUMN {sutun} {tip}")
    conn.commit()
    conn.close()


def fmt_tl(val):
    try:
        num = float(val or 0)
    except Exception:
        num = 0.0
    neg = num < 0
    num = abs(num)
    s = f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s} ₺"


def _kalem_fiyat_ve_metin(kd):
    sad = kd.get("stok_adi") or kd.get("urun_adi") or "Ürün"
    mik = float(kd.get("miktar") or 0)
    brm = kd.get("birim") or "Adet"
    kalinlik = kd.get("kalinlik") or kd.get("ebat") or ""

    fyt_raw = kd.get("birim_fiyat")
    if fyt_raw in (None, ""):
        fyt_raw = kd.get("fiyat")
    if fyt_raw in (None, ""):
        fyt_raw = kd.get("alis_fiyati")

    if fyt_raw not in (None, ""):
        fyt = float(fyt_raw or 0)
    else:
        satir_top = float(kd.get("toplam_tutar") or kd.get("tutar") or kd.get("genel_toplam") or 0)
        fyt = (satir_top / mik) if mik else 0.0

    ek_detay = f" [{kalinlik}]" if str(kalinlik).strip() else ""
    return f"{sad}{ek_detay} ({mik:g} {brm} × {fmt_tl(fyt)})"


def hesapla_cari_bakiyeleri():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM cariler ORDER BY id ASC")
    cariler = [dict(r) for r in cur.fetchall()]

    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tablolar = {r["name"] for r in cur.fetchall()}

    sonuc = []
    for c in cariler:
        cid = c["id"]
        unvan = (c.get("unvan") or "").strip()
        kod = (c.get("cari_kodu") or f"CR-{cid:04d}").strip()
        grup = (c.get("grup") or "Müşteri").strip()
        acilis_bakiye = float(c.get("bakiye") or 0)

        hareketler = []
        sira_sayac = 0

        if "stok_cikis_belgeleri" in tablolar:
            cur.execute("PRAGMA table_info(stok_cikis_belgeleri)")
            cols = {r["name"] for r in cur.fetchall()}
            where_parts = []
            params = []
            if "cari_id" in cols:
                where_parts.append("cari_id = ?")
                params.append(cid)
            if "cari_unvan" in cols and unvan:
                where_parts.append("cari_unvan = ?")
                params.append(unvan)
            if where_parts:
                cur.execute(
                    f"SELECT * FROM stok_cikis_belgeleri WHERE {' OR '.join(where_parts)}",
                    params,
                )
                for row in cur.fetchall():
                    r = dict(row)
                    sira_sayac += 1
                    tutar = float(r.get("genel_toplam") or r.get("toplam_tutar") or 0)
                    tarih = str(r.get("tarih") or r.get("islem_tarihi") or "")[:10]
                    belge_no = r.get("belge_no") or r.get("fatura_no") or f"STS-{r.get('id')}"
                    vade = str(r.get("vade_tarihi") or "")[:10]
                    kalem_ozet = []
                    if "stok_cikis_kalemleri" in tablolar:
                        cur.execute("PRAGMA table_info(stok_cikis_kalemleri)")
                        kcols = {x["name"] for x in cur.fetchall()}
                        fk = "belge_id" if "belge_id" in kcols else ("fatura_id" if "fatura_id" in kcols else None)
                        if fk:
                            cur.execute(f"SELECT * FROM stok_cikis_kalemleri WHERE {fk} = ?", (r["id"],))
                            for k in cur.fetchall():
                                kalem_ozet.append(_kalem_fiyat_ve_metin(dict(k)))
                    hareketler.append({
                        "_sira": sira_sayac,
                        "tarih": tarih or datetime.now().strftime("%Y-%m-%d"),
                        "tur": "Satış Faturası",
                        "belge_no": belge_no,
                        "aciklama": r.get("aciklama") or "Stok Satış / Çıkış",
                        "vade": vade,
                        "odeme_yontemi": "",
                        "borc": tutar,
                        "alacak": 0.0,
                        "kalemler": kalem_ozet,
                    })

        if "stok_giris_belgeleri" in tablolar:
            cur.execute("PRAGMA table_info(stok_giris_belgeleri)")
            cols = {r["name"] for r in cur.fetchall()}
            where_parts = []
            params = []
            if "cari_id" in cols:
                where_parts.append("cari_id = ?")
                params.append(cid)
            if "cari_unvan" in cols and unvan:
                where_parts.append("cari_unvan = ?")
                params.append(unvan)
            if where_parts:
                cur.execute(
                    f"SELECT * FROM stok_giris_belgeleri WHERE {' OR '.join(where_parts)}",
                    params,
                )
                for row in cur.fetchall():
                    r = dict(row)
                    sira_sayac += 1
                    tutar = float(r.get("genel_toplam") or r.get("toplam_tutar") or 0)
                    tarih = str(r.get("tarih") or r.get("islem_tarihi") or "")[:10]
                    belge_no = r.get("belge_no") or r.get("irsaliye_no") or f"IRS-{r.get('id')}"
                    vade = str(r.get("vade_tarihi") or "")[:10]
                    kalem_ozet = []
                    if "stok_giris_kalemleri" in tablolar:
                        cur.execute("PRAGMA table_info(stok_giris_kalemleri)")
                        kcols = {x["name"] for x in cur.fetchall()}
                        fk = "belge_id" if "belge_id" in kcols else ("fatura_id" if "fatura_id" in kcols else None)
                        if fk:
                            cur.execute(f"SELECT * FROM stok_giris_kalemleri WHERE {fk} = ?", (r["id"],))
                            for k in cur.fetchall():
                                kalem_ozet.append(_kalem_fiyat_ve_metin(dict(k)))
                    hareketler.append({
                        "_sira": sira_sayac,
                        "tarih": tarih or datetime.now().strftime("%Y-%m-%d"),
                        "tur": "Alış / Giriş",
                        "belge_no": belge_no,
                        "aciklama": r.get("aciklama") or "Stok Girişi / İrsaliye",
                        "vade": vade,
                        "odeme_yontemi": "",
                        "borc": 0.0,
                        "alacak": tutar,
                        "kalemler": kalem_ozet,
                    })

        if "tahsilatlar" in tablolar:
            cur.execute("PRAGMA table_info(tahsilatlar)")
            cols = {r["name"] for r in cur.fetchall()}
            where_parts = []
            params = []
            if "cari_id" in cols:
                where_parts.append("cari_id = ?")
                params.append(cid)
            if "cari_unvan" in cols and unvan:
                where_parts.append("cari_unvan = ?")
                params.append(unvan)
            if where_parts:
                cur.execute(f"SELECT * FROM tahsilatlar WHERE {' OR '.join(where_parts)}", params)
                for row in cur.fetchall():
                    r = dict(row)
                    sira_sayac += 1
                    tutar = float(r.get("tutar") or 0)
                    hareketler.append({
                        "_sira": sira_sayac,
                        "tarih": str(r.get("tarih") or datetime.now().strftime("%Y-%m-%d"))[:10],
                        "tur": "Tahsilat",
                        "belge_no": r.get("makbuz_no") or f"THS-{r.get('id')}",
                        "aciklama": r.get("aciklama") or "Tahsilat Makbuzu",
                        "vade": "",
                        "odeme_yontemi": r.get("odeme_yontemi") or r.get("yontem") or "",
                        "borc": 0.0,
                        "alacak": tutar,
                        "kalemler": [],
                    })

        if "odemeler" in tablolar:
            cur.execute("PRAGMA table_info(odemeler)")
            cols = {r["name"] for r in cur.fetchall()}
            where_parts = []
            params = []
            if "cari_id" in cols:
                where_parts.append("cari_id = ?")
                params.append(cid)
            if "cari_unvan" in cols and unvan:
                where_parts.append("cari_unvan = ?")
                params.append(unvan)
            if where_parts:
                cur.execute(f"SELECT * FROM odemeler WHERE {' OR '.join(where_parts)}", params)
                for row in cur.fetchall():
                    r = dict(row)
                    sira_sayac += 1
                    tutar = float(r.get("tutar") or 0)
                    hareketler.append({
                        "_sira": sira_sayac,
                        "tarih": str(r.get("tarih") or datetime.now().strftime("%Y-%m-%d"))[:10],
                        "tur": "Ödeme",
                        "belge_no": r.get("makbuz_no") or f"ODM-{r.get('id')}",
                        "aciklama": r.get("aciklama") or "Ödeme Makbuzu",
                        "vade": "",
                        "odeme_yontemi": r.get("odeme_yontemi") or r.get("yontem") or "",
                        "borc": tutar,
                        "alacak": 0.0,
                        "kalemler": [],
                    })

        hareketler.sort(key=lambda x: (x["tarih"], x["_sira"]))
        yuruyen = acilis_bakiye
        for h in hareketler:
            yuruyen += h["borc"] - h["alacak"]
            h["kalan_bakiye"] = yuruyen

        net = yuruyen

        sonuc.append({
            "id": cid,
            "cari_kodu": kod,
            "unvan": unvan or f"Cari #{cid}",
            "grup": grup,
            "acilis_bakiye": acilis_bakiye,
            "net_bakiye": net,
            "hareketler": hareketler,
        })

    conn.close()
    return sonuc


def inject_styles():
    st.markdown(
        """
        <style>
        .cr-hero {
            background: linear-gradient(135deg, #1b4d5c 0%, #245f70 100%);
            border-radius: 16px;
            padding: 14px 10px;
            color: #ffffff;
            display: flex;
            justify-content: space-between;
            align-items: center;
            text-align: center;
            box-shadow: 0 6px 16px rgba(27, 77, 92, 0.22);
            margin-bottom: 12px;
        }
        .cr-hero-col {
            flex: 1;
            padding: 2px 4px;
        }
        .cr-hero-col:not(:last-child) {
            border-right: 1px solid rgba(255, 255, 255, 0.22);
        }
        .cr-hero-lbl {
            font-size: 11px;
            color: #d6e9ee;
            margin-bottom: 3px;
            font-weight: 500;
        }
        .cr-hero-val {
            font-size: 15px;
            font-weight: 800;
            color: #ffffff;
            letter-spacing: -0.2px;
        }

        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-filter-marker) {
            background: #ffffff !important;
            border-radius: 16px !important;
            border: 1px solid #e2e8f0 !important;
            padding: 12px 12px 10px 12px !important;
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.05) !important;
            margin-bottom: 12px !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-filter-marker) input {
            background: #f8fafc !important;
            border: 1px solid #cbd5e1 !important;
            border-radius: 12px !important;
            height: 40px !important;
            font-size: 13px !important;
            color: #1e293b !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-filter-marker) button {
            border-radius: 999px !important;
            height: 35px !important;
            min-height: 35px !important;
            font-size: 12.5px !important;
            font-weight: 600 !important;
            padding: 0 10px !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-filter-marker) button[kind="primary"] {
            background: #1b4d5c !important;
            border-color: #1b4d5c !important;
            color: #ffffff !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-filter-marker) button[kind="secondary"] {
            background: #ffffff !important;
            border: 1.5px solid #cbd5e1 !important;
            color: #1e293b !important;
        }

        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-card-marker) {
            background: #ffffff !important;
            border-radius: 16px !important;
            border: 1px solid #e2e8f0 !important;
            padding: 13px 13px 11px 13px !important;
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.05) !important;
            margin-bottom: 10px !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-card-marker) button[kind="primary"] {
            background: #1b4d5c !important;
            border: none !important;
            border-radius: 10px !important;
            color: #ffffff !important;
            font-weight: 700 !important;
            font-size: 12.5px !important;
            height: 34px !important;
            min-height: 34px !important;
            padding: 0 12px !important;
            box-shadow: 0 2px 6px rgba(27, 77, 92, 0.25) !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-card-marker) button[kind="primary"]:hover {
            background: #143c48 !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.cr-card-marker) button[kind="secondary"] {
            background: #f1f5f9 !important;
            border: 1px solid #cbd5e1 !important;
            border-radius: 10px !important;
            color: #1b4d5c !important;
            font-weight: 700 !important;
            font-size: 12.5px !important;
            height: 34px !important;
            min-height: 34px !important;
        }

        .cr-unvan {
            font-size: 16px;
            font-weight: 800;
            color: #0f172a;
            line-height: 1.25;
            margin-bottom: 5px;
        }
        .cr-badge-musteri {
            display: inline-block;
            background: #e6f6ec;
            color: #15803d;
            font-size: 10.5px;
            font-weight: 800;
            padding: 2px 8px;
            border-radius: 6px;
            letter-spacing: 0.3px;
            margin-bottom: 6px;
        }
        .cr-badge-tedarikci {
            display: inline-block;
            background: #fef3c7;
            color: #b45309;
            font-size: 10.5px;
            font-weight: 800;
            padding: 2px 8px;
            border-radius: 6px;
            letter-spacing: 0.3px;
            margin-bottom: 6px;
        }
        .cr-kod {
            font-size: 12px;
            color: #64748b;
            font-weight: 600;
        }
        .cr-bal-alacak {
            background: #e6f6ec;
            color: #15803d;
            border-radius: 10px;
            padding: 6px 8px;
            text-align: center;
            font-size: 13px;
            font-weight: 800;
            margin-bottom: 7px;
            white-space: nowrap;
        }
        .cr-bal-borc {
            background: #fee2e2;
            color: #b91c1c;
            border-radius: 10px;
            padding: 6px 8px;
            text-align: center;
            font-size: 13px;
            font-weight: 800;
            margin-bottom: 7px;
            white-space: nowrap;
        }
        .cr-bal-sifir {
            background: #f1f5f9;
            color: #475569;
            border-radius: 10px;
            padding: 6px 8px;
            text-align: center;
            font-size: 13px;
            font-weight: 800;
            margin-bottom: 7px;
            white-space: nowrap;
        }
        .cr-eks-box {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 10px;
            margin-top: 8px;
        }
        .cr-eks-ozet {
            display: flex;
            justify-content: space-between;
            background: #eef4f6;
            border-radius: 8px;
            padding: 7px 8px;
            margin-bottom: 8px;
            font-size: 11px;
            text-align: center;
        }
        .cr-eks-row {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 8px 10px;
            margin-bottom: 6px;
        }
        .cr-kalem-tag {
            font-size: 11px;
            color: #334155;
            background: #f1f5f9;
            border-radius: 6px;
            padding: 3px 7px;
            margin-top: 4px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def cari_raporlari_bileseni():
    init_db()
    inject_styles()

    if "cr_filtre" not in st.session_state:
        st.session_state.cr_filtre = "Tümü"
    if "cr_acik_id" not in st.session_state:
        st.session_state.cr_acik_id = None

    st.markdown(
        "<h2 style='margin: 2px 0 10px 0; font-size: 24px; font-weight: 800; color: #0f172a;'>Cari Raporlarım</h2>",
        unsafe_allow_html=True,
    )

    cariler = hesapla_cari_bakiyeleri()
    toplam_alacak = sum(c["net_bakiye"] for c in cariler if c["net_bakiye"] > 0)
    toplam_borc = sum(abs(c["net_bakiye"]) for c in cariler if c["net_bakiye"] < 0)
    net_bakiye = toplam_alacak - toplam_borc

    st.markdown(
        f"""<div class="cr-hero">
<div class="cr-hero-col"><div class="cr-hero-lbl">Toplam Alacak:</div><div class="cr-hero-val">{fmt_tl(toplam_alacak)}</div></div>
<div class="cr-hero-col"><div class="cr-hero-lbl">Toplam Borç:</div><div class="cr-hero-val">{fmt_tl(toplam_borc)}</div></div>
<div class="cr-hero-col"><div class="cr-hero-lbl">Net Bakiye:</div><div class="cr-hero-val">{fmt_tl(net_bakiye)}</div></div>
</div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        st.markdown('<div class="cr-filter-marker" style="display:none;"></div>', unsafe_allow_html=True)
        arama = st.text_input(
            "Cari Ara",
            placeholder="🔍 Cari ünvan veya kod ara...",
            label_visibility="collapsed",
            key="cr_arama_input",
        )
        c1, c2, c3 = st.columns(3, gap="small")
        with c1:
            if st.button(
                "Tümü",
                key="cr_btn_tumu",
                type="primary" if st.session_state.cr_filtre == "Tümü" else "secondary",
                use_container_width=True,
            ):
                st.session_state.cr_filtre = "Tümü"
                st.rerun()
        with c2:
            if st.button(
                "Alacaklılar",
                key="cr_btn_alacak",
                type="primary" if st.session_state.cr_filtre == "Alacaklılar" else "secondary",
                use_container_width=True,
            ):
                st.session_state.cr_filtre = "Alacaklılar"
                st.rerun()
        with c3:
            if st.button(
                "Borçlular",
                key="cr_btn_borc",
                type="primary" if st.session_state.cr_filtre == "Borçlular" else "secondary",
                use_container_width=True,
            ):
                st.session_state.cr_filtre = "Borçlular"
                st.rerun()

    st.markdown(
        "<div style='font-size: 16px; font-weight: 800; color: #0f172a; margin: 6px 0 8px 2px;'>Cari Bakiye & Ekstre Listesi</div>",
        unsafe_allow_html=True,
    )

    filtrelenmis = []
    q = (arama or "").strip().lower()
    for c in cariler:
        if q and q not in c["unvan"].lower() and q not in c["cari_kodu"].lower():
            continue
        if st.session_state.cr_filtre == "Alacaklılar" and c["net_bakiye"] <= 0:
            continue
        if st.session_state.cr_filtre == "Borçlular" and c["net_bakiye"] >= 0:
            continue
        filtrelenmis.append(c)

    if not filtrelenmis:
        st.info("Seçilen filtreye uygun cari hesap bulunamadı.")
        return

    for c in filtrelenmis:
        cid = c["id"]
        net = c["net_bakiye"]
        grup_upper = c["grup"].upper()
        badge_cls = "cr-badge-tedarikci" if "TEDAR" in grup_upper else "cr-badge-musteri"

        if net > 0:
            bal_cls = "cr-bal-alacak"
            bal_txt = f"{fmt_tl(net)} Alacak"
        elif net < 0:
            bal_cls = "cr-bal-borc"
            bal_txt = f"{fmt_tl(abs(net))} Borç"
        else:
            bal_cls = "cr-bal-sifir"
            bal_txt = f"{fmt_tl(0)} Bakiye"

        acik_mi = st.session_state.cr_acik_id == cid

        with st.container(border=True):
            st.markdown('<div class="cr-card-marker" style="display:none;"></div>', unsafe_allow_html=True)
            sol, sag = st.columns([1.25, 1.05], gap="small")
            with sol:
                st.markdown(
                    f"""<div>
<div class="cr-unvan">{c['unvan']}</div>
<div><span class="{badge_cls}">{grup_upper}</span></div>
<div class="cr-kod">{c['cari_kodu']}</div>
</div>""",
                    unsafe_allow_html=True,
                )
            with sag:
                st.markdown(f'<div class="{bal_cls}">{bal_txt}</div>', unsafe_allow_html=True)
                btn_label = "Ekstreyi Kapat ▲" if acik_mi else "Ekstre Gör"
                if st.button(
                    btn_label,
                    key=f"cr_eks_btn_{cid}",
                    type="secondary" if acik_mi else "primary",
                    use_container_width=True,
                ):
                    st.session_state.cr_acik_id = None if acik_mi else cid
                    st.rerun()

            if acik_mi:
                hareketler = c["hareketler"]
                d_borc = sum(h["borc"] for h in hareketler)
                d_alacak = sum(h["alacak"] for h in hareketler)
                d_net = d_borc - d_alacak

                st.markdown(
                    f"""<div class="cr-eks-box">
<div style="font-size:12.5px; font-weight:800; color:#1b4d5c; margin-bottom:6px;">📄 {c['unvan']} ({c['cari_kodu']}) — Detaylı Ekstre</div>
<div class="cr-eks-ozet">
  <div><div style="color:#64748b;">Dönem Borç</div><div style="font-weight:800; color:#b91c1c;">{fmt_tl(d_borc)}</div></div>
  <div><div style="color:#64748b;">Dönem Alacak</div><div style="font-weight:800; color:#15803d;">{fmt_tl(d_alacak)}</div></div>
  <div><div style="color:#64748b;">Hareket Neti</div><div style="font-weight:800; color:#0f172a;">{fmt_tl(d_net)}</div></div>
</div>
</div>""",
                    unsafe_allow_html=True,
                )

                if not hareketler:
                    st.caption("Bu cari hesaba ait henüz fatura, tahsilat veya ödeme hareketi bulunmuyor.")
                else:
                    for h in reversed(hareketler):
                        if h["borc"] > 0:
                            tutar_html = f"<span style='color:#b91c1c; font-weight:800;'>Borç: {fmt_tl(h['borc'])}</span>"
                        else:
                            tutar_html = f"<span style='color:#15803d; font-weight:800;'>Alacak: {fmt_tl(h['alacak'])}</span>"

                        ekstra_bilgi = []
                        if h.get("vade"):
                            ekstra_bilgi.append(f"Vade: {h['vade']}")
                        if h.get("odeme_yontemi"):
                            ekstra_bilgi.append(h["odeme_yontemi"])
                        if h.get("aciklama"):
                            ekstra_bilgi.append(h["aciklama"])
                        alt_metin = " • ".join(ekstra_bilgi)

                        kalem_html = ""
                        if h.get("kalemler"):
                            kalem_satirlari = "<br>".join(f"• {k}" for k in h["kalemler"])
                            kalem_html = f'<div class="cr-kalem-tag">{kalem_satirlari}</div>'

                        st.markdown(
                            f"""<div class="cr-eks-row">
<div style="display:flex; justify-content:space-between; align-items:center; font-size:12.5px;">
  <span style="font-weight:800; color:#0f172a;">{h['tur']} • <span style="color:#1b4d5c;">{h['belge_no']}</span></span>
  {tutar_html}
</div>
<div style="display:flex; justify-content:space-between; align-items:center; font-size:11px; color:#64748b; margin-top:3px;">
  <span>📅 {h['tarih']} {('• ' + alt_metin) if alt_metin else ''}</span>
  <span style="font-weight:700; color:#334155;">Bakiye: {fmt_tl(h['kalan_bakiye'])}</span>
</div>
{kalem_html}
</div>""",
                            unsafe_allow_html=True,
                        )

                    df_eks = pd.DataFrame([
                        {
                            "Tarih": h["tarih"],
                            "İşlem Türü": h["tur"],
                            "Belge No": h["belge_no"],
                            "Açıklama": h["aciklama"],
                            "Vade": h["vade"],
                            "Ödeme Yöntemi": h["odeme_yontemi"],
                            "Kalemler": " | ".join(h["kalemler"]),
                            "Borç (TL)": h["borc"],
                            "Alacak (TL)": h["alacak"],
                            "Yürüyen Bakiye (TL)": h["kalan_bakiye"],
                        }
                        for h in hareketler
                    ])
                    csv_buf = io.StringIO()
                    df_eks.to_csv(csv_buf, index=False, sep=";")
                    st.download_button(
                        label="📥 Ayrıntılı Ekstreyi CSV İndir",
                        data=csv_buf.getvalue().encode("utf-8-sig"),
                        file_name=f"{c['cari_kodu']}_ekstre.csv",
                        mime="text/csv",
                        key=f"cr_csv_{cid}",
                        use_container_width=True,
                    )


cariraporlarim_bileseni = cari_raporlari_bileseni

if __name__ == "__main__":
    st.set_page_config(page_title="Cari Raporlarım", layout="centered")
    cari_raporlari_bileseni()