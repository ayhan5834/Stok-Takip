# -*- coding: utf-8 -*-
"""
StokKarti.py mantığını temel alan Streamlit uyumlu Stok Kartı Yönetim modülü.
mobil_ana_ekran_2.py / mobil_ana_ekran_3.py ile uyumlu `stok_karti_bileseni()` sunar.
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
VARSAYILAN_BIRIMLER = ["Adet", "m2", "mtül", "Kg", "Ton", "Kutu", "Paket"]


def _tr_title(metin: str) -> str:
    """Türkçe karakter uyumlu baş harf büyütme."""
    if not metin:
        return ""
    kelimeler = metin.split(" ")
    sonuc: list[str] = []
    for k in kelimeler:
        if not k:
            sonuc.append("")
            continue
        ilk = "İ" if k[0] == "i" else ("I" if k[0] == "ı" else k[0].upper())
        kalan = k[1:].replace("İ", "i").replace("I", "ı").lower()
        sonuc.append(ilk + kalan)
    return " ".join(sonuc)


def _tr_upper(metin: str) -> str:
    """Türkçe karakter uyumlu büyük harfe çevirme."""
    return str(metin or "").replace("i", "İ").replace("ı", "I").upper()


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {
        row[1]
        for row in conn.execute(f'PRAGMA table_info("{tablo_adi}")').fetchall()
    }


def _stok_kolonlarini_sagla(conn: sqlite3.Connection) -> None:
    """StokKarti tablosunun varlığını ve temel kolonlarını sağlar."""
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

    if "Id" in cols:
        id_kolon = "Id"
    elif "StokID" in cols:
        id_kolon = "StokID"
    else:
        id_kolon = "rowid"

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
    """SQLite bağlantısını yabancı anahtar ve bekleme ayarlarıyla açar."""
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    _stok_kolonlarini_sagla(conn)
    try:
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
                f"SELECT {m['kod']} FROM StokKarti "
                f"WHERE {m['kod']} LIKE ? "
                f"ORDER BY LENGTH({m['kod']}) DESC, {m['kod']} DESC LIMIT 1",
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
    with db_connect() as conn:
        m = _stok_kolon_haritasi(conn)
        birim_sel = m["birim"] if m["birim"] else "'Adet'"
        tur_sel = m["tur"] if m["tur"] else "''"
        rows = conn.execute(
            f"SELECT {m['kod']} AS StokKod, {m['ad']} AS StokAd, "
            f"{birim_sel} AS Birim, {tur_sel} AS StokTuru "
            f"FROM StokKarti ORDER BY {m['kod']} DESC"
        ).fetchall()

    sonuc: list[dict[str, str]] = []
    for r in rows:
        kayit = {
            "StokKod": str(r["StokKod"] or "").strip(),
            "StokAd": str(r["StokAd"] or "").strip(),
            "Birim": (str(r["Birim"] or "Adet").strip() or "Adet"),
            "StokTuru": str(r["StokTuru"] or "").strip(),
        }
        if aranan:
            birlesik = " ".join(kayit.values()).casefold()
            if aranan not in birlesik:
                continue
        sonuc.append(kayit)
    return sonuc


def stok_onerileri_ve_birimleri_getir() -> tuple[list[dict[str, str]], list[str], list[str]]:
    kayitlar = stok_kayitlarini_getir("")
    birimler = list(VARSAYILAN_BIRIMLER)
    turler: list[str] = []

    for k in kayitlar:
        if k["Birim"] and k["Birim"] not in birimler:
            birimler.append(k["Birim"])
        if k["StokTuru"] and k["StokTuru"] not in turler:
            turler.append(k["StokTuru"])

    return kayitlar, birimler, sorted(set(turler), key=lambda s: s.casefold())


def stok_karti_ekle(kod: str, ad: str, birim: str, tur: str) -> tuple[bool, str]:
    kodu = _tr_upper(str(kod or "").strip())
    adi = _tr_title(str(ad or "").strip())
    turu = _tr_title(str(tur or "").strip())
    birim_adi = _tr_title(str(birim or "").strip()) or "Adet"

    if not kodu:
        kodu = siradaki_stok_kodu_uret()

    if not adi:
        return False, "Stok Adı Boş Bırakılamaz!"

    with db_connect() as conn:
        m = _stok_kolon_haritasi(conn)
        cur = conn.cursor()

        if cur.execute(
            f"SELECT {m['kod']} FROM StokKarti WHERE {m['kod']}=? COLLATE NOCASE",
            (kodu,),
        ).fetchone():
            return False, f"'{kodu}' koduna sahip bir stok zaten kayıtlı!"

        if cur.execute(
            f"SELECT {m['ad']} FROM StokKarti WHERE {m['ad']}=? COLLATE NOCASE",
            (adi,),
        ).fetchone():
            return False, f"'{adi}' isminde bir stok zaten kayıtlı!"

        alanlar = [(m["kod"], kodu), (m["ad"], adi)]
        if m["birim"]:
            alanlar.append((m["birim"], birim_adi))
        if m["tur"]:
            alanlar.append((m["tur"], turu))

        cols = [col for col, _ in alanlar if col]
        vals = [val for col, val in alanlar if col]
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
            f"SELECT {m['kod']} FROM StokKarti WHERE {m['kod']}=? COLLATE NOCASE",
            (eski_kod,),
        ).fetchone()
        if not mevcut:
            return False, f"'{eski_kod}' kodlu stok kaydı bulunamadı."

        if kod_son.casefold() != eski_kod.casefold():
            cakisan = cur.execute(
                f"SELECT {m['kod']} FROM StokKarti WHERE {m['kod']}=? COLLATE NOCASE",
                (kod_son,),
            ).fetchone()
            if cakisan:
                return False, f"'{kod_son}' kodu başka bir stokta kullanılıyor!"

        set_clauses = [f"{m['kod']}=?", f"{m['ad']}=?"]
        params: list[Any] = [kod_son, adi_son]

        if m["birim"]:
            set_clauses.append(f"{m['birim']}=?")
            params.append(birim_son)
        if m["tur"]:
            set_clauses.append(f"{m['tur']}=?")
            params.append(tur_son)

        params.append(eski_kod)

        cur.execute(
            f"UPDATE StokKarti SET {', '.join(set_clauses)} WHERE {m['kod']}=? COLLATE NOCASE",
            tuple(params),
        )

    return True, "Kayıt Başarıyla Güncellendi."


def stok_karti_sil(stok_kodu: str) -> tuple[bool, str]:
    kod = _tr_upper(str(stok_kodu or "").strip())
    if not kod:
        return False, "Lütfen silinecek kaydı seçin!"

    try:
        with db_connect() as conn:
            m = _stok_kolon_haritasi(conn)
            cur = conn.cursor()
            silinen = cur.execute(
                f"DELETE FROM StokKarti WHERE {m['kod']}=? COLLATE NOCASE",
                (kod,),
            ).rowcount
            if silinen == 0:
                return False, f"'{kod}' kodlu kayıt bulunamadı."
        return True, f"{kod} kodlu kayıt silindi."
    except sqlite3.IntegrityError:
        return (
            False,
            f"'{kod}' kodlu stok hareket veya fatura kayıtlarında kullanıldığı için silinemez.",
        )


def _form_sifirla() -> None:
    st.session_state.sk_secili_kod = None
    st.session_state.sk_sil_onay_kodu = None
    st.session_state.sk_kod = ""
    st.session_state.sk_otomatik_kod_aktif = False
    st.session_state.sk_ad = ""
    st.session_state.sk_birim_secili = "Adet"
    st.session_state.sk_tur = ""
    st.session_state.sk_form_sayac = st.session_state.get("sk_form_sayac", 0) + 1
    for anahtar in list(st.session_state.keys()):
        if anahtar.startswith(("sk_kod_", "sk_ad_", "sk_birim_", "sk_tur_")):
            del st.session_state[anahtar]


def stok_karti_bileseni() -> None:
    st.subheader("Stok Kartı Yönetimi")

    aktif_ekran_anahtari = st.session_state.get("aktif_ekran")
    sayfa_modu_anahtari = st.session_state.get("sayfa_modu")
    onceki_durum = st.session_state.get("sk_son_ekran_durumu")
    suanki_durum = (sayfa_modu_anahtari, aktif_ekran_anahtari)

    if onceki_durum is not None and onceki_durum != suanki_durum:
        if aktif_ekran_anahtari == "StokKarti" and sayfa_modu_anahtari == "ekran":
            _form_sifirla()
    st.session_state.sk_son_ekran_durumu = suanki_durum

    if "sk_form_sayac" not in st.session_state:
        _form_sifirla()

    sayac = st.session_state.get("sk_form_sayac", 0)
    secili_kod = st.session_state.get("sk_secili_kod")
    sil_onay_kodu = st.session_state.get("sk_sil_onay_kodu")

    kod_key = f"sk_kod_{sayac}"
    ad_key = f"sk_ad_{sayac}"
    birim_key = f"sk_birim_{sayac}"
    tur_key = f"sk_tur_{sayac}"

    oneriler, birimler, _ = stok_onerileri_ve_birimleri_getir()
    birim_secenekleri = list(birimler)
    mevcut_birim = str(st.session_state.get("sk_birim_secili") or "Adet").strip() or "Adet"
    if mevcut_birim not in birim_secenekleri:
        birim_secenekleri.append(mevcut_birim)

    if ad_key not in st.session_state:
        st.session_state[ad_key] = str(st.session_state.get("sk_ad") or "")
    if birim_key not in st.session_state:
        st.session_state[birim_key] = mevcut_birim
    if tur_key not in st.session_state:
        st.session_state[tur_key] = str(st.session_state.get("sk_tur") or "")

    mevcut_ad_degeri = str(st.session_state.get(ad_key) or "").strip()
    mevcut_kod_degeri = str(
        st.session_state.get(kod_key) if kod_key in st.session_state else st.session_state.get("sk_kod") or ""
    ).strip()
    otomatik_uretildi = bool(st.session_state.get("sk_otomatik_kod_aktif", False))

    if kod_key not in st.session_state:
        st.session_state[kod_key] = str(st.session_state.get("sk_kod") or "")

    if not secili_kod:
        if mevcut_ad_degeri and not mevcut_kod_degeri:
            yeni_otomatik_kod = siradaki_stok_kodu_uret()
            st.session_state[kod_key] = yeni_otomatik_kod
            st.session_state.sk_kod = yeni_otomatik_kod
            st.session_state.sk_otomatik_kod_aktif = True
        elif not mevcut_ad_degeri and otomatik_uretildi:
            st.session_state[kod_key] = ""
            st.session_state.sk_kod = ""
            st.session_state.sk_otomatik_kod_aktif = False

    ust1, ust2 = st.columns([3.0, 1.0])
    with ust1:
        if secili_kod:
            st.info(f"Seçili Stok Kartı: **{secili_kod}** (Güncelle veya Sil yapabilirsiniz)")
        else:
            st.caption("Stok adını yazmaya başladığınızda stok kodu otomatik üretilir.")
    with ust2:
        if st.button("🧹 Temizle", use_container_width=True, key="sk_temizle_btn"):
            _form_sifirla()
            st.rerun()

    f1, f2 = st.columns([1.2, 2.8])
    with f1:
        kod_giris = st.text_input(
            "Stok Kodu",
            placeholder=f"Örn: {siradaki_stok_kodu_uret()}",
            key=kod_key,
        )
    with f2:
        ad_giris = st.text_input(
            "Stok Adı *",
            key=ad_key,
        )

    if (
        not secili_kod
        and str(ad_giris or "").strip()
        and not str(kod_giris or "").strip()
        and not st.session_state.get("sk_otomatik_kod_aktif", False)
    ):
        st.session_state.sk_otomatik_kod_aktif = True
        st.rerun()

    f3, f4 = st.columns([1.2, 2.8])
    with f3:
        birim_idx = birim_secenekleri.index(st.session_state[birim_key]) if st.session_state[birim_key] in birim_secenekleri else 0
        birim_giris = st.selectbox(
            "Birim",
            options=birim_secenekleri,
            index=birim_idx,
            key=birim_key,
        )
    with f4:
        tur_giris = st.text_input(
            "Stok Türü",
            key=tur_key,
        )

    st.session_state.sk_kod = kod_giris
    st.session_state.sk_ad = ad_giris
    st.session_state.sk_birim_secili = birim_giris
    st.session_state.sk_tur = tur_giris
    if str(kod_giris or "").strip() and str(kod_giris or "").strip().startswith(PREFIX):
        if not secili_kod:
            st.session_state.sk_otomatik_kod_aktif = True

    b1, b2, b3 = st.columns(3)
    with b1:
        if st.button("💾 Kaydet", type="primary", use_container_width=True, key="sk_kaydet_btn"):
            ok, msg = stok_karti_ekle(kod_giris, ad_giris, birim_giris, tur_giris)
            if ok:
                st.success(msg)
                _form_sifirla()
                st.rerun()
            else:
                st.error(msg)

    with b2:
        if st.button("✏️ Güncelle", use_container_width=True, key="sk_guncelle_btn"):
            hedef = secili_kod or kod_giris
            ok, msg = stok_karti_guncelle(hedef, kod_giris, ad_giris, birim_giris, tur_giris)
            if ok:
                st.success(msg)
                _form_sifirla()
                st.rerun()
            else:
                st.error(msg)

    with b3:
        if st.button("🗑️ Sil", use_container_width=True, key="sk_sil_btn"):
            hedef = _tr_upper(str(secili_kod or kod_giris or "").strip())
            if not hedef:
                st.error("Lütfen silinecek kaydı seçin veya stok kodu girin!")
            else:
                st.session_state.sk_sil_onay_kodu = hedef
                st.rerun()

    if sil_onay_kodu:
        with st.container(border=True):
            st.warning(
                f"**{sil_onay_kodu}** kodlu stok kartını silmek istediğinize emin misiniz?"
            )
            onay_col1, onay_col2 = st.columns(2)
            with onay_col1:
                if st.button(
                    "✅ Evet, Sil",
                    type="primary",
                    use_container_width=True,
                    key="sk_sil_evet_btn",
                ):
                    ok, msg = stok_karti_sil(sil_onay_kodu)
                    st.session_state.sk_sil_onay_kodu = None
                    if ok:
                        st.success(msg)
                        _form_sifirla()
                        st.rerun()
                    else:
                        st.error(msg)
                        st.rerun()
            with onay_col2:
                if st.button(
                    "❌ Vazgeç",
                    use_container_width=True,
                    key="sk_sil_vazgec_btn",
                ):
                    st.session_state.sk_sil_onay_kodu = None
                    st.rerun()

    st.divider()
    st.markdown("#### Stok Kartı Listesi ve Arama")

    arama_metni = st.text_input(
        "Stok Ara (Kod, Ad, Birim veya Tür)",
        value="",
        placeholder="Aramak için yazın veya aşağıdaki hızlı öneriden seçin...",
        key=f"sk_arama_{sayac}",
    )

    if oneriler:
        oneri_secenekleri = ["— Hızlı Öneri Seçin —"] + [
            f"{o['StokKod']} • {o['StokAd']} ({o['Birim']}{' • ' + o['StokTuru'] if o['StokTuru'] else ''})"
            for o in oneriler
        ]
        oneri_kod_map = {
            f"{o['StokKod']} • {o['StokAd']} ({o['Birim']}{' • ' + o['StokTuru'] if o['StokTuru'] else ''})": o
            for o in oneriler
        }
        secilen_oneri = st.selectbox(
            "Kayıtlı Stok Önerileri",
            options=oneri_secenekleri,
            index=0,
            key=f"sk_oneri_{sayac}",
        )
        if secilen_oneri != "— Hızlı Öneri Seçin —":
            kayit_sec = oneri_kod_map[secilen_oneri]
            st.session_state.sk_secili_kod = kayit_sec["StokKod"]
            st.session_state.sk_sil_onay_kodu = None
            st.session_state.sk_otomatik_kod_aktif = False
            st.session_state.sk_kod = kayit_sec["StokKod"]
            st.session_state.sk_ad = kayit_sec["StokAd"]
            st.session_state.sk_birim_secili = kayit_sec["Birim"] or "Adet"
            st.session_state.sk_tur = kayit_sec["StokTuru"]
            st.session_state.sk_form_sayac = sayac + 1
            for anahtar in list(st.session_state.keys()):
                if anahtar.startswith(("sk_kod_", "sk_ad_", "sk_birim_", "sk_tur_")):
                    del st.session_state[anahtar]
            st.rerun()

    try:
        kayitlar = stok_kayitlarini_getir(arama=arama_metni)
    except Exception as exc:
        st.error(f"Stok kayıtları okunamadı:\n{exc}")
        return

    st.metric("Toplam Stok Sayısı", len(kayitlar))

    if kayitlar:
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
        st.dataframe(tablo_satirlari, use_container_width=True, hide_index=True)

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
            use_container_width=True,
            key=f"sk_csv_{sayac}",
        )

        secenek_etiketleri = [
            f"{k['StokKod']} • {k['StokAd']} ({k['Birim']})"
            for k in kayitlar
        ]
        secilen_satir_etiket = st.selectbox(
            "Düzenlemek veya Silmek İçin Kayıt Seçin",
            options=secenek_etiketleri,
            key=f"sk_tablo_sec_{sayac}",
        )
        secilen_kayit = kayitlar[secenek_etiketleri.index(secilen_satir_etiket)]

        if st.button("📌 Seçili Kaydı Forma Aktar", use_container_width=True, key=f"sk_aktar_{sayac}"):
            st.session_state.sk_secili_kod = secilen_kayit["StokKod"]
            st.session_state.sk_sil_onay_kodu = None
            st.session_state.sk_otomatik_kod_aktif = False
            st.session_state.sk_kod = secilen_kayit["StokKod"]
            st.session_state.sk_ad = secilen_kayit["StokAd"]
            st.session_state.sk_birim_secili = secilen_kayit["Birim"] or "Adet"
            st.session_state.sk_tur = secilen_kayit["StokTuru"]
            st.session_state.sk_form_sayac = sayac + 1
            for anahtar in list(st.session_state.keys()):
                if anahtar.startswith(("sk_kod_", "sk_ad_", "sk_birim_", "sk_tur_")):
                    del st.session_state[anahtar]
            st.rerun()
    else:
        st.info("Gösterilecek stok kartı bulunamadı.")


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