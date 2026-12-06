# -*- coding: utf-8 -*-
"""STOK TAKİP PROGRAMI ekran düzenini ve tüm butonları içeren mobil uyumlu Streamlit paneli."""
from __future__ import annotations

import html
import importlib
import importlib.util
import os
import traceback
from datetime import date, datetime
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
os.chdir(str(BASE_DIR))

st.set_page_config(
    page_title="STOK TAKİP PROGRAMI",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed",
)

MODUL_HATALARI: dict[str, str] = {}

WEB_MODUL_ADLARI = (
    "aysonunetraporum_web",
    "cariraporlarim_web",
    "mustericarileri_web",
    "faturagirisekrani_web",
    "faturacikisekrani_web",
    "finansaldurum_web",
    "kasadurumu_web",
    "odeme_modulu_web",
    "stokdurumu_web",
    "stok_karti_web",
    "stok_raporlari_web",
    "tahsilat_modulu_web",
    "yilsonuraporu_web",
)

UST_ISLEM_BUTONLARI: list[tuple[str, str, str]] = [
    ("Stok Kartı Ekle", "StokKarti", "📦"),
    ("Tahsilat", "Tahsilat_Modulu", "💰"),
    ("Cari Hesaplar", "MusteriCarileri", "👥"),
    ("Ödeme", "Odeme_Modulu", "💳"),
    ("Stok Girişi", "FaturaGirisEkrani", "📥"),
    ("Stok Durumu", "StokDurumu", "📋"),
    ("Stok Satış", "FaturaCikisEkrani", "📤"),
]

SOL_RAPOR_BUTONLARI: list[tuple[str, str, str]] = [
    ("Cari Raporları", "CariRaporlarim", "📊"),
    ("Ay Sonu Raporu", "Ay Sonu Raporu", "📅"),
    ("Stok Raporları", "StokRaporlari", "📑"),
    ("Yıl Sonu Raporu", "Yıl Sonu Raporu", "🗓️"),
    ("Kasa Durumu", "Kasa Durumu", "🏦"),
    ("Finansal Durum", "Finansal Durum", "📈"),
]

EKRAN_BASLIKLARI: dict[str, str] = {
    "StokKarti": "Stok Kartı Ekle",
    "MusteriCarileri": "Cari Hesaplar",
    "FaturaGirisEkrani": "Stok Girişi (Fatura Girişi)",
    "FaturaCikisEkrani": "Stok Satış (Fatura Çıkışı)",
    "StokDurumu": "Stok Durumu",
    "Tahsilat_Modulu": "Tahsilat İşlemleri",
    "Odeme_Modulu": "Ödeme İşlemleri",
    "StokRaporlari": "Stok Raporları",
    "CariRaporlarim": "Cari Raporları",
    "Ay Sonu Raporu": "Ay Sonu Raporu",
    "Yıl Sonu Raporu": "Yıl Sonu Raporu",
    "Kasa Durumu": "Kasa Durumu",
    "Finansal Durum": "Finansal Durum",
    "Gider Yonetimi": "Gider Yönetimi",
}

TUM_EKRANLAR: list[str] = list(EKRAN_BASLIKLARI.keys())

