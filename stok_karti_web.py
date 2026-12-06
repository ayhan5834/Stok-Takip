# -*- coding: utf-8 -*-
"""
Stok Kartı Yönetimi — Streamlit Web Modülü

mobil_ana_ekran.py ile uyumlu:
    stok_karti_bileseni()
"""

from __future__ import annotations

import csv
import io
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "Veritabani.db"

PREFIX = "STK-"

VARSAYILAN_BIRIMLER = [
    "Adet",
    "m2",
    "mtül",
    "Kg",
    "Ton",
    "Kutu",
    "Paket",
]


def _tr_title(metin: str) -> str:
    if not metin:
        return ""
    kelimeler = metin.split(" ")
    sonuc = []
    for kelime in kelimeler:
        if not kelime:
            sonuc.append("")
            continue
        ilk = "İ" if kelime[0] == "i" else "I" if kelime[0] == "ı" else kelime[0].upper()
        kalan = kelime[1:].replace("İ", "i").replace("I", "ı").lower()
        sonuc.append(ilk + kalan)
    return " ".join(sonuc)


def _tr_upper(metin: str) -> str:
    return str(metin or "").replace("i", "İ").replace("ı", "I").upper()


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {
        row[1]
        for row in conn.execute(f'PRAGMA table_info("{tablo_adi}")').fetchall()
    }


