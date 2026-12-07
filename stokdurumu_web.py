# -*- coding: utf-8 -*-
"""Stok Durumu mobil ekranı (stokdurumu_web.py)."""
from __future__ import annotations

import html
import sqlite3
from pathlib import Path
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent


def _tr_sayi(deger: float | int | None, ondalik: int = 2) -> str:
    if deger is None:
        return "0,00"
    try:
        sayi = float(deger)
    except (TypeError, ValueError):
        return str(deger)
    fmt = f"{sayi:,.{ondalik}f}"
    return fmt.replace(",", "X").replace(".", ",").replace("X", ".")


def _veritabani_bul() -> Path | None:
    adaylar = ["stok_takip.db",]
    for ad in adaylar:
        yol = BASE_DIR / ad
        if yol.is_file():
            return yol
    db_dosyalari = sorted(BASE_DIR.glob("*.db"))
    if db_dosyalari:
        return db_dosyalari[0]
    db3_dosyalari = sorted(BASE_DIR.glob("*.sqlite*"))
    if db3_dosyalari:
        return db3_dosyalari[0]
    return None


def _stok_kayitlarini_getir() -> tuple[list[dict], str | None]:
    db_yolu = _veritabani_bul()
    if db_yolu is None:
        return [], None

    try:
        conn = sqlite3.connect(str(db_yolu))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tablolar = [r[0] for r in cur.fetchall()]

        hedef_tablo = None
        for t in tablolar:
            t_low = t.lower()
            if "stok" in t_low and "hareket" not in t_low and "fatura" not in t_low:
                hedef_tablo = t
                break
        if hedef_tablo is None:
            for t in tablolar:
                if "stok" in t.lower():
                    hedef_tablo = t
                    break

        if hedef_tablo is None:
            conn.close()
            return [], db_yolu.name

        cur.execute(f'PRAGMA table_info("{hedef_tablo}")')
        kolonlar = [r[1] for r in cur.fetchall()]

        def _kolon_sec(aday_kelimeler: tuple[str, ...]) -> str | None:
            for k in kolonlar:
                k_low = k.lower()
                if any(a in k_low for a in aday_kelimeler):
                    return k
            return None

        col_kod = _kolon_sec(("kod", "barkod", "code"))
        col_ad = _kolon_sec(("adi", "adı", "ad", "isim", "urun", "ürün", "name"))
        col_tur = _kolon_sec(("tur", "tür", "kategori", "grup", "cins"))
        col_birim = _kolon_sec(("birim", "unit"))
        col_miktar = _kolon_sec(("miktar", "kalan", "mevcut", "adet", "stok", "bakiye"))
        col_fiyat = _kolon_sec(("satis", "satış", "fiyat", "birim_fiyat"))

        cur.execute(f'SELECT * FROM "{hedef_tablo}"')
        satirlar = cur.fetchall()
        conn.close()

        sonuc: list[dict] = []
        for s in satirlar:
            d = dict(s)
            miktar_val = d.get(col_miktar, 0) if col_miktar else 0
            try:
                miktar_sayi = float(str(miktar_val).replace(",", "."))
            except (TypeError, ValueError):
                miktar_sayi = 0.0

            fiyat_val = d.get(col_fiyat, 0) if col_fiyat else 0
            try:
                fiyat_sayi = float(str(fiyat_val).replace(",", "."))
            except (TypeError, ValueError):
                fiyat_sayi = 0.0

            sonuc.append(
                {
                    "kod": str(d.get(col_kod, "-") or "-") if col_kod else "-",
                    "ad": str(d.get(col_ad, "İsimsiz Ürün") or "İsimsiz Ürün") if col_ad else "İsimsiz Ürün",
                    "tur": str(d.get(col_tur, "Genel") or "Genel") if col_tur else "Genel",
                    "birim": str(d.get(col_birim, "Adet") or "Adet") if col_birim else "Adet",
                    "miktar": miktar_sayi,
                    "fiyat": fiyat_sayi,
                }
            )
        return sonuc, db_yolu.name
    except Exception as exc:
        st.warning(f"Veritabanı okuma uyarısı: {exc}")
        return [], db_yolu.name if db_yolu else None