WEB_EKRAN_HARITASI: dict[str, tuple[str, str]] = {
    "Ay Sonu Raporu": ("aysonunetraporum_web", "ay_sonu_raporu_bileseni"),
    "Gider Yonetimi": ("aysonunetraporum_web", "gider_yonetimi_bileseni"),
    "CariRaporlarim": ("cariraporlarim_web", "cari_raporlarim_bileseni"),
    "MusteriCarileri": ("mustericarileri_web", "musteri_carileri_bileseni"),
    "FaturaGirisEkrani": ("faturagirisekrani_web", "fatura_giris_ekrani_bileseni"),
    "FaturaCikisEkrani": ("faturacikisekrani_web", "fatura_cikis_ekrani_bileseni"),
    "Finansal Durum": ("finansaldurum_web", "finansal_durum_bileseni"),
    "Kasa Durumu": ("kasadurumu_web", "kasa_durumu_bileseni"),
    "Odeme_Modulu": ("odeme_modulu_web", "odeme_modulu_bileseni"),
    "StokDurumu": ("stokdurumu_web", "stok_durumu_bileseni"),
    "StokKarti": ("stok_karti_web", "stok_karti_bileseni"),
    "StokRaporlari": ("stok_raporlari_web", "stok_raporlari_bileseni"),
    "Tahsilat_Modulu": ("tahsilat_modulu_web", "tahsilat_modulu_bileseni"),
    "Yıl Sonu Raporu": ("yilsonuraporu_web", "yil_sonu_raporu_bileseni"),
}

MODUL_STATE_ONEKLERI: dict[str, tuple[str, ...]] = {
    "StokKarti": ("sk_",),
    "Tahsilat_Modulu": ("tm_",),
    "Odeme_Modulu": ("om_",),
    "CariRaporlarim": ("cr_",),
    "FaturaGirisEkrani": ("fg_",),
    "FaturaCikisEkrani": ("fc_",),
    "MusteriCarileri": ("mc_",),
    "StokDurumu": ("sd_",),
    "StokRaporlari": ("sr_",),
    "Ay Sonu Raporu": ("asr_", "ay_sonu_", "aysonu_"),
    "Gider Yonetimi": ("gy_", "gider_"),
    "Kasa Durumu": ("kd_", "kasa_"),
    "Finansal Durum": ("fd_", "finansal_"),
    "Yıl Sonu Raporu": ("ysr_", "yil_sonu_", "yilsonu_"),
}

SAYAC_ANAHTARLARI: dict[str, str] = {
    "StokKarti": "sk_form_sayac",
    "Tahsilat_Modulu": "tm_form_sayac",
    "Odeme_Modulu": "om_form_sayac",
    "FaturaGirisEkrani": "fg_form_sayac",
    "FaturaCikisEkrani": "fc_form_sayac",
}

KORUNACAK_STATE_ANAHTARLARI = {
    "aktif_ekran",
    "sayfa_modu",
    "modul_cache_bust",
}


def tr_sayi(deger: float | int | None, ondalik: int = 2) -> str:
    if deger is None:
        return "0,00"
    try:
        sayi = float(deger)
    except (TypeError, ValueError):
        return str(deger)
    fmt = f"{sayi:,.{ondalik}f}"
    return fmt.replace(",", "X").replace(".", ",").replace("X", ".")


def tr_tarih(tarih_degeri: str | date | datetime | None) -> str:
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


def tablo_goster(
    kayitlar: list[dict[str, Any]],
    basliklar: list[str] | None = None,
    sag_hizali_kolonlar: set[str] | None = None,
) -> None:
    if not kayitlar:
        st.info("Gösterilecek kayıt bulunamadı.")
        return

    kolonlar = basliklar or list(kayitlar[0].keys())
    sag_hizali = sag_hizali_kolonlar or set()

    th_html = "".join(
        f"<th class='{'sag-hizali' if col in sag_hizali else ''}'>{html.escape(str(col))}</th>"
        for col in kolonlar
    )

    tr_list: list[str] = []
    for satir in kayitlar:
        td_html = "".join(
            f"<td class='{'sag-hizali' if col in sag_hizali else ''}'>{html.escape(str(satir.get(col, '') or ''))}</td>"
            for col in kolonlar
        )
        tr_list.append(f"<tr>{td_html}</tr>")

    tablo_html = f"""
    <div class="kurumsal-tablo-sarmal">
        <table class="kurumsal-tablo">
            <thead>
                <tr>{th_html}</tr>
            </thead>
            <tbody>
                {''.join(tr_list)}
            </tbody>
        </table>
    </div>
    """
    st.markdown(tablo_html, unsafe_allow_html=True)


