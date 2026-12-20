# -*- coding: utf-8 -*-
"""Stok Durumu mobil ekranı (stokdurumu_web.py)."""
from __future__ import annotations

import html
import re
import sqlite3
from pathlib import Path
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "stok_takip.db"
BIRIM_SECENEKLERI = ["Adet", "m²", "m³", "mtül", "Kg", "Litre", "Paket", "Kutu", "Metre"]
FILTRE_SECENEKLERI = [
    "Stokta Olanlar (> 0)",
    "Tümü",
    "Kritik Stok (1 - 5)",
    "Tükenenler (0)",
]


def tr_lower(metin: str) -> str:
    return (
        str(metin or "")
        .replace("İ", "i")
        .replace("I", "ı")
        .lower()
    )


def tr_capitalize_word(kelime: str) -> str:
    if not kelime:
        return ""
    kucuk = tr_lower(kelime)
    ilk = kucuk[0]
    if ilk == "i":
        ilk_buyuk = "İ"
    elif ilk == "ı":
        ilk_buyuk = "I"
    else:
        ilk_buyuk = ilk.upper()
    return ilk_buyuk + kucuk[1:]


def baslik_harfleri_buyut(metin: str) -> str:
    temiz = " ".join(str(metin or "").strip().split())
    if not temiz:
        return ""
    return " ".join(tr_capitalize_word(parca) for parca in temiz.split(" "))


def normalize_birim(birim: str | None) -> str:
    b = str(birim or "").strip()
    if b in BIRIM_SECENEKLERI:
        return b
    b_low = tr_lower(b)
    for sec in BIRIM_SECENEKLERI:
        if tr_lower(sec) == b_low:
            return sec
    return "m²"


def _tr_sayi(deger: float | int | None, ondalik: int = 2) -> str:
    if deger is None:
        return "0,00"
    try:
        sayi = float(deger)
    except (TypeError, ValueError):
        return str(deger)
    fmt = f"{sayi:,.{ondalik}f}"
    return fmt.replace(",", "X").replace(".", ",").replace("X", ".")


def _sayi_al(deger) -> float:
    if deger is None:
        return 0.0
    if isinstance(deger, (int, float)):
        return float(deger)
    ham = str(deger).replace("₺", "").replace("TL", "").strip()
    if not ham:
        return 0.0
    if "," in ham:
        parcalar = ham.split(",", 1)
        tam = re.sub(r"[^\d-]", "", parcalar[0]) or "0"
        kurus = re.sub(r"[^\d]", "", parcalar[1])[:2]
        return float(f"{tam}.{kurus}" if kurus else tam)
    if "." in ham:
        nokta_parcalar = ham.split(".")
        if len(nokta_parcalar) == 2 and nokta_parcalar[1].isdigit() and len(nokta_parcalar[1]) in (1, 2):
            return float(f"{nokta_parcalar[0] or '0'}.{nokta_parcalar[1]}")
        if all(p.lstrip("-").isdigit() for p in nokta_parcalar):
            return float("".join(nokta_parcalar))
    temiz = re.sub(r"[^\d-]", "", ham)
    return float(temiz) if temiz else 0.0


