# -*- coding: utf-8 -*-
"""
Odeme_Modulu.py (Ödeme İşlemleri) mantığını temel alan Streamlit uyumlu modül.
Musteriler ve StokGirisOdemesi (ve varsa KasaHareketleri) tablolarıyla çalışır.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "Veritabani.db"

DB_TABLE = "StokGirisOdemesi"
PARA_KURU = Decimal("0.01")
VARSAYILAN_ISLEMLER = (
    "Nakit",
    "Çek",
    "Vadeli",
    "Havale / EFT",
    "Kredi Kartı",
    "Senet",
)
ADRES_KOLONLARI = ("Mahalle", "Cadde", "Sokak", "KapiNo", "Ilce", "Il")


def _tr_lower(val: Any) -> Any:
    return val.casefold() if isinstance(val, str) else val


def db_connect() -> sqlite3.Connection:
    if not DB_FILE.is_file():
        raise FileNotFoundError(
            f"Veritabanı bulunamadı: {DB_FILE}\n"
            "Veritabani.db dosyasını uygulama klasörüne koyun."
        )
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.create_function("LOWER", 1, _tr_lower)
    return conn


def sayiya_cevir(deger: Any) -> Decimal:
    """Türkçe para biçimini Decimal sayısına dönüştürür (1.234,56)."""
    if deger is None:
        return Decimal("0")

    metin = str(deger).strip().replace("₺", "").replace("TL", "").replace(" ", "")
    if not metin:
        return Decimal("0")

    if "." in metin and "," in metin:
        metin = metin.replace(".", "").replace(",", ".")
    elif "," in metin:
        metin = metin.replace(",", ".")
    elif "." in metin:
        parcalar = metin.split(".")
        if len(parcalar) > 2 or (len(parcalar) == 2 and len(parcalar[1]) == 3):
            metin = metin.replace(".", "")

    try:
        sonuc = Decimal(metin)
    except InvalidOperation as exc:
        raise ValueError(f"Geçersiz ödeme tutarı: {deger}") from exc

    if not sonuc.is_finite():
        raise ValueError(f"Geçersiz ödeme tutarı: {deger}")
    return sonuc


def para_yuvarla(deger: Decimal) -> Decimal:
    return Decimal(str(deger)).quantize(PARA_KURU, rounding=ROUND_HALF_UP)


def para_format_tr(deger: Decimal | float | int | str) -> str:
    try:
        tutar = para_yuvarla(deger if isinstance(deger, Decimal) else sayiya_cevir(deger))
    except Exception:
        tutar = Decimal("0.00")
    return f"{tutar:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def tarih_tr(tarih_degeri: Any) -> str:
    if not tarih_degeri:
        return "-"
    if isinstance(tarih_degeri, datetime):
        return tarih_degeri.strftime("%d.%m.%Y")
    if isinstance(tarih_degeri, date):
        return tarih_degeri.strftime("%d.%m.%Y")
    s = str(tarih_degeri).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return s or "-"


def turkce_bas_harf_buyut(metin: str) -> str:
    """Türkçe karakter uyumlu (i->İ, ı->I) her kelimenin ilk harfini büyütür."""
    if not metin:
        return ""

    def kelime_duzenle(kelime: str) -> str:
        if not kelime:
            return ""
        ilk = kelime[0]
        if ilk == "i":
            ilk = "İ"
        elif ilk == "ı":
            ilk = "I"
        else:
            ilk = ilk.upper()
        return ilk + kelime[1:]

    sonuc, kelime = [], ""
    for ch in str(metin):
        if ch.isspace():
            if kelime:
                sonuc.append(kelime_duzenle(kelime))
                kelime = ""
            sonuc.append(ch)
        else:
            kelime += ch
    if kelime:
        sonuc.append(kelime_duzenle(kelime))
    return "".join(sonuc)


def _satir_bakiye_adimi(
    tur_cf: str,
    fis_cf: str,
    fatura: Decimal,
    odeme: Decimal,
    mevcut_bakiye: Decimal,
) -> Decimal:
    fis_temiz = str(fis_cf or "").strip().upper()
    tur_temiz = str(tur_cf or "").strip().casefold()

    # Kullanıcının yaptığı ödeme (ODM-): bakiyeyi borçtan düşürür (+)
    if fis_temiz.startswith("ODM-") or "ödeme" in tur_temiz or "odeme" in tur_temiz:
        tutar = odeme if odeme > Decimal("0") else fatura
        return mevcut_bakiye + tutar

    # Satış faturası (+): bakiye artar
    if "satış" in tur_temiz or "satis" in tur_temiz:
        tutar = fatura if fatura > Decimal("0") else odeme
        return mevcut_bakiye + tutar

    # Alış faturası (-): bakiye azalır
    if "alış" in tur_temiz or "alis" in tur_temiz:
        tutar = fatura if fatura > Decimal("0") else odeme
        return mevcut_bakiye - tutar

    # Kasa giriş / tahsilat / nakit giriş (-): bakiye azalır
    tutar = odeme if odeme > Decimal("0") else fatura
    return mevcut_bakiye - tutar


def cari_bakiye_getir(m_kod: str, unvan: str = "") -> Decimal:
    kod_temiz = str(m_kod or "").strip()
    unvan_temiz = str(unvan or "").strip()
    if not kod_temiz and not unvan_temiz:
        return Decimal("0.00")

    try:
        with db_connect() as conn:
            if kod_temiz and unvan_temiz:
                satirlar = conn.execute(
                    f"""
                    SELECT
                        rowid AS KayitID,
                        COALESCE(FaturaFis, '') AS FaturaFis,
                        COALESCE(IslemTarihi, '') AS IslemTarihi,
                        COALESCE(IslemTuru, '') AS IslemTuru,
                        COALESCE(FaturaTutar, 0) AS FaturaTutar,
                        COALESCE(OdemeTutar, 0) AS OdemeTutar
                    FROM "{DB_TABLE}"
                    WHERE TRIM(COALESCE(MKod, '')) = ? COLLATE NOCASE
                       OR TRIM(COALESCE(TicariUnvan, '')) = ? COLLATE NOCASE
                    ORDER BY date(IslemTarihi), ABS(rowid)
                    """,
                    (kod_temiz, unvan_temiz),
                ).fetchall()
            elif kod_temiz:
                satirlar = conn.execute(
                    f"""
                    SELECT
                        rowid AS KayitID,
                        COALESCE(FaturaFis, '') AS FaturaFis,
                        COALESCE(IslemTarihi, '') AS IslemTarihi,
                        COALESCE(IslemTuru, '') AS IslemTuru,
                        COALESCE(FaturaTutar, 0) AS FaturaTutar,
                        COALESCE(OdemeTutar, 0) AS OdemeTutar
                    FROM "{DB_TABLE}"
                    WHERE TRIM(COALESCE(MKod, '')) = ? COLLATE NOCASE
                    ORDER BY date(IslemTarihi), ABS(rowid)
                    """,
                    (kod_temiz,),
                ).fetchall()
            else:
                satirlar = conn.execute(
                    f"""
                    SELECT
                        rowid AS KayitID,
                        COALESCE(FaturaFis, '') AS FaturaFis,
                        COALESCE(IslemTarihi, '') AS IslemTarihi,
                        COALESCE(IslemTuru, '') AS IslemTuru,
                        COALESCE(FaturaTutar, 0) AS FaturaTutar,
                        COALESCE(OdemeTutar, 0) AS OdemeTutar
                    FROM "{DB_TABLE}"
                    WHERE TRIM(COALESCE(TicariUnvan, '')) = ? COLLATE NOCASE
                    ORDER BY date(IslemTarihi), ABS(rowid)
                    """,
                    (unvan_temiz,),
                ).fetchall()

            bakiye = Decimal("0.00")
            mevcut_fisler = set()
            for row in satirlar:
                fis_no = str(row["FaturaFis"] or "").strip()
                if fis_no:
                    mevcut_fisler.add(fis_no.upper())
                bakiye = _satir_bakiye_adimi(
                    str(row["IslemTuru"] or ""),
                    fis_no,
                    sayiya_cevir(row["FaturaTutar"]),
                    sayiya_cevir(row["OdemeTutar"]),
                    bakiye,
                )

            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='KasaHareketleri'"
            ).fetchone():
                ks_cols = {r["name"] for r in conn.execute('PRAGMA table_info("KasaHareketleri")')}
                tutar_col = next((c for c in ("Tutar", "IslemTutari") if c in ks_cols), "")
                if tutar_col:
                    ref_col = next((c for c in ("ReferansNo", "FaturaFis", "FisNo") if c in ks_cols), "")
                    yon_col = next((c for c in ("HareketTipi", "IslemYonu", "IslemTuru") if c in ks_cols), "")
                    arama_alanlari = [
                        c for c in ("Aciklama", "ReferansNo", "FaturaFis", "FisNo", "TicariUnvan", "Unvan", "MKod", "CariKod")
                        if c in ks_cols
                    ]
                    kosullar = []
                    parametreler = []
                    for metin in (unvan_temiz, kod_temiz):
                        if metin:
                            m_cf = metin.casefold()
                            for alan in arama_alanlari:
                                kosullar.append(f'LOWER(COALESCE("{alan}", \'\')) LIKE ?')
                                parametreler.append(f"%{m_cf}%")
                    if kosullar:
                        yon_sql = (
                            f' AND (LOWER(COALESCE("{yon_col}", \'\')) LIKE \'%giriş%\''
                            f' OR LOWER(COALESCE("{yon_col}", \'\')) LIKE \'%giris%\''
                            f' OR LOWER(COALESCE("{yon_col}", \'\')) LIKE \'%tahsilat%\')'
                            if yon_col else ""
                        )
                        ref_sql = f'TRIM(COALESCE("{ref_col}", \'\'))' if ref_col else "''"
                        kasa_satirlar = conn.execute(
                            f"""
                            SELECT {ref_sql} AS RefNo, COALESCE("{tutar_col}", 0) AS Tutar
                            FROM KasaHareketleri
                            WHERE ({' OR '.join(kosullar)}) {yon_sql}
                            """,
                            tuple(parametreler),
                        ).fetchall()
                        for kr in kasa_satirlar:
                            ref_no = str(kr["RefNo"] or "").strip().upper()
                            if ref_no and ref_no in mevcut_fisler:
                                continue
                            bakiye -= abs(sayiya_cevir(kr["Tutar"]))

            return para_yuvarla(bakiye)
    except sqlite3.Error:
        return Decimal("0.00")


def sonraki_odeme_fis_no_uret(tarih_obj: date | None = None) -> str:
    yil = (tarih_obj or date.today()).year
    prefix = f"ODM-{yil}-"
    son_no = 0
    try:
        with db_connect() as conn:
            satirlar = conn.execute(
                f'SELECT FaturaFis FROM "{DB_TABLE}" WHERE FaturaFis LIKE ?',
                (f"{prefix}%",),
            ).fetchall()
            for row in satirlar:
                parca = str(row["FaturaFis"] or "").rsplit("-", 1)[-1]
                if parca.isdigit():
                    son_no = max(son_no, int(parca))
    except sqlite3.Error:
        pass
    return f"{prefix}{son_no + 1:04d}"


def form_verilerini_yukle() -> dict[str, Any]:
    firmalar: list[dict[str, str]] = []
    kod_haritasi: dict[str, str] = {}
    islem_turleri: list[str] = list(VARSAYILAN_ISLEMLER)
    son_odemeler: list[dict[str, Any]] = []

    with db_connect() as conn:
        tablolar = {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if DB_TABLE not in tablolar:
            raise RuntimeError(f"'{DB_TABLE}' tablosu bulunamadı.")
        if "Musteriler" not in tablolar:
            raise RuntimeError("'Musteriler' tablosu bulunamadı.")

        odeme_kolonlari = {r["name"] for r in conn.execute(f'PRAGMA table_info("{DB_TABLE}")')}
        if "IslemTuru" not in odeme_kolonlari:
            conn.execute(f'ALTER TABLE "{DB_TABLE}" ADD COLUMN "IslemTuru" TEXT')
            conn.commit()

        m_cols = {r["name"] for r in conn.execute('PRAGMA table_info("Musteriler")')}
        secilen = ["TRIM(Unvan) AS Unvan", "TRIM(CariKod) AS CariKod"]
        aktif_adres = []
        for col in ADRES_KOLONLARI:
            if col in m_cols:
                secilen.append(f"COALESCE({col}, '') AS {col}")
                aktif_adres.append(col)

        musteri_satirlari = conn.execute(
            f"""
            SELECT {', '.join(secilen)}
            FROM Musteriler
            WHERE Unvan IS NOT NULL AND TRIM(Unvan) <> ''
            ORDER BY TRIM(Unvan) COLLATE NOCASE
            """
        ).fetchall()

        gorulen = set()
        for r in musteri_satirlari:
            unvan = str(r["Unvan"] or "").strip()
            cari_kod = str(r["CariKod"] or "").strip()
            if not unvan:
                continue
            cf = unvan.casefold()
            if cf in gorulen:
                continue
            gorulen.add(cf)
            kod_haritasi[cf] = cari_kod

            adres_parcalari = [
                str(r[c] or "").strip()
                for c in aktif_adres
                if str(r[c] or "").strip() and str(r[c] or "").strip() != "None"
            ]
            firmalar.append({
                "unvan": unvan,
                "cari_kod": cari_kod,
                "adres": ", ".join(adres_parcalari) if adres_parcalari else "Adres girilmemiş",
            })

        db_islemler = conn.execute(
            f'SELECT DISTINCT IslemTuru FROM "{DB_TABLE}" '
            "WHERE IslemTuru IS NOT NULL AND TRIM(IslemTuru) <> '' "
            "ORDER BY IslemTuru COLLATE NOCASE"
        ).fetchall()
        for r in db_islemler:
            t = str(r["IslemTuru"] or "").strip()
            if t and t not in islem_turleri:
                islem_turleri.append(t)

        son_satirlar = conn.execute(
            f"""
            SELECT
                rowid AS KayitId,
                COALESCE(MKod, '') AS MKod,
                COALESCE(TicariUnvan, '') AS TicariUnvan,
                COALESCE(FaturaFis, '') AS FaturaFis,
                COALESCE(IslemTarihi, '') AS IslemTarihi,
                COALESCE(VadeTarihi, '') AS VadeTarihi,
                COALESCE(IslemTuru, '') AS IslemTuru,
                COALESCE(OdemeTutar, 0) AS OdemeTutar,
                COALESCE(Aciklama, '') AS Aciklama
            FROM "{DB_TABLE}"
            WHERE COALESCE(OdemeTutar, 0) > 0
               OR UPPER(TRIM(COALESCE(FaturaFis, ''))) LIKE 'ODM-%'
               OR LOWER(COALESCE(IslemTuru, '')) LIKE '%ödeme%'
               OR LOWER(COALESCE(IslemTuru, '')) LIKE '%odeme%'
            ORDER BY date(IslemTarihi) DESC, rowid DESC
            LIMIT 25
            """
        ).fetchall()

        for sr in son_satirlar:
            son_odemeler.append({
                "id": sr["KayitId"],
                "mkod": str(sr["MKod"] or "").strip(),
                "unvan": str(sr["TicariUnvan"] or "").strip(),
                "fis_no": str(sr["FaturaFis"] or "").strip(),
                "islem_tarihi": tarih_tr(sr["IslemTarihi"]),
                "vade_tarihi": tarih_tr(sr["VadeTarihi"]),
                "islem_turu": str(sr["IslemTuru"] or "").strip(),
                "tutar": para_yuvarla(sayiya_cevir(sr["OdemeTutar"])),
                "aciklama": str(sr["Aciklama"] or "").strip(),
            })

    return {
        "firmalar": firmalar,
        "kod_haritasi": kod_haritasi,
        "islem_turleri": islem_turleri,
        "son_odemeler": son_odemeler,
    }


def bakiye_durum_metni(bakiye: Decimal) -> str:
    tutar_str = para_format_tr(abs(bakiye))
    if bakiye > 0:
        return f"Alacak: {tutar_str} ₺"
    if bakiye < 0:
        return f"Borç: {tutar_str} ₺"
    return "0,00 ₺ (Kapalı)"


def odeme_kaydi_ekle(
    unvan: str,
    m_kod: str,
    fatura_fis: str,
    islem_turu: str,
    tutar_metni: str,
    islem_tarihi: date,
    vade_tarihi: date,
    aciklama: str,
    bakiye_asim_onayli: bool = False,
) -> dict[str, Any]:
    temiz_unvan = turkce_bas_harf_buyut(str(unvan or "").strip())
    temiz_fis = str(fatura_fis or "").strip()
    temiz_tur = turkce_bas_harf_buyut(str(islem_turu or "").strip())
    temiz_aciklama = turkce_bas_harf_buyut(str(aciklama or "").strip())
    temiz_kod = str(m_kod or "").strip()

    if not temiz_unvan:
        raise ValueError("Lütfen tedarikçi / firma unvanı seçin veya girin.")
    if not temiz_fis:
        raise ValueError("Lütfen ödeme / fiş numarası girin.")
    if not temiz_tur:
        raise ValueError("Lütfen işlem türü seçin veya girin.")

    odeme = para_yuvarla(sayiya_cevir(tutar_metni))
    if odeme <= Decimal("0"):
        raise ValueError("Ödeme tutarı sıfırdan büyük olmalıdır.")

    if not temiz_kod:
        with db_connect() as conn:
            row = conn.execute(
                "SELECT TRIM(CariKod) AS CariKod FROM Musteriler WHERE TRIM(Unvan) = ? COLLATE NOCASE LIMIT 1",
                (temiz_unvan,),
            ).fetchone()
            if row and row["CariKod"]:
                temiz_kod = str(row["CariKod"]).strip()

    if not temiz_kod:
        raise ValueError(
            f"'{temiz_unvan}' kayıtlı firmalar arasında bulunamadı. "
            "Listeden kayıtlı bir firma seçin."
        )

    mevcut_bakiye = cari_bakiye_getir(temiz_kod, temiz_unvan)
    if odeme > abs(mevcut_bakiye) and not bakiye_asim_onayli:
        return {
            "durum": "onay_gerekli",
            "odeme": odeme,
            "mevcut_bakiye": mevcut_bakiye,
            "mesaj": (
                f"Girilen ödeme tutarı ({para_format_tr(odeme)} ₺), "
                f"mevcut bakiye tutarından ({para_format_tr(abs(mevcut_bakiye))} ₺) yüksek."
            ),
        }

    islem_iso = islem_tarihi.strftime("%Y-%m-%d")
    vade_iso = vade_tarihi.strftime("%Y-%m-%d")

    with db_connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        mukerrer = conn.execute(
            f'SELECT 1 FROM "{DB_TABLE}" WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE LIMIT 1',
            (temiz_fis,),
        ).fetchone()
        if mukerrer:
            raise ValueError(f"'{temiz_fis}' numaralı fiş/ödeme kaydı zaten mevcut.")

        conn.execute(
            f"""
            INSERT INTO "{DB_TABLE}"
            (MKod, TicariUnvan, FaturaFis, IslemTarihi, IslemTuru,
             FaturaTutar, OdemeTutar, Aciklama, VadeTarihi)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                temiz_kod,
                temiz_unvan,
                temiz_fis,
                islem_iso,
                temiz_tur,
                0.0,
                float(odeme),
                temiz_aciklama,
                vade_iso,
            ),
        )
        conn.commit()

    yeni_bakiye = cari_bakiye_getir(temiz_kod, temiz_unvan)
    return {
        "durum": "kaydedildi",
        "odeme": odeme,
        "fis_no": temiz_fis,
        "yeni_bakiye": yeni_bakiye,
        "bakiye_metni": bakiye_durum_metni(yeni_bakiye),
    }