def modul_yukle(modul_adi: str, sinif_adi: str, etiket: str | None = None):
    etiket = etiket or modul_adi
    try:
        modul = importlib.import_module(modul_adi)
        return getattr(modul, sinif_adi)
    except Exception:
        MODUL_HATALARI[etiket] = traceback.format_exc()
        return None


def dosyadan_sinif_yukle(dosya_adlari: list[str], sinif_adi: str, etiket: str):
    hatalar: list[str] = []
    for ad in dosya_adlari:
        dosya_yolu = BASE_DIR / ad
        if not dosya_yolu.is_file():
            continue
        try:
            modul_kimligi = f"dinamik_web_{dosya_yolu.stem}"
            spec = importlib.util.spec_from_file_location(modul_kimligi, str(dosya_yolu))
            if spec is None or spec.loader is None:
                hatalar.append(f"{ad}: spec oluşturulamadı")
                continue
            modul = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(modul)
            sinif = getattr(modul, sinif_adi, None)
            if sinif is not None:
                return sinif
            hatalar.append(f"{ad}: '{sinif_adi}' sınıfı bulunamadı")
        except Exception:
            hatalar.append(f"{ad}:\n{traceback.format_exc()}")

    yedek = modul_yukle("finasn", sinif_adi, etiket)
    if yedek is not None:
        return yedek

    if hatalar:
        MODUL_HATALARI[etiket] = "\n\n".join(hatalar)
    return None


def kasa_sinifi_yukle():
    adaylar = [
        ("Kasa", "KasaDurumu"),
        ("KasaDurumu", "KasaDurumu"),
        ("Kasa_4", "KasaDurumu"),
        ("Kasa", "Kasa_4"),
    ]
    son_hata = None
    for modul_adi, sinif_adi in adaylar:
        try:
            modul = importlib.import_module(modul_adi)
            sinif = getattr(modul, sinif_adi, None)
            if sinif is not None:
                return sinif
        except Exception:
            son_hata = traceback.format_exc()
    if son_hata:
        MODUL_HATALARI["Kasa Durumu"] = son_hata
    return None


@st.cache_resource
def web_servislerini_yukle(_cache_bust: int = 0) -> dict[str, object | None]:
    yuklenenler: dict[str, object | None] = {}
    for mod_adi in WEB_MODUL_ADLARI:
        dosya_yolu = BASE_DIR / f"{mod_adi}.py"
        if not dosya_yolu.is_file():
            MODUL_HATALARI[mod_adi] = f"Dosya bulunamadı: {dosya_yolu}"
            yuklenenler[mod_adi] = None
            continue
        try:
            spec = importlib.util.spec_from_file_location(mod_adi, str(dosya_yolu))
            if spec is None or spec.loader is None:
                MODUL_HATALARI[mod_adi] = f"Spec oluşturulamadı: {dosya_yolu}"
                yuklenenler[mod_adi] = None
                continue
            modul = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(modul)
            MODUL_HATALARI.pop(mod_adi, None)
            yuklenenler[mod_adi] = modul
        except Exception:
            MODUL_HATALARI[mod_adi] = traceback.format_exc()
            yuklenenler[mod_adi] = None
    return yuklenenler


