# -*- coding: utf-8 -*-
"""STOK TAKİP PROGRAMI - Yıl Sonu Raporu Mobil Web Modülü."""
from __future__ import annotations

import calendar
import html
import sqlite3
from datetime import date, datetime
from pathlib import Path

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent

AY_ADLARI = [
    "Ocak",
    "Şubat",
    "Mart",
    "Nisan",
    "Mayıs",
    "Haziran",
    "Temmuz",
    "Ağustos",
    "Eylül",
    "Ekim",
    "Kasım",
    "Aralık",
]


def _tr_sayi(deger: float | int | None, ondalik: int = 2) -> str:
    if deger is None:
        return "0,00"
    try:
        sayi = float(deger)
    except (TypeError, ValueError):
        return "0,00"
    fmt = f"{sayi:,.{ondalik}f}"
    return fmt.replace(",", "X").replace(".", ",").replace("X", ".")


def _db_yolu_bul() -> Path | None:
    oncelikli = [
        "stok_takip.db",
        "muhasebe.db",
        "on_muhasebe.db",
        "veritabani.db",
        "database.db",
        "data.db",
    ]
    for ad in oncelikli:
        aday = BASE_DIR / ad
        if aday.is_file():
            return aday
    for dosya in sorted(BASE_DIR.glob("*.db")):
        return dosya
    for dosya in sorted(BASE_DIR.glob("*.sqlite*")):
        return dosya
    return None


def _tarih_coz(deger: str | None) -> date | None:
    if not deger:
        return None
    s = str(deger).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, kalip).date()
        except ValueError:
            continue
    return None


def _sutun_sec(sutunlar: list[str], adaylar: list[str]) -> str | None:
    kucuk = {c.lower(): c for c in sutunlar}
    for aday in adaylar:
        if aday.lower() in kucuk:
            return kucuk[aday.lower()]
    for aday in adaylar:
        for c in sutunlar:
            if aday.lower() in c.lower():
                return c
    return None


def _yillik_veri_hesapla(secili_yil: int) -> list[dict]:
    bugun = date.today()
    aylik = []
    for ay_no in range(1, 13):
        if secili_yil < bugun.year or (secili_yil == bugun.year and ay_no < bugun.month):
            durum = "Tamamlandı"
        elif secili_yil == bugun.year and ay_no == bugun.month:
            durum = "Devam Ediyor"
        else:
            durum = "Bekleniyor"

        aylik.append(
            {
                "ay_no": ay_no,
                "ay_adi": AY_ADLARI[ay_no - 1],
                "alis": 0.0,
                "satis": 0.0,
                "smm": 0.0,
                "brut_kar": 0.0,
                "gider": 0.0,
                "net_kar": 0.0,
                "durum": durum,
            }
        )

    db_yolu = _db_yolu_bul()
    if db_yolu is None:
        return aylik

    try:
        conn = sqlite3.connect(str(db_yolu))
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tablolar = [r[0] for r in cur.fetchall()]

        # 1. Alış / Satış / Fatura / Stok Hareketleri
        hareket_tablo = None
        for t in tablolar:
            tl = t.lower()
            if any(k in tl for k in ("fatura", "stok_hareket", "stokhareket", "hareket")):
                hareket_tablo = t
                break

        if hareket_tablo:
            cur.execute(f"PRAGMA table_info('{hareket_tablo}')")
            cols = [r[1] for r in cur.fetchall()]
            col_tarih = _sutun_sec(cols, ["tarih", "fatura_tarihi", "islem_tarihi", "date"])
            col_tur = _sutun_sec(cols, ["tur", "islem_turu", "tip", "fatura_turu", "yon"])
            col_tutar = _sutun_sec(cols, ["kdv_haric_tutar", "ara_toplam", "net_tutar", "toplam_tutar", "tutar", "genel_toplam"])
            col_maliyet = _sutun_sec(cols, ["maliyet", "alis_maliyeti", "birim_maliyet", "smm"])

            if col_tarih and col_tutar:
                secilen = [col_tarih, col_tutar]
                if col_tur:
                    secilen.append(col_tur)
                if col_maliyet:
                    secilen.append(col_maliyet)
                cur.execute(f"SELECT {', '.join(secilen)} FROM '{hareket_tablo}'")
                for satir in cur.fetchall():
                    t_obj = _tarih_coz(satir[0])
                    if not t_obj or t_obj.year != secili_yil:
                        continue
                    idx = 2
                    tur_val = str(satir[idx]).lower() if col_tur else ""
                    if col_tur:
                        idx += 1
                    maliyet_val = float(satir[idx] or 0) if col_maliyet else 0.0
                    tutar_val = float(satir[1] or 0)

                    hedef = aylik[t_obj.month - 1]
                    if any(k in tur_val for k in ("alis", "alış", "giris", "giriş")):
                        hedef["alis"] += tutar_val
                    elif any(k in tur_val for k in ("satis", "satış", "cikis", "çıkış")):
                        hedef["satis"] += tutar_val
                        hedef["smm"] += maliyet_val

        # 2. İşletme Giderleri
        gider_tablo = None
        for t in tablolar:
            tl = t.lower()
            if "gider" in tl or "masraf" in tl:
                gider_tablo = t
                break

        if gider_tablo:
            cur.execute(f"PRAGMA table_info('{gider_tablo}')")
            cols = [r[1] for r in cur.fetchall()]
            col_tarih = _sutun_sec(cols, ["tarih", "gider_tarihi", "islem_tarihi", "date"])
            col_tutar = _sutun_sec(cols, ["tutar", "miktar", "toplam", "gider_tutari"])
            if col_tarih and col_tutar:
                cur.execute(f"SELECT {col_tarih}, {col_tutar} FROM '{gider_tablo}'")
                for t_str, tutar in cur.fetchall():
                    t_obj = _tarih_coz(t_str)
                    if t_obj and t_obj.year == secili_yil:
                        aylik[t_obj.month - 1]["gider"] += float(tutar or 0)

        conn.close()
    except Exception:
        pass

    for h in aylik:
        if h["smm"] == 0.0 and h["satis"] > 0 and h["alis"] > 0:
            h["smm"] = min(h["alis"], h["satis"])
        h["brut_kar"] = h["satis"] - h["smm"]
        h["net_kar"] = h["brut_kar"] - h["gider"]

    return aylik


