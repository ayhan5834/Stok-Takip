# -*- coding: utf-8 -*-
"""
StokDurumu.py mantığını temel alan Streamlit uyumlu modül.
StokKarti ve FaturaDetay tablolarıyla çalışır.
"""

from __future__ import annotations

import csv
import html
import io
import sqlite3
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "Veritabani.db"

TABLO_KOLONLARI = (
    "Stok Kodu",
    "Stok Adı",
    "Stok Türü",
    "Birim",
    "Mevcut Stok",
)

SAYISAL_KOLONLAR = {
    "Mevcut Stok",
}


def _db_connect() -> sqlite3.Connection:
    if not DB_PATH.is_file():
        raise FileNotFoundError(f"Veritabanı bulunamadı:\n{DB_PATH}")
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {
        row[1]
        for row in conn.execute(f'PRAGMA table_info("{tablo_adi}")').fetchall()
    }


def _mevcut_tablolar(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }


def _stok_durumu_semasi(conn: sqlite3.Connection) -> dict[str, str]:
    tablolar = _mevcut_tablolar(conn)
    sk_cols = _tablo_kolonlari(conn, "StokKarti") if "StokKarti" in tablolar else set()
    fd_cols = _tablo_kolonlari(conn, "FaturaDetay") if "FaturaDetay" in tablolar else set()

    kod_col = "StokKod" if "StokKod" in sk_cols else ("StokKodu" if "StokKodu" in sk_cols else "''")
    ad_col = "StokAd" if "StokAd" in sk_cols else ("StokAdi" if "StokAdi" in sk_cols else "''")
    tur_col = "StokTuru" if "StokTuru" in sk_cols else ""
    stok_col = "MevcutStok" if "MevcutStok" in sk_cols else "0"
    sk_birim_col = "Birim" if "Birim" in sk_cols else ""
    sk_id_col = "Id" if "Id" in sk_cols else ("StokID" if "StokID" in sk_cols else "")

    fd_stok_id = "StokId" if "StokId" in fd_cols else ("StokID" if "StokID" in fd_cols else "")
    fd_stok_kod = "StokKod" if "StokKod" in fd_cols else ("StokKodu" if "StokKodu" in fd_cols else "")
    fd_birim_col = "Birim" if "Birim" in fd_cols else ""
    fd_order_col = "Id" if "Id" in fd_cols else ("DetayID" if "DetayID" in fd_cols else "rowid")

    return {
        "has_sk": "1" if "StokKarti" in tablolar else "0",
        "has_fd": "1" if "FaturaDetay" in tablolar else "0",
        "kod_col": kod_col,
        "ad_col": ad_col,
        "tur_col": tur_col,
        "stok_col": stok_col,
        "sk_birim_col": sk_birim_col,
        "sk_id_col": sk_id_col,
        "fd_stok_id": fd_stok_id,
        "fd_stok_kod": fd_stok_kod,
        "fd_birim_col": fd_birim_col,
        "fd_order_col": fd_order_col,
    }


def _fd_eslesme_kosulu(s: dict[str, str], s_alias: str = "s", fd_alias: str = "fd") -> str:
    if s["fd_stok_id"] and s["sk_id_col"]:
        return f'{fd_alias}."{s["fd_stok_id"]}" = {s_alias}."{s["sk_id_col"]}"'
    if s["fd_stok_kod"] and s["kod_col"] != "''":
        return f'{fd_alias}."{s["fd_stok_kod"]}" = {s_alias}."{s["kod_col"]}"'
    return "0"