@st.cache_resource
def modulleri_hazirla(_cache_bust: int = 0) -> dict[str, object]:
    return {
        "Ay Sonu Raporu": modul_yukle("AysonuNetRaporum", "AySonuRaporu", "Ay Sonu Raporu"),
        "Gider Yonetimi": modul_yukle("AysonuNetRaporum", "GiderYonetimi", "Gider Yonetimi"),
        "Yıl Sonu Raporu": modul_yukle("YilSonuRaporu", "YilSonuRaporu", "Yıl Sonu Raporu"),
        "MusteriCarileri": modul_yukle("MusteriCarileri", "Musteri", "MusteriCarileri"),
        "CariRaporlarim": modul_yukle("CariRaporlarim", "Cari_Hareket", "CariRaporlarim"),
        "StokRaporlari": modul_yukle("StokRaporlari", "Toplu_Cari_Hareket", "StokRaporlari"),
        "StokKarti": modul_yukle("StokKarti", "StokGirisEkleme", "StokKarti"),
        "FaturaGirisEkrani": modul_yukle("FaturaGirisEkrani", "Fatura_GirisEkrani", "FaturaGirisEkrani"),
        "FaturaCikisEkrani": modul_yukle("FaturaCikisEkrani", "Fatura_CikisEkrani", "FaturaCikisEkrani"),
        "Tahsilat_Modulu": modul_yukle("Tahsilat_Modulu", "TahsilatIslemleri", "Tahsilat_Modulu"),
        "Odeme_Modulu": modul_yukle("Odeme_Modulu", "OdemeIslemleri", "Odeme_Modulu"),
        "Finansal Durum": dosyadan_sinif_yukle(
            [
                "Finansal Durum ve Vade Takibi_2.py",
                "Finansal Durum ve Vade Takibi.py",
                "Finalsal Durum ve Vade Takibi.py",
                "finasn.py",
            ],
            "FinansalDurumEkrani",
            "Finansal Durum",
        ),
        "Kasa Durumu": kasa_sinifi_yukle(),
        "StokDurumu": modul_yukle("StokDurumu", "StokDurumum", "StokDurumu"),
    }


def _modulleri_yeniden_yukle():
    st.session_state.modul_cache_bust = st.session_state.get("modul_cache_bust", 0) + 1
    web_servislerini_yukle.clear()
    modulleri_hazirla.clear()
    MODUL_HATALARI.clear()