def _ensure_stok_tablosu(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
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
    cur.execute("PRAGMA table_info(stok_kartlari)")
    mevcut = {r[1] for r in cur.fetchall()}
    eksikler = {
        "stok_kodu": "TEXT",
        "birim": "TEXT DEFAULT 'm²'",
        "stok_turu": "TEXT DEFAULT 'Plaka'",
        "miktar": "REAL DEFAULT 0.0",
        "alis_fiyati": "REAL DEFAULT 0.0",
        "satis_fiyati": "REAL DEFAULT 0.0",
    }
    for kolon, tanim in eksikler.items():
        if kolon not in mevcut:
            cur.execute(f"ALTER TABLE stok_kartlari ADD COLUMN {kolon} {tanim}")
    conn.commit()


def _stok_kayitlarini_getir() -> tuple[list[dict], str]:
    try:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _ensure_stok_tablosu(conn)
        cur = conn.cursor()

        cur.execute(
            """
            SELECT
                id,
                COALESCE(stok_kodu, '-') AS stok_kodu,
                COALESCE(stok_adi, 'İsimsiz Ürün') AS stok_adi,
                COALESCE(stok_turu, 'Plaka') AS stok_turu,
                COALESCE(birim, 'm²') AS birim,
                COALESCE(miktar, 0.0) AS miktar,
                COALESCE(alis_fiyati, 0.0) AS alis_fiyati,
                COALESCE(satis_fiyati, 0.0) AS satis_fiyati
            FROM stok_kartlari
            ORDER BY stok_adi ASC, id DESC
            """
        )
        satirlar = cur.fetchall()
        conn.close()

        sonuc: list[dict] = []
        for s in satirlar:
            miktar_sayi = _sayi_al(s["miktar"])
            alis_sayi = _sayi_al(s["alis_fiyati"])
            satis_sayi = _sayi_al(s["satis_fiyati"])
            birim_norm = normalize_birim(s["birim"])
            ad_norm = baslik_harfleri_buyut(s["stok_adi"]) or "İsimsiz Ürün"
            tur_norm = baslik_harfleri_buyut(s["stok_turu"]) or "Genel"

            sonuc.append(
                {
                    "id": int(s["id"]),
                    "kod": str(s["stok_kodu"] or "-").strip() or "-",
                    "ad": ad_norm,
                    "tur": tur_norm,
                    "birim": birim_norm,
                    "miktar": miktar_sayi,
                    "alis": alis_sayi,
                    "satis": satis_sayi,
                }
            )
        return sonuc, DB_PATH.name
    except Exception as exc:
        st.warning(f"Veritabanı okuma uyarısı: {exc}")
        return [], DB_PATH.name


def stok_durumu_bileseni():
    if not st.session_state.get("sd_filtre_baslatildi"):
        st.session_state["sd_durum_filtre"] = FILTRE_SECENEKLERI[0]
        st.session_state["sd_filtre_baslatildi"] = True

    st.markdown(
        """<style>
* { box-sizing: border-box !important; }
html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; }
.main .block-container { max-width: 100% !important; padding-left: 0.75rem !important; padding-right: 0.75rem !important; padding-bottom: 5.5rem !important; }
.sd-baslik-kart { display: flex; align-items: center; justify-content: space-between; margin-bottom: 0.75rem; }
.sd-baslik-sol { display: flex; align-items: center; gap: 0.6rem; }
.sd-ikon-kutu { width: 38px; height: 38px; border-radius: 10px; background: #e6f4f1; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
.sd-baslik-metin { font-size: 1.15rem; font-weight: 800; color: #0f172a; margin: 0; }
.sd-kpi-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.55rem; margin: 0.75rem 0 0.65rem 0; }
.sd-kpi-kart { background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%); border: 1px solid #e2e8f0; border-radius: 14px; padding: 0.75rem 0.75rem; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04); min-width: 0; }
.sd-kpi-etiket { font-size: 0.72rem; font-weight: 700; color: #64748b; margin-bottom: 0.22rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sd-kpi-deger { font-size: 1.15rem; font-weight: 800; color: #0f172a; font-variant-numeric: tabular-nums; line-height: 1.2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sd-birim-ozet { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 0.55rem 0.75rem; margin-bottom: 0.85rem; font-size: 0.76rem; color: #334155; display: flex; flex-wrap: wrap; gap: 0.45rem; align-items: center; }
.sd-birim-chip { background: #f1f5f9; color: #0f172a; font-weight: 700; padding: 0.2rem 0.5rem; border-radius: 7px; font-variant-numeric: tabular-nums; }

.sd-ozet-sarici { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 16px; box-shadow: 0 3px 10px rgba(15, 23, 42, 0.05); margin-top: 0.25rem; }
.sd-ozet-tablo { width: 100%; min-width: 340px; border-collapse: collapse; }
.sd-ozet-tablo thead th { background: #164e63; color: #ffffff; font-size: 0.78rem; font-weight: 700; text-align: left; padding: 0.72rem 0.75rem; white-space: nowrap; }
.sd-ozet-tablo thead th.sd-sag { text-align: right; }
.sd-ozet-tablo tbody td { padding: 0.72rem 0.75rem; border-bottom: 1px solid #eef2f6; vertical-align: middle; font-size: 0.8rem; color: #334155; font-variant-numeric: tabular-nums; }
.sd-ozet-tablo tbody tr:last-child td { border-bottom: none; }
.sd-ozet-tablo tbody tr:nth-child(even) { background: #f9fbfc; }
.sd-urun-ad { font-size: 0.84rem; font-weight: 700; color: #0f172a; line-height: 1.25; }
.sd-urun-kod { font-size: 0.72rem; color: #64748b; margin-top: 0.14rem; }
.sd-tur-hucre { color: #475569; white-space: nowrap; }
.sd-mevcut-hucre { text-align: right; white-space: nowrap; font-weight: 700; color: #0f172a; }

.sd-kart-sarici { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; overflow: hidden; box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04); margin-top: 0.25rem; }
.sd-kart-tablo { width: 100%; border-collapse: collapse; table-layout: fixed; }
.sd-kart-tablo thead th { background: #f8fafc; color: #475569; font-size: 0.72rem; font-weight: 800; text-align: left; padding: 0.6rem 0.75rem; border-bottom: 1px solid #e2e8f0; text-transform: uppercase; letter-spacing: 0.02em; }
.sd-kart-tablo thead th.sd-sag { text-align: right; width: 118px; }
.sd-kart-tablo tbody td { padding: 0.72rem 0.75rem; border-bottom: 1px solid #f1f5f9; vertical-align: middle; min-width: 0; }
.sd-kart-tablo tbody tr:last-child td { border-bottom: none; }
.sd-kart-tablo tbody tr:nth-child(even) { background: #fcfcfd; }
.sd-kart-ad { font-size: 0.88rem; font-weight: 700; color: #0f172a; margin-bottom: 0.26rem; word-break: break-word; }
.sd-urun-meta { display: flex; flex-wrap: wrap; gap: 0.35rem; align-items: center; }
.sd-kod-rozet { background: #f1f5f9; color: #475569; font-size: 0.7rem; font-weight: 700; padding: 0.14rem 0.45rem; border-radius: 6px; }
.sd-tur-rozet { background: #e6f4f1; color: #0f766e; font-size: 0.7rem; font-weight: 600; padding: 0.14rem 0.45rem; border-radius: 6px; }
.sd-fiyat-metin { font-size: 0.72rem; color: #64748b; font-weight: 600; }
.sd-hucre-sag { text-align: right; white-space: nowrap; }
.sd-miktar-rozet { display: inline-block; padding: 0.28rem 0.58rem; border-radius: 9px; font-size: 0.78rem; font-weight: 800; white-space: nowrap; font-variant-numeric: tabular-nums; }
.sd-stok-var { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.sd-stok-kritik { background: #fffbeb; color: #b45309; border: 1px solid #fde68a; }
.sd-stok-yok { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.sd-bos-durum { background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 14px; padding: 1.5rem 1rem; text-align: center; color: #475569; margin-top: 0.5rem; }

@media screen and (max-width: 480px) {
.main .block-container { padding-left: 6px !important; padding-right: 6px !important; padding-bottom: 5.5rem !important; }
[data-testid="stHorizontalBlock"] { display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; gap: 6px !important; width: 100% !important; }
[data-testid="stHorizontalBlock"] > div { flex: 1 1 0 !important; min-width: 0 !important; }
.sd-baslik-metin { font-size: 1.05rem !important; }
.sd-kpi-grid { gap: 0.35rem !important; }
.sd-kpi-kart { padding: 0.6rem 0.55rem !important; }
.sd-kpi-etiket { font-size: 0.66rem !important; }
.sd-kpi-deger { font-size: 0.92rem !important; }
.sd-ozet-tablo { min-width: 310px; }
.sd-ozet-tablo thead th { padding: 0.58rem 0.55rem; font-size: 0.72rem; }
.sd-ozet-tablo tbody td { padding: 0.58rem 0.55rem; font-size: 0.74rem; }
.sd-urun-ad { font-size: 0.78rem; }
.sd-urun-kod { font-size: 0.68rem; }
.sd-kart-tablo thead th { padding: 0.54rem 0.55rem !important; font-size: 0.68rem !important; }
.sd-kart-tablo thead th.sd-sag { width: 98px !important; }
.sd-kart-tablo tbody td { padding: 0.62rem 0.55rem !important; }
.sd-kart-ad { font-size: 0.82rem !important; }
.sd-miktar-rozet { font-size: 0.72rem !important; padding: 0.25rem 0.46rem !important; }
div.stButton > button { width: 100% !important; min-width: 0 !important; font-size: 0.75rem !important; padding: 5px 4px !important; }
}
</style>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sd-baslik-kart"><div class="sd-baslik-sol"><div class="sd-ikon-kutu"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#0f766e" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg></div><div class="sd-baslik-metin">Stok Durumu</div></div></div>""",
        unsafe_allow_html=True,
    )

    col_ara, col_yenile = st.columns([3.2, 1.1])
    with col_ara:
        arama = st.text_input(
            "Stok Ara",
            key="sd_arama_metni",
            placeholder="Stok adı, kodu, türü veya birimine göre ara...",
            label_visibility="collapsed",
        )
    with col_yenile:
        if st.button("🔄 Yenile", key="sd_yenile_btn", use_container_width=True):
            st.rerun()

    col_filtre, col_gorunum = st.columns([1.25, 1.0])
    with col_filtre:
        filtre = st.selectbox(
            "Stok Durum Filtresi",
            FILTRE_SECENEKLERI,
            key="sd_durum_filtre",
            label_visibility="collapsed",
        )
    with col_gorunum:
        gorunum = st.selectbox(
            "Görünüm Türü",
            ["Özet Tablo", "Kart / Özet Tablo"],
            key="sd_gorunum_turu",
            label_visibility="collapsed",
        )

    kayitlar, _ = _stok_kayitlarini_getir()

    q = tr_lower(arama).strip()
    filtrelenmis: list[dict] = []
    for k in kayitlar:
        if q:
            birlesik = tr_lower(f"{k['kod']} {k['ad']} {k['tur']} {k['birim']}")
            if q not in birlesik:
                continue
        m = k["miktar"]
        if filtre == "Stokta Olanlar (> 0)" and m <= 0:
            continue
        elif filtre == "Kritik Stok (1 - 5)" and not (0 < m <= 5):
            continue
        elif filtre == "Tükenenler (0)" and m > 0:
            continue
        filtrelenmis.append(k)

    toplam_kayit = len(filtrelenmis)
    birim_toplamlari: dict[str, float] = {}
    tahmini_maliyet_toplam = 0.0
    for x in filtrelenmis:
        b_adi = x["birim"] or "m²"
        birim_toplamlari[b_adi] = birim_toplamlari.get(b_adi, 0.0) + x["miktar"]
        referans_fiyat = x["alis"] if x["alis"] > 0 else x["satis"]
        if x["miktar"] > 0 and referans_fiyat > 0:
            tahmini_maliyet_toplam += x["miktar"] * referans_fiyat

    birim_chipleri = "".join(
        f'<span class="sd-birim-chip">{_tr_sayi(val)} {html.escape(birim)}</span>'
        for birim, val in birim_toplamlari.items()
    )

    st.markdown(
        f'<div class="sd-kpi-grid">'
        f'<div class="sd-kpi-kart"><div class="sd-kpi-etiket">Toplam Kayıt</div><div class="sd-kpi-deger">{toplam_kayit}</div></div>'
        f'<div class="sd-kpi-kart"><div class="sd-kpi-etiket">Birim Sayısı</div><div class="sd-kpi-deger" style="color:#164e63;">{len(birim_toplamlari)}</div></div>'
        f'<div class="sd-kpi-kart"><div class="sd-kpi-etiket">Stok Değeri</div><div class="sd-kpi-deger" style="color:#0f766e;">₺ {_tr_sayi(tahmini_maliyet_toplam)}</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if birim_chipleri:
        st.markdown(
            f'<div class="sd-birim-ozet"><span style="font-weight:700;color:#475569;">Birim Toplamları:</span>{birim_chipleri}</div>',
            unsafe_allow_html=True,
        )

    if not filtrelenmis:
        st.markdown(
            """<div class="sd-bos-durum"><div style="font-size:1.4rem; margin-bottom:0.35rem;">📦</div><div style="font-weight:700; color:#1e293b; font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem; color:#64748b; margin-top:0.2rem;">Arama veya filtre kriterlerine uygun stok kaydı mevcut değil.</div></div>""",
            unsafe_allow_html=True,
        )
        return

    if gorunum == "Özet Tablo":
        satir_listesi: list[str] = []
        for item in filtrelenmis:
            fiyat_satiri = ""
            if item["satis"] > 0:
                fiyat_satiri = f"Satış: ₺ {_tr_sayi(item['satis'])}"
            elif item["alis"] > 0:
                fiyat_satiri = f"Alış: ₺ {_tr_sayi(item['alis'])}"
            fiyat_html = f'<div class="sd-urun-kod">{html.escape(fiyat_satiri)}</div>' if fiyat_satiri else ""

            satir_html = (
                "<tr>"
                "<td>"
                f'<div class="sd-urun-ad">{html.escape(item["ad"])}</div>'
                f'<div class="sd-urun-kod">{html.escape(item["kod"])}</div>'
                "</td>"
                f'<td class="sd-tur-hucre">{html.escape(item["tur"])}</td>'
                f'<td class="sd-mevcut-hucre">{_tr_sayi(item["miktar"])} {html.escape(item["birim"])}{fiyat_html}</td>'
                "</tr>"
            )
            satir_listesi.append(satir_html)

        tablo_html = (
            '<div class="sd-ozet-sarici">'
            '<table class="sd-ozet-tablo">'
            "<thead>"
            "<tr>"
            "<th>Ürün / Kod</th>"
            "<th>Tür</th>"
            '<th class="sd-sag">Mevcut</th>'
            "</tr>"
            "</thead>"
            f'<tbody>{"".join(satir_listesi)}</tbody>'
            "</table>"
            "</div>"
        )
        st.markdown(tablo_html, unsafe_allow_html=True)
    else:
        satir_listesi = []
        for item in filtrelenmis:
            m = item["miktar"]
            if m <= 0:
                rozet_sinif = "sd-stok-yok"
            elif m <= 5:
                rozet_sinif = "sd-stok-kritik"
            else:
                rozet_sinif = "sd-stok-var"

            if item["satis"] > 0:
                fiyat_html = f'<span class="sd-fiyat-metin">• Satış: {_tr_sayi(item["satis"])} ₺</span>'
            elif item["alis"] > 0:
                fiyat_html = f'<span class="sd-fiyat-metin">• Alış: {_tr_sayi(item["alis"])} ₺</span>'
            else:
                fiyat_html = ""

            satir_html = (
                "<tr>"
                "<td>"
                f'<div class="sd-kart-ad">{html.escape(item["ad"])}</div>'
                '<div class="sd-urun-meta">'
                f'<span class="sd-kod-rozet">{html.escape(item["kod"])}</span>'
                f'<span class="sd-tur-rozet">{html.escape(item["tur"])}</span>'
                f"{fiyat_html}"
                "</div>"
                "</td>"
                '<td class="sd-hucre-sag">'
                f'<span class="sd-miktar-rozet {rozet_sinif}">{_tr_sayi(m)} {html.escape(item["birim"])}</span>'
                "</td>"
                "</tr>"
            )
            satir_listesi.append(satir_html)

        tablo_html = (
            '<div class="sd-kart-sarici">'
            '<table class="sd-kart-tablo">'
            '<thead><tr><th>STOK BİLGİSİ</th><th class="sd-sag">MİKTAR</th></tr></thead>'
            f'<tbody>{"".join(satir_listesi)}</tbody>'
            "</table>"
            "</div>"
        )
        st.markdown(tablo_html, unsafe_allow_html=True)


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Durumu", layout="wide", initial_sidebar_state="collapsed")
    stok_durumu_bileseni()