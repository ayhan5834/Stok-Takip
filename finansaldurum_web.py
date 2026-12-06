# -*- coding: utf-8 -*-
"""
Finansal Durum ve Vade Takibi.py mantığını temel alan Streamlit uyumlu modül.
Musteriler, FaturaBaslik, StokGirisOdemesi ve KasaHareketleri tablolarıyla çalışır.
"""

from __future__ import annotations

import datetime
import html
import io
import os
import sqlite3
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import streamlit as st

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    OPENPYXL_MEVCUT = True
except Exception:
    OPENPYXL_MEVCUT = False

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    REPORTLAB_MEVCUT = True
except Exception:
    REPORTLAB_MEVCUT = False

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "Veritabani.db"

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
TOLERANCE = Decimal("0.005")


def to_decimal(deger: Any) -> Decimal:
    if deger is None:
        return ZERO
    if isinstance(deger, Decimal):
        return deger.quantize(CENT, rounding=ROUND_HALF_UP) if deger.is_finite() else ZERO
    if isinstance(deger, (int, float)):
        try:
            dec = Decimal(str(deger))
            return dec.quantize(CENT, rounding=ROUND_HALF_UP) if dec.is_finite() else ZERO
        except (InvalidOperation, ValueError):
            return ZERO

    metin = str(deger).strip().replace("₺", "").replace("TL", "").replace(" ", "")
    if not metin:
        return ZERO

    if "," in metin and "." in metin:
        metin = metin.replace(".", "").replace(",", ".")
    elif "," in metin:
        metin = metin.replace(",", ".")
    elif metin.count(".") > 1:
        metin = metin.replace(".", "")

    try:
        dec = Decimal(metin)
        return dec.quantize(CENT, rounding=ROUND_HALF_UP) if dec.is_finite() else ZERO
    except (InvalidOperation, ValueError):
        return ZERO


def format_tr(deger: Any) -> str:
    sayi = float(to_decimal(deger))
    metin = f"{sayi:,.2f}"
    return metin.replace(",", "X").replace(".", ",").replace("X", ".")


def tarih_objesi(tarih_degeri: Any) -> datetime.date | None:
    if not tarih_degeri:
        return None
    if isinstance(tarih_degeri, datetime.datetime):
        return tarih_degeri.date()
    if isinstance(tarih_degeri, datetime.date):
        return tarih_degeri
    s = str(tarih_degeri).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def tarih_str_tr(tarih_degeri: Any) -> str:
    obj = tarih_objesi(tarih_degeri)
    if not obj:
        return "-"
    return obj.strftime("%d.%m.%Y")