def mobil_stil_uygula():
    st.markdown(
        """
        <style>
        .stApp {
            background: linear-gradient(180deg, #f1f5f9 0%, #e2e8f0 100%);
            color: #0f172a;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }
        .block-container {
            padding-top: 0.75rem;
            padding-bottom: 2.5rem;
            padding-left: 0.85rem;
            padding-right: 0.85rem;
            max-width: 100%;
        }
        header[data-testid="stHeader"] {
            background: transparent;
        }
        .ust-baslik-bar {
            background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 60%, #0369a1 100%);
            color: #ffffff;
            padding: 0.85rem 1.05rem;
            border-radius: 14px;
            box-shadow: 0 8px 20px -6px rgba(15, 23, 42, 0.35);
            margin-bottom: 0.85rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            border: 1px solid rgba(255, 255, 255, 0.14);
        }
        .ust-baslik-sol {
            display: flex;
            flex-direction: column;
            gap: 2px;
        }
        .ust-baslik-ana {
            font-weight: 800;
            font-size: 1.05rem;
            letter-spacing: 0.5px;
            line-height: 1.2;
        }
        .ust-baslik-alt {
            font-size: 0.75rem;
            color: #bae6fd;
            font-weight: 500;
        }
        .ust-tarih-rozet {
            background: rgba(255, 255, 255, 0.16);
            backdrop-filter: blur(6px);
            padding: 0.32rem 0.65rem;
            border-radius: 999px;
            font-size: 0.78rem;
            font-weight: 700;
            color: #f8fafc;
            border: 1px solid rgba(255, 255, 255, 0.22);
            white-space: nowrap;
        }
        div[data-testid="stVerticalBlockBorderWrapper"] {
            background-color: #ffffff;
            border-radius: 14px !important;
            border: 1px solid #e2e8f0 !important;
            box-shadow: 0 4px 12px -4px rgba(15, 23, 42, 0.08);
            padding: 0.45rem 0.55rem;
            margin-bottom: 0.75rem;
        }
        .bolum-etiketi {
            font-size: 0.74rem;
            font-weight: 800;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: #475569;
            margin: 0.15rem 0 0.5rem 0.15rem;
        }
        .aktif-ekran-rozet {
            background: #eff6ff;
            color: #1e3a8a;
            border: 1px solid #bfdbfe;
            border-radius: 10px;
            padding: 0.5rem 0.75rem;
            font-weight: 700;
            font-size: 0.84rem;
            display: flex;
            align-items: center;
            height: 100%;
        }

        label, .stTextInput label, .stSelectbox label, .stNumberInput label, .stDateInput label {
            color: #0f172a !important;
            font-weight: 700 !important;
        }

        div[data-testid="stTextInput"] div[data-baseweb="input"],
        div[data-testid="stTextInput"] div[data-baseweb="input"] > div,
        div[data-testid="stNumberInput"] div[data-baseweb="input"],
        div[data-testid="stNumberInput"] div[data-baseweb="input"] > div,
        div[data-testid="stDateInput"] div[data-baseweb="input"],
        div[data-testid="stDateInput"] div[data-baseweb="input"] > div,
        div[data-testid="stTextArea"] div[data-baseweb="textarea"],
        div[data-testid="stTextArea"] div[data-baseweb="textarea"] > div,
        div[data-testid="stSelectbox"] div[data-baseweb="select"] > div {
            background-color: #ffffff !important;
            color: #0f172a !important;
            border-color: #cbd5e1 !important;
            border-radius: 10px !important;
        }

        div[data-testid="stTextInput"] input,
        div[data-testid="stNumberInput"] input,
        div[data-testid="stDateInput"] input,
        div[data-testid="stTextArea"] textarea,
        div[data-testid="stSelectbox"] div[data-baseweb="select"] span,
        div[data-testid="stSelectbox"] div[data-baseweb="select"] div {
            background-color: #ffffff !important;
            color: #0f172a !important;
            -webkit-text-fill-color: #0f172a !important;
            font-weight: 600;
        }

        div[data-testid="stTextInput"] input::placeholder,
        div[data-testid="stNumberInput"] input::placeholder,
        div[data-testid="stTextArea"] textarea::placeholder {
            color: #64748b !important;
            -webkit-text-fill-color: #64748b !important;
            opacity: 1 !important;
        }

        div[data-testid="stTextInput"] div[data-baseweb="input"]:focus-within,
        div[data-testid="stNumberInput"] div[data-baseweb="input"]:focus-within,
        div[data-testid="stDateInput"] div[data-baseweb="input"]:focus-within,
        div[data-testid="stTextArea"] div[data-baseweb="textarea"]:focus-within,
        div[data-testid="stSelectbox"] div[data-baseweb="select"] > div:focus-within {
            border-color: #1d4ed8 !important;
            box-shadow: 0 0 0 2px rgba(29, 78, 216, 0.16) !important;
        }

        div.stButton > button {
            width: 100%;
            min-height: 2.2rem;
            border-radius: 9px;
            font-weight: 700;
            font-size: 0.76rem;
            padding: 0.22rem 0.35rem;
            background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
            color: #0f172a;
            border: 1px solid #cbd5e1;
            box-shadow: 0 2px 4px rgba(15, 23, 42, 0.05);
            transition: all 0.16s ease;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        div.stButton > button:hover {
            background: linear-gradient(180deg, #eff6ff 0%, #dbeafe 100%);
            border-color: #1d4ed8;
            color: #1e3a8a;
            transform: translateY(-1px);
            box-shadow: 0 5px 12px -3px rgba(29, 78, 216, 0.22);
        }
        div.stButton > button:active {
            transform: translateY(0px);
            background: #dbeafe;
        }
        div.stButton > button[kind="primary"] {
            background: linear-gradient(135deg, #1e3a8a 0%, #0369a1 100%);
            color: #ffffff !important;
            border: none;
            box-shadow: 0 4px 12px -3px rgba(30, 58, 138, 0.4);
        }
        div.stButton > button[kind="primary"]:hover {
            background: linear-gradient(135deg, #172554 0%, #075985 100%);
            color: #ffffff !important;
        }
        div[data-testid="stMetric"] {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.65rem 0.75rem;
        }
        div[data-testid="stMetricLabel"] {
            font-size: 0.76rem;
            font-weight: 700;
            color: #64748b;
        }
        div[data-testid="stMetricValue"] {
            font-size: 1.15rem;
            font-weight: 800;
            color: #0f172a;
        }

        .kurumsal-tablo-sarmal {
            width: 100%;
            overflow-x: auto;
            border-radius: 12px;
            border: 1px solid #1e3a8a;
            background-color: #ffffff;
            box-shadow: 0 4px 12px -4px rgba(15, 23, 42, 0.18);
            margin-top: 0.35rem;
        }
        table.kurumsal-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.88rem;
            background-color: #ffffff;
            color: #0f172a;
        }
        table.kurumsal-tablo thead,
        table.kurumsal-tablo thead tr {
            background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 60%, #0369a1 100%) !important;
        }
        table.kurumsal-tablo thead th {
            background: transparent !important;
            color: #ffffff !important;
            -webkit-text-fill-color: #ffffff !important;
            font-weight: 800 !important;
            letter-spacing: 0.02em;
            text-align: left;
            padding: 0.72rem 0.85rem;
            border-bottom: 2px solid #0f172a !important;
            border-right: 1px solid rgba(255, 255, 255, 0.22);
            white-space: nowrap;
        }
        table.kurumsal-tablo thead th:last-child {
            border-right: none;
        }
        table.kurumsal-tablo tbody td {
            padding: 0.65rem 0.85rem;
            color: #0f172a !important;
            border-bottom: 1px solid #e2e8f0;
            border-right: 1px solid #f1f5f9;
            background-color: #ffffff;
        }
        table.kurumsal-tablo tbody td:last-child {
            border-right: none;
        }
        table.kurumsal-tablo tbody tr:nth-child(even) td {
            background-color: #f8fafc;
        }
        table.kurumsal-tablo tbody tr:hover td {
            background-color: #eff6ff !important;
        }
        table.kurumsal-tablo .sag-hizali {
            text-align: right;
            font-variant-numeric: tabular-nums;
        }

        div[data-testid="stDataFrame"] {
            border-radius: 12px;
            overflow: hidden;
            border: 1px solid #1e3a8a;
        }
        div[data-testid="stDownloadButton"] > button {
            min-height: 2.35rem;
            border-radius: 9px;
            font-weight: 700;
            font-size: 0.80rem;
            padding: 0.25rem 0.45rem;
            background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%);
            color: #ffffff !important;
            border: none;
        }
        div[data-testid="stDownloadButton"] > button:hover {
            background: linear-gradient(135deg, #115e59 0%, #0f766e 100%);
            color: #ffffff !important;
        }
        @media (max-width: 900px) {
            div[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stHorizontalBlock"],
            [data-testid="stHorizontalBlock"] {
                display: flex !important;
                flex-direction: row !important;
                flex-wrap: wrap !important;
                gap: 0.35rem !important;
            }
            div[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stHorizontalBlock"] > div[data-testid="column"],
            div[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stHorizontalBlock"] > div[data-testid="stColumn"],
            [data-testid="stHorizontalBlock"] > [data-testid="column"],
            [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                width: calc(50% - 0.2rem) !important;
                min-width: calc(50% - 0.2rem) !important;
                max-width: calc(50% - 0.2rem) !important;
                flex: 0 0 calc(50% - 0.2rem) !important;
            }
            .ust-baslik-ana {
                font-size: 0.94rem;
            }
            div.stButton > button {
                min-height: 2.35rem;
                font-size: 0.68rem;
                padding: 0.2rem 0.22rem;
            }
            table.kurumsal-tablo {
                font-size: 0.82rem;
            }
            table.kurumsal-tablo thead th,
            table.kurumsal-tablo tbody td {
                padding: 0.55rem 0.65rem;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _web_bileseni_cagir(modul_adi: str, fn_adi: str, cache_bust: int) -> bool:
    web_mods = web_servislerini_yukle(cache_bust)
    mod = web_mods.get(modul_adi)
    if mod is not None and hasattr(mod, fn_adi):
        try:
            getattr(mod, fn_adi)()
            return True
        except Exception as exc:
            st.error(f"`{modul_adi}.{fn_adi}` çalıştırılırken hata oluştu: {exc}")
            st.code(traceback.format_exc(), language="text")
            return True

    st.error(f"`{modul_adi}.py` bulunamadı veya `{fn_adi}` yüklenemedi.")
    hata_metni = MODUL_HATALARI.get(modul_adi)
    if hata_metni:
        st.code(hata_metni, language="text")
    if st.button("🔄 Modülleri Yeniden Yükle", key=f"yeniden_yukle_{modul_adi}"):
        _modulleri_yeniden_yukle()
        st.rerun()
    return False


def ekran_icerigi_goster(secili_ekran: str, moduller: dict[str, object], cache_bust: int):
    eslesme = WEB_EKRAN_HARITASI.get(secili_ekran)
    if eslesme is not None:
        modul_adi, fn_adi = eslesme
        if _web_bileseni_cagir(modul_adi, fn_adi, cache_bust):
            return

    sinif = moduller.get(secili_ekran)
    st.subheader(EKRAN_BASLIKLARI.get(secili_ekran, secili_ekran))

    if secili_ekran in MODUL_HATALARI or sinif is None:
        st.warning(
            "Bu modül doğrudan `PyQt5` penceresi (`QWidget`/`QMainWindow`) içerdiği için "
            "web arayüzüne henüz bağımsız servis katmanı olarak bağlanmamış."
        )
        detay = MODUL_HATALARI.get(secili_ekran)
        if detay:
            with st.expander("Modül yükleme / içe aktarma detayı"):
                st.code(detay, language="text")
        st.info(
            "Sonraki adım: Bu modülün SQLite sorgularını ve hesaplama fonksiyonlarını "
            "ayrı bir web/servis modülüne alıp burada bağlamak."
        )
        return

    st.success(f"`{sinif.__name__}` sınıfı bulundu.")


def _modul_durumunu_sifirla(ekran_adi: str | None = None):
    hedef_ekranlar = [ekran_adi] if ekran_adi else TUM_EKRANLAR
    for ekran in hedef_ekranlar:
        onekler = MODUL_STATE_ONEKLERI.get(ekran, ())
        if onekler:
            for anahtar in list(st.session_state.keys()):
                if anahtar in KORUNACAK_STATE_ANAHTARLARI:
                    continue
                if anahtar.startswith(onekler):
                    del st.session_state[anahtar]
        sayac_anahtari = SAYAC_ANAHTARLARI.get(ekran)
        if sayac_anahtari:
            st.session_state[sayac_anahtari] = int(st.session_state.get(sayac_anahtari, 0)) + 1


def _ekran_ac(ekran_adi: str):
    _modul_durumunu_sifirla(ekran_adi)
    st.session_state.aktif_ekran = ekran_adi
    st.session_state.sayfa_modu = "ekran"


def _ana_menuye_don():
    mevcut_ekran = st.session_state.get("aktif_ekran")
    if mevcut_ekran:
        _modul_durumunu_sifirla(mevcut_ekran)
    else:
        _modul_durumunu_sifirla()
    st.session_state.sayfa_modu = "menu"


def _ana_menu_gorunumu():
    def _iki_sutun_buton_listesi(butonlar: list[tuple[str, str, str]], onek: str):
        for i in range(0, len(butonlar), 2):
            c1, c2 = st.columns(2, gap="small")
            etiket1, kod1, ikon1 = butonlar[i]
            with c1:
                if st.button(f"{ikon1} {etiket1}", key=f"{onek}_{kod1}"):
                    _ekran_ac(kod1)
                    st.rerun()
            if i + 1 < len(butonlar):
                etiket2, kod2, ikon2 = butonlar[i + 1]
                with c2:
                    if st.button(f"{ikon2} {etiket2}", key=f"{onek}_{kod2}"):
                        _ekran_ac(kod2)
                        st.rerun()

    with st.container(border=True):
        st.markdown('<div class="bolum-etiketi">İşlem Menüsü</div>', unsafe_allow_html=True)
        _iki_sutun_buton_listesi(UST_ISLEM_BUTONLARI, "ust_btn")

    with st.container(border=True):
        st.markdown('<div class="bolum-etiketi">Rapor & Durum</div>', unsafe_allow_html=True)
        _iki_sutun_buton_listesi(SOL_RAPOR_BUTONLARI, "sol_btn")


def _modul_ekran_gorunumu(secili_ekran: str, moduller: dict[str, object], cache_bust: int):
    baslik = EKRAN_BASLIKLARI.get(secili_ekran, secili_ekran)
    ust_col1, ust_col2 = st.columns([1.2, 2.8])
    with ust_col1:
        if st.button("⬅️ Ana Menü", key="btn_ana_menu_don", type="primary"):
            _ana_menuye_don()
            st.rerun()
    with ust_col2:
        st.markdown(
            f'<div class="aktif-ekran-rozet">{baslik}</div>',
            unsafe_allow_html=True,
        )

    with st.container(border=True):
        ekran_icerigi_goster(secili_ekran, moduller, cache_bust)


def main():
    mobil_stil_uygula()

    if "modul_cache_bust" not in st.session_state:
        st.session_state.modul_cache_bust = 0
    if "aktif_ekran" not in st.session_state or st.session_state.aktif_ekran not in TUM_EKRANLAR:
        st.session_state.aktif_ekran = "StokDurumu"
    if "sayfa_modu" not in st.session_state:
        st.session_state.sayfa_modu = "menu"

    cache_bust = st.session_state.modul_cache_bust
    moduller = modulleri_hazirla(cache_bust)

    st.markdown(
        f"""
        <div class="ust-baslik-bar">
            <div class="ust-baslik-sol">
                <div class="ust-baslik-ana">STOK TAKİP PROGRAMI</div>
                <div class="ust-baslik-alt">Mobil Stok, Cari & Finans Paneli</div>
            </div>
            <div class="ust-tarih-rozet">{tr_tarih(date.today())}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.sayfa_modu == "ekran":
        _modul_ekran_gorunumu(st.session_state.aktif_ekran, moduller, cache_bust)
    else:
        _ana_menu_gorunumu()

    with st.sidebar:
        st.header("Ekran Geçişi")
        st.button("🏠 Ana Menü", key="sidebar_ana_menu", on_click=_ana_menuye_don)
        st.divider()
        for ekran_kodu, baslik in EKRAN_BASLIKLARI.items():
            st.button(
                baslik,
                key=f"sidebar_btn_{ekran_kodu}",
                on_click=_ekran_ac,
                args=(ekran_kodu,),
            )
        st.divider()
        st.button("🔄 Modülleri Yeniden Yükle", key="sidebar_yeniden_yukle", on_click=_modulleri_yeniden_yukle)


if __name__ == "__main__":
    import sys
    from streamlit.web import cli as stcli

    if os.environ.get("STREAMLIT_RUNNING") == "1":
        main()
    else:
        os.environ["STREAMLIT_RUNNING"] = "1"
        sys.argv = [
            "streamlit",
            "run",
            str(Path(__file__).resolve()),
            "--server.headless",
            "false",
        ]
        sys.exit(stcli.main())