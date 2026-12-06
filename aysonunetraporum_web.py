# -*- coding: utf-8 -*-
"""
AysonuNetRaporum.py mantığını temel alan Streamlit uyumlu Ay Sonu Raporu ve Gider Yönetimi.
"""

from __future__ import annotations

import csv
import html
import io
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "Veritabani.db"

GIDER_KATEGORILERI = [
    "Kira", "Personel", "Elektrik", "Su", "Doğalgaz",
    "İnternet / Telefon", "Nakliye", "Akaryakıt", "Bakım / Onarım",
    "Ofis / Kırtasiye", "Vergi / Harç", "Banka / Komisyon", "Diğer",
]

ZERO = Decimal("0")
CENT = Decimal("0.01")
HUNDRED = Decimal("100")


def D(value: Any) -> Decimal:
    """SQLite veya Python sayısal değerini güvenli Decimal'e dönüştürür."""
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def yuvarla(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def para_formatla(value: Any) -> str:
    """Türkçe para biçimi: 1.234.567,89"""
    try:
        amount = yuvarla(D(value))
    except (InvalidOperation, ValueError, TypeError):
        amount = ZERO
    text = f"{amount:,.2f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def sayiya_cevir(value: Any) -> Decimal:
    """Türkçe veya standart para metnini Decimal'e dönüştürür."""
    if value is None:
        return ZERO
    text = str(value).strip()
    text = text.replace("₺", "").replace("TL", "").replace("tl", "")
    text = text.replace(" ", "")
    if not text:
        return ZERO

    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    elif "." in text:
        left, right = text.split(".", 1)
        if len(right) == 3 and len(left.lstrip("+-")) <= 3:
            text = left + right

    try:
        result = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Geçersiz tutar: {value}") from exc
    if not result.is_finite():
        raise ValueError(f"Geçersiz tutar: {value}")
    return result


def tarih_iso(value: Any) -> str:
    """GG.AA.YYYY, YYYY-MM-DD veya date/datetime nesnesini YYYY-MM-DD yapar."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    text = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError("Tarih GG.AA.YYYY biçiminde olmalıdır.")


def tarih_tr(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%d.%m.%Y")
    s = str(value).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return str(value)


def tur_siniflandir(value: Any) -> str:
    """Fatura türünü alis/satis/alis_iade/satis_iade/diger olarak sınıflandırır."""
    text = (
        str(value or "")
        .casefold()
        .replace("ı", "i")
        .replace("ş", "s")
        .replace("ğ", "g")
    )
    if "alis" in text and "iade" in text:
        return "alis_iade"
    if "satis" in text and "iade" in text:
        return "satis_iade"
    if "alis" in text or "giris" in text:
        return "alis"
    if "satis" in text or "cikis" in text:
        return "satis"
    return "diger"


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {row["name"] for row in conn.execute(f'PRAGMA table_info("{tablo_adi}")')}


def _html_tablo_render(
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
                td_cells.append(f'<td class="asr-sayi">{html.escape(metin)}</td>')
            else:
                td_cells.append(f'<td class="asr-metin">{html.escape(metin)}</td>')
        tr_list.append(f"<tr>{''.join(td_cells)}</tr>")

    st.markdown(
        f"""
        <style>
        .asr-tablo-sarici {{
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
            margin-bottom: 0.75rem;
        }}
        table.asr-tablo {{
            width: 100%;
            border-collapse: collapse;
            font-variant-numeric: tabular-nums;
            font-size: 0.9rem;
        }}
        table.asr-tablo th,
        table.asr-tablo td {{
            padding: 7px 10px;
            border-bottom: 1px solid rgba(128, 128, 128, 0.25);
            white-space: nowrap;
        }}
        table.asr-tablo th {{
            font-weight: 700;
            background-color: rgba(105, 105, 105, 0.22);
        }}
        table.asr-tablo td.asr-sayi {{
            text-align: right !important;
        }}
        table.asr-tablo td.asr-metin {{
            text-align: left !important;
        }}
        </style>
        <div class="asr-tablo-sarici">
            <table class="asr-tablo">
                <thead><tr>{''.join(th_cells)}</tr></thead>
                <tbody>{''.join(tr_list)}</tbody>
            </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


@contextmanager
def db_connect():
    """Veritabanı bağlantısını ve transaction'ı güvenli yönetir."""
    if not DB_PATH.is_file():
        raise FileNotFoundError(
            f"Veritabanı bulunamadı:\n{DB_PATH}\n\n"
            "Veritabani.db dosyasını bu uygulama ile aynı klasöre koyun."
        )

    conn = sqlite3.connect(str(DB_PATH), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 20000")
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS Giderler (
                Id INTEGER PRIMARY KEY AUTOINCREMENT,
                Tarih TEXT NOT NULL,
                GiderTuru TEXT NOT NULL,
                Tutar REAL NOT NULL DEFAULT 0.0,
                OdemeSekli TEXT DEFAULT 'Nakit',
                Aciklama TEXT DEFAULT ''
            )"""
        )
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _gider_id_kolonu(conn: sqlite3.Connection) -> str:
    cols = _tablo_kolonlari(conn, "Giderler")
    return "Id" if "Id" in cols else "GiderID"


def giderleri_getir() -> list[dict[str, Any]]:
    with db_connect() as conn:
        id_col = _gider_id_kolonu(conn)
        rows = conn.execute(
            f"""SELECT {id_col} AS GiderId, Tarih, GiderTuru, Tutar, Aciklama
                FROM Giderler
                ORDER BY DATE(Tarih) DESC, {id_col} DESC"""
        ).fetchall()
    return [dict(r) for r in rows]


def gider_kaydet(tarih_str: str, tur: str, aciklama: str, tutar_metni: str) -> None:
    if not tur or not tur.strip():
        raise ValueError("Lütfen gider türünü seçin.")
    tarih_val = tarih_iso(tarih_str)
    tutar = sayiya_cevir(tutar_metni)
    if tutar <= ZERO:
        raise ValueError("Gider tutarı sıfırdan büyük olmalıdır.")
    tutar_float = float(yuvarla(tutar))

    with db_connect() as conn:
        cols = _tablo_kolonlari(conn, "Giderler")
        if "OdemeSekli" in cols:
            conn.execute(
                "INSERT INTO Giderler (Tarih, GiderTuru, Tutar, OdemeSekli, Aciklama) VALUES (?, ?, ?, ?, ?)",
                (tarih_val, tur.strip(), tutar_float, "Nakit", (aciklama or "").strip()),
            )
        else:
            conn.execute(
                "INSERT INTO Giderler (Tarih, GiderTuru, Aciklama, Tutar) VALUES (?, ?, ?, ?)",
                (tarih_val, tur.strip(), (aciklama or "").strip(), tutar_float),
            )


def gider_guncelle(gider_id: int, tarih_str: str, tur: str, aciklama: str, tutar_metni: str) -> None:
    if not tur or not tur.strip():
        raise ValueError("Lütfen gider türünü seçin.")
    tarih_val = tarih_iso(tarih_str)
    tutar = sayiya_cevir(tutar_metni)
    if tutar <= ZERO:
        raise ValueError("Gider tutarı sıfırdan büyük olmalıdır.")
    tutar_float = float(yuvarla(tutar))

    with db_connect() as conn:
        id_col = _gider_id_kolonu(conn)
        cur = conn.execute(
            f"""UPDATE Giderler
                SET Tarih = ?, GiderTuru = ?, Aciklama = ?, Tutar = ?
                WHERE {id_col} = ?""",
            (tarih_val, tur.strip(), (aciklama or "").strip(), tutar_float, int(gider_id)),
        )
        if cur.rowcount == 0:
            raise ValueError("Seçilen gider kaydı bulunamadı.")


def gider_sil_kayit(gider_id: int) -> None:
    with db_connect() as conn:
        id_col = _gider_id_kolonu(conn)
        conn.execute(f"DELETE FROM Giderler WHERE {id_col} = ?", (int(gider_id),))


def _fatura_hareketlerini_hesapla(conn: sqlite3.Connection, bitis_iso: str, baslangic_iso: str):
    """Tüm geçmişi kronolojik işleyerek dönem satış maliyetini hesaplar."""
    rows = conn.execute(
        """SELECT
               f.Id AS FaturaID,
               f.Tarih AS IslemTarihi,
               f.FaturaNo AS FaturaFisNo,
               f.FaturaTipi AS IslemTuru,
               COALESCE(m.Unvan, f.TicariUnvan, 'Cari Yok') AS Unvan,
               d.Id AS DetayID,
               COALESCE(s.Id, 0) AS StokID,
               d.StokKod AS StokKod,
               d.BirimFiyat AS BirimFiyati,
               d.Miktar AS Miktar,
               d.KdvOrani AS KdvOrani,
               d.Tutar AS SatirToplami
           FROM FaturaBaslik f
           LEFT JOIN Musteriler m ON TRIM(m.CariKod) = TRIM(f.MKod)
           LEFT JOIN FaturaDetay d ON TRIM(d.FaturaNo) = TRIM(f.FaturaNo)
           LEFT JOIN StokKarti s ON TRIM(s.StokKod) = TRIM(d.StokKod)
           WHERE DATE(f.Tarih) <= DATE(?)
           ORDER BY DATE(f.Tarih), f.Id, d.Id""",
        (bitis_iso,),
    ).fetchall()

    invoices: dict[int, dict[str, Any]] = {}
    stock: dict[str, dict[str, Decimal]] = {}
    last_average: dict[str, Decimal] = {}
    period_cogs = ZERO
    unresolved_qty = ZERO
    unresolved_stocks: set[str] = set()

    for row in rows:
        invoice_id = int(row["FaturaID"])
        invoice = invoices.setdefault(invoice_id, {
            "FaturaID": invoice_id,
            "Tarih": row["IslemTarihi"],
            "FisNo": row["FaturaFisNo"] or "",
            "Tur": row["IslemTuru"] or "",
            "Unvan": row["Unvan"] or "Cari Yok",
            "KdvHaric": ZERO,
            "Kdv": ZERO,
            "KdvDahil": ZERO,
            "MaliyetBelirsiz": False,
        })

        if row["DetayID"] is None:
            continue

        quantity = D(row["Miktar"])
        unit_price = D(row["BirimFiyati"])
        kdv_rate = D(row["KdvOrani"])
        line_total = D(row["SatirToplami"])

        if line_total == ZERO and quantity > ZERO and unit_price > ZERO:
            net = quantity * unit_price
            vat = (net * kdv_rate) / HUNDRED
            line_total = net + vat
        else:
            if kdv_rate > ZERO:
                net = line_total / (Decimal("1") + (kdv_rate / HUNDRED))
                vat = line_total - net
            else:
                net = line_total
                vat = ZERO

        invoice["KdvHaric"] += net
        invoice["Kdv"] += vat
        invoice["KdvDahil"] += line_total

        movement = tur_siniflandir(row["IslemTuru"])
        stock_key = str(row["StokKod"] or row["StokID"] or "").strip()
        if not stock_key or quantity <= ZERO:
            continue

        state = stock.setdefault(stock_key, {"qty": ZERO, "value": ZERO})
        current_qty = state["qty"]
        current_value = state["value"]
        average = (
            current_value / current_qty
            if current_qty > ZERO
            else last_average.get(stock_key, ZERO)
        )

        if movement == "alis":
            state["qty"] += quantity
            state["value"] += quantity * unit_price
            if state["qty"] > ZERO:
                last_average[stock_key] = state["value"] / state["qty"]

        elif movement == "satis":
            available = max(state["qty"], ZERO)
            costed_qty = min(quantity, available)
            sale_cost = costed_qty * average
            state["qty"] = max(state["qty"] - costed_qty, ZERO)
            state["value"] = max(state["value"] - sale_cost, ZERO)
            if state["qty"] > ZERO:
                last_average[stock_key] = state["value"] / state["qty"]
            if baslangic_iso <= str(row["IslemTarihi"])[:10] <= bitis_iso:
                period_cogs += sale_cost
            missing = quantity - costed_qty
            if missing > ZERO:
                if baslangic_iso <= str(row["IslemTarihi"])[:10] <= bitis_iso:
                    unresolved_qty += missing
                    unresolved_stocks.add(stock_key)
                    invoice["MaliyetBelirsiz"] = True

        elif movement == "alis_iade":
            returned_qty = min(quantity, max(state["qty"], ZERO))
            reduction = returned_qty * average
            state["qty"] = max(state["qty"] - returned_qty, ZERO)
            state["value"] = max(state["value"] - reduction, ZERO)
            if quantity > returned_qty and baslangic_iso <= str(row["IslemTarihi"])[:10] <= bitis_iso:
                unresolved_qty += quantity - returned_qty
                unresolved_stocks.add(stock_key)

        elif movement == "satis_iade":
            return_cost = last_average.get(stock_key, average)
            if return_cost <= ZERO:
                if baslangic_iso <= str(row["IslemTarihi"])[:10] <= bitis_iso:
                    unresolved_qty += quantity
                    unresolved_stocks.add(stock_key)
                    invoice["MaliyetBelirsiz"] = True
            else:
                state["qty"] += quantity
                state["value"] += quantity * return_cost
                last_average[stock_key] = (
                    state["value"] / state["qty"] if state["qty"] > ZERO else return_cost
                )
            if baslangic_iso <= str(row["IslemTarihi"])[:10] <= bitis_iso and return_cost > ZERO:
                period_cogs -= quantity * return_cost

    period_invoices = []
    for invoice in invoices.values():
        invoice_date = str(invoice["Tarih"] or "")[:10]
        if baslangic_iso <= invoice_date <= bitis_iso:
            kind = tur_siniflandir(invoice["Tur"])
            sign = Decimal("-1") if kind in ("alis_iade", "satis_iade") else Decimal("1")
            invoice["KdvHaric"] *= sign
            invoice["Kdv"] *= sign
            invoice["KdvDahil"] *= sign
            period_invoices.append(invoice)

    period_invoices.sort(key=lambda item: (str(item["Tarih"]), item["FaturaID"]), reverse=True)
    return period_invoices, yuvarla(period_cogs), unresolved_qty, unresolved_stocks


def rapor_verisi_uret(baslangic_str: str, bitis_str: str) -> dict[str, Any]:
    start_iso = tarih_iso(baslangic_str)
    end_iso = tarih_iso(bitis_str)
    if start_iso > end_iso:
        raise ValueError("Başlangıç tarihi bitiş tarihinden büyük olamaz.")

    with db_connect() as conn:
        invoices, cogs, unresolved_qty, unresolved_stocks = _fatura_hareketlerini_hesapla(
            conn, end_iso, start_iso
        )
        expense_row = conn.execute(
            """SELECT COALESCE(SUM(Tutar), 0)
               FROM Giderler
               WHERE DATE(Tarih) BETWEEN DATE(?) AND DATE(?)""",
            (start_iso, end_iso),
        ).fetchone()
        total_expense = D(expense_row[0] if expense_row else 0)

    total_purchase = ZERO
    total_sales = ZERO
    tablo_satirlari = []

    for invoice in invoices:
        kind = tur_siniflandir(invoice["Tur"])
        amount = invoice["KdvHaric"]
        if kind in ("alis", "alis_iade"):
            total_purchase += amount
        elif kind in ("satis", "satis_iade"):
            total_sales += amount

        kind_text = f'{invoice["Tur"]} *' if invoice["MaliyetBelirsiz"] else str(invoice["Tur"] or "")
        tablo_satirlari.append({
            "İşlem Tarihi": tarih_tr(invoice["Tarih"]),
            "Fatura / Fiş No": str(invoice["FisNo"]),
            "Cari Unvanı": str(invoice["Unvan"]),
            "İşlem Türü": kind_text,
            "KDV Hariç Tutar": f"{para_formatla(invoice['KdvHaric'])} ₺",
            "KDV Tutarı": f"{para_formatla(invoice['Kdv'])} ₺",
            "KDV Dahil Tutar": f"{para_formatla(invoice['KdvDahil'])} ₺",
        })

    gross_profit = total_sales - cogs
    net_profit = gross_profit - total_expense

    return {
        "satirlar": tablo_satirlari,
        "alis": total_purchase,
        "satis": total_sales,
        "maliyet": cogs,
        "brut_kar": gross_profit,
        "gider": total_expense,
        "net_kar": None if unresolved_qty > ZERO else net_profit,
        "net_kar_ham": net_profit,
        "maliyet_eksik_miktar": unresolved_qty,
        "maliyet_eksik_stoklar": sorted(str(x) for x in unresolved_stocks),
    }


def csv_icerigi_olustur(sonuc: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    kolonlar = [
        "İşlem Tarihi", "Fatura / Fiş No", "Cari Unvanı", "İşlem Türü",
        "KDV Hariç Tutar", "KDV Tutarı", "KDV Dahil Tutar",
    ]
    writer.writerow(kolonlar)
    for r in sonuc["satirlar"]:
        writer.writerow([
            str(r.get(c, "")).replace(" ₺", "")
            for c in kolonlar
        ])

    writer.writerow([])
    net_text = (
        "İşletme Net Kârı: HESAPLANAMADI"
        if sonuc["net_kar"] is None
        else f"İşletme Net Kârı: {para_formatla(sonuc['net_kar'])} ₺"
    )
    ozet_satirlari = [
        f"Toplam Alış (KDV Hariç): {para_formatla(sonuc['alis'])} ₺",
        f"Toplam Satış (KDV Hariç): {para_formatla(sonuc['satis'])} ₺",
        f"Satılan Malın Maliyeti: {para_formatla(sonuc['maliyet'])} ₺",
        f"Brüt Kâr: {para_formatla(sonuc['brut_kar'])} ₺",
        f"Toplam İşletme Gideri: {para_formatla(sonuc['gider'])} ₺",
        net_text,
    ]
    for sat in ozet_satirlari:
        writer.writerow([sat])

    return buf.getvalue().encode("utf-8-sig")


def gider_yonetimi_bileseni():
    st.subheader("İşletme Giderleri Yönetimi")

    with st.form("yeni_gider_formu", clear_on_submit=True):
        st.markdown("**Yeni Gider Kaydı**")
        c1, c2 = st.columns(2)
        with c1:
            g_tarih = st.date_input("Tarih", value=date.today(), format="DD.MM.YYYY")
        with c2:
            g_tur = st.selectbox("Gider Türü", options=GIDER_KATEGORILERI)

        c3, c4 = st.columns(2)
        with c3:
            g_tutar = st.text_input("Tutar (Örn. 12.500,00)", placeholder="12.500,00")
        with c4:
            g_aciklama = st.text_input("Açıklama", placeholder="Açıklama girin")

        kaydet_basildi = st.form_submit_button("Gider Kaydet", width="stretch")
        if kaydet_basildi:
            try:
                gider_kaydet(g_tarih.strftime("%d.%m.%Y"), g_tur, g_aciklama, g_tutar)
                st.success("Gider kaydı eklendi.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    try:
        kayitlar = giderleri_getir()
    except Exception as exc:
        st.error(f"Giderler okunamadı:\n{exc}")
        return

    toplam_gider = sum((D(k["Tutar"]) for k in kayitlar), ZERO)
    st.metric("Toplam Gider", f"{para_formatla(toplam_gider)} ₺")

    if not kayitlar:
        st.info("Kayıtlı gider bulunmuyor.")
        return

    liste_gorunum = [
        {
            "Kayıt No": str(int(k["GiderId"])),
            "Tarih": tarih_tr(k["Tarih"]),
            "Gider Türü": str(k["GiderTuru"] or ""),
            "Açıklama": str(k["Aciklama"] or ""),
            "Tutar (₺)": f"{para_formatla(k['Tutar'])} ₺",
        }
        for k in kayitlar
    ]
    _html_tablo_render(
        liste_gorunum,
        ("Kayıt No", "Tarih", "Gider Türü", "Açıklama", "Tutar (₺)"),
        {"Tutar (₺)"},
    )

    secenekler = {
        f"#{k['GiderId']} • {tarih_tr(k['Tarih'])} • {k['GiderTuru']} • {para_formatla(k['Tutar'])} ₺": k
        for k in kayitlar
    }
    secilen_etiket = st.selectbox("Düzenle / Sil İçin Kayıt Seçin", options=list(secenekler.keys()))
    secili = secenekler[secilen_etiket]
    secili_id = int(secili["GiderId"])

    with st.expander("Seçili Gideri Düzenle"):
        mevcut_tarih = datetime.strptime(str(secili["Tarih"])[:10], "%Y-%m-%d").date()
        mevcut_tur = str(secili["GiderTuru"] or "Diğer")
        tur_idx = GIDER_KATEGORILERI.index(mevcut_tur) if mevcut_tur in GIDER_KATEGORILERI else len(GIDER_KATEGORILERI) - 1

        with st.form("gider_duzenle_formu"):
            d_tarih = st.date_input("Tarih", value=mevcut_tarih, format="DD.MM.YYYY", key="duzenle_tarih")
            d_tur = st.selectbox("Gider Türü", options=GIDER_KATEGORILERI, index=tur_idx, key="duzenle_tur")
            d_tutar = st.text_input("Tutar", value=para_formatla(secili["Tutar"]), key="duzenle_tutar")
            d_aciklama = st.text_input("Açıklama", value=str(secili["Aciklama"] or ""), key="duzenle_aciklama")
            guncelle_basildi = st.form_submit_button("Değişiklikleri Kaydet", width="stretch")
            if guncelle_basildi:
                try:
                    gider_guncelle(secili_id, d_tarih.strftime("%d.%m.%Y"), d_tur, d_aciklama, d_tutar)
                    st.success("Gider kaydı güncellendi.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    if st.button("Seçili Gideri Sil", type="secondary", width="stretch"):
        try:
            gider_sil_kayit(secili_id)
            st.success("Gider kaydı silindi.")
            st.rerun()
        except Exception as exc:
            st.error(str(exc))


def ay_sonu_raporu_bileseni():
    st.subheader("Ay Sonu İşletme Kâr / Zarar Raporu")

    today = date.today()
    c1, c2 = st.columns(2)
    with c1:
        bas_tarih = st.date_input("Başlangıç Tarihi", value=today.replace(day=1), format="DD.MM.YYYY")
    with c2:
        bit_tarih = st.date_input("Bitiş Tarihi", value=today, format="DD.MM.YYYY")

    col_btn1, col_btn2 = st.columns(2)
    with col_btn1:
        raporla_basildi = st.button("Raporla", width="stretch", type="primary")
    with col_btn2:
        gider_ac = st.checkbox("Gider Yönetimi Panelini Göster", value=False)

    if raporla_basildi or "ayson_sonuc" not in st.session_state:
        try:
            st.session_state["ayson_sonuc"] = rapor_verisi_uret(
                bas_tarih.strftime("%d.%m.%Y"),
                bit_tarih.strftime("%d.%m.%Y"),
            )
            st.session_state["ayson_hata"] = None
        except Exception as exc:
            st.session_state["ayson_hata"] = str(exc)

    if st.session_state.get("ayson_hata"):
        st.error(st.session_state["ayson_hata"])
        return

    sonuc = st.session_state["ayson_sonuc"]

    m1, m2, m3 = st.columns(3)
    m1.metric("Toplam Alış (KDV Hariç)", f"{para_formatla(sonuc['alis'])} ₺")
    m2.metric("Toplam Satış (KDV Hariç)", f"{para_formatla(sonuc['satis'])} ₺")
    m3.metric("Satılan Malın Maliyeti", f"{para_formatla(sonuc['maliyet'])} ₺")

    m4, m5, m6 = st.columns(3)
    m4.metric("Brüt Kâr", f"{para_formatla(sonuc['brut_kar'])} ₺")
    m5.metric("Toplam İşletme Gideri", f"{para_formatla(sonuc['gider'])} ₺")

    if sonuc["net_kar"] is None:
        m6.metric("İşletme Net Kârı", "HESAPLANAMADI")
        stok_listesi = ", ".join(sonuc["maliyet_eksik_stoklar"])
        st.warning(
            "UYARI: Bazı satışların maliyeti hesaplanamadı. "
            f"Maliyeti eksik kalan miktar: {para_formatla(sonuc['maliyet_eksik_miktar'])} birim. "
            f"Stok Kodu: {stok_listesi}. Açılış stok maliyetlerini ve geçmiş alışları kontrol edin."
        )
    else:
        m6.metric("İşletme Net Kârı", f"{para_formatla(sonuc['net_kar'])} ₺")
        st.info(
            "Hesaplama: KDV hariç net satış − satılan malın maliyeti − "
            "seçilen dönemde kaydedilmiş işletme giderleri. "
            "Stok maliyeti hareketli ağırlıklı ortalama yöntemiyledir."
        )

    if sonuc["satirlar"]:
        _html_tablo_render(
            sonuc["satirlar"],
            (
                "İşlem Tarihi", "Fatura / Fiş No", "Cari Unvanı", "İşlem Türü",
                "KDV Hariç Tutar", "KDV Tutarı", "KDV Dahil Tutar",
            ),
            {"KDV Hariç Tutar", "KDV Tutarı", "KDV Dahil Tutar"},
        )
        csv_bytes = csv_icerigi_olustur(sonuc)
        st.download_button(
            label="CSV / Excel Tablosu İndir",
            data=csv_bytes,
            file_name=f"Ay_Sonu_Raporu_{today:%Y%m%d}.csv",
            mime="text/csv",
            width="stretch",
        )
    else:
        st.info("Seçilen tarih aralığında fatura kaydı bulunmuyor.")

    if gider_ac:
        st.divider()
        gider_yonetimi_bileseni()


def main():
    st.set_page_config(
        page_title="Ay Sonu Kâr / Zarar Raporu",
        page_icon="📊",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1rem;
            padding-bottom: 2rem;
            padding-left: 0.9rem;
            padding-right: 0.9rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    ay_sonu_raporu_bileseni()


if __name__ == "__main__":
    main()