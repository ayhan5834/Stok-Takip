# -*- coding: utf-8 -*-
"""STOK TAKİP PROGRAMI ekran düzenini ve tüm butonları içeren mobil uyumlu Streamlit paneli."""
from __future__ import annotations

import html
import importlib
import importlib.util
import os
import sys
import traceback
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = Path(__file__).resolve().parent
os.chdir(str(BASE_DIR))
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

st.set_page_config(
    page_title="STOK TAKİP PROGRAMI",
    page_icon="📊",
    layout="centered",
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

# 3 Sütunlu Mobil Kart Düzeni İçin Sıralı Menü ve Renk/İkon Eşleşmeleri
MOBIL_KART_MENUSU: list[tuple[str, str, str, str]] = [
    ("Stok Kartı Ekle", "StokKarti", "stok_ekle", "#3B82F6"),
    ("Cari Hesaplar", "MusteriCarileri", "cari", "#22C55E"),
    ("Stok Girişi", "FaturaGirisEkrani", "stok_giris", "#F97316"),
    ("Stok Satış", "FaturaCikisEkrani", "stok_satis", "#EF4444"),
    ("Tahsilat", "Tahsilat_Modulu", "tahsilat", "#EAB308"),
    ("Ödeme", "Odeme_Modulu", "odeme", "#0D9488"),
    ("Stok Durumu", "StokDurumu", "stok_durum", "#8B5CF6"),
    ("Cari Raporları", "CariRaporlarim", "cari_rapor", "#EC4899"),
    ("Kasa Durumu", "Kasa Durumu", "kasa", "#06B6D4"),
    ("Stok Raporları", "StokRaporlari", "stok_rapor", "#6366F1"),
    ("Ay Sonu Raporu", "Ay Sonu Raporu", "ay_sonu", "#14B8A6"),
    ("Yıl Sonu Raporu", "Yıl Sonu Raporu", "yil_sonu", "#F59E0B"),
    ("Finansal Durum", "Finansal Durum", "finansal", "#10B981"),
    ("Gider Yönetimi", "Gider Yonetimi", "gider", "#F43F5E"),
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
    "Gider Yönetimi": "Gider Yönetimi",
}

TUM_EKRANLAR: list[str] = list(EKRAN_BASLIKLARI.keys())

WEB_EKRAN_HARITASI: dict[str, tuple[str, str]] = {
    "Ay Sonu Raporu": ("aysonunetraporum_web", "ay_sonu_raporu_bileseni"),
    "Gider Yonetimi": ("aysonunetraporum_web", "gider_yonetimi_bileseni"),
    "CariRaporlarim": ("cariraporlarim_web", "cari_raporlari_bileseni"),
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


def _ekran_url(ekran_kodu: str) -> str:
    return f"?ekran={quote(ekran_kodu, safe='')}"


def svg_ikon_getir(ikon_adi: str, renk: str) -> str:
    yollar = {
        "stok_ekle": '<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/>',
        "cari": '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
        "stok_giris": '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><polyline points="10 17 15 12 10 7"/><line x1="15" y1="12" x2="3" y2="12"/>',
        "stok_satis": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>',
        "tahsilat": '<line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/>',
        "odeme": '<rect x="1" y="4" width="22" height="16" rx="2" ry="2"/><line x1="1" y1="10" x2="23" y2="10"/>',
        "stok_durum": '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1" ry="1"/><line x1="8" y1="11" x2="16" y2="11"/><line x1="8" y1="15" x2="16" y2="15"/>',
        "cari_rapor": '<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>',
        "kasa": '<rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="12" cy="12" r="3"/><line x1="12" y1="7" x2="12" y2="9"/><line x1="12" y1="15" x2="12" y2="17"/>',
        "stok_rapor": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>',
        "ay_sonu": '<rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>',
        "yil_sonu": '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
        "finansal": '<polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/><polyline points="17 6 23 6 23 12"/>',
        "gider": '<circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/>',
    }
    ic = yollar.get(ikon_adi, yollar["stok_durum"])
    return f'<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="{renk}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{ic}</svg>'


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


def _cariraporlarim_fonksiyon_yukle(sinif_adi: str, etiket: str):
    dosya_yolu = BASE_DIR / "cariraporlarim_web.py"
    if not dosya_yolu.is_file():
        MODUL_HATALARI[etiket] = f"Dosya bulunamadı: {dosya_yolu}"
        return None
    try:
        modul_kimligi = "dinamik_web_cariraporlarim_web"
        spec = importlib.util.spec_from_file_location(modul_kimligi, str(dosya_yolu))
        if spec is None or spec.loader is None:
            MODUL_HATALARI[etiket] = f"Spec oluşturulamadı: {dosya_yolu}"
            return None
        modul = importlib.util.module_from_spec(spec)
        sys.modules[modul_kimligi] = modul
        spec.loader.exec_module(modul)
        MODUL_HATALARI.pop(etiket, None)
        return (
            getattr(modul, "cari_raporlari_bileseni", None)
            or getattr(modul, "cari_raporlarim_bileseni", None)
            or getattr(modul, sinif_adi, None)
        )
    except Exception:
        MODUL_HATALARI[etiket] = traceback.format_exc()
        return None


def modul_yukle(modul_adi: str, sinif_adi: str, etiket: str | None = None):
    etiket = etiket or modul_adi
    if modul_adi.strip().lower() in {"cariraporlarim", "cariraporlarim_web", "cari_raporlarim_bileseni"}:
        return _cariraporlarim_fonksiyon_yukle(sinif_adi, etiket)

    try:
        modul = importlib.import_module(modul_adi)
        MODUL_HATALARI.pop(etiket, None)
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
            spec = importlib.util.spec_from_file_location(
                modul_kimligi, str(dosya_yolu)
            )
            if spec is None or spec.loader is None:
                hatalar.append(f"{ad}: spec oluşturulamadı")
                continue

            modul = importlib.util.module_from_spec(spec)
            sys.modules[modul_kimligi] = modul
            spec.loader.exec_module(modul)

            sinif = getattr(modul, sinif_adi, None)
            if isinstance(sinif, type):
                return sinif
            hatalar.append(f"{ad}: '{sinif_adi}' sınıfı bulunamadı")
        except Exception:
            hatalar.append(f"{ad}:\n{traceback.format_exc()}")

    yedek = modul_yukle("finans", sinif_adi, etiket)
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
            sys.modules[mod_adi] = modul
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


def _alt_logoyu_gizle_js():
    components.html(
        """
        <script>
        (function() {
            const hedefler = [
                'header[data-testid="stHeader"]',
                '[data-testid="stHeader"]',
                '[data-testid="stToolbar"]',
                '[data-testid="stToolbarActions"]',
                '[data-testid="stDecoration"]',
                '[data-testid="stStatusWidget"]',
                '[data-testid="manage-app-button"]',
                '#MainMenu',
                'footer',
                '[data-testid="stFooter"]',
                '[class*="viewerBadge"]',
                '[class*="stDeployButton"]',
                '[class*="_container_"] a[href*="streamlit.io"]',
                '[class*="_viewerBadge_"]'
            ];

            function tekDokumandaGizle(doc) {
                if (!doc || !doc.documentElement) return;
                try {
                    if (!doc.getElementById("mobil-st-gizle-stil")) {
                        const style = doc.createElement("style");
                        style.id = "mobil-st-gizle-stil";
                        style.textContent = `
                            ${hedefler.join(", ")} {
                                display: none !important;
                                visibility: hidden !important;
                                opacity: 0 !important;
                                width: 0 !important;
                                height: 0 !important;
                                min-height: 0 !important;
                                max-height: 0 !important;
                                overflow: hidden !important;
                                pointer-events: none !important;
                            }
                        `;
                        (doc.head || doc.documentElement).appendChild(style);
                    }

                    doc.querySelectorAll(hedefler.join(", ")).forEach((el) => {
                        el.style.setProperty("display", "none", "important");
                        el.style.setProperty("visibility", "hidden", "important");
                        el.style.setProperty("opacity", "0", "important");
                        el.style.setProperty("height", "0", "important");
                        el.style.setProperty("min-height", "0", "important");
                        el.style.setProperty("max-height", "0", "important");
                        el.style.setProperty("pointer-events", "none", "important");
                    });

                    doc.querySelectorAll('a[href*="streamlit.io"], a[href*="streamlit.app"]').forEach((a) => {
                        if (!a.closest(".gib-menu-item") && !a.closest(".gib-bottom-nav")) {
                            const kapsayici = a.closest('[data-testid]') || a.parentElement || a;
                            kapsayici.style.setProperty("display", "none", "important");
                            kapsayici.style.setProperty("visibility", "hidden", "important");
                        }
                    });
                } catch (err) {}
            }

            function hepsindeGizle() {
                const pencereListesi = [window, window.parent, window.top];
                pencereListesi.forEach((win) => {
                    try {
                        if (win && win.document) {
                            tekDokumandaGizle(win.document);
                        }
                    } catch (err) {}
                });
            }

            hepsindeGizle();
            [150, 400, 800, 1500, 3000].forEach((ms) => setTimeout(hepsindeGizle, ms));

            try {
                const anaDoc = (window.parent && window.parent.document) || document;
                if (anaDoc && anaDoc.body && !window.__mobilStGozlemci) {
                    window.__mobilStGozlemci = new MutationObserver(hepsindeGizle);
                    window.__mobilStGozlemci.observe(anaDoc.body, {
                        childList: true,
                        subtree: true
                    });
                }
            } catch (err) {}
        })();
        </script>
        """,
        height=0,
        width=0,
    )

def mobil_stil_uygula():
    st.markdown(
        """
        <style>
        header[data-testid="stHeader"],
        [data-testid="stToolbar"],
        [data-testid="stDecoration"],
        [data-testid="stStatusWidget"],
        [data-testid="manage-app-button"],
        #MainMenu,
        footer,
        footer[data-testid="stFooter"],
        div[data-testid="stFooter"],
        [class*="viewerBadge"],
        [class*="stDeployButton"] {
            display: none !important;
            visibility: hidden !important;
            height: 0 !important;
            min-height: 0 !important;
            max-height: 0 !important;
            overflow: hidden !important;
            pointer-events: none !important;
        }
        .stApp {
            background-color: #F2F5F8;
            color: #0f172a;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }
        .block-container {
            padding-top: 0.4rem !important;
            padding-bottom: 5.5rem !important;
            padding-left: 0.85rem !important;
            padding-right: 0.85rem !important;
            max-width: 480px !important;
        }
        /* GİB Mobil Tarzı Koyu Turkuaz Üst Başlık */
        .gib-ust-bar {
            background: linear-gradient(135deg, #236477 0%, #174957 100%);
            color: #ffffff;
            padding: 1.35rem 1.25rem 3.4rem 1.25rem;
            border-radius: 0 0 22px 22px;
            margin: -0.4rem -0.85rem 0 -0.85rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 6px 18px rgba(23, 73, 87, 0.25);
        }
        .gib-ust-sol {
            display: flex;
            flex-direction: column;
            gap: 2px;
        }
        .gib-hosgeldin {
            font-size: 0.78rem;
            color: #cbd5e1;
            font-weight: 500;
        }
        .gib-unvan {
            font-weight: 800;
            font-size: 1.05rem;
            letter-spacing: 0.4px;
        }
        .gib-tarih-rozet {
            background: rgba(255, 255, 255, 0.16);
            padding: 0.32rem 0.7rem;
            border-radius: 999px;
            font-size: 0.76rem;
            font-weight: 700;
            color: #f8fafc;
            border: 1px solid rgba(255, 255, 255, 0.22);
        }
        /* Yüzen Özet Kartı */
        .gib-ozet-kart {
            background: #ffffff;
            margin-top: -2.4rem;
            padding: 1rem 1.1rem;
            border-radius: 16px;
            box-shadow: 0 6px 18px rgba(15, 23, 42, 0.07);
            margin-bottom: 1rem;
            border: 1px solid #e2e8f0;
        }
        .gib-ozet-baslik {
            font-size: 0.82rem;
            font-weight: 700;
            color: #475569;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .gib-ozet-alt-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 0.6rem;
            margin-top: 0.75rem;
        }
        .gib-mini-kutu {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 0.6rem 0.75rem;
        }
        /* 3 Sütunlu SVG İkonlu Mobil Izgara */
        .gib-menu-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 0.65rem;
            margin-top: 0.4rem;
        }
        .gib-menu-item {
            background: #ffffff;
            border-radius: 14px;
            padding: 1.05rem 0.4rem;
            text-align: center;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
            border: 1px solid #e2e8f0;
            text-decoration: none !important;
            color: #1e293b !important;
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            gap: 0.5rem;
            transition: transform 0.12s ease, box-shadow 0.12s ease;
        }
        .gib-menu-item:hover {
            transform: translateY(-2px);
            box-shadow: 0 6px 14px rgba(35, 100, 119, 0.14);
            border-color: #236477;
        }
        .gib-menu-item:active {
            transform: scale(0.96);
        }
        .gib-menu-yazi {
            font-size: 0.76rem;
            font-weight: 700;
            line-height: 1.2;
            color: #1e293b;
        }
        /* Alt Sabit Gezinme Çubuğu */
        .gib-bottom-nav {
            position: fixed;
            bottom: 0;
            left: 50%;
            transform: translateX(-50%);
            width: 100%;
            max-width: 480px;
            background: #ffffff;
            border-top: 1px solid #e2e8f0;
            display: flex;
            justify-content: space-around;
            padding: 0.55rem 0 0.75rem 0;
            z-index: 999;
            box-shadow: 0 -4px 12px rgba(15, 23, 42, 0.05);
        }
        .gib-nav-btn {
            text-decoration: none !important;
            color: #64748b !important;
            font-size: 0.7rem;
            font-weight: 700;
            display: flex;
            flex-direction: column;
            align-items: center;
            gap: 3px;
        }
        .gib-nav-btn.aktif {
            color: #236477 !important;
        }

        /* Alt Modül İçerik Stilleri (Korunan Kurumsal Tasarım) */
        div[data-testid="stVerticalBlockBorderWrapper"] {
            background-color: #ffffff;
            border-radius: 14px !important;
            border: 1px solid #e2e8f0 !important;
            box-shadow: 0 4px 12px -4px rgba(15, 23, 42, 0.08);
            padding: 0.55rem 0.65rem;
            margin-top: 0.5rem;
            margin-bottom: 0.75rem;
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
        div.stButton > button {
            width: 100%;
            min-height: 2.3rem;
            border-radius: 9px;
            font-weight: 700;
            font-size: 0.78rem;
            background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
            color: #0f172a;
            border: 1px solid #cbd5e1;
        }
        div.stButton > button[kind="primary"] {
            background: linear-gradient(135deg, #236477 0%, #174957 100%);
            color: #ffffff !important;
            border: none;
        }
        div[data-testid="stMetric"] {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.65rem 0.75rem;
        }
        .kurumsal-tablo-sarmal {
            width: 100%;
            overflow-x: auto;
            border-radius: 12px;
            border: 1px solid #236477;
            background-color: #ffffff;
            margin-top: 0.35rem;
        }
        table.kurumsal-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.85rem;
            background-color: #ffffff;
            color: #0f172a;
        }
        table.kurumsal-tablo thead,
        table.kurumsal-tablo thead tr {
            background: linear-gradient(135deg, #236477 0%, #174957 100%) !important;
        }
        table.kurumsal-tablo thead th {
            background: transparent !important;
            color: #ffffff !important;
            -webkit-text-fill-color: #ffffff !important;
            font-weight: 800 !important;
            text-align: left;
            padding: 0.65rem 0.8rem;
            white-space: nowrap;
        }
        table.kurumsal-tablo tbody td {
            padding: 0.6rem 0.8rem;
            color: #0f172a !important;
            border-bottom: 1px solid #e2e8f0;
            background-color: #ffffff;
        }
        table.kurumsal-tablo tbody tr:nth-child(even) td {
            background-color: #f8fafc;
        }
        table.kurumsal-tablo .sag-hizali {
            text-align: right;
            font-variant-numeric: tabular-nums;
        }
        div[data-testid="stDownloadButton"] > button {
            min-height: 2.35rem;
            border-radius: 9px;
            font-weight: 700;
            background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%);
            color: #ffffff !important;
            border: none;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    _alt_logoyu_gizle_js()


def _web_bileseni_cagir(modul_adi: str, fn_adi: str, cache_bust: int) -> bool:
    web_mods = web_servislerini_yukle(cache_bust)
    mod = web_mods.get(modul_adi)
    fn = getattr(mod, fn_adi, None) if mod is not None else None
    if callable(fn):
        try:
            fn()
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
    kartlar_html = []
    for etiket, kod, ikon_adi, renk in MOBIL_KART_MENUSU:
        svg_kod = svg_ikon_getir(ikon_adi, renk)
        kartlar_html.append(
            f'<a href="{_ekran_url(kod)}" target="_self" class="gib-menu-item">'
            f'<div>{svg_kod}</div>'
            f'<span class="gib-menu-yazi">{html.escape(etiket)}</span>'
            f'</a>'
        )

    st.markdown(
        f"""
        <div class="gib-ozet-kart">
            <div class="gib-ozet-baslik">
                <span>Hızlı Erişim Özeti</span>
                <span style="color:#236477; font-size:0.75rem;">14 Aktif Modül</span>
            </div>
            <div class="gib-ozet-alt-grid">
                <a href="{_ekran_url('Kasa Durumu')}" target="_self" style="text-decoration:none;">
                    <div class="gib-mini-kutu">
                        <div style="font-size:0.72rem; color:#64748b; font-weight:600;">Kasa & Nakit</div>
                        <div style="font-size:0.86rem; font-weight:800; color:#0d9488; margin-top:2px;">Kasayı Gör →</div>
                    </div>
                </a>
                <a href="{_ekran_url('Finansal Durum')}" target="_self" style="text-decoration:none;">
                    <div class="gib-mini-kutu">
                        <div style="font-size:0.72rem; color:#64748b; font-weight:600;">Vade & Cari</div>
                        <div style="font-size:0.86rem; font-weight:800; color:#236477; margin-top:2px;">Finansal Durum →</div>
                    </div>
                </a>
            </div>
        </div>

        <div class="gib-menu-grid">
            {''.join(kartlar_html)}
        </div>
        """,
        unsafe_allow_html=True,
    )


def _modul_ekran_gorunumu(secili_ekran: str, moduller: dict[str, object], cache_bust: int):
    st.markdown("<div style='margin-top:0.5rem;'></div>", unsafe_allow_html=True)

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

    # Kart veya alt bar tıklamasını URL parametresinden yakala
    hedef_ekran = st.query_params.get("ekran")
    if hedef_ekran:
        st.query_params.clear()
        if hedef_ekran == "MENU":
            _ana_menuye_don()
        elif hedef_ekran in TUM_EKRANLAR:
            _ekran_ac(hedef_ekran)
        st.rerun()

    cache_bust = st.session_state.modul_cache_bust
    moduller = modulleri_hazirla(cache_bust)

    # Üst Turkuaz Başlık (Modül ekranındayken üst boşluğu daralt)
    alt_padding = "3.4rem" if st.session_state.sayfa_modu == "menu" else "1.1rem"
    st.markdown(
        f"""
        <div class="gib-ust-bar" style="padding-bottom:{alt_padding};">
            <div class="gib-ust-sol">
                <div class="gib-hosgeldin">Hoş Geldin Ayhan Arslan • Stok, Cari & Finans</div>
                <div class="gib-unvan">STOK TAKİP PROGRAMI</div>
            </div>
            <div class="gib-tarih-rozet">{tr_tarih(date.today())}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.sayfa_modu == "ekran":
        _modul_ekran_gorunumu(st.session_state.aktif_ekran, moduller, cache_bust)
    else:
        _ana_menu_gorunumu()

    # Sabit Alt Gezinme Barı
    aktif_mod = st.session_state.sayfa_modu
    aktif_ekr = st.session_state.aktif_ekran
    cls_menu = " aktif" if aktif_mod == "menu" else ""
    cls_satis = " aktif" if aktif_mod == "ekran" and aktif_ekr == "FaturaCikisEkrani" else ""
    cls_alis = " aktif" if aktif_mod == "ekran" and aktif_ekr == "FaturaGirisEkrani" else ""
    cls_tahsilat = " aktif" if aktif_mod == "ekran" and aktif_ekr == "Tahsilat_Modulu" else ""
    cls_kasa = " aktif" if aktif_mod == "ekran" and aktif_ekr == "Kasa Durumu" else ""

    st.markdown(
        f"""
        <div class="gib-bottom-nav">
            <a href="{_ekran_url('MENU')}" target="_self" class="gib-nav-btn{cls_menu}">
                <span>🏠</span><span>Ana Menü</span>
            </a>
            <a href="{_ekran_url('FaturaCikisEkrani')}" target="_self" class="gib-nav-btn{cls_satis}">
                <span>📤</span><span>Stok Satış</span>
            </a>
            <a href="{_ekran_url('FaturaGirisEkrani')}" target="_self" class="gib-nav-btn{cls_alis}">
                <span>📥</span><span>Stok Alış</span>
            </a>
            <a href="{_ekran_url('Tahsilat_Modulu')}" target="_self" class="gib-nav-btn{cls_tahsilat}">
                <span>💰</span><span>Tahsilat</span>
            </a>
            <a href="{_ekran_url('Kasa Durumu')}" target="_self" class="gib-nav-btn{cls_kasa}">
                <span>🏦</span><span>Kasa</span>
            </a>
        </div>
        """,
        unsafe_allow_html=True,
    )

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
