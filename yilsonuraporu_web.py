# -*- coding: utf-8 -*-
"""Yıl Sonu Aylık Özet Raporu — Streamlit / Mobil Uyumlu Modül."""
from __future__ import annotations

import csv
import datetime
import html
import importlib.util
import io
import os
import sqlite3
import sys
from decimal import Decimal
from typing import Any

import streamlit as st

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def _modul_yukle(mod_adi: str):
    dosya = os.path.join(BASE_DIR, f"{mod_adi}.py")
    if not os.path.isfile(dosya):
        return None
    try:
        spec = importlib.util.spec_from_file_location(f"ysr_{mod_adi}", dosya)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


_KAYNAK_MOD = (
    _modul_yukle("aysonunetraporum_web")
    or _modul_yukle("AysonuNetRaporum_5")
    or _modul_yukle("AysonuNetRaporum")
)

if _KAYNAK_MOD is None:
    raise ImportError(
        "Ay sonu rapor motoru bulunamadı (aysonunetraporum_web.py, "
        "AysonuNetRaporum_5.py veya AysonuNetRaporum.py)."
    )

D = _KAYNAK_MOD.D
ZERO = _KAYNAK_MOD.ZERO
db_connect = _KAYNAK_MOD.db_connect
para_formatla = _KAYNAK_MOD.para_formatla
tur_siniflandir = _KAYNAK_MOD.tur_siniflandir
_fatura_hareketlerini_hesapla = _KAYNAK_MOD._fatura_hareketlerini_hesapla

AYLAR = (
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
)

KOLONLAR = (
    "Ay",
    "Toplam Alış",
    "Toplam Satış",
    "Satılan Malın Maliyeti",
    "Brüt Kâr / Zarar",
    "İşletme Gideri",
    "Net Kâr / Zarar",
    "Durum",
)

SAYISAL_KOLONLAR = {
    "Toplam Alış",
    "Toplam Satış",
    "Satılan Malın Maliyeti",
    "Brüt Kâr / Zarar",
    "İşletme Gideri",
    "Net Kâr / Zarar",
}


def _ay_araligi(yil: int, ay: int) -> tuple[str, str]:
    start = f"{yil:04d}-{ay:02d}-01"
    if ay == 12:
        end = f"{yil:04d}-12-31"
    else:
        next_month = datetime.date(yil + (ay == 12), (ay % 12) + 1, 1)
        end = (next_month - datetime.timedelta(days=1)).isoformat()
    return start, end


def _aylik_hesapla(conn, yil: int, ay: int) -> dict[str, Any]:
    start, end = _ay_araligi(yil, ay)
    invoices, cogs, missing_qty, missing_stocks = _fatura_hareketlerini_hesapla(
        conn, end, start
    )

    purchases = ZERO
    sales = ZERO
    for invoice in invoices:
        kind = tur_siniflandir(invoice.get("Tur"))
        if kind in ("alis", "alis_iade"):
            purchases += D(invoice.get("KdvHaric", ZERO))
        elif kind in ("satis", "satis_iade"):
            sales += D(invoice.get("KdvHaric", ZERO))

    expense_row = conn.execute(
        """SELECT COALESCE(SUM(Tutar), 0)
           FROM Giderler
           WHERE DATE(Tarih) BETWEEN DATE(?) AND DATE(?)""",
        (start, end),
    ).fetchone()
    expenses = D(expense_row[0] if expense_row else ZERO)
    gross = sales - cogs
    net = gross - expenses

    return {
        "ay": AYLAR[ay - 1],
        "alis": purchases,
        "satis": sales,
        "maliyet": cogs,
        "brut": gross,
        "gider": expenses,
        "net": None if missing_qty > ZERO else net,
        "eksik_miktar": missing_qty,
        "eksik_stoklar": sorted(missing_stocks),
    }


def _d_to_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, Decimal):
        return round(float(val), 2)
    return round(float(D(val)), 2)


def yil_sonu_raporu_hesapla(yil: int) -> dict[str, Any]:
    bugun = datetime.date.today()
    results: list[dict[str, Any]] = []

    with db_connect() as conn:
        for month in range(1, 13):
            results.append(_aylik_hesapla(conn, int(yil), month))

    totals = {key: ZERO for key in ("alis", "satis", "maliyet", "brut", "gider")}
    any_unresolved = False
    satirlar: list[dict[str, Any]] = []

    for row_index, result in enumerate(results):
        unresolved = result["net"] is None
        any_unresolved = any_unresolved or unresolved
        for key in totals:
            totals[key] += result[key]

        ayin_sonu_mu = (yil < bugun.year) or (
            yil == bugun.year and (row_index + 1) < bugun.month
        )

        if unresolved:
            durum_metni = "Eksik stok maliyeti"
        elif ayin_sonu_mu:
            durum_metni = "Tamamlandı"
        else:
            durum_metni = "Devam Ediyor"

        satirlar.append({
            "Ay": result["ay"],
            "Toplam Alış": _d_to_float(result["alis"]),
            "Toplam Satış": _d_to_float(result["satis"]),
            "Satılan Malın Maliyeti": _d_to_float(result["maliyet"]),
            "Brüt Kâr / Zarar": _d_to_float(result["brut"]),
            "İşletme Gideri": _d_to_float(result["gider"]),
            "Net Kâr / Zarar": None if unresolved else _d_to_float(result["net"]),
            "Durum": durum_metni,
        })

    satirlar.append({
        "Ay": "",
        "Toplam Alış": None,
        "Toplam Satış": None,
        "Satılan Malın Maliyeti": None,
        "Brüt Kâr / Zarar": None,
        "İşletme Gideri": None,
        "Net Kâr / Zarar": None,
        "Durum": "",
    })

    year_net = totals["brut"] - totals["gider"]
    yil_bitti_mi = yil < bugun.year
    yil_durum = (
        "Yıl tamamlandı"
        if yil_bitti_mi
        else ("Devam ediyor" if yil == bugun.year else "Gelecek yıl")
    )
    if any_unresolved:
        yil_durum = "Eksik maliyet var"

    satirlar.append({
        "Ay": f"{yil} TOPLAM",
        "Toplam Alış": _d_to_float(totals["alis"]),
        "Toplam Satış": _d_to_float(totals["satis"]),
        "Satılan Malın Maliyeti": _d_to_float(totals["maliyet"]),
        "Brüt Kâr / Zarar": _d_to_float(totals["brut"]),
        "İşletme Gideri": _d_to_float(totals["gider"]),
        "Net Kâr / Zarar": None if any_unresolved else _d_to_float(year_net),
        "Durum": yil_durum,
    })

    return {
        "yil": int(yil),
        "results": results,
        "satirlar": satirlar,
        "totals": totals,
        "year_net": year_net,
        "any_unresolved": any_unresolved,
    }