def _anlik_binlik_nokta_js(form_sayac: int = 0) -> None:
    """Ödeme tutarı alanında yazarken tam kısımda her üç rakamda bir nokta koyar."""
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const win = window.parent;
            const formSayac = {int(form_sayac)};

            function formatla(deger) {{
                let temiz = String(deger || '').replace(/[^0-9,]/g, '');
                if (!temiz) return '';

                const virgul = temiz.indexOf(',');
                let tam = virgul >= 0 ? temiz.substring(0, virgul) : temiz;
                let ondalik = virgul >= 0 ? temiz.substring(virgul + 1).replace(/,/g, '') : null;

                tam = tam.replace(/^0+(?=\\d)/, '');
                tam = tam.replace(/\\B(?=(\\d{{3}})+(?!\\d))/g, '.');

                if (ondalik !== null) {{
                    return (tam || '0') + ',' + ondalik;
                }}
                return tam;
            }}

            function degerYaz(inp, yeniDeger) {{
                const nativeSetter = Object.getOwnPropertyDescriptor(
                    win.HTMLInputElement.prototype,
                    'value'
                )?.set;
                if (nativeSetter) {{
                    nativeSetter.call(inp, yeniDeger);
                }} else {{
                    inp.value = yeniDeger;
                }}
                inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
            }}

            function bagla() {{
                const inputs = doc.querySelectorAll('[data-testid="stTextInput"] input');
                inputs.forEach(function(inp) {{
                    const kapsayici = inp.closest('[data-testid="stTextInput"]');
                    if (!kapsayici) return;
                    const label = kapsayici.querySelector('label');
                    if (!label) return;
                    const etiket = label.innerText.replace(/\\*/g, '').trim();
                    if (etiket !== 'Ödeme Tutarı (₺)') return;

                    const anahtar = formSayac + ':' + etiket;
                    if (inp.dataset.binlikBagKey === anahtar) return;
                    inp.dataset.binlikBagKey = anahtar;

                    inp.addEventListener('input', function() {{
                        if (inp.dataset.formatlaniyor === '1') return;
                        const eski = inp.value;
                        const imlec = inp.selectionStart || eski.length;
                        const yeni = formatla(eski);

                        if (eski !== yeni) {{
                            const temizImlec = eski
                                .substring(0, imlec)
                                .replace(/[^0-9,]/g, '').length;

                            let yeniImlec = 0;
                            let sayac = 0;
                            while (yeniImlec < yeni.length && sayac < temizImlec) {{
                                if (yeni[yeniImlec] !== '.') {{
                                    sayac++;
                                }}
                                yeniImlec++;
                            }}

                            inp.dataset.formatlaniyor = '1';
                            degerYaz(inp, yeni);
                            try {{
                                inp.setSelectionRange(yeniImlec, yeniImlec);
                            }} catch (e) {{}}
                            setTimeout(function() {{
                                inp.dataset.formatlaniyor = '0';
                            }}, 0);
                        }}
                    }});
                }});
            }}

            bagla();
            const gozlemci = new MutationObserver(function() {{
                bagla();
            }});
            gozlemci.observe(doc.body, {{ childList: true, subtree: true }});
            setTimeout(function() {{ gozlemci.disconnect(); }}, 60000);
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _ekrani_temizle_ve_yenile(today: date, sonuc: dict[str, Any]) -> None:
    """Kayıt sonrası form alanlarını temizler, yeni fiş üretir ve durum mesajını saklar."""
    yeni_sayac = int(st.session_state.get("om_form_sayac", 0)) + 1
    yeni_fis = sonraki_odeme_fis_no_uret(today)

    st.session_state["om_form_sayac"] = yeni_sayac
    st.session_state["om_fis_no"] = yeni_fis
    st.session_state["om_fis_sayac"] = yeni_sayac
    st.session_state[f"om_fis_input_{yeni_sayac}"] = yeni_fis

    st.session_state["om_bekleyen_unvan"] = ""
    st.session_state["om_unvan_input"] = ""
    st.session_state["om_son_secili_firma"] = ""
    st.session_state["om_son_tablo_tiklanan_id"] = None
    st.session_state["om_asim_onay"] = None
    st.session_state["om_son_mesaj"] = (
        f"Ödeme kaydı başarıyla eklendi ({sonuc['fis_no']}).\n\n"
        f"**Ödenen Tutar:** {para_format_tr(sonuc['odeme'])} ₺  |  "
        f"**Güncel Cari Bakiye:** {sonuc['bakiye_metni']}"
    )
    st.rerun()