def _stil_ekle():
    st.markdown(
        """
        <style>
        .ysr-hero {
            background: linear-gradient(135deg, #236477 0%, #154350 100%);
            color: #ffffff;
            border-radius: 16px;
            padding: 1rem 1.15rem;
            margin-bottom: 0.75rem;
            box-shadow: 0 6px 16px rgba(21, 67, 80, 0.22);
        }
        .ysr-hero-ust {
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 0.78rem;
            color: #cbd5e1;
            font-weight: 600;
        }
        .ysr-rozet {
            background: rgba(255, 255, 255, 0.18);
            color: #ffffff;
            padding: 0.2rem 0.6rem;
            border-radius: 999px;
            font-size: 0.72rem;
            font-weight: 800;
        }
        .ysr-hero-tutar {
            font-size: 1.55rem;
            font-weight: 800;
            margin-top: 0.25rem;
            letter-spacing: -0.3px;
        }
        .ysr-hero-alt {
            font-size: 0.75rem;
            color: #bae6fd;
            margin-top: 0.2rem;
        }
        .ysr-kpi-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.55rem;
            margin-bottom: 0.85rem;
        }
        .ysr-kpi-kart {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.65rem 0.75rem;
            border-left: 4px solid #236477;
        }
        .ysr-kpi-etiket {
            font-size: 0.72rem;
            font-weight: 700;
            color: #64748b;
        }
        .ysr-kpi-deger {
            font-size: 0.96rem;
            font-weight: 800;
            color: #0f172a;
            margin-top: 2px;
            font-variant-numeric: tabular-nums;
        }
        .ysr-ay-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 14px;
            padding: 0.8rem 0.9rem;
            margin-bottom: 0.6rem;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
        }
        .ysr-ay-ust {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid #f1f5f9;
            padding-bottom: 0.45rem;
            margin-bottom: 0.55rem;
        }
        .ysr-ay-ad {
            font-size: 0.92rem;
            font-weight: 800;
            color: #0f172a;
        }
        .ysr-durum {
            font-size: 0.7rem;
            font-weight: 700;
            padding: 0.18rem 0.55rem;
            border-radius: 999px;
        }
        .ysr-durum-tamam {
            background: #dcfce7;
            color: #166534;
        }
        .ysr-durum-devam {
            background: #fef3c7;
            color: #92400e;
        }
        .ysr-durum-bekle {
            background: #f1f5f9;
            color: #475569;
        }
        .ysr-satir-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 0.45rem;
            font-size: 0.74rem;
        }
        .ysr-hucre-etiket {
            color: #64748b;
            font-size: 0.68rem;
            font-weight: 600;
        }
        .ysr-hucre-deger {
            color: #0f172a;
            font-weight: 700;
            font-variant-numeric: tabular-nums;
        }
        .ysr-net-satir {
            margin-top: 0.5rem;
            padding-top: 0.45rem;
            border-top: 1px dashed #e2e8f0;
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 0.8rem;
        }
        .ysr-tablo-sarmal {
            width: 100%;
            overflow-x: auto;
            border-radius: 12px;
            border: 1px solid #236477;
        }
        table.ysr-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.78rem;
        }
        table.ysr-tablo thead th {
            background: #236477 !important;
            color: #ffffff !important;
            -webkit-text-fill-color: #ffffff !important;
            padding: 0.55rem 0.6rem;
            text-align: left;
            white-space: nowrap;
        }
        table.ysr-tablo tbody td {
            padding: 0.5rem 0.6rem;
            border-bottom: 1px solid #e2e8f0;
            color: #0f172a !important;
            white-space: nowrap;
        }
        table.ysr-tablo tfoot td {
            background: #e2e8f0 !important;
            font-weight: 800;
            padding: 0.55rem 0.6rem;
            color: #0f172a !important;
            white-space: nowrap;
        }
        .sag {
            text-align: right !important;
            font-variant-numeric: tabular-nums;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def yil_sonu_raporu_bileseni() -> None:
    _stil_ekle()

    bugun = date.today()
    yillar = list(range(bugun.year + 1, bugun.year - 6, -1))
    varsayilan_idx = yillar.index(bugun.year) if bugun.year in yillar else 0

    col_yil, col_gorunum = st.columns([1, 1.3], gap="small")
    with col_yil:
        secili_yil = st.selectbox("Rapor Yılı", yillar, index=varsayilan_idx, key="ysr_yil_sec")
    with col_gorunum:
        gorunum = st.selectbox(
            "Görünüm Türü",
            ["Mobil Kartlar", "Özet Tablo"],
            index=0,
            key="ysr_gorunum_sec",
        )

    aylik_veriler = _yillik_veri_hesapla(int(secili_yil))

    top_alis = sum(x["alis"] for x in aylik_veriler)
    top_satis = sum(x["satis"] for x in aylik_veriler)
    top_smm = sum(x["smm"] for x in aylik_veriler)
    top_brut = sum(x["brut_kar"] for x in aylik_veriler)
    top_gider = sum(x["gider"] for x in aylik_veriler)
    top_net = sum(x["net_kar"] for x in aylik_veriler)

    if top_net > 0:
        durum_metin = "YILLIK NET KÂR"
    elif top_net < 0:
        durum_metin = "YILLIK NET ZARAR"
    else:
        durum_metin = "DENGEDE"

    genel_durum = "Tamamlandı" if secili_yil < bugun.year else "Devam Ediyor"

    # Üst Vurgulu Yıllık Net Kâr Kartı
    st.markdown(
        f"""
        <div class="ysr-hero">
            <div class="ysr-hero-ust">
                <span>{secili_yil} Yılı Net Kâr / Zarar</span>
                <span class="ysr-rozet">{durum_metin}</span>
            </div>
            <div class="ysr-hero-tutar">{_tr_sayi(top_net)} ₺</div>
            <div class="ysr-hero-alt">Dönem Durumu: {genel_durum} • Brüt Kâr: {_tr_sayi(top_brut)} ₺</div>
        </div>

        <div class="ysr-kpi-grid">
            <div class="ysr-kpi-kart" style="border-left-color:#0d9488;">
                <div class="ysr-kpi-etiket">Toplam Satış</div>
                <div class="ysr-kpi-deger">{_tr_sayi(top_satis)} ₺</div>
            </div>
            <div class="ysr-kpi-kart" style="border-left-color:#3b82f6;">
                <div class="ysr-kpi-etiket">Toplam Alış</div>
                <div class="ysr-kpi-deger">{_tr_sayi(top_alis)} ₺</div>
            </div>
            <div class="ysr-kpi-kart" style="border-left-color:#f59e0b;">
                <div class="ysr-kpi-etiket">Satılan Mal Maliyeti</div>
                <div class="ysr-kpi-deger">{_tr_sayi(top_smm)} ₺</div>
            </div>
            <div class="ysr-kpi-kart" style="border-left-color:#ef4444;">
                <div class="ysr-kpi-etiket">İşletme Gideri</div>
                <div class="ysr-kpi-deger">{_tr_sayi(top_gider)} ₺</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if gorunum == "Mobil Kartlar":
        ay_filtre = st.radio(
            "Filtre",
            ["Tüm Aylar (12)", "Sadece Hareket Olanlar"],
            horizontal=True,
            key="ysr_ay_filtre",
        )
        gosterilecek = aylik_veriler
        if ay_filtre == "Sadece Hareket Olanlar":
            gosterilecek = [
                x
                for x in aylik_veriler
                if any(abs(x[k]) > 0 for k in ("alis", "satis", "smm", "gider", "net_kar"))
            ]
            if not gosterilecek:
                st.info(f"{secili_yil} yılı için henüz finansal hareket kaydı bulunmuyor.")
                return

        kartlar_html = []
        for satir in gosterilecek:
            if satir["durum"] == "Tamamlandı":
                d_sinif = "ysr-durum-tamam"
            elif satir["durum"] == "Devam Ediyor":
                d_sinif = "ysr-durum-devam"
            else:
                d_sinif = "ysr-durum-bekle"

            net_renk = "#0d9488" if satir["net_kar"] > 0 else ("#e11d48" if satir["net_kar"] < 0 else "#0f172a")

            kartlar_html.append(
                f"""
                <div class="ysr-ay-kart">
                    <div class="ysr-ay-ust">
                        <span class="ysr-ay-ad">{html.escape(satir['ay_adi'])} {secili_yil}</span>
                        <span class="ysr-durum {d_sinif}">{html.escape(satir['durum'])}</span>
                    </div>
                    <div class="ysr-satir-grid">
                        <div>
                            <div class="ysr-hucre-etiket">Toplam Alış</div>
                            <div class="ysr-hucre-deger">{_tr_sayi(satir['alis'])} ₺</div>
                        </div>
                        <div>
                            <div class="ysr-hucre-etiket">Toplam Satış</div>
                            <div class="ysr-hucre-deger">{_tr_sayi(satir['satis'])} ₺</div>
                        </div>
                        <div>
                            <div class="ysr-hucre-etiket">SMM</div>
                            <div class="ysr-hucre-deger">{_tr_sayi(satir['smm'])} ₺</div>
                        </div>
                        <div>
                            <div class="ysr-hucre-etiket">Brüt Kâr</div>
                            <div class="ysr-hucre-deger">{_tr_sayi(satir['brut_kar'])} ₺</div>
                        </div>
                        <div>
                            <div class="ysr-hucre-etiket">İşletme Gideri</div>
                            <div class="ysr-hucre-deger">{_tr_sayi(satir['gider'])} ₺</div>
                        </div>
                        <div>
                            <div class="ysr-hucre-etiket">Net Kâr/Zarar</div>
                            <div class="ysr-hucre-deger" style="color:{net_renk};">{_tr_sayi(satir['net_kar'])} ₺</div>
                        </div>
                    </div>
                </div>
                """
            )
        st.markdown("".join(kartlar_html), unsafe_allow_html=True)

    else:
        satirlar_html = []
        for s in aylik_veriler:
            satirlar_html.append(
                f"<tr>"
                f"<td><strong>{html.escape(s['ay_adi'])}</strong></td>"
                f"<td class='sag'>{_tr_sayi(s['alis'])}</td>"
                f"<td class='sag'>{_tr_sayi(s['satis'])}</td>"
                f"<td class='sag'>{_tr_sayi(s['smm'])}</td>"
                f"<td class='sag'>{_tr_sayi(s['brut_kar'])}</td>"
                f"<td class='sag'>{_tr_sayi(s['gider'])}</td>"
                f"<td class='sag'><strong>{_tr_sayi(s['net_kar'])}</strong></td>"
                f"<td>{html.escape(s['durum'])}</td>"
                f"</tr>"
            )

        st.markdown(
            f"""
            <div class="ysr-tablo-sarmal">
                <table class="ysr-tablo">
                    <thead>
                        <tr>
                            <th>Ay</th>
                            <th class="sag">Toplam Alış</th>
                            <th class="sag">Toplam Satış</th>
                            <th class="sag">SMM</th>
                            <th class="sag">Brüt Kâr</th>
                            <th class="sag">Gider</th>
                            <th class="sag">Net Kâr</th>
                            <th>Durum</th>
                        </tr>
                    </thead>
                    <tbody>
                        {''.join(satirlar_html)}
                    </tbody>
                    <tfoot>
                        <tr>
                            <td>{secili_yil} TOPLAM</td>
                            <td class="sag">{_tr_sayi(top_alis)}</td>
                            <td class="sag">{_tr_sayi(top_satis)}</td>
                            <td class="sag">{_tr_sayi(top_smm)}</td>
                            <td class="sag">{_tr_sayi(top_brut)}</td>
                            <td class="sag">{_tr_sayi(top_gider)}</td>
                            <td class="sag">{_tr_sayi(top_net)}</td>
                            <td>{genel_durum}</td>
                        </tr>
                    </tfoot>
                </table>
            </div>
            """,
            unsafe_allow_html=True,
        )


if __name__ == "__main__":
    st.set_page_config(page_title="Yıl Sonu Raporu", layout="centered")
    yil_sonu_raporu_bileseni()