def stok_durumu_bileseni():
    st.markdown(
        """
        <style>
        .sd-baslik-kart {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 0.75rem;
        }
        .sd-baslik-sol {
            display: flex;
            align-items: center;
            gap: 0.6rem;
        }
        .sd-ikon-kutu {
            width: 38px;
            height: 38px;
            border-radius: 10px;
            background: #f3e8ff;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .sd-baslik-metin {
            font-size: 1.15rem;
            font-weight: 800;
            color: #0f172a;
            margin: 0;
        }
        .sd-kpi-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 0.65rem;
            margin: 0.75rem 0 0.95rem 0;
        }
        .sd-kpi-kart {
            background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
            border: 1px solid #e2e8f0;
            border-radius: 14px;
            padding: 0.85rem 0.9rem;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }
        .sd-kpi-etiket {
            font-size: 0.74rem;
            font-weight: 700;
            color: #64748b;
            margin-bottom: 0.25rem;
        }
        .sd-kpi-deger {
            font-size: 1.35rem;
            font-weight: 800;
            color: #0f172a;
            font-variant-numeric: tabular-nums;
            line-height: 1.2;
        }
        .sd-urun-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 13px;
            padding: 0.8rem 0.9rem;
            margin-bottom: 0.55rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 0.6rem;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.03);
        }
        .sd-urun-ad {
            font-size: 0.88rem;
            font-weight: 700;
            color: #0f172a;
            margin-bottom: 0.22rem;
        }
        .sd-urun-meta {
            display: flex;
            flex-wrap: wrap;
            gap: 0.35rem;
            align-items: center;
        }
        .sd-kod-rozet {
            background: #f1f5f9;
            color: #475569;
            font-size: 0.7rem;
            font-weight: 700;
            padding: 0.14rem 0.45rem;
            border-radius: 6px;
        }
        .sd-tur-rozet {
            background: #eff6ff;
            color: #1d4ed8;
            font-size: 0.7rem;
            font-weight: 600;
            padding: 0.14rem 0.45rem;
            border-radius: 6px;
        }
        .sd-miktar-rozet {
            padding: 0.3rem 0.6rem;
            border-radius: 9px;
            font-size: 0.8rem;
            font-weight: 800;
            white-space: nowrap;
            font-variant-numeric: tabular-nums;
        }
        .sd-stok-var {
            background: #ecfdf5;
            color: #047857;
            border: 1px solid #a7f3d0;
        }
        .sd-stok-kritik {
            background: #fffbeb;
            color: #b45309;
            border: 1px solid #fde68a;
        }
        .sd-stok-yok {
            background: #fef2f2;
            color: #b91c1c;
            border: 1px solid #fecaca;
        }
        .sd-bos-durum {
            background: #f8fafc;
            border: 1px dashed #cbd5e1;
            border-radius: 14px;
            padding: 1.5rem 1rem;
            text-align: center;
            color: #475569;
            margin-top: 0.5rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="sd-baslik-kart">
            <div class="sd-baslik-sol">
                <div class="sd-ikon-kutu">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#7c3aed" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/>
                        <polyline points="3.27 6.96 12 12.01 20.73 6.96"/>
                        <line x1="12" y1="22.08" x2="12" y2="12"/>
                    </svg>
                </div>
                <div class="sd-baslik-metin">Stok Durumu</div>
            </div>
        </div>
        """,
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

    filtre = st.selectbox(
        "Stok Durum Filtresi",
        ["Tümü", "Stokta Olanlar (> 0)", "Kritik Stok (1 - 5)", "Tükenenler (0)"],
        key="sd_durum_filtre",
        label_visibility="collapsed",
    )

    kayitlar, _ = _stok_kayitlarini_getir()

    q = (arama or "").strip().lower()
    filtrelenmis: list[dict] = []
    for k in kayitlar:
        if q:
            birlesik = f"{k['kod']} {k['ad']} {k['tur']} {k['birim']}".lower()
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
    toplam_stok = sum(x["miktar"] for x in filtrelenmis)

    st.markdown(
        f"""
        <div class="sd-kpi-grid">
            <div class="sd-kpi-kart">
                <div class="sd-kpi-etiket">Toplam Kayıt</div>
                <div class="sd-kpi-deger">{toplam_kayit}</div>
            </div>
            <div class="sd-kpi-kart">
                <div class="sd-kpi-etiket">Toplam Mevcut Stok</div>
                <div class="sd-kpi-deger" style="color:#236477;">{_tr_sayi(toplam_stok)}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not filtrelenmis:
        st.markdown(
            """
            <div class="sd-bos-durum">
                <div style="font-size:1.4rem; margin-bottom:0.35rem;">📦</div>
                <div style="font-weight:700; color:#1e293b; font-size:0.9rem;">Kayıt Bulunamadı</div>
                <div style="font-size:0.78rem; color:#64748b; margin-top:0.2rem;">
                    Arama veya filtre kriterlerine uygun stok kaydı mevcut değil.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    kart_listesi: list[str] = []
    for item in filtrelenmis:
        m = item["miktar"]
        if m <= 0:
            rozet_sinif = "sd-stok-yok"
        elif m <= 5:
            rozet_sinif = "sd-stok-kritik"
        else:
            rozet_sinif = "sd-stok-var"

        fiyat_bilgi = f" • {_tr_sayi(item['fiyat'])} ₺" if item["fiyat"] > 0 else ""
        kart_listesi.append(
            f"""
            <div class="sd-urun-kart">
                <div>
                    <div class="sd-urun-ad">{html.escape(item['ad'])}</div>
                    <div class="sd-urun-meta">
                        <span class="sd-kod-rozet">{html.escape(item['kod'])}</span>
                        <span class="sd-tur-rozet">{html.escape(item['tur'])}</span>
                        <span style="font-size:0.72rem; color:#64748b; font-weight:600;">{html.escape(fiyat_bilgi)}</span>
                    </div>
                </div>
                <div class="sd-miktar-rozet {rozet_sinif}">
                    {_tr_sayi(m)} {html.escape(item['birim'])}
                </div>
            </div>
            """
        )

    st.markdown("".join(kart_listesi), unsafe_allow_html=True)