def odeme_modulu_bileseni():
    st.subheader("💳 Ödeme İşlemleri")

    # Widget'lar oluşturulmadan önce bekleyen firma unvanını session_state'e uygula
    if st.session_state.get("om_bekleyen_unvan") is not None:
        bekleyen_unvan = str(st.session_state.pop("om_bekleyen_unvan") or "").strip()
        st.session_state["om_unvan_input"] = bekleyen_unvan
        st.session_state["om_son_secili_firma"] = bekleyen_unvan

    if st.session_state.get("om_son_mesaj"):
        st.success(st.session_state.pop("om_son_mesaj"))

    try:
        veri = form_verilerini_yukle()
    except Exception as exc:
        st.error(f"Ödeme modülü başlatılamadı:\n{exc}")
        return

    firmalar = veri["firmalar"]
    kod_haritasi = veri["kod_haritasi"]
    islem_turleri = veri["islem_turleri"]
    son_odemeler = veri["son_odemeler"]

    unvan_secenekleri = [""] + [f["unvan"] for f in firmalar]
    firma_detay_map = {f["unvan"].casefold(): f for f in firmalar}

    today = date.today()
    if "om_form_sayac" not in st.session_state:
        st.session_state["om_form_sayac"] = 0
    if "om_fis_no" not in st.session_state:
        st.session_state["om_fis_no"] = sonraki_odeme_fis_no_uret(today)
    if "om_unvan_input" not in st.session_state:
        st.session_state["om_unvan_input"] = ""
    if "om_fis_sayac" not in st.session_state:
        st.session_state["om_fis_sayac"] = int(st.session_state["om_form_sayac"])
    if "om_asim_onay" not in st.session_state:
        st.session_state["om_asim_onay"] = None

    form_sayac = int(st.session_state["om_form_sayac"])
    fis_sayac = int(st.session_state["om_fis_sayac"])
    fis_input_key = f"om_fis_input_{fis_sayac}"
    tutar_input_key = f"om_tutar_input_{form_sayac}"
    aciklama_input_key = f"om_aciklama_input_{form_sayac}"

    if fis_input_key not in st.session_state:
        st.session_state[fis_input_key] = st.session_state["om_fis_no"]

    # Firma seçimi anlık bakiye gösterimi için form dışında tutulur
    sec_col1, sec_col2 = st.columns([2, 1])
    with sec_col1:
        secili_firma_listeden = st.selectbox(
            "Kayıtlı Firma / Tedarikçi Seç",
            options=unvan_secenekleri,
            format_func=lambda x: "— Kayıtlı Firma Seçin —" if x == "" else x,
            key="om_firma_sec",
        )
    with sec_col2:
        if secili_firma_listeden and st.session_state.get("om_son_secili_firma") != secili_firma_listeden:
            st.session_state["om_son_secili_firma"] = secili_firma_listeden
            st.session_state["om_unvan_input"] = secili_firma_listeden
            st.session_state["om_asim_onay"] = None
            if not st.session_state.get(fis_input_key, "").strip():
                yeni_fis = sonraki_odeme_fis_no_uret(today)
                st.session_state["om_fis_no"] = yeni_fis
                st.session_state["om_fis_sayac"] = fis_sayac + 1
                st.rerun()

        st.write("")
        if st.button("🔢 Yeni Fiş No Üret", width="stretch", key="om_yeni_fis_btn"):
            yeni_fis = sonraki_odeme_fis_no_uret(today)
            st.session_state["om_fis_no"] = yeni_fis
            st.session_state["om_fis_sayac"] = fis_sayac + 1
            st.rerun()

    unvan_degeri = st.text_input(
        "Firma / Tedarikçi Ünvanı *",
        placeholder="Firma ünvanı girin veya yukarıdan seçin...",
        key="om_unvan_input",
    )
    duzenli_unvan = turkce_bas_harf_buyut(unvan_degeri.strip())
    detay = firma_detay_map.get(duzenli_unvan.casefold())
    cari_kod = detay["cari_kod"] if detay else kod_haritasi.get(duzenli_unvan.casefold(), "")

    if not cari_kod and duzenli_unvan:
        for k_cf, kod_val in kod_haritasi.items():
            if k_cf.startswith(duzenli_unvan.casefold()):
                cari_kod = kod_val
                break

    if detay:
        st.caption(f"📍 {detay['adres']}")

    if cari_kod:
        guncel_bakiye = cari_bakiye_getir(cari_kod, duzenli_unvan)
        b_col1, b_col2 = st.columns([1, 2])
        b_col1.metric("Cari Kod", cari_kod)
        b_col2.metric("Mevcut Cari Bakiye", bakiye_durum_metni(guncel_bakiye))

    with st.form("odeme_kayit_formu", clear_on_submit=False):
        r1_c1, r1_c2 = st.columns(2)
        with r1_c1:
            fatura_fis = st.text_input(
                "Ödeme / Fiş No *",
                placeholder="ODM-2026-0001",
                key=fis_input_key,
            )
        with r1_c2:
            sec_tur = st.selectbox(
                "İşlem Türü *",
                options=islem_turleri,
                index=0,
                key="om_tur_select",
            )

        r2_c1, r2_c2, r2_c3 = st.columns(3)
        with r2_c1:
            tutar_metni = st.text_input(
                "Ödeme Tutarı (₺) *",
                placeholder="0,00",
                key=tutar_input_key,
            )
        with r2_c2:
            islem_tarihi = st.date_input(
                "İşlem Tarihi *",
                value=today,
                format="DD.MM.YYYY",
                key="om_islem_tarih",
            )
        with r2_c3:
            vade_tarihi = st.date_input(
                "Vade Tarihi *",
                value=today,
                format="DD.MM.YYYY",
                key="om_vade_tarih",
            )

        aciklama = st.text_input(
            "Açıklama",
            placeholder="Ödeme açıklaması (isteğe bağlı)...",
            key=aciklama_input_key,
        )

        kaydet_basildi = st.form_submit_button(
            "💾 Ödeme Kaydını Kaydet",
            type="primary",
            width="stretch",
        )

    _anlik_binlik_nokta_js(form_sayac)

    if kaydet_basildi:
        try:
            sonuc = odeme_kaydi_ekle(
                unvan=unvan_degeri,
                m_kod=cari_kod,
                fatura_fis=fatura_fis,
                islem_turu=sec_tur,
                tutar_metni=tutar_metni,
                islem_tarihi=islem_tarihi,
                vade_tarihi=vade_tarihi,
                aciklama=aciklama,
                bakiye_asim_onayli=False,
            )
            if sonuc["durum"] == "onay_gerekli":
                st.session_state["om_asim_onay"] = {
                    "unvan": unvan_degeri,
                    "m_kod": cari_kod,
                    "fatura_fis": fatura_fis,
                    "islem_turu": sec_tur,
                    "tutar_metni": tutar_metni,
                    "islem_tarihi": islem_tarihi,
                    "vade_tarihi": vade_tarihi,
                    "aciklama": aciklama,
                    "mesaj": sonuc["mesaj"],
                }
                st.rerun()
            else:
                _ekrani_temizle_ve_yenile(today, sonuc)
        except Exception as exc:
            st.error(f"Ödeme kaydı eklenemedi:\n{exc}")

    bekleyen_onay = st.session_state.get("om_asim_onay")
    if bekleyen_onay:
        st.warning(f"⚠️ **Bakiye Uyarısı:** {bekleyen_onay['mesaj']} Yine de kaydetmek istiyor musunuz?")
        o1, o2 = st.columns(2)
        with o1:
            if st.button("✅ Evet, Yine de Kaydet", type="primary", width="stretch", key="om_asim_evet"):
                try:
                    sonuc = odeme_kaydi_ekle(
                        unvan=bekleyen_onay["unvan"],
                        m_kod=bekleyen_onay["m_kod"],
                        fatura_fis=bekleyen_onay["fatura_fis"],
                        islem_turu=bekleyen_onay["islem_turu"],
                        tutar_metni=bekleyen_onay["tutar_metni"],
                        islem_tarihi=bekleyen_onay["islem_tarihi"],
                        vade_tarihi=bekleyen_onay["vade_tarihi"],
                        aciklama=bekleyen_onay["aciklama"],
                        bakiye_asim_onayli=True,
                    )
                    _ekrani_temizle_ve_yenile(today, sonuc)
                except Exception as exc:
                    st.error(f"Ödeme kaydı eklenemedi:\n{exc}")
        with o2:
            if st.button("❌ Hayır, Vazgeç", width="stretch", key="om_asim_hayir"):
                st.session_state["om_asim_onay"] = None
                st.rerun()

    st.divider()
    st.markdown("### Son Ödeme Hareketleri")
    if son_odemeler:
        st.markdown(
            """
            <style>
            [data-testid="stDataFrame"] [data-testid="glideDataEditor"] {
                font-variant-numeric: tabular-nums;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        tablo_verisi = [
            {
                "Tarih": s["islem_tarihi"],
                "Vade": s["vade_tarihi"],
                "Fiş No": s["fis_no"],
                "Firma Ünvanı": s["unvan"],
                "İşlem Türü": s["islem_turu"],
                "Ödeme Tutarı": float(para_yuvarla(sayiya_cevir(s["tutar"]))),
                "Açıklama": s["aciklama"] or "-",
            }
            for s in son_odemeler
        ]

        tablo_olay = st.dataframe(
            tablo_verisi,
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="om_hareket_tablo",
            column_config={
                "Ödeme Tutarı": st.column_config.NumberColumn(
                    "Ödeme Tutarı",
                    format="%.2f ₺",
                ),
            },
        )

        secili_satirlar = []
        if hasattr(tablo_olay, "selection") and getattr(tablo_olay.selection, "rows", None):
            secili_satirlar = list(tablo_olay.selection.rows)
        elif isinstance(tablo_olay, dict):
            secili_satirlar = list(tablo_olay.get("selection", {}).get("rows", []))

        if secili_satirlar:
            satir_no = int(secili_satirlar[0])
            if 0 <= satir_no < len(son_odemeler):
                secilen_kayit = son_odemeler[satir_no]
                kayit_anahtari = secilen_kayit.get("id") or f"{satir_no}_{secilen_kayit.get('fis_no')}"
                if st.session_state.get("om_son_tablo_tiklanan_id") != kayit_anahtari:
                    secilen_unvan = str(secilen_kayit.get("unvan") or "").strip()
                    st.session_state["om_son_tablo_tiklanan_id"] = kayit_anahtari
                    st.session_state["om_asim_onay"] = None
                    if secilen_unvan:
                        st.session_state["om_bekleyen_unvan"] = secilen_unvan
                    st.rerun()
        else:
            st.session_state["om_son_tablo_tiklanan_id"] = None
    else:
        st.info("Henüz kayıtlı ödeme hareketi bulunmuyor.")


def main():
    st.set_page_config(
        page_title="Ödeme İşlemleri",
        page_icon="💳",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    odeme_modulu_bileseni()


if __name__ == "__main__":
    main()