def _sorgu_kur(s: dict[str, str]) -> str:
    kod_expr = f's."{s["kod_col"]}"' if s["kod_col"] != "''" else "''"
    ad_expr = f's."{s["ad_col"]}"' if s["ad_col"] != "''" else "''"
    tur_expr = f'COALESCE(s."{s["tur_col"]}", \'\')' if s["tur_col"] else "''"
    stok_expr = f'COALESCE(s."{s["stok_col"]}", 0)' if s["stok_col"] != "0" else "0"
    sk_birim_expr = f's."{s["sk_birim_col"]}"' if s["sk_birim_col"] else "'Adet'"

    if s["has_fd"] == "1":
        eslesme = _fd_eslesme_kosulu(s, "s", "fd")
        if s["fd_birim_col"]:
            birim_expr = (
                f"COALESCE((SELECT fd.\"{s['fd_birim_col']}\" FROM FaturaDetay fd "
                f"WHERE {eslesme} ORDER BY fd.\"{s['fd_order_col']}\" DESC LIMIT 1), "
                f"{sk_birim_expr}, 'Adet')"
            )
        else:
            birim_expr = f"COALESCE({sk_birim_expr}, 'Adet')"
        hareket_kosulu = f"(EXISTS (SELECT 1 FROM FaturaDetay fd WHERE {eslesme}) OR {stok_expr} <> 0)"
    else:
        birim_expr = f"COALESCE({sk_birim_expr}, 'Adet')"
        hareket_kosulu = f"({stok_expr} <> 0)"

    return f"""
        SELECT
            {kod_expr} AS StokKod,
            {ad_expr} AS StokAd,
            {tur_expr} AS StokTuru,
            {birim_expr} AS Birim,
            {stok_expr} AS MevcutStok
        FROM StokKarti s
        WHERE {hareket_kosulu}
        ORDER BY {ad_expr} COLLATE NOCASE, {kod_expr} COLLATE NOCASE
    """


def virgulu_kaldir(num: Any) -> float:
    try:
        if num is None or num == "":
            return 0.0
        if isinstance(num, (int, float)):
            return float(num)
        s = str(num).strip().replace(" ", "")
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif s.count(".") > 1:
            s = s.replace(".", "")
        elif "." in s:
            sol, sag = s.split(".", 1)
            if len(sag) == 3 and len(sol.lstrip("+-")) <= 3:
                s = sol + sag
        return float(s)
    except (ValueError, TypeError):
        return 0.0


def format_tr(sayi: Any) -> str:
    try:
        if sayi is None or sayi == "":
            sayi = 0.0
        f_sayi = float(sayi)
        f = "{:,.2f}".format(f_sayi)
        return f.replace(",", "X").replace(".", ",").replace("X", ".")
    except (ValueError, TypeError):
        return str(sayi)


def stok_durumu_verilerini_yukle(arama: str = "") -> dict[str, Any]:
    with _db_connect() as conn:
        s = _stok_durumu_semasi(conn)
        if s["has_sk"] != "1":
            raise RuntimeError("'StokKarti' tablosu bulunamadı.")

        rows = conn.execute(_sorgu_kur(s)).fetchall()
        metin = str(arama or "").strip().casefold()

        kayitlar: list[dict[str, Any]] = []
        toplam_stok = 0.0

        for r in rows:
            stok_kodu = str(r["StokKod"] or "").strip()
            stok_adi = str(r["StokAd"] or "").strip()
            stok_turu = str(r["StokTuru"] or "").strip()
            birim = str(r["Birim"] or "Adet").strip()
            miktar = virgulu_kaldir(r["MevcutStok"])

            if metin:
                birlesik = f"{stok_kodu} {stok_adi} {stok_turu} {birim}".casefold()
                if metin not in birlesik:
                    continue

            toplam_stok += miktar
            kayitlar.append({
                "stok_kodu": stok_kodu,
                "stok_adi": stok_adi,
                "stok_turu": stok_turu,
                "birim": birim,
                "mevcut_stok": miktar,
            })

        return {
            "kayitlar": kayitlar,
            "toplam_kayit": len(kayitlar),
            "toplam_stok": toplam_stok,
        }


def stok_durumu_csv_olustur(kayitlar: list[dict[str, Any]], toplam_stok: float) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Stok Kodu", "Stok Adı", "Stok Türü", "Birim", "Mevcut Stok"])
    for k in kayitlar:
        writer.writerow([
            k["stok_kodu"],
            k["stok_adi"],
            k["stok_turu"],
            k["birim"],
            format_tr(k["mevcut_stok"]),
        ])
    writer.writerow([])
    writer.writerow(["Toplam Kayıt", len(kayitlar), "", "Toplam Miktar", format_tr(toplam_stok)])
    return buf.getvalue().encode("utf-8-sig")


