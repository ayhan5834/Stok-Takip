# -*- coding: utf-8 -*-
"""Stok Raporları (Alış, Satış ve Net Kâr Analizi) - Mobil Uyumlu Web Modülü."""
from __future__ import annotations

import html
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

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


def _tr_tarih(tarih_degeri: str | date | datetime | None) -> str:
    if tarih_degeri is None or tarih_degeri == "":
        return ""
    if isinstance(tarih_degeri, datetime):
        return tarih_degeri.strftime("%d.%m.%Y")
    if isinstance(tarih_degeri, date):
        return tarih_degeri.strftime("%d.%m.%Y")
    s = str(tarih_degeri).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, kalip).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return str(tarih_degeri)


def _tarih_objesi(tarih_str: str | None) -> date | None:
    if not tarih_str:
        return None
    s = str(tarih_str).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, kalip).date()
        except ValueError:
            continue
    return None


def _veritabani_yolu_bul() -> Path | None:
    adaylar = [
        "stok_takip.db",
        "muhasebe.db",
        "on_muhasebe.db",
        "veritabani.db",
        "database.db",
        "stok.db",
    ]
    for ad in adaylar:
        yol = BASE_DIR / ad
        if yol.is_file():
            return yol
    db_dosyalari = sorted(BASE_DIR.glob("*.db"))
    return db_dosyalari[0] if db_dosyalari else None


def _stok_hareketlerini_cek() -> list[dict[str, Any]]:
    db_yolu = _veritabani_yolu_bul()
    if db_yolu is None:
        return []

    kayitlar: list[dict[str, Any]] = []
    try:
        with sqlite3.connect(str(db_yolu)) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tablolar = [r[0] for r in cur.fetchall()]

            aday_tablolar = [
                t for t in tablolar
                if any(k in t.lower() for k in ("stok_hareket", "fatura", "hareket", "alis", "satis", "stok"))
                and "kart" not in t.lower()
            ]

            for tablo in aday_tablolar:
                cur.execute(f"PRAGMA table_info('{tablo}')")
                sutunlar = [r[1] for r in cur.fetchall()]
                sutun_map = {s.lower(): s for s in sutunlar}

                stok_col = next((sutun_map[k] for k in ("stok_adi", "urun_adi", "malzeme_adi", "stok", "urun") if k in sutun_map), None)
                tutar_col = next((sutun_map[k] for k in ("toplam_tutar", "genel_toplam", "tutar", "net_tutar", "fiyat") if k in sutun_map), None)
                if not stok_col or not tutar_col:
                    continue

                fis_col = next((sutun_map[k] for k in ("fis_no", "fatura_no", "belge_no", "evrak_no", "id") if k in sutun_map), None)
                tur_col = next((sutun_map[k] for k in ("islem_turu", "hareket_turu", "tur", "tip", "fatura_turu") if k in sutun_map), None)
                tarih_col = next((sutun_map[k] for k in ("tarih", "islem_tarihi", "fatura_tarihi", "kayit_tarihi") if k in sutun_map), None)
                miktar_col = next((sutun_map[k] for k in ("miktar", "adet") if k in sutun_map), None)
                birim_col = next((sutun_map[k] for k in ("birim", "olcu_birimi") if k in sutun_map), None)
                bfiyat_col = next((sutun_map[k] for k in ("birim_fiyat", "fiyat") if k in sutun_map), None)
                cari_col = next((sutun_map[k] for k in ("cari_unvan", "cari_adi", "unvan", "firma") if k in sutun_map), None)

                cur.execute(f"SELECT * FROM '{tablo}' ORDER BY rowid DESC LIMIT 500")
                for row in cur.fetchall():
                    d = dict(row)
                    ham_tur = str(d.get(tur_col, "") or "").strip() if tur_col else ""
                    tur_kucuk = ham_tur.lower()
                    if any(k in tur_kucuk for k in ("satış", "satis", "çıkış", "cikis")):
                        tur = "Satış"
                    elif any(k in tur_kucuk for k in ("alış", "alis", "giriş", "giris")):
                        tur = "Alış"
                    else:
                        tur = ham_tur or ("Alış" if "alis" in tablo.lower() or "giris" in tablo.lower() else "Satış")

                    try:
                        tutar_val = float(d.get(tutar_col) or 0.0)
                    except (TypeError, ValueError):
                        tutar_val = 0.0

                    try:
                        miktar_val = float(d.get(miktar_col) or 0.0) if miktar_col else 0.0
                    except (TypeError, ValueError):
                        miktar_val = 0.0

                    try:
                        bfiyat_val = float(d.get(bfiyat_col) or 0.0) if bfiyat_col else 0.0
                    except (TypeError, ValueError):
                        bfiyat_val = 0.0

                    kayitlar.append({
                        "stok_adi": str(d.get(stok_col) or "İsimsiz Ürün"),
                        "fis_no": str(d.get(fis_col) or "-") if fis_col else "-",
                        "tur": tur,
                        "tarih": str(d.get(tarih_col) or "") if tarih_col else "",
                        "miktar": miktar_val,
                        "birim": str(d.get(birim_col) or "Adet") if birim_col else "Adet",
                        "birim_fiyat": bfiyat_val,
                        "tutar": tutar_val,
                        "cari": str(d.get(cari_col) or "") if cari_col else "",
                    })
                if kayitlar:
                    break
    except Exception:
        return []

    return kayitlar