def _finans_tablo_html_render(
    satirlar: list[dict[str, Any]],
    kolonlar: tuple[str, ...],
    sayisal_kolonlar: set[str],
) -> None:
    th_cells = []
    for col in kolonlar:
        align = "right" if col in sayisal_kolonlar else "left"
        th_cells.append(f'<th style="text-align:{align};">{html.escape(col)}</th>')

    tr_list = []
    for satir in satirlar:
        td_cells = []
        for col in kolonlar:
            metin = str(satir.get(col) or "")
            if col in sayisal_kolonlar:
                td_cells.append(f'<td class="fd-sayi">{html.escape(metin)}</td>')
            else:
                td_cells.append(f'<td class="fd-metin">{html.escape(metin)}</td>')
        tr_list.append(f"<tr>{''.join(td_cells)}</tr>")

    st.markdown(
        f"""
        <style>
        .fd-tablo-sarici {{
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
            margin-bottom: 0.75rem;
        }}
        table.fd-tablo {{
            width: 100%;
            border-collapse: collapse;
            font-variant-numeric: tabular-nums;
            font-size: 0.9rem;
        }}
        table.fd-tablo th,
        table.fd-tablo td {{
            padding: 7px 10px;
            border-bottom: 1px solid rgba(128, 128, 128, 0.25);
            white-space: nowrap;
        }}
        table.fd-tablo th {{
            font-weight: 700;
            background-color: rgba(105, 105, 105, 0.22);
        }}
        table.fd-tablo td.fd-sayi {{
            text-align: right !important;
        }}
        table.fd-tablo td.fd-metin {{
            text-align: left !important;
        }}
        </style>
        <div class="fd-tablo-sarici">
            <table class="fd-tablo">
                <thead><tr>{''.join(th_cells)}</tr></thead>
                <tbody>{''.join(tr_list)}</tbody>
            </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


@contextmanager
def _db_baglan():
    if not DB_FILE.is_file():
        raise FileNotFoundError(f"Veritabanı bulunamadı: {DB_FILE}")
    conn = sqlite3.connect(str(DB_FILE), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 20000")
    try:
        yield conn
    finally:
        conn.close()


def _tablo_var_mi(conn: sqlite3.Connection, tablo_adi: str) -> bool:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND LOWER(name)=LOWER(?)",
        (tablo_adi,),
    )
    return cur.fetchone() is not None


def _kolonlar(conn: sqlite3.Connection, tablo_adi: str) -> dict[str, str]:
    cur = conn.execute(f'PRAGMA table_info("{tablo_adi}")')
    return {row["name"].lower(): row["name"] for row in cur.fetchall()}


def _kolon_ifadesi(kol_sozlugu: dict[str, str], adaylar: list[str], varsayilan: str = "''") -> str:
    for aday in adaylar:
        gercek_ad = kol_sozlugu.get(aday.lower())
        if gercek_ad:
            return f"COALESCE({gercek_ad}, '')"
    return varsayilan


def _adres_birlestir(row: sqlite3.Row | dict[str, Any]) -> str:
    def alan(ad: str) -> str:
        try:
            if isinstance(row, sqlite3.Row):
                return str(row[ad] or "").strip()
            return str(row.get(ad) or "").strip()
        except Exception:
            return ""

    mahalle = alan("Mahalle")
    cadde = alan("Cadde")
    sokak = alan("Sokak")
    kapi = alan("KapiNo")
    ilce = alan("Ilce")
    il = alan("Il")

    sokak_satiri = " ".join(
        p
        for p in (
            f"{mahalle} Mah." if mahalle and "mah" not in mahalle.casefold() else mahalle,
            f"{cadde} Cad." if cadde and "cad" not in cadde.casefold() else cadde,
            f"{sokak} Sok." if sokak and "sok" not in sokak.casefold() else sokak,
            f"No:{kapi}" if kapi and "no" not in kapi.casefold() else kapi,
        )
        if p
    )
    il_ilce = "/".join(p for p in (ilce, il) if p)
    return " ".join(p for p in (sokak_satiri, il_ilce) if p).strip()


def _fatura_yonu(tip_metni: str | None) -> str | None:
    tip = (tip_metni or "").casefold()
    if "alış" in tip or "alis" in tip or "giriş" in tip or "giris" in tip or "purchase" in tip:
        return "BORC"
    if "satış" in tip or "satis" in tip or "çıkış" in tip or "cikis" in tip or "sale" in tip:
        return "ALACAK"
    return None


def _hareket_sinifi(fis_no: str | None, tur_metni: str | None, aciklama_metni: str | None) -> str | None:
    fis = (fis_no or "").strip().casefold()
    tur = (tur_metni or "").strip().casefold()
    aciklama = (aciklama_metni or "").strip().casefold()

    if fis.startswith("odm"):
        return "ODM"
    if fis.startswith("tsm") or fis.startswith("ths"):
        return "TSM"
    if fis.startswith("ksa") or "kasa" in tur:
        return "KSA"
    if "tahsilat" in tur or "tahsilat" in aciklama:
        return "TSM"
    if "ödeme" in tur or "odeme" in tur or "ödeme" in aciklama or "odeme" in aciklama:
        return "ODM"
    return None


def _metinden_firma_bul(metin: str | None, cari_kayitlari: list[dict[str, str]]) -> dict[str, str]:
    icerik = (metin or "").strip().casefold()
    if not icerik:
        return {"mkod": "", "unvan": ""}

    eslesenler = []
    for c in cari_kayitlari:
        unvan = str(c.get("unvan") or "").strip()
        mkod = str(c.get("mkod") or "").strip()
        u_low = unvan.casefold()
        k_low = mkod.casefold()
        if u_low and u_low in icerik:
            eslesenler.append((len(u_low), mkod, unvan))
        elif k_low and k_low in icerik:
            eslesenler.append((len(k_low), mkod, unvan))

    if eslesenler:
        eslesenler.sort(key=lambda x: x[0], reverse=True)
        _, mkod, unvan = eslesenler[0]
        return {"mkod": mkod, "unvan": unvan}

    return {"mkod": "", "unvan": str(metin or "").strip()}


def _cari_anahtar(
    kayit: dict[str, Any],
    mkod_to_unvan: dict[str, str] | None = None,
    unvan_to_mkod: dict[str, str] | None = None,
) -> str:
    mkod = str(kayit.get("mkod") or "").strip().casefold()
    unvan = str(kayit.get("unvan") or "").strip().casefold()
    if mkod and mkod_to_unvan and mkod in mkod_to_unvan:
        unvan = mkod_to_unvan[mkod]
    elif unvan and unvan_to_mkod and unvan in unvan_to_mkod:
        mkod = unvan_to_mkod[unvan]
    if mkod:
        return f"kod:{mkod}"
    if unvan:
        return f"unvan:{unvan}"
    return ""


def _tum_cari_bakiyeden_netlestir(
    benim_borclarim: list[dict[str, Any]],
    benim_alacaklarim: list[dict[str, Any]],
    hareket_kayitlari: list[dict[str, Any]],
    cari_adres_haritasi: dict[str, str],
) -> None:
    mkod_to_unvan: dict[str, str] = {}
    unvan_to_mkod: dict[str, str] = {}
    cari_gorunen_ad: dict[str, str] = {}
    cari_son_hareket: dict[str, dict[str, Any]] = {}

    def adres_bul(mkod_val: str, unvan_val: str) -> str:
        k = str(mkod_val or "").strip().casefold()
        u = str(unvan_val or "").strip().casefold()
        if k and f"kod:{k}" in cari_adres_haritasi:
            return cari_adres_haritasi[f"kod:{k}"]
        if u and f"unvan:{u}" in cari_adres_haritasi:
            return cari_adres_haritasi[f"unvan:{u}"]
        return ""

    for kayit in benim_borclarim + benim_alacaklarim + hareket_kayitlari:
        k = str(kayit.get("mkod") or "").strip().casefold()
        u = str(kayit.get("unvan") or "").strip().casefold()
        if k and u:
            mkod_to_unvan.setdefault(k, u)
            unvan_to_mkod.setdefault(u, k)

    for fat in benim_borclarim + benim_alacaklarim:
        fat["odenen_dec"] = ZERO
        fat["odenen"] = 0.0
        anahtar = _cari_anahtar(fat, mkod_to_unvan, unvan_to_mkod)
        if anahtar and fat.get("unvan"):
            cari_gorunen_ad.setdefault(anahtar, str(fat["unvan"]).strip())

    cari_net: dict[str, Decimal] = {}
    cari_borc_faturalari: dict[str, list[dict[str, Any]]] = {}
    cari_alacak_faturalari: dict[str, list[dict[str, Any]]] = {}

    for fat in benim_borclarim:
        anahtar = _cari_anahtar(fat, mkod_to_unvan, unvan_to_mkod)
        if not anahtar:
            continue
        tutar = to_decimal(fat.get("tutar_dec", fat.get("tutar")))
        cari_net[anahtar] = (cari_net.get(anahtar, ZERO) - tutar).quantize(CENT, rounding=ROUND_HALF_UP)
        cari_borc_faturalari.setdefault(anahtar, []).append(fat)

    for fat in benim_alacaklarim:
        anahtar = _cari_anahtar(fat, mkod_to_unvan, unvan_to_mkod)
        if not anahtar:
            continue
        tutar = to_decimal(fat.get("tutar_dec", fat.get("tutar")))
        cari_net[anahtar] = (cari_net.get(anahtar, ZERO) + tutar).quantize(CENT, rounding=ROUND_HALF_UP)
        cari_alacak_faturalari.setdefault(anahtar, []).append(fat)

    for hrk in hareket_kayitlari:
        anahtar = _cari_anahtar(hrk, mkod_to_unvan, unvan_to_mkod)
        if not anahtar:
            continue
        if hrk.get("unvan"):
            cari_gorunen_ad.setdefault(anahtar, str(hrk["unvan"]).strip())
        cari_son_hareket[anahtar] = hrk

        tutar = to_decimal(hrk.get("tutar_dec"))
        if tutar <= ZERO:
            continue

        sinif = _hareket_sinifi(hrk.get("fis_no"), hrk.get("tur"), hrk.get("aciklama"))
        tur_low = str(hrk.get("tur") or "").casefold()
        acik_low = str(hrk.get("aciklama") or "").casefold()

        if sinif == "ODM":
            cari_net[anahtar] = (cari_net.get(anahtar, ZERO) + tutar).quantize(CENT, rounding=ROUND_HALF_UP)
        elif sinif == "TSM":
            cari_net[anahtar] = (cari_net.get(anahtar, ZERO) - tutar).quantize(CENT, rounding=ROUND_HALF_UP)
        elif sinif == "KSA":
            if "çıkış" in tur_low or "cikis" in tur_low or "çıkış" in acik_low or "cikis" in acik_low:
                cari_net[anahtar] = (cari_net.get(anahtar, ZERO) + tutar).quantize(CENT, rounding=ROUND_HALF_UP)
            else:
                cari_net[anahtar] = (cari_net.get(anahtar, ZERO) - tutar).quantize(CENT, rounding=ROUND_HALF_UP)
        else:
            if "çıkış" in tur_low or "cikis" in tur_low:
                cari_net[anahtar] = (cari_net.get(anahtar, ZERO) + tutar).quantize(CENT, rounding=ROUND_HALF_UP)
            else:
                cari_net[anahtar] = (cari_net.get(anahtar, ZERO) - tutar).quantize(CENT, rounding=ROUND_HALF_UP)

    siralama_anahtari = lambda x: (
        x["vade_tarihi"] or datetime.date.max,
        x["islem_tarihi"] or datetime.date.max,
        str(x.get("fatura_no") or "").casefold(),
    )

    def fazla_bakiye_kalemi_ekle(anahtar: str, net_bakiye: Decimal, fazla_tutar: Decimal) -> None:
        if fazla_tutar <= TOLERANCE:
            return
        son_hrk = cari_son_hareket.get(anahtar, {})
        unvan = cari_gorunen_ad.get(anahtar) or str(son_hrk.get("unvan") or "").strip()
        mkod = str(son_hrk.get("mkod") or "").strip()
        adres = adres_bul(mkod, unvan)
        fis_no = str(son_hrk.get("fis_no") or "").strip() or "Cari Hareket"
        tarih_obj = son_hrk.get("tarih") or son_hrk.get("vade_tarihi")
        vade_obj = son_hrk.get("vade_tarihi") or tarih_obj
        aciklama = str(son_hrk.get("aciklama") or "").strip() or "Fazla Cari Hareket"
        if adres and adres.casefold() not in aciklama.casefold():
            aciklama = f"{aciklama} | Adres: {adres}".strip(" |")
        tutar_mutlak = fazla_tutar.quantize(CENT, rounding=ROUND_HALF_UP)

        if net_bakiye > ZERO:
            benim_alacaklarim.append({
                "mkod": mkod,
                "unvan": unvan,
                "adres": adres,
                "fatura_no": fis_no,
                "islem_turu": "Fazla Ödeme / Alacak",
                "islem_tarihi": tarih_obj,
                "vade_tarihi": vade_obj,
                "tutar_dec": tutar_mutlak,
                "odenen_dec": ZERO,
                "tutar": float(tutar_mutlak),
                "odenen": 0.0,
                "aciklama": aciklama,
            })
        else:
            benim_borclarim.append({
                "mkod": mkod,
                "unvan": unvan,
                "adres": adres,
                "fatura_no": fis_no,
                "islem_turu": "Fazla Tahsilat / Borç",
                "islem_tarihi": tarih_obj,
                "vade_tarihi": vade_obj,
                "tutar_dec": tutar_mutlak,
                "odenen_dec": ZERO,
                "tutar": float(tutar_mutlak),
                "odenen": 0.0,
                "aciklama": aciklama,
            })

    for anahtar, net_bakiye in cari_net.items():
        borc_fats = sorted(cari_borc_faturalari.get(anahtar, []), key=siralama_anahtari)
        alacak_fats = sorted(cari_alacak_faturalari.get(anahtar, []), key=siralama_anahtari)

        if net_bakiye > ZERO:
            kalan_alacak = net_bakiye
            for fat in alacak_fats:
                tutar = to_decimal(fat.get("tutar_dec", fat.get("tutar")))
                acik_tutar = min(tutar, kalan_alacak).quantize(CENT, rounding=ROUND_HALF_UP)
                mahsup = max(ZERO, (tutar - acik_tutar).quantize(CENT, rounding=ROUND_HALF_UP))
                fat["odenen_dec"] = mahsup
                fat["odenen"] = float(mahsup)
                kalan_alacak = max(ZERO, (kalan_alacak - acik_tutar).quantize(CENT, rounding=ROUND_HALF_UP))
            for fat in borc_fats:
                tutar = to_decimal(fat.get("tutar_dec", fat.get("tutar")))
                fat["odenen_dec"] = tutar
                fat["odenen"] = float(tutar)
            if kalan_alacak > TOLERANCE:
                fazla_bakiye_kalemi_ekle(anahtar, net_bakiye, kalan_alacak)

        elif net_bakiye < ZERO:
            kalan_borc = abs(net_bakiye)
            for fat in borc_fats:
                tutar = to_decimal(fat.get("tutar_dec", fat.get("tutar")))
                acik_tutar = min(tutar, kalan_borc).quantize(CENT, rounding=ROUND_HALF_UP)
                mahsup = max(ZERO, (tutar - acik_tutar).quantize(CENT, rounding=ROUND_HALF_UP))
                fat["odenen_dec"] = mahsup
                fat["odenen"] = float(mahsup)
                kalan_borc = max(ZERO, (kalan_borc - acik_tutar).quantize(CENT, rounding=ROUND_HALF_UP))
            for fat in alacak_fats:
                tutar = to_decimal(fat.get("tutar_dec", fat.get("tutar")))
                fat["odenen_dec"] = tutar
                fat["odenen"] = float(tutar)
            if kalan_borc > TOLERANCE:
                fazla_bakiye_kalemi_ekle(anahtar, net_bakiye, kalan_borc)

        else:
            for fat in borc_fats + alacak_fats:
                tutar = to_decimal(fat.get("tutar_dec", fat.get("tutar")))
                fat["odenen_dec"] = tutar
                fat["odenen"] = float(tutar)


def _fatura_durumlarini_hazirla(
    faturalar: list[dict[str, Any]],
    bugun: datetime.date,
    yon: str,
    cari_adres_haritasi: dict[str, str],
) -> list[dict[str, Any]]:
    def adres_bul(mkod_val: str, unvan_val: str) -> str:
        k = str(mkod_val or "").strip().casefold()
        u = str(unvan_val or "").strip().casefold()
        if k and f"kod:{k}" in cari_adres_haritasi:
            return cari_adres_haritasi[f"kod:{k}"]
        if u and f"unvan:{u}" in cari_adres_haritasi:
            return cari_adres_haritasi[f"unvan:{u}"]
        return ""

    sonuc = []
    for f in faturalar:
        tutar_dec = to_decimal(f.get("tutar_dec", f.get("tutar")))
        odenen_dec = to_decimal(f.get("odenen_dec", f.get("odenen")))
        kalan_dec = max(ZERO, (tutar_dec - odenen_dec).quantize(CENT, rounding=ROUND_HALF_UP))

        vade = f["vade_tarihi"]
        gun_farki = (vade - bugun).days if vade else 9999

        if kalan_dec <= TOLERANCE:
            kalan_dec = ZERO
            durum = "Kapandı"
            kod = "kapali"
        elif gun_farki < 0:
            durum = f"Vadesi Geçti ({abs(gun_farki)} gün)"
            kod = "gecikmis"
        elif gun_farki == 0:
            durum = "Bugün Son Gün"
            kod = "yaklasan_7"
        elif gun_farki <= 7:
            durum = f"{gun_farki} Gün Kaldı"
            kod = "yaklasan_7"
        elif gun_farki <= 30:
            durum = f"{gun_farki} Gün Kaldı"
            kod = "yaklasan_30"
        else:
            durum = f"Vadeye {gun_farki} Gün"
            kod = "normal"

        islem_turu = f.get("islem_turu") or ("Alış Faturası" if yon == "Borç" else "Satış Faturası")
        adres = f.get("adres") or adres_bul(f.get("mkod"), f.get("unvan"))
        sonuc.append({
            **f,
            "adres": adres,
            "islem_turu": islem_turu,
            "tutar_dec": tutar_dec,
            "odenen_dec": odenen_dec,
            "kalan_dec": kalan_dec,
            "tutar": float(tutar_dec),
            "odenen": float(odenen_dec),
            "kalan": float(kalan_dec),
            "gun_farki": gun_farki,
            "durum": durum,
            "kod": kod,
            "yon": yon,
        })
    return sonuc


def finansal_verileri_yukle() -> dict[str, Any]:
    bugun = datetime.date.today()
    benim_borclarim: list[dict[str, Any]] = []
    benim_alacaklarim: list[dict[str, Any]] = []
    hareket_kayitlari: list[dict[str, Any]] = []
    eslesen_kasa_refleri: set[str] = set()
    cari_adres_haritasi: dict[str, str] = {}

    def adres_bul(mkod_val: str, unvan_val: str) -> str:
        k = str(mkod_val or "").strip().casefold()
        u = str(unvan_val or "").strip().casefold()
        if k and f"kod:{k}" in cari_adres_haritasi:
            return cari_adres_haritasi[f"kod:{k}"]
        if u and f"unvan:{u}" in cari_adres_haritasi:
            return cari_adres_haritasi[f"unvan:{u}"]
        return ""

    with _db_baglan() as baglanti:
        if _tablo_var_mi(baglanti, "Musteriler"):
            m_kol = _kolonlar(baglanti, "Musteriler")
            m_kod = _kolon_ifadesi(m_kol, ["carikod", "mkod", "musterikod"])
            m_unvan = _kolon_ifadesi(m_kol, ["unvan", "ticariunvan", "cariunvan"])
            m_mah = _kolon_ifadesi(m_kol, ["mahalle"])
            m_cad = _kolon_ifadesi(m_kol, ["cadde"])
            m_sok = _kolon_ifadesi(m_kol, ["sokak"])
            m_kapi = _kolon_ifadesi(m_kol, ["kapino", "kapi_no", "bina_no"])
            m_ilce = _kolon_ifadesi(m_kol, ["ilce"])
            m_il = _kolon_ifadesi(m_kol, ["il"])

            m_sorgu = f"""
                SELECT
                    {m_kod} AS MKod,
                    {m_unvan} AS Unvan,
                    {m_mah} AS Mahalle,
                    {m_cad} AS Cadde,
                    {m_sok} AS Sokak,
                    {m_kapi} AS KapiNo,
                    {m_ilce} AS Ilce,
                    {m_il} AS Il
                FROM Musteriler
            """
            for r in baglanti.execute(m_sorgu).fetchall():
                adres = _adres_birlestir(r)
                kod_low = str(r["MKod"] or "").strip().casefold()
                unvan_low = str(r["Unvan"] or "").strip().casefold()
                if adres:
                    if kod_low:
                        cari_adres_haritasi[f"kod:{kod_low}"] = adres
                    if unvan_low:
                        cari_adres_haritasi[f"unvan:{unvan_low}"] = adres

        if _tablo_var_mi(baglanti, "FaturaBaslik"):
            kol = _kolonlar(baglanti, "FaturaBaslik")
            mkod_ifade = _kolon_ifadesi(kol, ["mkod", "carikod", "musterikod"])
            unvan_ifade = _kolon_ifadesi(kol, ["ticariunvan", "cariunvan", "unvan", "firmaadi"])
            fis_ifade = _kolon_ifadesi(kol, ["faturano", "faturafis", "fisno", "belgeno"])
            tarih_ifade = _kolon_ifadesi(kol, ["tarih", "faturatarihi", "islemtarihi"])
            vade_ifade = _kolon_ifadesi(kol, ["vadetarihi", "vade"], tarih_ifade)
            tip_ifade = _kolon_ifadesi(kol, ["faturatipi", "islemturu", "tip"])
            tutar_ifade = _kolon_ifadesi(kol, ["geneltoplam", "toplamtutar", "tutar", "faturatutar"], "0")
            aciklama_ifade = _kolon_ifadesi(kol, ["aciklama", "notlar"])

            sorgu = f"""
                SELECT
                    {mkod_ifade} AS MKod,
                    {unvan_ifade} AS TicariUnvan,
                    {fis_ifade} AS FaturaNo,
                    {tarih_ifade} AS IslemTarihi,
                    {vade_ifade} AS VadeTarihi,
                    {tip_ifade} AS FaturaTipi,
                    {tutar_ifade} AS Tutar,
                    {aciklama_ifade} AS Aciklama
                FROM FaturaBaslik
            """
            for r in baglanti.execute(sorgu).fetchall():
                tutar_dec = to_decimal(r["Tutar"])
                if tutar_dec <= ZERO:
                    continue
                yon = _fatura_yonu(r["FaturaTipi"])
                if not yon:
                    continue

                fatura_no = str(r["FaturaNo"] or "").strip()
                if fatura_no:
                    eslesen_kasa_refleri.add(fatura_no.casefold())

                mkod = str(r["MKod"] or "").strip()
                unvan = str(r["TicariUnvan"] or "").strip()
                adres = adres_bul(mkod, unvan)
                aciklama = str(r["Aciklama"] or "").strip()
                if adres and adres.casefold() not in aciklama.casefold():
                    aciklama = f"{aciklama} | Adres: {adres}".strip(" |")

                islem_turu = str(r["FaturaTipi"] or "").strip() or (
                    "Alış Faturası" if yon == "BORC" else "Satış Faturası"
                )
                kayit = {
                    "mkod": mkod,
                    "unvan": unvan,
                    "adres": adres,
                    "fatura_no": fatura_no,
                    "islem_turu": islem_turu,
                    "islem_tarihi": tarih_objesi(r["IslemTarihi"]),
                    "vade_tarihi": tarih_objesi(r["VadeTarihi"]) or tarih_objesi(r["IslemTarihi"]),
                    "tutar_dec": tutar_dec,
                    "odenen_dec": ZERO,
                    "tutar": float(tutar_dec),
                    "odenen": 0.0,
                    "aciklama": aciklama,
                }
                if yon == "BORC":
                    benim_borclarim.append(kayit)
                else:
                    benim_alacaklarim.append(kayit)

        if _tablo_var_mi(baglanti, "StokGirisOdemesi"):
            kol = _kolonlar(baglanti, "StokGirisOdemesi")
            mkod_ifade = _kolon_ifadesi(kol, ["mkod", "carikod"])
            unvan_ifade = _kolon_ifadesi(kol, ["ticariunvan", "cariunvan", "unvan"])
            fis_ifade = _kolon_ifadesi(kol, ["faturafis", "faturano", "fisno"])
            tur_ifade = _kolon_ifadesi(kol, ["islemturu", "faturatipi"])
            fat_ifade = _kolon_ifadesi(kol, ["faturatutar", "tutar"], "0")
            ode_ifade = _kolon_ifadesi(kol, ["odemetutar"], "0")
            tarih_ifade = _kolon_ifadesi(kol, ["islemtarihi", "tarih"])
            vade_ifade = _kolon_ifadesi(kol, ["vadetarihi", "vade"], tarih_ifade)
            aciklama_ifade = _kolon_ifadesi(kol, ["aciklama"])

            sorgu = f"""
                SELECT
                    {mkod_ifade} AS MKod,
                    {unvan_ifade} AS TicariUnvan,
                    {fis_ifade} AS FaturaFis,
                    {tur_ifade} AS IslemTuru,
                    {fat_ifade} AS FaturaTutar,
                    {ode_ifade} AS OdemeTutar,
                    {tarih_ifade} AS IslemTarihi,
                    {vade_ifade} AS VadeTarihi,
                    {aciklama_ifade} AS Aciklama
                FROM StokGirisOdemesi
            """
            for r in baglanti.execute(sorgu).fetchall():
                fis = str(r["FaturaFis"] or "").strip()
                tur = str(r["IslemTuru"] or "").strip()
                aciklama = str(r["Aciklama"] or "").strip()
                unvan = str(r["TicariUnvan"] or "").strip()
                mkod = str(r["MKod"] or "").strip()
                fat_dec = to_decimal(r["FaturaTutar"])
                ode_dec = to_decimal(r["OdemeTutar"])

                if fis:
                    eslesen_kasa_refleri.add(fis.casefold())

                if ode_dec <= ZERO or fat_dec > ZERO:
                    continue

                hareket_kayitlari.append({
                    "mkod": mkod,
                    "unvan": unvan,
                    "adres": adres_bul(mkod, unvan),
                    "fis_no": fis,
                    "tur": tur,
                    "tarih": tarih_objesi(r["IslemTarihi"]),
                    "vade_tarihi": tarih_objesi(r["VadeTarihi"]) or tarih_objesi(r["IslemTarihi"]),
                    "aciklama": aciklama,
                    "tutar_dec": ode_dec,
                    "kaynak_turu": "ODEME_TABLOSU",
                })

        cari_kayitlari: list[dict[str, str]] = []
        for anahtar_str, adr in cari_adres_haritasi.items():
            if anahtar_str.startswith("kod:"):
                cari_kayitlari.append({"mkod": anahtar_str[4:], "unvan": "", "adres": adr})
            elif anahtar_str.startswith("unvan:"):
                cari_kayitlari.append({"mkod": "", "unvan": anahtar_str[6:], "adres": adr})
        for fat in benim_borclarim + benim_alacaklarim:
            cari_kayitlari.append({"mkod": fat.get("mkod", ""), "unvan": fat.get("unvan", ""), "adres": fat.get("adres", "")})

        if _tablo_var_mi(baglanti, "KasaHareketleri"):
            kol = _kolonlar(baglanti, "KasaHareketleri")
            mkod_ifade = _kolon_ifadesi(kol, ["mkod", "carikod", "musterikod"])
            unvan_ifade = _kolon_ifadesi(kol, ["ticariunvan", "cariunvan", "unvan"])
            fis_ifade = _kolon_ifadesi(kol, ["fisno", "referansno", "belgeno", "faturafis"])
            tip_ifade = _kolon_ifadesi(kol, ["harekettipi", "islemturu", "tip"])
            kaynak_ifade = _kolon_ifadesi(kol, ["kaynak"])
            tarih_ifade = _kolon_ifadesi(kol, ["tarih", "islemtarihi"])
            vade_ifade = _kolon_ifadesi(kol, ["vadetarihi", "vade"], tarih_ifade)
            tutar_ifade = _kolon_ifadesi(kol, ["tutar"], "0")
            aciklama_ifade = _kolon_ifadesi(kol, ["aciklama", "notlar"])

            sorgu = f"""
                SELECT
                    {mkod_ifade} AS MKod,
                    {unvan_ifade} AS TicariUnvan,
                    {fis_ifade} AS FisNo,
                    {tip_ifade} AS HareketTipi,
                    {kaynak_ifade} AS Kaynak,
                    {tarih_ifade} AS Tarih,
                    {vade_ifade} AS VadeTarihi,
                    {tutar_ifade} AS Tutar,
                    {aciklama_ifade} AS Aciklama
                FROM KasaHareketleri
            """
            for r in baglanti.execute(sorgu).fetchall():
                fis = str(r["FisNo"] or "").strip()
                aciklama = str(r["Aciklama"] or "").strip()
                kaynak = str(r["Kaynak"] or "").strip()
                mkod = str(r["MKod"] or "").strip()
                unvan = str(r["TicariUnvan"] or "").strip()
                tutar_dec = to_decimal(r["Tutar"])
                if tutar_dec <= ZERO:
                    continue

                if fis and fis.casefold() in eslesen_kasa_refleri:
                    continue

                if not mkod and not unvan:
                    bulunan = _metinden_firma_bul(aciklama or kaynak, cari_kayitlari)
                    mkod = bulunan["mkod"]
                    unvan = bulunan["unvan"]

                if not mkod and not unvan:
                    continue

                hareket_kayitlari.append({
                    "mkod": mkod,
                    "unvan": unvan,
                    "adres": adres_bul(mkod, unvan),
                    "fis_no": fis,
                    "tur": str(r["HareketTipi"] or "").strip(),
                    "tarih": tarih_objesi(r["Tarih"]),
                    "vade_tarihi": tarih_objesi(r["VadeTarihi"]) or tarih_objesi(r["Tarih"]),
                    "aciklama": f"{aciklama} {kaynak}".strip(),
                    "tutar_dec": tutar_dec,
                    "kaynak_turu": "KASA_TABLOSU",
                })

    _tum_cari_bakiyeden_netlestir(benim_borclarim, benim_alacaklarim, hareket_kayitlari, cari_adres_haritasi)

    borclar_listesi = _fatura_durumlarini_hazirla(benim_borclarim, bugun, "Borç", cari_adres_haritasi)
    alacaklar_listesi = _fatura_durumlarini_hazirla(benim_alacaklarim, bugun, "Alacak", cari_adres_haritasi)

    benim_borcum = sum((x["kalan_dec"] for x in borclar_listesi if x["kalan_dec"] > ZERO), ZERO)
    benim_alacagim = sum((x["kalan_dec"] for x in alacaklar_listesi if x["kalan_dec"] > ZERO), ZERO)
    gecikmis_borc = sum((x["kalan_dec"] for x in borclar_listesi if x["kod"] == "gecikmis"), ZERO)
    yedi_gun_odeme = sum(
        (x["kalan_dec"] for x in borclar_listesi if x["kalan_dec"] > ZERO and 0 <= x["gun_farki"] <= 7),
        ZERO,
    )
    yedi_gun_tahsilat = sum(
        (x["kalan_dec"] for x in alacaklar_listesi if x["kalan_dec"] > ZERO and 0 <= x["gun_farki"] <= 7),
        ZERO,
    )
    net_fark = benim_alacagim - benim_borcum

    takvim_listesi: list[dict[str, Any]] = []
    for b in borclar_listesi:
        if b["kalan_dec"] > ZERO:
            takvim_listesi.append({
                "vade": b["vade_tarihi"],
                "gun_farki": b["gun_farki"],
                "yon": "Ödeme (Çıkış)",
                "unvan": b["unvan"],
                "adres": b.get("adres", ""),
                "fis_no": b["fatura_no"],
                "tutar_dec": b["kalan_dec"],
                "tutar": float(b["kalan_dec"]),
                "durum": b["durum"],
                "kod": b["kod"],
            })
    for a in alacaklar_listesi:
        if a["kalan_dec"] > ZERO:
            takvim_listesi.append({
                "vade": a["vade_tarihi"],
                "gun_farki": a["gun_farki"],
                "yon": "Tahsilat (Giriş)",
                "unvan": a["unvan"],
                "adres": a.get("adres", ""),
                "fis_no": a["fatura_no"],
                "tutar_dec": a["kalan_dec"],
                "tutar": float(a["kalan_dec"]),
                "durum": a["durum"],
                "kod": a["kod"],
            })
    takvim_listesi.sort(key=lambda x: (x["vade"] or datetime.date.max, str(x.get("fis_no") or "").casefold()))

    ay_sonu = (bugun.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)

    def topla(liste: list[dict[str, Any]], baslangic: datetime.date, bitis: datetime.date, gecmis_dahil: bool = False) -> Decimal:
        toplam = ZERO
        for item in liste:
            if item["kalan_dec"] <= ZERO or not item["vade_tarihi"]:
                continue
            v = item["vade_tarihi"]
            if gecmis_dahil and v < baslangic:
                toplam += item["kalan_dec"]
            elif baslangic <= v <= bitis:
                toplam += item["kalan_dec"]
        return toplam.quantize(CENT, rounding=ROUND_HALF_UP)

    h_cikis = topla(borclar_listesi, bugun, bugun + datetime.timedelta(days=7), gecmis_dahil=True)
    h_giris = topla(alacaklar_listesi, bugun, bugun + datetime.timedelta(days=7), gecmis_dahil=True)
    ay_cikis = topla(borclar_listesi, bugun, ay_sonu, gecmis_dahil=True)
    haftalik_fark = h_giris - h_cikis

    donemler = [
        ("Vadesi Geçmiş Bekleyenler", topla(alacaklar_listesi, datetime.date.min, bugun - datetime.timedelta(days=1)), topla(borclar_listesi, datetime.date.min, bugun - datetime.timedelta(days=1))),
        ("Bugün", topla(alacaklar_listesi, bugun, bugun), topla(borclar_listesi, bugun, bugun)),
        ("Önümüzdeki 7 Gün (Bu Hafta)", topla(alacaklar_listesi, bugun, bugun + datetime.timedelta(days=7)), topla(borclar_listesi, bugun, bugun + datetime.timedelta(days=7))),
        ("Bu Ay Sonuna Kadar", topla(alacaklar_listesi, bugun, ay_sonu), topla(borclar_listesi, bugun, ay_sonu)),
        ("Önümüzdeki 30 Gün", topla(alacaklar_listesi, bugun, bugun + datetime.timedelta(days=30)), topla(borclar_listesi, bugun, bugun + datetime.timedelta(days=30))),
    ]

    nakit_akis_listesi: list[dict[str, Any]] = []
    for ad, giris, cikis in donemler:
        fark = (giris - cikis).quantize(CENT, rounding=ROUND_HALF_UP)
        nakit_akis_listesi.append({
            "donem": ad,
            "giris_dec": giris,
            "cikis_dec": cikis,
            "fark_dec": fark,
            "giris": float(giris),
            "cikis": float(cikis),
            "fark": float(fark),
            "durum": "✅ Karşılıyor" if fark >= ZERO else "🔴 Açık Var",
        })

    return {
        "borclar": borclar_listesi,
        "alacaklar": alacaklar_listesi,
        "takvim": takvim_listesi,
        "nakit_akis": nakit_akis_listesi,
        "cari_adres_haritasi": cari_adres_haritasi,
        "kpi": {
            "toplam_borc": benim_borcum,
            "toplam_alacak": benim_alacagim,
            "gecikmis_borc": gecikmis_borc,
            "yedi_gun_odeme": yedi_gun_odeme,
            "yedi_gun_tahsilat": yedi_gun_tahsilat,
            "net_fark": net_fark,
            "h_cikis": h_cikis,
            "h_giris": h_giris,
            "ay_cikis": ay_cikis,
            "haftalik_fark": haftalik_fark,
        },
    }


def _kayit_filtreye_uygun_mu(
    kayit: dict[str, Any],
    arama_metni: str,
    vade_secimi: str,
    cari_adres_haritasi: dict[str, str],
) -> bool:
    if arama_metni:
        adres = kayit.get("adres") or ""
        if not adres:
            k = str(kayit.get("mkod") or "").strip().casefold()
            u = str(kayit.get("unvan") or "").strip().casefold()
            adres = cari_adres_haritasi.get(f"kod:{k}") or cari_adres_haritasi.get(f"unvan:{u}") or ""
        metin = f"{kayit.get('unvan', '')} {kayit.get('fatura_no', '')} {kayit.get('fis_no', '')} {kayit.get('islem_turu', '')} {adres}".casefold()
        if arama_metni not in metin:
            return False

    kod = kayit.get("kod", "")
    kalan_dec = to_decimal(kayit.get("kalan_dec", kayit.get("kalan", kayit.get("tutar", ZERO))))

    if vade_secimi == "Vadesi Geçenler":
        return kod == "gecikmis"
    if vade_secimi == "7 Gün İçinde Vadesi Gelenler":
        return kod == "yaklasan_7"
    if vade_secimi == "30 Gün İçinde Vadesi Gelenler":
        return kod in ("yaklasan_7", "yaklasan_30")
    if vade_secimi == "Kapanmış / Ödenmiş":
        return kalan_dec <= TOLERANCE
    return True


def finansal_excel_olustur(veri: dict[str, Any]) -> bytes:
    if not OPENPYXL_MEVCUT:
        raise RuntimeError("Excel raporu için 'openpyxl' kütüphanesi gereklidir.")

    wb = openpyxl.Workbook()
    baslik_dolgu = PatternFill(start_color="4A587F", end_color="4A587F", fill_type="solid")
    baslik_font = Font(color="FFFFFF", bold=True)
    ince_kenar = Border(
        left=Side(style="thin", color="CCCCCC"),
        right=Side(style="thin", color="CCCCCC"),
        top=Side(style="thin", color="CCCCCC"),
        bottom=Side(style="thin", color="CCCCCC"),
    )

    def sayfa_yaz(ws, basliklar: list[str], satirlar: list[list[Any]]) -> None:
        ws.append(basliklar)
        for hucre in ws[1]:
            hucre.fill = baslik_dolgu
            hucre.font = baslik_font
            hucre.alignment = Alignment(horizontal="center", vertical="center")
            hucre.border = ince_kenar

        for s in satirlar:
            ws.append(s)

        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.border = ince_kenar

        for col in ws.columns:
            max_uzunluk = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max_uzunluk + 4, 42)

    ws_borc = wb.active
    ws_borc.title = "Borclarim"
    sayfa_yaz(
        ws_borc,
        ["Tedarikçi Firma", "Fatura No", "Fatura Tarihi", "Vade Tarihi", "Fatura Tutarı", "Ödenen Tutar", "Kalan Borç", "Durum"],
        [
            [
                x["unvan"], x["fatura_no"], tarih_str_tr(x["islem_tarihi"]),
                tarih_str_tr(x["vade_tarihi"]), x["tutar"], x["odenen"], x["kalan"], x["durum"]
            ]
            for x in veri["borclar"]
        ],
    )

    ws_alacak = wb.create_sheet("Alacaklarim")
    sayfa_yaz(
        ws_alacak,
        ["Müşteri Firma", "Fatura No", "Fatura Tarihi", "Vade Tarihi", "Fatura Tutarı", "Tahsil Edilen", "Kalan Alacak", "Durum"],
        [
            [
                x["unvan"], x["fatura_no"], tarih_str_tr(x["islem_tarihi"]),
                tarih_str_tr(x["vade_tarihi"]), x["tutar"], x["odenen"], x["kalan"], x["durum"]
            ]
            for x in veri["alacaklar"]
        ],
    )

    ws_takvim = wb.create_sheet("Odeme_Takvimi")
    sayfa_yaz(
        ws_takvim,
        ["Vade Tarihi", "İşlem Yönü", "Firma Ünvanı", "Fatura/Fiş No", "Kalan Tutar", "Durum"],
        [
            [
                tarih_str_tr(x["vade"]), x["yon"], x["unvan"], x["fis_no"], x["tutar"], x["durum"]
            ]
            for x in veri["takvim"]
        ],
    )

    ws_nakit = wb.create_sheet("Nakit_Akisi")
    sayfa_yaz(
        ws_nakit,
        ["Dönem", "Beklenen Tahsilat", "Beklenen Ödeme", "Net Fark", "Durum"],
        [[x["donem"], x["giris"], x["cikis"], x["fark"], x["durum"]] for x in veri["nakit_akis"]],
    )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def finansal_pdf_olustur(veri: dict[str, Any]) -> bytes:
    if not REPORTLAB_MEVCUT:
        raise RuntimeError("PDF raporu için 'reportlab' kütüphanesi gereklidir.")

    font_adi = "Helvetica"
    for yol in (
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.exists(yol):
            try:
                pdfmetrics.registerFont(TTFont("ArialTR", yol))
                font_adi = "ArialTR"
                break
            except Exception:
                pass

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        rightMargin=24,
        leftMargin=24,
        topMargin=24,
        bottomMargin=24,
    )
    stiller = getSampleStyleSheet()
    baslik_stil = ParagraphStyle("BaslikTR", parent=stiller["Heading1"], fontName=font_adi, fontSize=15, textColor=colors.HexColor("#2c354d"))
    alt_stil = ParagraphStyle("AltTR", parent=stiller["Heading2"], fontName=font_adi, fontSize=11, textColor=colors.HexColor("#4a587f"))

    kpi = veri["kpi"]
    elemanlar: list[Any] = [
        Paragraph(f"Finansal Durum ve Vade Takibi Raporu ({datetime.date.today().strftime('%d.%m.%Y')})", baslik_stil),
        Spacer(1, 10),
    ]

    ozet_veri = [
        ["Toplam Borcum", "Toplam Alacağım", "Vadesi Geçmiş Borç", "7 Gün İçinde Ödenecek", "7 Gün İçinde Tahsilat"],
        [
            f"{format_tr(kpi['toplam_borc'])} ₺",
            f"{format_tr(kpi['toplam_alacak'])} ₺",
            f"{format_tr(kpi['gecikmis_borc'])} ₺",
            f"{format_tr(kpi['yedi_gun_odeme'])} ₺",
            f"{format_tr(kpi['yedi_gun_tahsilat'])} ₺",
        ],
    ]
    ozet_tablo = Table(ozet_veri, colWidths=[150, 150, 155, 160, 160])
    ozet_tablo.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4a587f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), font_adi),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elemanlar.extend([ozet_tablo, Spacer(1, 14), Paragraph("Ödeme ve Tahsilat Takvimi", alt_stil), Spacer(1, 6)])

    takvim_veri = [["Vade Tarihi", "İşlem Yönü", "Firma Ünvanı", "Fatura/Fiş No", "Kalan Tutar", "Durum"]]
    for x in veri["takvim"][:60]:
        takvim_veri.append([
            tarih_str_tr(x["vade"]),
            x["yon"],
            str(x["unvan"] or "")[:36],
            x["fis_no"],
            f"{format_tr(x['tutar_dec'])} ₺",
            x["durum"],
        ])

    takvim_tablo = Table(takvim_veri, colWidths=[85, 115, 240, 110, 110, 115])
    takvim_tablo.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#36415e")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), font_adi),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("ALIGN", (4, 1), (4, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6fa")]),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    elemanlar.append(takvim_tablo)

    doc.build(elemanlar)
    return buf.getvalue()


def finansal_durum_bileseni():
    st.subheader("Finansal Durum ve Vade Takibi")

    if st.button("🔄 Verileri Yenile", width="stretch", key="fd_yenile_btn"):
        st.rerun()

    try:
        veri = finansal_verileri_yukle()
    except Exception as exc:
        st.error(f"Finansal veriler okunamadı:\n{exc}")
        return

    kpi = veri["kpi"]
    adres_haritasi = veri["cari_adres_haritasi"]

    k1, k2, k3 = st.columns(3)
    k1.metric("Toplam Borcum", f"{format_tr(kpi['toplam_borc'])} ₺")
    k2.metric("Toplam Alacağım", f"{format_tr(kpi['toplam_alacak'])} ₺")
    k3.metric("Vadesi Geçmiş Borç", f"{format_tr(kpi['gecikmis_borc'])} ₺")

    k4, k5 = st.columns(2)
    k4.metric("7 Gün İçinde Ödenecek", f"{format_tr(kpi['yedi_gun_odeme'])} ₺")
    k5.metric("7 Gün İçinde Tahsilat", f"{format_tr(kpi['yedi_gun_tahsilat'])} ₺")

    net_fark = kpi["net_fark"]
    if net_fark >= ZERO:
        st.success(f"**Net Finansal Pozisyon:** +{format_tr(net_fark)} ₺ (Alacak Fazlası)")
    else:
        st.error(f"**Net Finansal Pozisyon:** -{format_tr(abs(net_fark))} ₺ (Borç Fazlası)")

    f1, f2 = st.columns([2, 1])
    with f1:
        arama_metni = st.text_input(
            "Firma / Fatura / Açıklama Ara",
            placeholder="Firma ünvanı, fatura/fiş no, işlem türü veya adres...",
            key="fd_arama",
        ).strip().casefold()
    with f2:
        vade_secimi = st.selectbox(
            "Vade Filtresi",
            options=[
                "Tümü",
                "Vadesi Geçenler",
                "7 Gün İçinde Vadesi Gelenler",
                "30 Gün İçinde Vadesi Gelenler",
                "Kapanmış / Ödenmiş",
            ],
            key="fd_vade_filtre",
        )

    filtreli_borclar = [
        x for x in veri["borclar"]
        if _kayit_filtreye_uygun_mu(x, arama_metni, vade_secimi, adres_haritasi)
    ]
    filtreli_alacaklar = [
        x for x in veri["alacaklar"]
        if _kayit_filtreye_uygun_mu(x, arama_metni, vade_secimi, adres_haritasi)
    ]

    tab_borc, tab_alacak, tab_takvim, tab_nakit = st.tabs([
        f"📤 Borçlarım ({len(filtreli_borclar)})",
        f"📥 Alacaklarım ({len(filtreli_alacaklar)})",
        "📅 Ödeme / Tahsilat Takvimi",
        "💧 Nakit Akışı",
    ])

    with tab_borc:
        if filtreli_borclar:
            borc_satirlari = [
                {
                    "Tedarikçi Firma": r["unvan"],
                    "Fatura No": r["fatura_no"],
                    "İşlem Türü": r["islem_turu"],
                    "Fatura Tarihi": tarih_str_tr(r["islem_tarihi"]),
                    "Vade Tarihi": tarih_str_tr(r["vade_tarihi"]),
                    "Fatura Tutarı": f"{format_tr(r['tutar_dec'])} ₺",
                    "Ödenen Tutar": f"{format_tr(r['odenen_dec'])} ₺",
                    "Kalan Borç": f"{format_tr(r['kalan_dec'])} ₺",
                    "Durum": r["durum"],
                    "Açıklama": r["aciklama"],
                }
                for r in filtreli_borclar
            ]
            _finans_tablo_html_render(
                borc_satirlari,
                (
                    "Tedarikçi Firma", "Fatura No", "İşlem Türü",
                    "Fatura Tarihi", "Vade Tarihi", "Fatura Tutarı",
                    "Ödenen Tutar", "Kalan Borç", "Durum", "Açıklama",
                ),
                {"Fatura Tutarı", "Ödenen Tutar", "Kalan Borç"},
            )
        else:
            st.info("Filtreye uygun borç kaydı bulunamadı.")

    with tab_alacak:
        if filtreli_alacaklar:
            alacak_satirlari = [
                {
                    "Müşteri Firma": r["unvan"],
                    "Fatura No": r["fatura_no"],
                    "İşlem Türü": r["islem_turu"],
                    "Fatura Tarihi": tarih_str_tr(r["islem_tarihi"]),
                    "Vade Tarihi": tarih_str_tr(r["vade_tarihi"]),
                    "Fatura Tutarı": f"{format_tr(r['tutar_dec'])} ₺",
                    "Tahsil Edilen": f"{format_tr(r['odenen_dec'])} ₺",
                    "Kalan Alacak": f"{format_tr(r['kalan_dec'])} ₺",
                    "Durum": r["durum"],
                    "Açıklama": r["aciklama"],
                }
                for r in filtreli_alacaklar
            ]
            _finans_tablo_html_render(
                alacak_satirlari,
                (
                    "Müşteri Firma", "Fatura No", "İşlem Türü",
                    "Fatura Tarihi", "Vade Tarihi", "Fatura Tutarı",
                    "Tahsil Edilen", "Kalan Alacak", "Durum", "Açıklama",
                ),
                {"Fatura Tutarı", "Tahsil Edilen", "Kalan Alacak"},
            )
        else:
            st.info("Filtreye uygun alacak kaydı bulunamadı.")

    with tab_takvim:
        tur_filtre = st.selectbox(
            "Takvim Türü",
            options=["Tümü", "Sadece Ödemeler", "Sadece Tahsilatlar"],
            key="fd_takvim_tur",
        )
        takvim_satirlari = []
        for r in veri["takvim"]:
            if tur_filtre == "Sadece Ödemeler" and "Ödeme" not in r["yon"]:
                continue
            if tur_filtre == "Sadece Tahsilatlar" and "Tahsilat" not in r["yon"]:
                continue
            if not _kayit_filtreye_uygun_mu(r, arama_metni, vade_secimi, adres_haritasi):
                continue

            gun_metin = (
                f"{abs(r['gun_farki'])} gün geçti"
                if r["gun_farki"] < 0
                else ("Bugün" if r["gun_farki"] == 0 else f"{r['gun_farki']} gün")
            )
            satir_dict: dict[str, Any] = {
                "Vade Tarihi": tarih_str_tr(r["vade"]),
                "Kalan Gün": gun_metin,
            }
            if tur_filtre != "Sadece Ödemeler":
                satir_dict["İşlem Yönü"] = r["yon"]
            satir_dict.update({
                "Firma Ünvanı": r["unvan"],
                "Fatura/Fiş No": r["fis_no"],
                "Kalan Tutar": f"{format_tr(r['tutar_dec'])} ₺",
                "Durum": r["durum"],
            })
            takvim_satirlari.append(satir_dict)

        if takvim_satirlari:
            takvim_kolonlari = (
                tuple(
                    k for k in (
                        "Vade Tarihi",
                        "Kalan Gün",
                        "İşlem Yönü",
                        "Firma Ünvanı",
                        "Fatura/Fiş No",
                        "Kalan Tutar",
                        "Durum",
                    )
                    if k in takvim_satirlari[0]
                )
            )
            _finans_tablo_html_render(
                takvim_satirlari,
                takvim_kolonlari,
                {"Kalan Tutar"},
            )
        else:
            st.info("Filtreye uygun vade takvimi kaydı bulunamadı.")

    with tab_nakit:
        n1, n2, n3, n4 = st.columns(4)
        n1.metric("Bu Hafta Çıkış", f"{format_tr(kpi['h_cikis'])} ₺")
        n2.metric("Bu Hafta Giriş", f"{format_tr(kpi['h_giris'])} ₺")
        n3.metric("Ay Sonuna Kadar Yük", f"{format_tr(kpi['ay_cikis'])} ₺")
        n4.metric(
            "Haftalık Karşılama Farkı",
            f"{'+' if kpi['haftalik_fark'] >= ZERO else ''}{format_tr(kpi['haftalik_fark'])} ₺",
        )
        if kpi["haftalik_fark"] >= ZERO:
            st.caption("✅ Tahsilatlar bu haftaki ödemeleri karşılıyor.")
        else:
            st.caption("⚠️ Bu hafta ek nakit/kasa desteği gerekiyor.")

        nakit_satirlari = [
            {
                "Dönem": r["donem"],
                "Beklenen Tahsilat": f"{format_tr(r['giris_dec'])} ₺",
                "Beklenen Ödeme": f"{format_tr(r['cikis_dec'])} ₺",
                "Net Fark": f"{'+' if r['fark_dec'] >= ZERO else ''}{format_tr(r['fark_dec'])} ₺",
                "Durum": r["durum"],
            }
            for r in veri["nakit_akis"]
        ]
        _finans_tablo_html_render(
            nakit_satirlari,
            ("Dönem", "Beklenen Tahsilat", "Beklenen Ödeme", "Net Fark", "Durum"),
            {"Beklenen Tahsilat", "Beklenen Ödeme", "Net Fark"},
        )

    st.divider()
    ex1, ex2 = st.columns(2)
    with ex1:
        if OPENPYXL_MEVCUT:
            try:
                excel_bytes = finansal_excel_olustur(veri)
                st.download_button(
                    "📊 Excel Raporu İndir (.xlsx)",
                    data=excel_bytes,
                    file_name=f"Finansal_Durum_Vade_Raporu_{datetime.date.today().strftime('%d_%m_%Y')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                    key="fd_excel_btn",
                )
            except Exception as exc:
                st.error(f"Excel hatası: {exc}")
        else:
            st.caption("Excel çıktısı için `openpyxl` gereklidir.")

    with ex2:
        if REPORTLAB_MEVCUT:
            try:
                pdf_bytes = finansal_pdf_olustur(veri)
                st.download_button(
                    "📄 PDF Raporu İndir (.pdf)",
                    data=pdf_bytes,
                    file_name=f"Finansal_Durum_Vade_Raporu_{datetime.date.today().strftime('%d_%m_%Y')}.pdf",
                    mime="application/pdf",
                    width="stretch",
                    key="fd_pdf_btn",
                )
            except Exception as exc:
                st.error(f"PDF hatası: {exc}")
        else:
            st.caption("PDF çıktısı için `reportlab` gereklidir.")


def main():
    st.set_page_config(
        page_title="Finansal Durum ve Vade Takibi",
        page_icon="💹",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    finansal_durum_bileseni()


if __name__ == "__main__":
    main()