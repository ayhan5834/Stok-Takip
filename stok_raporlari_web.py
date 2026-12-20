# -*- coding: utf-8 -*-
"""Stok Raporları (FIFO Maliyet, Gerçekleşen Kâr ve Stok Değeri) - Mobil Uyumlu Web Modülü."""
from __future__ import annotations

import html
import sqlite3
from collections import deque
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


def _guvenli_float(deger: Any) -> float:
    try:
        return float(deger or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _siralama_anahtari(kayit: dict[str, Any]) -> tuple[date, int, str]:
    t_obj = _tarih_objesi(kayit.get("tarih")) or date.min
    tur_oncelik = 0 if kayit.get("tur") == "Alış" else 1
    return (t_obj, tur_oncelik, str(kayit.get("fis_no") or ""))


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
            tablolar = {r[0].lower(): r[0] for r in cur.fetchall()}

            uyumlu_kaynak_var = (
                "stok_giris_kalemleri" in tablolar or "stok_cikis_kalemleri" in tablolar
            )

            if uyumlu_kaynak_var:
                if "stok_giris_kalemleri" in tablolar:
                    belge_join = (
                        "LEFT JOIN stok_giris_belgeleri b ON b.id = k.belge_id"
                        if "stok_giris_belgeleri" in tablolar
                        else ""
                    )
                    belge_no_ifade = "COALESCE(b.belge_no, '-')" if belge_join else "'-'"
                    tarih_ifade = "COALESCE(b.islem_tarihi, '')" if belge_join else "''"
                    cari_ifade = "COALESCE(b.cari_unvan, '')" if belge_join else "''"
                    order_ifade = "COALESCE(b.islem_tarihi, '') ASC, k.id ASC" if belge_join else "k.id ASC"

                    cur.execute(
                        f"""
                        SELECT
                            COALESCE(k.stok_adi, 'İsimsiz Ürün') AS stok_adi,
                            {belge_no_ifade} AS fis_no,
                            {tarih_ifade} AS tarih,
                            COALESCE(k.miktar, 0.0) AS miktar,
                            COALESCE(k.birim, 'm²') AS birim,
                            COALESCE(k.birim_fiyat, 0.0) AS birim_fiyat,
                            COALESCE(k.tutar, 0.0) AS tutar,
                            {cari_ifade} AS cari
                        FROM stok_giris_kalemleri k
                        {belge_join}
                        ORDER BY {order_ifade}
                        """
                    )
                    for row in cur.fetchall():
                        miktar = _guvenli_float(row["miktar"])
                        tutar = _guvenli_float(row["tutar"])
                        birim_fiyat = _guvenli_float(row["birim_fiyat"])
                        if birim_fiyat <= 0 and miktar > 0:
                            birim_fiyat = tutar / miktar
                        kayitlar.append({
                            "stok_adi": str(row["stok_adi"] or "İsimsiz Ürün"),
                            "fis_no": str(row["fis_no"] or "-"),
                            "tur": "Alış",
                            "tarih": str(row["tarih"] or ""),
                            "miktar": miktar,
                            "birim": str(row["birim"] or "m²"),
                            "birim_fiyat": birim_fiyat,
                            "tutar": tutar,
                            "cari": str(row["cari"] or ""),
                        })

                if "stok_cikis_kalemleri" in tablolar:
                    belge_join = (
                        "LEFT JOIN stok_cikis_belgeleri b ON b.id = k.belge_id"
                        if "stok_cikis_belgeleri" in tablolar
                        else ""
                    )
                    belge_no_ifade = "COALESCE(b.belge_no, '-')" if belge_join else "'-'"
                    tarih_ifade = "COALESCE(b.islem_tarihi, '')" if belge_join else "''"
                    cari_ifade = "COALESCE(b.cari_unvan, '')" if belge_join else "''"
                    order_ifade = "COALESCE(b.islem_tarihi, '') ASC, k.id ASC" if belge_join else "k.id ASC"

                    cur.execute(
                        f"""
                        SELECT
                            COALESCE(k.stok_adi, 'İsimsiz Ürün') AS stok_adi,
                            {belge_no_ifade} AS fis_no,
                            {tarih_ifade} AS tarih,
                            COALESCE(k.miktar, 0.0) AS miktar,
                            COALESCE(k.birim, 'm²') AS birim,
                            COALESCE(k.birim_fiyat, 0.0) AS birim_fiyat,
                            COALESCE(k.tutar, 0.0) AS tutar,
                            {cari_ifade} AS cari
                        FROM stok_cikis_kalemleri k
                        {belge_join}
                        ORDER BY {order_ifade}
                        """
                    )
                    for row in cur.fetchall():
                        miktar = _guvenli_float(row["miktar"])
                        tutar = _guvenli_float(row["tutar"])
                        birim_fiyat = _guvenli_float(row["birim_fiyat"])
                        if birim_fiyat <= 0 and miktar > 0:
                            birim_fiyat = tutar / miktar
                        kayitlar.append({
                            "stok_adi": str(row["stok_adi"] or "İsimsiz Ürün"),
                            "fis_no": str(row["fis_no"] or "-"),
                            "tur": "Satış",
                            "tarih": str(row["tarih"] or ""),
                            "miktar": miktar,
                            "birim": str(row["birim"] or "m²"),
                            "birim_fiyat": birim_fiyat,
                            "tutar": tutar,
                            "cari": str(row["cari"] or ""),
                        })

                return kayitlar

            # Yedek: eski/alternatif şemalar
            aday_tablolar = [
                t for t in tablolar.values()
                if any(k in t.lower() for k in ("stok_hareket", "fatura", "hareket", "alis", "satis", "stok"))
                and "kart" not in t.lower()
            ]

            for tablo in aday_tablolar:
                cur.execute(f"PRAGMA table_info('{tablo}')")
                sutunlar = [r[1] for r in cur.fetchall()]
                sutun_map = {s.lower(): s for s in sutunlar}

                stok_col = next((sutun_map[k] for k in ("stok_adi", "urun_adi", "malzeme_adi", "stok", "urun") if k in sutun_map), None)
                tutar_col = next((sutun_map[k] for k in ("tutar", "toplam_tutar", "genel_toplam", "net_tutar", "fiyat") if k in sutun_map), None)
                if not stok_col or not tutar_col:
                    continue

                fis_col = next((sutun_map[k] for k in ("belge_no", "fis_no", "fatura_no", "evrak_no", "id") if k in sutun_map), None)
                tur_col = next((sutun_map[k] for k in ("islem_turu", "hareket_turu", "tur", "tip", "fatura_turu") if k in sutun_map), None)
                tarih_col = next((sutun_map[k] for k in ("islem_tarihi", "tarih", "fatura_tarihi", "kayit_tarihi") if k in sutun_map), None)
                miktar_col = next((sutun_map[k] for k in ("miktar", "adet") if k in sutun_map), None)
                birim_col = next((sutun_map[k] for k in ("birim", "olcu_birimi") if k in sutun_map), None)
                bfiyat_col = next((sutun_map[k] for k in ("birim_fiyat", "fiyat") if k in sutun_map), None)
                cari_col = next((sutun_map[k] for k in ("cari_unvan", "cari_adi", "unvan", "firma") if k in sutun_map), None)

                cur.execute(f"SELECT * FROM '{tablo}' ORDER BY rowid ASC LIMIT 500")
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

                    miktar = _guvenli_float(d.get(miktar_col)) if miktar_col else 0.0
                    tutar = _guvenli_float(d.get(tutar_col))
                    birim_fiyat = _guvenli_float(d.get(bfiyat_col)) if bfiyat_col else 0.0
                    if birim_fiyat <= 0 and miktar > 0:
                        birim_fiyat = tutar / miktar

                    kayitlar.append({
                        "stok_adi": str(d.get(stok_col) or "İsimsiz Ürün"),
                        "fis_no": str(d.get(fis_col) or "-") if fis_col else "-",
                        "tur": tur,
                        "tarih": str(d.get(tarih_col) or "") if tarih_col else "",
                        "miktar": miktar,
                        "birim": str(d.get(birim_col) or "m²") if birim_col else "m²",
                        "birim_fiyat": birim_fiyat,
                        "tutar": tutar,
                        "cari": str(d.get(cari_col) or "") if cari_col else "",
                    })
                if kayitlar:
                    break
    except Exception:
        return []

    return kayitlar


def _fifo_analizi_hesapla(kayitlar: list[dict[str, Any]]) -> tuple[dict[str, dict[str, float]], list[dict[str, Any]]]:
    """Kronolojik FIFO (İlk Giren İlk Çıkar) ile ürün bazlı stok, SMM ve gerçekleşen kâr üretir."""
    sirali = sorted(kayitlar, key=_siralama_anahtari)
    partiler: dict[str, deque[list[float]]] = {}
    urun_ozet: dict[str, dict[str, float]] = {}
    zengin_kayitlar: list[dict[str, Any]] = []

    for k in sirali:
        ad = k["stok_adi"]
        tur = k["tur"]
        miktar = max(0.0, _guvenli_float(k["miktar"]))
        tutar = _guvenli_float(k["tutar"])
        birim_fiyat = _guvenli_float(k["birim_fiyat"])
        if birim_fiyat <= 0 and miktar > 0:
            birim_fiyat = tutar / miktar

        d = urun_ozet.setdefault(
            ad,
            {
                "alis_tutar": 0.0,
                "satis_tutar": 0.0,
                "alis_miktar": 0.0,
                "satis_miktar": 0.0,
                "smm": 0.0,
                "kalan_miktar": 0.0,
                "kalan_deger": 0.0,
                "gerceklesen_kar": 0.0,
            },
        )
        q = partiler.setdefault(ad, deque())

        kopya = dict(k)
        if tur == "Alış":
            if miktar > 0:
                q.append([miktar, birim_fiyat])
            d["alis_tutar"] += tutar
            d["alis_miktar"] += miktar
            kopya["maliyet_tutar"] = tutar
            kopya["satir_kar"] = 0.0
        elif tur == "Satış":
            kalan_dusulecek = miktar
            smm = 0.0
            while kalan_dusulecek > 1e-9 and q:
                parti_miktar, parti_fiyat = q[0]
                kullanilan = min(parti_miktar, kalan_dusulecek)
                smm += kullanilan * parti_fiyat
                parti_miktar -= kullanilan
                kalan_dusulecek -= kullanilan
                if parti_miktar <= 1e-9:
                    q.popleft()
                else:
                    q[0][0] = parti_miktar

            if kalan_dusulecek > 1e-9:
                eksik_maliyet = kalan_dusulecek * birim_fiyat
                smm += eksik_maliyet

            satir_kar = tutar - smm
            d["satis_tutar"] += tutar
            d["satis_miktar"] += miktar
            d["smm"] += smm
            d["gerceklesen_kar"] += satir_kar
            kopya["maliyet_tutar"] = smm
            kopya["satir_kar"] = satir_kar
        else:
            kopya["maliyet_tutar"] = 0.0
            kopya["satir_kar"] = 0.0

        zengin_kayitlar.append(kopya)

    for ad, d in urun_ozet.items():
        q = partiler.get(ad, deque())
        d["kalan_miktar"] = sum(p[0] for p in q)
        d["kalan_deger"] = sum(p[0] * p[1] for p in q)

    zengin_kayitlar.sort(key=_siralama_anahtari, reverse=True)
    return urun_ozet, zengin_kayitlar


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
        .sr-kpi-kart.stok {
            border-left: 4px solid #0f766e;
            background: #f0fdfa;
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
        .sr-liste-ust {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin: 0.45rem 0 0.4rem 0;
            padding: 0 0.1rem;
            font-size: 0.74rem;
            font-weight: 700;
            color: #334155;
        }
        .sr-liste-ipucu {
            font-size: 0.69rem;
            font-weight: 700;
            color: #0f766e;
            background: #f0fdfa;
            border: 1px solid #99f6e4;
            padding: 0.16rem 0.5rem;
            border-radius: 999px;
        }
        .sr-liste-kaydir {
            max-height: 690px;
            overflow-y: auto;
            overflow-x: hidden;
            -webkit-overflow-scrolling: touch;
            padding: 0.15rem 0.35rem 0.25rem 0.05rem;
            border: 1px solid #e2e8f0;
            border-radius: 14px;
            background: #f8fafc;
        }
        .sr-liste-kaydir::-webkit-scrollbar {
            width: 6px;
        }
        .sr-liste-kaydir::-webkit-scrollbar-track {
            background: #e2e8f0;
            border-radius: 999px;
        }
        .sr-liste-kaydir::-webkit-scrollbar-thumb {
            background: #64748b;
            border-radius: 999px;
        }
        .sr-hareket-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.72rem 0.85rem;
            margin-bottom: 0.55rem;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }
        .sr-hareket-kart:last-child {
            margin-bottom: 0;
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
        .sr-satir-kar {
            font-size: 0.71rem;
            font-weight: 700;
            margin-top: 0.28rem;
            text-align: right;
        }
        @media (max-width: 900px) {
            .sr-liste-kaydir {
                max-height: 660px;
            }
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
                    <div class="sr-baslik-alt">FIFO Maliyet, SMM ve Gerçekleşen Kâr</div>
                </div>
            </div>
            <div class="sr-kayit-rozet">{len(tum_kayitlar)} Toplam</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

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

    urun_ozet_tum, zengin_tum = _fifo_analizi_hesapla(tum_kayitlar)

    filtrelenmis: list[dict[str, Any]] = []
    for k in zengin_tum:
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
    smm_toplam = sum(k.get("maliyet_tutar", 0.0) for k in satis_kayitlari)
    gerceklesen_kar = satis_toplam - smm_toplam
    nakit_farki = satis_toplam - alis_toplam

    filtrelenmis_urunler = {k["stok_adi"] for k in filtrelenmis}
    kalan_stok_degeri = sum(
        urun_ozet_tum[ad]["kalan_deger"]
        for ad in filtrelenmis_urunler
        if ad in urun_ozet_tum
    )
    kalan_stok_miktar = sum(
        urun_ozet_tum[ad]["kalan_miktar"]
        for ad in filtrelenmis_urunler
        if ad in urun_ozet_tum
    )

    kar_sinif = "kar" if gerceklesen_kar >= 0 else "zarar"
    kar_renk = "#16a34a" if gerceklesen_kar >= 0 else "#dc2626"
    kar_etiket = "↑ Gerçekleşen Kâr" if gerceklesen_kar >= 0 else "↓ Gerçekleşen Zarar"

    st.markdown(
        f"""
        <div class="sr-kpi-grid">
            <div class="sr-kpi-kart {kar_sinif}">
                <span class="sr-kpi-etiket">Gerçekleşen Kâr / Zarar</span>
                <span class="sr-kpi-deger" style="color:{kar_renk};">{_tr_sayi(gerceklesen_kar)} ₺</span>
                <span class="sr-kpi-alt" style="color:{kar_renk};">{kar_etiket} (SMM: {_tr_sayi(smm_toplam)} ₺)</span>
            </div>
            <div class="sr-kpi-kart stok">
                <span class="sr-kpi-etiket">Elde Kalan Stok Değeri</span>
                <span class="sr-kpi-deger" style="color:#0f766e;">{_tr_sayi(kalan_stok_degeri)} ₺</span>
                <span class="sr-kpi-alt" style="color:#0f766e;">Kalan: {_tr_sayi(kalan_stok_miktar)} birim</span>
            </div>
            <div class="sr-kpi-kart alis">
                <span class="sr-kpi-etiket">Alış Genel Toplam</span>
                <span class="sr-kpi-deger">{_tr_sayi(alis_toplam)} ₺</span>
                <span class="sr-kpi-alt" style="color:#c2410c;">{len(alis_kayitlari)} Alış Kaydı</span>
            </div>
            <div class="sr-kpi-kart satis">
                <span class="sr-kpi-etiket">Satış Genel Toplam</span>
                <span class="sr-kpi-deger">{_tr_sayi(satis_toplam)} ₺</span>
                <span class="sr-kpi-alt" style="color:#1d4ed8;">{len(satis_kayitlari)} Satış Kaydı</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("📊 Alış, SMM ve Stok Kırılım Detayları", expanded=False):
        alis_miktar = sum(k["miktar"] for k in alis_kayitlari)
        satis_miktar = sum(k["miktar"] for k in satis_kayitlari)
        nakit_renk = "#16a34a" if nakit_farki >= 0 else "#dc2626"

        detay_satirlari = [
            ("Alış İşlem Adedi", f"{len(alis_kayitlari)} adet ({_tr_sayi(alis_miktar)} birim) — {_tr_sayi(alis_toplam)} ₺", "#0f172a"),
            ("Satış İşlem Adedi", f"{len(satis_kayitlari)} adet ({_tr_sayi(satis_miktar)} birim) — {_tr_sayi(satis_toplam)} ₺", "#0f172a"),
            ("Satılan Malın Maliyeti (FIFO SMM)", f"{_tr_sayi(smm_toplam)} ₺", "#0f172a"),
            ("Gerçekleşen Kâr / Zarar (Satış - SMM)", f"{_tr_sayi(gerceklesen_kar)} ₺", kar_renk),
            ("Nakit / Fatura Farkı (Satış - Alış)", f"{_tr_sayi(nakit_farki)} ₺", nakit_renk),
        ]
        detay_html = "".join(
            f"<tr>"
            f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;color:#334155;font-weight:600;'>{baslik}</td>"
            f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:800;color:{renk};font-variant-numeric:tabular-nums;white-space:nowrap;'>{deger}</td>"
            f"</tr>"
            for baslik, deger, renk in detay_satirlari
        )
        st.markdown(
            f"<table style='width:100%;border-collapse:collapse;font-size:12.5px;margin-bottom:8px;'><tbody>{detay_html}</tbody></table>",
            unsafe_allow_html=True,
        )

        if filtrelenmis_urunler:
            satirlar = []
            for ad in sorted(
                filtrelenmis_urunler,
                key=lambda x: urun_ozet_tum.get(x, {}).get("gerceklesen_kar", 0.0),
                reverse=True,
            ):
                d = urun_ozet_tum.get(ad, {})
                g_kar = d.get("gerceklesen_kar", 0.0)
                renk = "#16a34a" if g_kar >= 0 else "#dc2626"
                satirlar.append(
                    f"<tr>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;font-weight:700;'>{html.escape(ad)}</td>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;'>{_tr_sayi(d.get('kalan_miktar', 0.0))}</td>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;'>{_tr_sayi(d.get('kalan_deger', 0.0))} ₺</td>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:800;color:{renk};font-variant-numeric:tabular-nums;white-space:nowrap;'>{_tr_sayi(g_kar)} ₺</td>"
                    f"</tr>"
                )
            st.markdown(
                "<div style='overflow-x:auto;margin-top:6px;'><table style='width:100%;border-collapse:collapse;font-size:12px;'>"
                "<thead><tr style='background:#164e63;color:#fff;'>"
                "<th style='padding:6px;text-align:left;'>Ürün</th>"
                "<th style='padding:6px;text-align:right;'>Kalan</th>"
                "<th style='padding:6px;text-align:right;'>Stok Değeri</th>"
                "<th style='padding:6px;text-align:right;'>Kâr/Zarar</th>"
                "</tr></thead><tbody>" + "".join(satirlar) + "</tbody></table></div>",
                unsafe_allow_html=True,
            )
            

    if not filtrelenmis:
        st.info("Seçili kriterlere uygun stok hareket kaydı bulunamadı.")
        return

    gosterilen = filtrelenmis[:500]
    kaydir_ipucu = "5+ Kayıt Kaydırılabilir" if len(gosterilen) > 5 else f"{len(gosterilen)} Kayıt"
    st.markdown(
        f'<div class="sr-liste-ust"><span>Hareket Listesi ({len(gosterilen)})</span><span class="sr-liste-ipucu">{kaydir_ipucu}</span></div>',
        unsafe_allow_html=True,
    )

  
    liste_kutusu = st.container(height=680 if len(gosterilen) > 5 else "content", border=True)
    with liste_kutusu:
        for k in gosterilen:
            tur_sinif = "alis" if k["tur"] == "Alış" else "satis"
            tarih_goster = _tr_tarih(k["tarih"]) or "-"
            miktar_bilgi = f"{_tr_sayi(k['miktar'])} {html.escape(k['birim'])}" if k["miktar"] else "-"
            cari_temiz = str(k.get("cari") or "").strip()
            cari_bilgi = f" • {html.escape(cari_temiz)}" if cari_temiz else ""

            kar_satiri = ""
            if k["tur"] == "Satış":
                satir_kar = _guvenli_float(k.get("satir_kar"))
                maliyet_tutar = _guvenli_float(k.get("maliyet_tutar"))
                s_renk = "#16a34a" if satir_kar >= 0 else "#dc2626"
                kar_satiri = (
                    f"<div class='sr-satir-kar' style='color:{s_renk};'>"
                    f"SMM: {_tr_sayi(maliyet_tutar)} ₺ · Satış Kârı: {_tr_sayi(satir_kar)} ₺"
                    f"</div>"
                )

            kart_html = (
                f'<div class="sr-hareket-kart">'
                f'<div class="sr-hareket-ust">'
                f'<span class="sr-urun-adi">{html.escape(k["stok_adi"])}</span>'
                f'<span class="sr-tur-rozet {tur_sinif}">{html.escape(k["tur"])}</span>'
                f'</div>'
                f'<div class="sr-hareket-orta">'
                f'<span>Fiş: #{html.escape(k["fis_no"])}</span>'
                f'<span>• {tarih_goster}</span>'
                f'<span>{cari_bilgi}</span>'
                f'</div>'
                f'<div class="sr-hareket-alt">'
                f'<span style="color:#475569; font-weight:600;">Miktar: <strong>{miktar_bilgi}</strong></span>'
                f'<span class="sr-tutar-vurgulu">{_tr_sayi(k["tutar"])} ₺</span>'
                f'</div>'
                f'{kar_satiri}'
                f'</div>'
            )
            st.markdown(kart_html, unsafe_allow_html=True)
        

  