def _stil_ekle():
    st.markdown(
        """
        <style>
        .sr-baslik-kutu {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 0.65rem;
        }
        .sr-baslik-sol {
            display: flex;
            align-items: center;
            gap: 0.55rem;
        }
        .sr-baslik-ikon {
            width: 38px;
            height: 38px;
            border-radius: 11px;
            background: linear-gradient(135deg, #236477 0%, #174957 100%);
            display: flex;
            align-items: center;
            justify-content: center;
            color: #ffffff;
            box-shadow: 0 4px 10px rgba(35, 100, 119, 0.25);
        }
        .sr-baslik-metin {
            font-size: 1.15rem;
            font-weight: 800;
            color: #0f172a;
            line-height: 1.15;
        }
        .sr-baslik-alt {
            font-size: 0.72rem;
            color: #64748b;
            font-weight: 600;
        }
        .sr-kayit-rozet {
            background: #eff6ff;
            color: #1e3a8a;
            border: 1px solid #bfdbfe;
            padding: 0.25rem 0.6rem;
            border-radius: 999px;
            font-size: 0.74rem;
            font-weight: 800;
        }
        /* Üst 2x2 Kompakt KPI Izgarası */
        .sr-kpi-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.55rem;
            margin: 0.55rem 0 0.75rem 0;
        }
        .sr-kpi-kart {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.65rem 0.75rem;
            display: flex;
            flex-direction: column;
            gap: 3px;
        }
        .sr-kpi-kart.alis {
            border-left: 4px solid #f97316;
            background: #fff7ed;
        }
        .sr-kpi-kart.satis {
            border-left: 4px solid #2563eb;
            background: #eff6ff;
        }
        .sr-kpi-kart.kar {
            border-left: 4px solid #16a34a;
            background: #f0fdf4;
        }
        .sr-kpi-kart.zarar {
            border-left: 4px solid #dc2626;
            background: #fef2f2;
        }
        .sr-kpi-etiket {
            font-size: 0.71rem;
            font-weight: 700;
            color: #475569;
        }
        .sr-kpi-deger {
            font-size: 1.02rem;
            font-weight: 800;
            color: #0f172a;
            font-variant-numeric: tabular-nums;
        }
        .sr-kpi-alt {
            font-size: 0.68rem;
            font-weight: 700;
        }
        /* Mobil Hareket Kartları */
        .sr-hareket-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.72rem 0.85rem;
            margin-bottom: 0.55rem;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }
        .sr-hareket-ust {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 0.5rem;
            margin-bottom: 0.35rem;
        }
        .sr-urun-adi {
            font-size: 0.88rem;
            font-weight: 800;
            color: #0f172a;
            line-height: 1.25;
        }
        .sr-tur-rozet {
            padding: 0.18rem 0.55rem;
            border-radius: 999px;
            font-size: 0.68rem;
            font-weight: 800;
            white-space: nowrap;
        }
        .sr-tur-rozet.alis {
            background: #ffedd5;
            color: #c2410c;
        }
        .sr-tur-rozet.satis {
            background: #dbeafe;
            color: #1d4ed8;
        }
        .sr-hareket-orta {
            display: flex;
            flex-wrap: wrap;
            gap: 0.45rem;
            font-size: 0.73rem;
            color: #64748b;
            font-weight: 600;
            margin-bottom: 0.4rem;
        }
        .sr-hareket-alt {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-top: 1px dashed #e2e8f0;
            padding-top: 0.38rem;
            font-size: 0.76rem;
        }
        .sr-tutar-vurgulu {
            font-size: 0.92rem;
            font-weight: 800;
            color: #0f172a;
            font-variant-numeric: tabular-nums;
        }
        /* Mobil ekranda tarih ve filtre sütunlarını yan yana tut */
        @media (max-width: 900px) {
            [data-testid="stHorizontalBlock"] {
                display: grid !important;
                grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
                gap: 0.45rem !important;
            }
            [data-testid="stHorizontalBlock"] > div {
                width: 100% !important;
                min-width: 0 !important;
                flex: none !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def stok_raporlari_bileseni() -> None:
    _stil_ekle()

    tum_kayitlar = _stok_hareketlerini_cek()

    st.markdown(
        f"""
        <div class="sr-baslik-kutu">
            <div class="sr-baslik-sol">
                <div class="sr-baslik-ikon">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                        <line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>
                    </svg>
                </div>
                <div>
                    <div class="sr-baslik-metin">Stok Raporları</div>
                    <div class="sr-baslik-alt">Alış, Satış ve Net Kâr Analizi</div>
                </div>
            </div>
            <div class="sr-kayit-rozet">{len(tum_kayitlar)} Toplam</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Arama ve İşlem Türü Yan Yana
    c_ara, c_tur = st.columns([1.4, 1.0], gap="small")
    with c_ara:
        arama_metni = st.text_input(
            "Stok Adı veya Fiş No Ara",
            placeholder="Stok adı veya fiş no...",
            key="sr_arama",
        ).strip().lower()
    with c_tur:
        islem_turu = st.selectbox(
            "İşlem Türü",
            options=["Hepsi", "Alış", "Satış"],
            key="sr_islem_turu",
        )

    tarih_filtre_aktif = st.checkbox("Tarih Aralığı Filtresi", value=False, key="sr_tarih_aktif")

    bugun = date.today()
    ay_basi = bugun.replace(day=1)
    c_bas, c_bit = st.columns(2, gap="small")
    with c_bas:
        baslangic_tarihi = st.date_input(
            "Başlangıç Tarihi",
            value=ay_basi,
            format="DD.MM.YYYY",
            disabled=not tarih_filtre_aktif,
            key="sr_baslangic",
        )
    with c_bit:
        bitis_tarihi = st.date_input(
            "Bitiş Tarihi",
            value=bugun,
            format="DD.MM.YYYY",
            disabled=not tarih_filtre_aktif,
            key="sr_bitis",
        )

    # Filtreleme
    filtrelenmis: list[dict[str, Any]] = []
    for k in tum_kayitlar:
        if arama_metni:
            hedef = f"{k['stok_adi']} {k['fis_no']} {k['cari']}".lower()
            if arama_metni not in hedef:
                continue
        if islem_turu != "Hepsi" and k["tur"] != islem_turu:
            continue
        if tarih_filtre_aktif:
            t_obj = _tarih_objesi(k["tarih"])
            if t_obj is not None and not (baslangic_tarihi <= t_obj <= bitis_tarihi):
                continue
        filtrelenmis.append(k)

    alis_kayitlari = [k for k in filtrelenmis if k["tur"] == "Alış"]
    satis_kayitlari = [k for k in filtrelenmis if k["tur"] == "Satış"]

    alis_toplam = sum(k["tutar"] for k in alis_kayitlari)
    satis_toplam = sum(k["tutar"] for k in satis_kayitlari)
    net_kar = satis_toplam - alis_toplam

    kar_sinif = "kar" if net_kar >= 0 else "zarar"
    kar_renk = "#16a34a" if net_kar >= 0 else "#dc2626"
    kar_etiket = "↑ Kâr Durumu" if net_kar >= 0 else "↓ Zarar Durumu"

    # 2x2 Kompakt KPI Kartları
    st.markdown(
        f"""
        <div class="sr-kpi-grid">
            <div class="sr-kpi-kart">
                <span class="sr-kpi-etiket">Toplam Kayıt</span>
                <span class="sr-kpi-deger">{len(filtrelenmis)}</span>
                <span class="sr-kpi-alt" style="color:#64748b;">{len(alis_kayitlari)} Alış · {len(satis_kayitlari)} Satış</span>
            </div>
            <div class="sr-kpi-kart {kar_sinif}">
                <span class="sr-kpi-etiket">Net Kâr Durumu</span>
                <span class="sr-kpi-deger" style="color:{kar_renk};">{_tr_sayi(net_kar)} ₺</span>
                <span class="sr-kpi-alt" style="color:{kar_renk};">{kar_etiket}</span>
            </div>
            <div class="sr-kpi-kart alis">
                <span class="sr-kpi-etiket">Alış Genel Toplam</span>
                <span class="sr-kpi-deger">{_tr_sayi(alis_toplam)} ₺</span>
                <span class="sr-kpi-alt" style="color:#c2410c;">Stok Giriş Tutarı</span>
            </div>
            <div class="sr-kpi-kart satis">
                <span class="sr-kpi-etiket">Satış Genel Toplam</span>
                <span class="sr-kpi-deger">{_tr_sayi(satis_toplam)} ₺</span>
                <span class="sr-kpi-alt" style="color:#1d4ed8;">Stok Çıkış Tutarı</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("📊 Alış ve Satış Kırılım Detayları", expanded=False):
        alis_miktar = sum(k["miktar"] for k in alis_kayitlari)
        satis_miktar = sum(k["miktar"] for k in satis_kayitlari)
        st.markdown(
            f"""
            - **Alış İşlem Adedi:** {len(alis_kayitlari)} adet ({_tr_sayi(alis_miktar)} birim) — **{_tr_sayi(alis_toplam)} ₺**
            - **Satış İşlem Adedi:** {len(satis_kayitlari)} adet ({_tr_sayi(satis_miktar)} birim) — **{_tr_sayi(satis_toplam)} ₺**
            - **Net Fark (Satış - Alış):** **{_tr_sayi(net_kar)} ₺**
            """
        )

    if not filtrelenmis:
        st.info("Seçili kriterlere uygun stok hareket kaydı bulunamadı.")
        return

    # Mobil Hareket Kartları Listesi
    kartlar_html: list[str] = []
    for k in filtrelenmis[:100]:
        tur_sinif = "alis" if k["tur"] == "Alış" else "satis"
        tarih_goster = _tr_tarih(k["tarih"]) or "-"
        miktar_bilgi = f"{_tr_sayi(k['miktar'])} {html.escape(k['birim'])}" if k["miktar"] else "-"
        cari_bilgi = f" • {html.escape(k['cari'])}" if k["cari"] else ""
        kartlar_html.append(
            f"""
            <div class="sr-hareket-kart">
                <div class="sr-hareket-ust">
                    <span class="sr-urun-adi">{html.escape(k['stok_adi'])}</span>
                    <span class="sr-tur-rozet {tur_sinif}">{html.escape(k['tur'])}</span>
                </div>
                <div class="sr-hareket-orta">
                    <span>Fiş: #{html.escape(k['fis_no'])}</span>
                    <span>• {tarih_goster}</span>
                    <span>{cari_bilgi}</span>
                </div>
                <div class="sr-hareket-alt">
                    <span style="color:#475569; font-weight:600;">Miktar: <strong>{miktar_bilgi}</strong></span>
                    <span class="sr-tutar-vurgulu">{_tr_sayi(k['tutar'])} ₺</span>
                </div>
            </div>
            """
        )

    st.markdown("".join(kartlar_html), unsafe_allow_html=True)