def _stok_kolonlarini_sagla(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS StokKarti (
            Id INTEGER PRIMARY KEY AUTOINCREMENT,
            StokKod TEXT NOT NULL UNIQUE,
            StokAd TEXT NOT NULL,
            Birim TEXT DEFAULT 'Adet',
            StokTuru TEXT DEFAULT ''
        )
        """
    )
    cols = _tablo_kolonlari(conn, "StokKarti")
    ek_kolonlar = {
        "Birim": "ALTER TABLE StokKarti ADD COLUMN Birim TEXT DEFAULT 'Adet'",
        "StokTuru": "ALTER TABLE StokKarti ADD COLUMN StokTuru TEXT DEFAULT ''",
    }
    for kolon, sql in ek_kolonlar.items():
        if kolon not in cols:
            cur.execute(sql)


def _stok_kolon_haritasi(conn: sqlite3.Connection) -> dict[str, str]:
    cols = _tablo_kolonlari(conn, "StokKarti")
    id_kolon = "Id" if "Id" in cols else "StokID" if "StokID" in cols else "rowid"
    kod_kolon = "StokKod" if "StokKod" in cols else "StokKodu"
    ad_kolon = "StokAd" if "StokAd" in cols else "StokAdi"
    tur_kolon = "StokTuru" if "StokTuru" in cols else ""
    birim_kolon = "Birim" if "Birim" in cols else ""
    return {
        "id": id_kolon,
        "kod": kod_kolon,
        "ad": ad_kolon,
        "tur": tur_kolon,
        "birim": birim_kolon,
    }


@contextmanager
def db_connect():
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    try:
        _stok_kolonlarini_sagla(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_son_numara(prefix: str = PREFIX) -> int:
    try:
        with db_connect() as conn:
            m = _stok_kolon_haritasi(conn)
            row = conn.execute(
                f"""
                SELECT {m['kod']}
                FROM StokKarti
                WHERE {m['kod']} LIKE ?
                ORDER BY LENGTH({m['kod']}) DESC, {m['kod']} DESC
                LIMIT 1
                """,
                (f"{prefix}%",),
            ).fetchone()
            if row and row[0]:
                parca = str(row[0]).split("-")
                if len(parca) > 1 and parca[1].isdigit():
                    return int(parca[1])
        return 0
    except Exception:
        return 0


def siradaki_stok_kodu_uret(prefix: str = PREFIX) -> str:
    return f"{prefix}{get_son_numara(prefix) + 1:04d}"


def stok_kayitlarini_getir(arama: str = "") -> list[dict[str, str]]:
    aranan = str(arama or "").strip().casefold()
    kelimeler = [k for k in aranan.split() if k]

    with db_connect() as conn:
        m = _stok_kolon_haritasi(conn)
        birim_sel = m["birim"] if m["birim"] else "'Adet'"
        tur_sel = m["tur"] if m["tur"] else "''"
        rows = conn.execute(
            f"""
            SELECT
                {m['kod']} AS StokKod,
                {m['ad']} AS StokAd,
                {birim_sel} AS Birim,
                {tur_sel} AS StokTuru
            FROM StokKarti
            ORDER BY {m['kod']} DESC
            """
        ).fetchall()

    sonuc = []
    for r in rows:
        kayit = {
            "StokKod": str(r["StokKod"] or "").strip(),
            "StokAd": str(r["StokAd"] or "").strip(),
            "Birim": str(r["Birim"] or "Adet").strip() or "Adet",
            "StokTuru": str(r["StokTuru"] or "").strip(),
        }
        if kelimeler:
            birlesik = " ".join(kayit.values()).casefold()
            if not all(k in birlesik for k in kelimeler):
                continue
        sonuc.append(kayit)
    return sonuc


def stok_onerileri_ve_birimleri_getir():
    kayitlar = stok_kayitlarini_getir("")
    birimler = list(VARSAYILAN_BIRIMLER)
    turler = []
    for k in kayitlar:
        if k["Birim"] and k["Birim"] not in birimler:
            birimler.append(k["Birim"])
        if k["StokTuru"] and k["StokTuru"] not in turler:
            turler.append(k["StokTuru"])
    return kayitlar, birimler, sorted(set(turler), key=lambda s: s.casefold())


def _stok_adi_koddan_bul(stok_kodu: str) -> str:
    kod = _tr_upper(str(stok_kodu or "").strip())
    if not kod:
        return ""
    try:
        with db_connect() as conn:
            m = _stok_kolon_haritasi(conn)
            row = conn.execute(
                f"SELECT {m['ad']} FROM StokKarti WHERE {m['kod']} = ? COLLATE NOCASE",
                (kod,),
            ).fetchone()
            if row and row[0]:
                return _tr_title(str(row[0]).strip())
    except Exception:
        pass
    return ""


def stok_karti_ekle(kod: str, ad: str, birim: str, tur: str) -> tuple[bool, str]:
    kodu = _tr_upper(str(kod or "").strip())
    adi = _tr_title(str(ad or "").strip())
    turu = _tr_title(str(tur or "").strip())
    birim_adi = _tr_title(str(birim or "").strip()) or "Adet"

    if not adi:
        return False, "Stok Adı Boş Bırakılamaz!"

    with db_connect() as conn:
        m = _stok_kolon_haritasi(conn)
        cur = conn.cursor()

        if not kodu:
            kodu = siradaki_stok_kodu_uret()

        mevcut_kod = cur.execute(
            f"SELECT {m['kod']} FROM StokKarti WHERE {m['kod']} = ? COLLATE NOCASE",
            (kodu,),
        ).fetchone()
        if mevcut_kod:
            return False, f"'{kodu}' koduna sahip stok zaten kayıtlı!"

        mevcut_ad = cur.execute(
            f"SELECT {m['ad']} FROM StokKarti WHERE {m['ad']} = ? COLLATE NOCASE",
            (adi,),
        ).fetchone()
        if mevcut_ad:
            return False, f"'{adi}' isminde bir stok zaten kayıtlı!"

        alanlar = [(m["kod"], kodu), (m["ad"], adi)]
        if m["birim"]:
            alanlar.append((m["birim"], birim_adi))
        if m["tur"]:
            alanlar.append((m["tur"], turu))

        cols = [col for col, _ in alanlar]
        vals = [val for _, val in alanlar]
        placeholders = ", ".join("?" for _ in cols)
        cur.execute(
            f"INSERT INTO StokKarti ({', '.join(cols)}) VALUES ({placeholders})",
            tuple(vals),
        )

    return True, f"Stok Kartı Başarıyla Eklendi ({kodu})."


def stok_karti_guncelle(
    hedef_kod: str,
    yeni_kod: str,
    yeni_ad: str,
    yeni_birim: str,
    yeni_tur: str,
) -> tuple[bool, str]:
    eski_kod = _tr_upper(str(hedef_kod or "").strip())
    kod_son = _tr_upper(str(yeni_kod or "").strip()) or eski_kod
    adi_son = _tr_title(str(yeni_ad or "").strip())
    tur_son = _tr_title(str(yeni_tur or "").strip())
    birim_son = _tr_title(str(yeni_birim or "").strip()) or "Adet"

    if not eski_kod:
        return False, "Lütfen güncellenecek kaydı seçin!"
    if not adi_son:
        return False, "Stok Adı Boş Bırakılamaz!"

    with db_connect() as conn:
        m = _stok_kolon_haritasi(conn)
        cur = conn.cursor()

        mevcut = cur.execute(
            f"SELECT {m['kod']} FROM StokKarti WHERE {m['kod']} = ? COLLATE NOCASE",
            (eski_kod,),
        ).fetchone()
        if not mevcut:
            return False, f"'{eski_kod}' kodlu stok bulunamadı."

        cakisan_kod = cur.execute(
            f"""
            SELECT {m['kod']}
            FROM StokKarti
            WHERE {m['kod']} = ? COLLATE NOCASE
              AND {m['kod']} != ? COLLATE NOCASE
            """,
            (kod_son, eski_kod),
        ).fetchone()
        if cakisan_kod:
            return False, f"'{kod_son}' kodu başka stokta kullanılıyor!"

        cakisan_ad = cur.execute(
            f"""
            SELECT {m['kod']}
            FROM StokKarti
            WHERE {m['ad']} = ? COLLATE NOCASE
              AND {m['kod']} != ? COLLATE NOCASE
            """,
            (adi_son, eski_kod),
        ).fetchone()
        if cakisan_ad:
            return False, f"'{adi_son}' isminde başka bir stok var!"

        set_clauses = [f"{m['kod']} = ?", f"{m['ad']} = ?"]
        params: list[Any] = [kod_son, adi_son]
        if m["birim"]:
            set_clauses.append(f"{m['birim']} = ?")
            params.append(birim_son)
        if m["tur"]:
            set_clauses.append(f"{m['tur']} = ?")
            params.append(tur_son)
        params.append(eski_kod)

        cur.execute(
            f"UPDATE StokKarti SET {', '.join(set_clauses)} WHERE {m['kod']} = ? COLLATE NOCASE",
            tuple(params),
        )

    return True, "Stok Kartı Başarıyla Güncellendi."


def stok_karti_sil(stok_kodu: str, stok_adi: str = "") -> tuple[bool, str]:
    kod = _tr_upper(str(stok_kodu or "").strip())
    if not kod:
        return False, "Lütfen silinecek kaydı seçin!"

    isim = _tr_title(str(stok_adi or "").strip()) or _stok_adi_koddan_bul(kod) or kod

    try:
        with db_connect() as conn:
            m = _stok_kolon_haritasi(conn)
            cur = conn.cursor()
            silinen = cur.execute(
                f"DELETE FROM StokKarti WHERE {m['kod']} = ? COLLATE NOCASE",
                (kod,),
            ).rowcount
            if silinen == 0:
                return False, f"'{isim}' isimli kayıt bulunamadı."
        return True, f"'{isim}' isimli stok kartı silindi."
    except sqlite3.IntegrityError:
        return (
            False,
            f"'{isim}' stok kartı hareket veya fatura kayıtlarında kullanıldığı için silinemez.",
        )


def _kaydi_forma_aktar(secilen_kayit: dict[str, str], sayac: int) -> None:
    st.session_state.sk_secili_kod = secilen_kayit["StokKod"]
    st.session_state.sk_secili_ad = secilen_kayit["StokAd"]
    st.session_state.sk_sil_onay_kodu = None
    st.session_state.sk_sil_onay_ad = ""
    st.session_state.sk_otomatik_kod_aktif = False
    st.session_state.sk_kod = secilen_kayit["StokKod"]
    st.session_state.sk_ad = secilen_kayit["StokAd"]
    st.session_state.sk_birim_secili = secilen_kayit["Birim"] or "Adet"
    st.session_state.sk_tur = secilen_kayit["StokTuru"]
    st.session_state.sk_form_sayac = sayac + 1

    for anahtar in list(st.session_state.keys()):
        if anahtar.startswith((
            "sk_kod_",
            "sk_ad_",
            "sk_birim_",
            "sk_tur_",
            "sk_tablo_sec_",
        )):
            del st.session_state[anahtar]


def _form_sifirla() -> None:
    st.session_state.sk_secili_kod = None
    st.session_state.sk_secili_ad = ""
    st.session_state.sk_sil_onay_kodu = None
    st.session_state.sk_sil_onay_ad = ""
    st.session_state.sk_kod = ""
    st.session_state.sk_ad = ""
    st.session_state.sk_birim_secili = "Adet"
    st.session_state.sk_tur = ""
    st.session_state.sk_otomatik_kod_aktif = False
    st.session_state.sk_aktif_arama = ""
    st.session_state.sk_form_sayac = st.session_state.get("sk_form_sayac", 0) + 1

    temizlenecek_on_ekler = (
        "sk_kod_",
        "sk_ad_",
        "sk_birim_",
        "sk_tur_",
        "sk_oneri_",
        "sk_listele_btn_",
        "sk_tablo_sec_",
        "sk_csv_",
        "sk_aktar_",
    )
    for anahtar in list(st.session_state.keys()):
        if anahtar.startswith(temizlenecek_on_ekler):
            del st.session_state[anahtar]


def _stok_adi_degisti_callback(ad_key: str, kod_key: str) -> None:
    if st.session_state.get("sk_secili_kod"):
        return
    ad_metin = str(st.session_state.get(ad_key) or "").strip()
    kod_metin = str(st.session_state.get(kod_key) or "").strip()
    otomatik_aktif = bool(st.session_state.get("sk_otomatik_kod_aktif", False))

    if ad_metin and not kod_metin:
        yeni_kod = siradaki_stok_kodu_uret()
        st.session_state[kod_key] = yeni_kod
        st.session_state.sk_kod = yeni_kod
        st.session_state.sk_otomatik_kod_aktif = True
    elif not ad_metin and otomatik_aktif:
        st.session_state[kod_key] = ""
        st.session_state.sk_kod = ""
        st.session_state.sk_otomatik_kod_aktif = False


def stok_karti_bileseni() -> None:
    st.subheader("Stok Kartı Yönetimi")

    st.markdown(
        """
        <style>
        .sk-buton-hiza {
            margin-top: 0.45rem;
        }
        @media (max-width: 768px) {
            [data-testid="stHorizontalBlock"] {
                flex-wrap: wrap !important;
                gap: 0.4rem !important;
            }
            [data-testid="stHorizontalBlock"] > [data-testid="column"] {
                min-width: 100% !important;
                width: 100% !important;
                flex: 1 1 100% !important;
            }
            .sk-buton-satiri {
                display: flex !important;
                flex-direction: row !important;
                gap: 0.3rem !important;
                width: 100% !important;
                margin-top: 0.25rem !important;
            }
            .sk-buton-satiri > div {
                flex: 1 1 0 !important;
                min-width: 0 !important;
            }
            .stButton > button {
                padding: 0.28rem 0.25rem !important;
                font-size: 0.75rem !important;
                min-height: 2.1rem !important;
                white-space: nowrap !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if "sk_form_sayac" not in st.session_state:
        _form_sifirla()

    sayac = st.session_state.sk_form_sayac
    secili_kod = st.session_state.get("sk_secili_kod")
    sil_onay_kodu = st.session_state.get("sk_sil_onay_kodu")
    sil_onay_ad = str(st.session_state.get("sk_sil_onay_ad") or "").strip()

    kod_key = f"sk_kod_{sayac}"
    ad_key = f"sk_ad_{sayac}"
    birim_key = f"sk_birim_{sayac}"
    tur_key = f"sk_tur_{sayac}"

    try:
        _, birimler, _ = stok_onerileri_ve_birimleri_getir()
    except Exception as exc:
        st.error(f"Stok kayıtları okunamadı: {exc}")
        return

    birim_secenekleri = list(birimler)
    mevcut_birim = str(st.session_state.get("sk_birim_secili", "Adet")).strip() or "Adet"
    if mevcut_birim not in birim_secenekleri:
        birim_secenekleri.append(mevcut_birim)

    if ad_key not in st.session_state:
        st.session_state[ad_key] = str(st.session_state.get("sk_ad") or "")
    if kod_key not in st.session_state:
        st.session_state[kod_key] = str(st.session_state.get("sk_kod") or "")
    if birim_key not in st.session_state:
        st.session_state[birim_key] = mevcut_birim
    if tur_key not in st.session_state:
        st.session_state[tur_key] = str(st.session_state.get("sk_tur") or "")

    mevcut_ad = str(st.session_state.get(ad_key) or "").strip()
    mevcut_kod = str(st.session_state.get(kod_key) or "").strip()

    if not secili_kod and mevcut_ad and not mevcut_kod:
        yeni_kod = siradaki_stok_kodu_uret()
        st.session_state[kod_key] = yeni_kod
        st.session_state.sk_kod = yeni_kod
        st.session_state.sk_otomatik_kod_aktif = True

    ust1, ust2 = st.columns([3.0, 1.0])
    with ust1:
        if secili_kod:
            aktif_ad = (
                st.session_state.get(ad_key)
                or st.session_state.get("sk_secili_ad")
                or _stok_adi_koddan_bul(secili_kod)
                or "Stok"
            )
            st.info(f"Seçili Stok Kartı: **{aktif_ad}** — Güncelle veya Sil yapabilirsiniz.")
        else:
            st.caption("Stok adını yazdığınızda stok kodu otomatik üretilir.")
    with ust2:
        if st.button("🧹 Temizle", width="stretch", key="sk_temizle_btn"):
            _form_sifirla()
            st.rerun()

    f1, f2 = st.columns([1.2, 2.8])
    with f1:
        kod_giris = st.text_input("Stok Kodu", key=kod_key)
    with f2:
        ad_giris = st.text_input(
            "Stok Adı *",
            key=ad_key,
            on_change=_stok_adi_degisti_callback,
            args=(ad_key, kod_key),
        )

    f3, f4 = st.columns([1.2, 2.8])
    with f3:
        birim_giris = st.selectbox(
            "Birim",
            options=birim_secenekleri,
            index=birim_secenekleri.index(st.session_state[birim_key]),
            key=birim_key,
        )
    with f4:
        tur_giris = st.text_input("Stok Türü", key=tur_key)

    st.session_state.sk_kod = kod_giris
    st.session_state.sk_ad = ad_giris
    st.session_state.sk_birim_secili = birim_giris
    st.session_state.sk_tur = tur_giris

    if not secili_kod and str(kod_giris or "").strip().startswith(PREFIX):
        st.session_state.sk_otomatik_kod_aktif = True

    with st.container():
        st.markdown('<span class="sk-buton-grubu"></span>', unsafe_allow_html=True)
        b1, b2, b3 = st.columns(3)
        with b1:
            if st.button("💾 Kaydet", type="primary", width="stretch", key="sk_kaydet_btn"):
                ok, msg = stok_karti_ekle(kod_giris, ad_giris, birim_giris, tur_giris)
                if ok:
                    st.success(msg)
                    _form_sifirla()
                    st.rerun()
                else:
                    st.error(msg)
        with b2:
            if st.button("✏️ Güncelle", width="stretch", key="sk_guncelle_btn"):
                hedef = secili_kod or kod_giris
                ok, msg = stok_karti_guncelle(hedef, kod_giris, ad_giris, birim_giris, tur_giris)
                if ok:
                    st.success(msg)
                    _form_sifirla()
                    st.rerun()
                else:
                    st.error(msg)
        with b3:
            if st.button("🗑️ Sil", width="stretch", key="sk_sil_btn"):
                hedef_kod = _tr_upper(str(secili_kod or kod_giris or "").strip())
                if not hedef_kod:
                    st.error("Lütfen silinecek stok kaydını seçin!")
                else:
                    hedef_ad = (
                        st.session_state.get("sk_secili_ad")
                        or ad_giris
                        or _stok_adi_koddan_bul(hedef_kod)
                        or "Stok"
                    )
                    st.session_state.sk_sil_onay_kodu = hedef_kod
                    st.session_state.sk_sil_onay_ad = hedef_ad
                    st.rerun()

    if sil_onay_kodu:
        silinecek_isim = sil_onay_ad or _stok_adi_koddan_bul(sil_onay_kodu) or "Stok"
        with st.container(border=True):
            st.warning(f"**{silinecek_isim}** stok kartını silmek istediğinize emin misiniz?")
            onay_col1, onay_col2 = st.columns(2)
            with onay_col1:
                if st.button("✅ Evet, Sil", type="primary", width="stretch", key="sk_sil_evet_btn"):
                    ok, msg = stok_karti_sil(sil_onay_kodu, silinecek_isim)
                    st.session_state.sk_sil_onay_kodu = None
                    st.session_state.sk_sil_onay_ad = ""
                    if ok:
                        st.success(msg)
                        _form_sifirla()
                        st.rerun()
                    else:
                        st.error(msg)
            with onay_col2:
                if st.button("❌ Vazgeç", width="stretch", key="sk_sil_vazgec_btn"):
                    st.session_state.sk_sil_onay_kodu = None
                    st.session_state.sk_sil_onay_ad = ""
                    st.rerun()

    # ========================================================
    # STOK LİSTESİ VE SEÇİM
    # ========================================================

    st.divider()
    st.markdown("#### Stok Kartı Listesi")

    try:
        tum_kayitlar = stok_kayitlarini_getir("")
    except Exception as exc:
        st.error(f"Stok kayıtları okunamadı: {exc}")
        return

    oneri_sec_key = f"sk_oneri_{sayac}"
    aktif_filtre = str(st.session_state.get("sk_aktif_arama") or "").strip()

    stok_secenek_map: dict[str, dict[str, str]] = {}
    stok_secenek_listesi = ["— Stok Kartı Seçin —"]
    for k in tum_kayitlar:
        etiket = f"{k['StokKod']} • {k['StokAd']}"
        if k["StokTuru"]:
            etiket += f" ({k['StokTuru']})"
        temel = etiket
        ek = 2
        while etiket in stok_secenek_map:
            etiket = f"{temel} [{ek}]"
            ek += 1
        stok_secenek_map[etiket] = k
        stok_secenek_listesi.append(etiket)

    secilen_stok_etiket = st.selectbox(
        "Kayıtlı Stoklardan Seç",
        options=stok_secenek_listesi,
        index=0,
        key=oneri_sec_key,
    )

    if secilen_stok_etiket != "— Stok Kartı Seçin —":
        secilen_k = stok_secenek_map[secilen_stok_etiket]
        st.session_state.sk_aktif_arama = secilen_k["StokKod"]
        st.session_state.sk_form_sayac = sayac + 1
        for anahtar in list(st.session_state.keys()):
            if anahtar.startswith(("sk_oneri_", "sk_listele_btn_")):
                del st.session_state[anahtar]
        st.rerun()

    if aktif_filtre:
        if st.button("📋 Tümünü Göster", width="stretch", key=f"sk_listele_btn_{sayac}"):
            st.session_state.sk_aktif_arama = ""
            st.session_state.sk_form_sayac = sayac + 1
            for anahtar in list(st.session_state.keys()):
                if anahtar.startswith(("sk_oneri_", "sk_listele_btn_")):
                    del st.session_state[anahtar]
            st.rerun()

    kayitlar = stok_kayitlarini_getir(arama=aktif_filtre) if aktif_filtre else tum_kayitlar

    st.metric("Toplam Stok Sayısı", len(kayitlar))

    tablo_satirlari = [
        {
            "Sıra": idx,
            "Stok Kodu": k["StokKod"],
            "Stok Adı": k["StokAd"],
            "Birim": k["Birim"],
            "Stok Türü": k["StokTuru"],
        }
        for idx, k in enumerate(kayitlar, start=1)
    ]

    if tablo_satirlari:
        st.dataframe(tablo_satirlari, width="stretch", hide_index=True)
    else:
        st.info("Gösterilecek stok kaydı bulunamadı.")

    # ========================================================
    # CSV İNDİR
    # ========================================================

    csv_buf = io.StringIO()
    yazici = csv.writer(csv_buf, delimiter=";")
    yazici.writerow(["Sıra", "Stok Kodu", "Stok Adı", "Birim", "Stok Türü"])
    for r in tablo_satirlari:
        yazici.writerow(list(r.values()))

    st.download_button(
        "📥 Stok Listesini CSV İndir",
        data=csv_buf.getvalue().encode("utf-8-sig"),
        file_name="Stok_Karti_Listesi.csv",
        mime="text/csv",
        width="stretch",
        key=f"sk_csv_{sayac}",
    )

    # ========================================================
    # TABLODAN KAYIT SEÇME
    # ========================================================

    st.divider()
    st.markdown("#### Kayıt Düzenleme ve Silme")

    kayit_secin_etiket = "— Kayıt Seçin —"
    stok_secim_listesi: dict[str, dict[str, str]] = {}
    secenekler = [kayit_secin_etiket]

    for k in kayitlar:
        etiket = k["StokAd"]
        if etiket in stok_secim_listesi:
            etiket = f"{etiket} ({k['Birim']})"
        temel_etiket = etiket
        sayi = 2
        while etiket in stok_secim_listesi:
            etiket = f"{temel_etiket} ({sayi})"
            sayi += 1
        stok_secim_listesi[etiket] = k
        secenekler.append(etiket)

    tablo_sec_key = f"sk_tablo_sec_{sayac}"
    secilen_satir_etiket = st.selectbox(
        "Düzenlemek veya Silmek İçin Kayıt Seçin",
        options=secenekler,
        index=0,
        key=tablo_sec_key,
    )

    if st.button("📌 Seçili Kaydı Forma Aktar", width="stretch", key=f"sk_aktar_{sayac}"):
        if secilen_satir_etiket == kayit_secin_etiket:
            st.warning("Lütfen önce listeden bir stok adı seçin.")
        else:
            secilen_kayit = stok_secim_listesi.get(secilen_satir_etiket)
            if secilen_kayit is None:
                st.error("Seçilen stok kaydı bulunamadı.")
            else:
                _kaydi_forma_aktar(secilen_kayit, sayac)
                st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="Stok Kartı Yönetimi",
        page_icon="📦",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    stok_karti_bileseni()


if __name__ == "__main__":
    main()