def _stok_durumu_tablo_html_render(kayitlar: list[dict[str, Any]]) -> None:
    th_cells = []
    for col in TABLO_KOLONLARI:
        align = "right" if col in SAYISAL_KOLONLAR else "left"
        th_cells.append(f'<th style="text-align:{align};">{html.escape(col)}</th>')

    tr_list = []
    for k in kayitlar:
        hucre_degerleri = {
            "Stok Kodu": k["stok_kodu"],
            "Stok Adı": k["stok_adi"],
            "Stok Türü": k["stok_turu"],
            "Birim": k["birim"],
            "Mevcut Stok": format_tr(k["mevcut_stok"]),
        }
        td_cells = []
        for col in TABLO_KOLONLARI:
            metin = str(hucre_degerleri.get(col) or "")
            if col in SAYISAL_KOLONLAR:
                td_cells.append(f'<td class="sd-sayi">{html.escape(metin)}</td>')
            else:
                td_cells.append(f'<td class="sd-metin">{html.escape(metin)}</td>')
        tr_list.append(f"<tr>{''.join(td_cells)}</tr>")

    st.markdown(
        f"""
        <style>
        .sd-tablo-sarici {{
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
            margin-bottom: 0.75rem;
        }}
        table.sd-tablo {{
            width: 100%;
            border-collapse: collapse;
            font-variant-numeric: tabular-nums;
            font-size: 0.9rem;
        }}
        table.sd-tablo th,
        table.sd-tablo td {{
            padding: 7px 10px;
            border-bottom: 1px solid rgba(128, 128, 128, 0.25);
            white-space: nowrap;
        }}
        table.sd-tablo th {{
            font-weight: 700;
            background-color: rgba(105, 105, 105, 0.22);
        }}
        table.sd-tablo td.sd-sayi {{
            text-align: right !important;
        }}
        table.sd-tablo td.sd-metin {{
            text-align: left !important;
        }}
        </style>
        <div class="sd-tablo-sarici">
            <table class="sd-tablo">
                <thead><tr>{''.join(th_cells)}</tr></thead>
                <tbody>{''.join(tr_list)}</tbody>
            </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


def stok_durumu_bileseni():
    st.subheader("📦 Stok Durumu")

    col_ara, col_btn = st.columns([3, 1])
    with col_ara:
        arama_metni = st.text_input(
            "Stok Ara",
            placeholder="Stok adı, kodu, türü veya birimine göre ara...",
            key="sd_arama_input",
        )
    with col_btn:
        st.write("")
        if st.button("🔄 Yenile", width="stretch", key="sd_yenile_btn"):
            st.rerun()

    try:
        veri = stok_durumu_verilerini_yukle(arama_metni)
    except Exception as exc:
        st.error(f"Stok durumu yüklenemedi:\n{exc}")
        return

    kayitlar = veri["kayitlar"]

    turler = sorted({k["stok_turu"] for k in kayitlar if k["stok_turu"]})
    if turler:
        secili_tur = st.selectbox(
            "Stok Türü Filtresi",
            options=["Tümü"] + turler,
            key="sd_tur_filtre",
        )
        if secili_tur != "Tümü":
            kayitlar = [k for k in kayitlar if k["stok_turu"] == secili_tur]

    toplam_kayit = len(kayitlar)
    toplam_stok = sum((k["mevcut_stok"] for k in kayitlar), 0.0)

    m1, m2 = st.columns(2)
    m1.metric("Toplam Kayıt", f"{toplam_kayit}")
    m2.metric("Toplam Mevcut Stok", format_tr(toplam_stok))

    if kayitlar:
        birim_ozet: dict[str, float] = {}
        for k in kayitlar:
            birim_ozet[k["birim"]] = birim_ozet.get(k["birim"], 0.0) + k["mevcut_stok"]
        ozet_metni = " • ".join(f"{b}: {format_tr(m)}" for b, m in sorted(birim_ozet.items()))
        st.caption(f"Birim Dağılımı: {ozet_metni}")

        _stok_durumu_tablo_html_render(kayitlar)

        csv_bytes = stok_durumu_csv_olustur(kayitlar, toplam_stok)
        st.download_button(
            "📥 Stok Durumunu CSV Olarak İndir",
            data=csv_bytes,
            file_name="Stok_Durumu.csv",
            mime="text/csv",
            width="stretch",
            key="sd_csv_btn",
        )
    else:
        st.info("Arama veya filtre kriterlerine uygun stok kaydı bulunamadı.")


def main():
    st.set_page_config(
        page_title="Stok Durumu",
        page_icon="📦",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    stok_durumu_bileseni()


if __name__ == "__main__":
    main()