def yil_sonu_csv_olustur(rapor: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(KOLONLAR)

    for s in rapor["satirlar"]:
        row_out = []
        for col in KOLONLAR:
            val = s.get(col)
            if col in SAYISAL_KOLONLAR:
                if s.get("Ay") == "":
                    row_out.append("")
                elif val is None:
                    row_out.append("HESAPLANAMADI")
                else:
                    row_out.append(para_formatla(D(str(val))))
            else:
                row_out.append("" if val is None else str(val))
        writer.writerow(row_out)

    return buf.getvalue().encode("utf-8-sig")


def _tablo_html_olustur(satirlar: list[dict[str, Any]]) -> str:
    th_cells = []
    for col in KOLONLAR:
        align = "right" if col in SAYISAL_KOLONLAR else "left"
        th_cells.append(f'<th style="text-align:{align};">{html.escape(col)}</th>')

    tr_list = []
    for satir in satirlar:
        ay_metni = str(satir.get("Ay") or "")
        bos_satir = ay_metni == "" and all(
            satir.get(c) is None for c in SAYISAL_KOLONLAR
        )
        toplam_satir = ay_metni.endswith("TOPLAM")

        if bos_satir:
            tr_list.append('<tr class="ysr-bos"><td colspan="8">&nbsp;</td></tr>')
            continue

        tr_cls = ' class="ysr-toplam"' if toplam_satir else ""
        td_cells = []
        for col in KOLONLAR:
            val = satir.get(col)
            if col in SAYISAL_KOLONLAR:
                if val is None:
                    metin = "HESAPLANAMADI"
                else:
                    metin = para_formatla(D(str(val)))
                td_cells.append(f'<td class="ysr-sayi">{html.escape(metin)}</td>')
            else:
                metin = "" if val is None else str(val)
                td_cells.append(f'<td class="ysr-metin">{html.escape(metin)}</td>')

        tr_list.append(f"<tr{tr_cls}>{''.join(td_cells)}</tr>")

    return f"""
    <style>
    .ysr-tablo-sarici {{
        width: 100%;
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
    }}
    table.ysr-tablo {{
        width: 100%;
        border-collapse: collapse;
        font-variant-numeric: tabular-nums;
        font-size: 0.9rem;
    }}
    table.ysr-tablo th,
    table.ysr-tablo td {{
        padding: 7px 10px;
        border-bottom: 1px solid rgba(128, 128, 128, 0.25);
        white-space: nowrap;
    }}
    table.ysr-tablo th {{
        font-weight: 700;
        background-color: rgba(105, 105, 105, 0.22);
    }}
    table.ysr-tablo td.ysr-sayi {{
        text-align: right !important;
    }}
    table.ysr-tablo td.ysr-metin {{
        text-align: left !important;
    }}
    table.ysr-tablo tr.ysr-bos td {{
        border-bottom: none;
        padding: 4px 10px;
    }}
    table.ysr-tablo tr.ysr-toplam td {{
        font-weight: 700;
        background-color: rgba(105, 105, 105, 0.22);
        border-top: 2px solid rgba(128, 128, 128, 0.45);
    }}
    </style>
    <div class="ysr-tablo-sarici">
        <table class="ysr-tablo">
            <thead><tr>{''.join(th_cells)}</tr></thead>
            <tbody>{''.join(tr_list)}</tbody>
        </table>
    </div>
    """


def yil_sonu_raporu_bileseni():
    yil = int(st.session_state.get("ysr_yil", datetime.date.today().year))
    try:
        rapor = yil_sonu_raporu_hesapla(yil)
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        st.error(f"Yıl sonu raporu hesaplanırken hata oluştu: {exc}")
        return
    except Exception as exc:
        st.error(f"Beklenmeyen rapor hatası: {exc}")
        return

    st.markdown(_tablo_html_olustur(rapor["satirlar"]), unsafe_allow_html=True)


def main():
    st.set_page_config(
        page_title="Yıl Sonu Raporu",
        page_icon="🗓️",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    yil_sonu_raporu_bileseni()


if __name__ == "__main__":
    main()
