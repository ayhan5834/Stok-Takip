# -*- coding: utf-8 -*-
"""
MusteriCarileri.py mantığını temel alan Streamlit uyumlu Cari Hesaplar modülü.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "Veritabani.db"

CARI_GRUPLARI = ["GENEL", "TEDARİKÇİ", "MÜŞTERİ", "MERMER / GRANİT", "DİĞER"]


@contextmanager
def _db_baglan():
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS Musteriler (
                Id INTEGER PRIMARY KEY AUTOINCREMENT,
                CariKod TEXT NOT NULL UNIQUE,
                Grubu TEXT DEFAULT 'GENEL',
                Unvan TEXT NOT NULL,
                VergiDairesi TEXT DEFAULT '',
                VergiNo TEXT DEFAULT '',
                Telefon TEXT DEFAULT '',
                Eposta TEXT DEFAULT '',
                Mahalle TEXT DEFAULT '',
                Cadde TEXT DEFAULT '',
                Sokak TEXT DEFAULT '',
                KapiNo TEXT DEFAULT '',
                Ilce TEXT DEFAULT '',
                Il TEXT DEFAULT '',
                Yetkili TEXT DEFAULT ''
            )"""
        )
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {r["name"] for r in conn.execute(f'PRAGMA table_info("{tablo_adi}")')}


def sonraki_cari_kodu_uret() -> str:
    with _db_baglan() as conn:
        rows = conn.execute("SELECT CariKod FROM Musteriler").fetchall()
    max_no = 0
    for r in rows:
        kod = str(r["CariKod"] or "").strip().upper()
        if kod.startswith("CR-"):
            parca = kod.replace("CR-", "").strip()
            if parca.isdigit():
                max_no = max(max_no, int(parca))
    return f"CR-{max_no + 1:04d}"


def carileri_getir(arama: str = "", grup: str = "Tümü") -> list[dict[str, Any]]:
    arama_temiz = str(arama or "").strip().casefold()
    with _db_baglan() as conn:
        cols = _tablo_kolonlari(conn, "Musteriler")
        grup_sec = "COALESCE(Grubu, 'GENEL') AS Grubu" if "Grubu" in cols else "'GENEL' AS Grubu"
        sql = f"""
            SELECT Id, CariKod, {grup_sec}, Unvan,
                   COALESCE(VergiDairesi, '') AS VergiDairesi,
                   COALESCE(VergiNo, '') AS VergiNo,
                   COALESCE(Telefon, '') AS Telefon,
                   COALESCE(Eposta, '') AS Eposta,
                   COALESCE(Mahalle, '') AS Mahalle,
                   COALESCE(Cadde, '') AS Cadde,
                   COALESCE(Sokak, '') AS Sokak,
                   COALESCE(KapiNo, '') AS KapiNo,
                   COALESCE(Ilce, '') AS Ilce,
                   COALESCE(Il, '') AS Il,
                   COALESCE(Yetkili, '') AS Yetkili
            FROM Musteriler
            ORDER BY Unvan COLLATE NOCASE, Id DESC
        """
        rows = [dict(r) for r in conn.execute(sql).fetchall()]

    sonuc = []
    for row in rows:
        if grup != "Tümü" and str(row.get("Grubu") or "GENEL").strip() != grup:
            continue
        if arama_temiz:
            alanlar = " ".join(
                str(row.get(k) or "")
                for k in ("CariKod", "Unvan", "VergiNo", "Telefon", "Yetkili", "Ilce", "Il")
            ).casefold()
            if arama_temiz not in alanlar:
                continue
        adres_parcalari = [
            str(row.get(k) or "").strip()
            for k in ("Mahalle", "Cadde", "Sokak", "KapiNo", "Ilce", "Il")
            if str(row.get(k) or "").strip()
        ]
        row["Adres"] = ", ".join(adres_parcalari)
        sonuc.append(row)
    return sonuc


def cari_kaydet(veri: dict[str, str], kayit_id: int | None = None) -> None:
    cari_kod = str(veri.get("CariKod") or "").strip().upper()
    unvan = str(veri.get("Unvan") or "").strip()
    if not cari_kod:
        raise ValueError("Cari kodu boş olamaz.")
    if not unvan:
        raise ValueError("Ticari ünvan boş olamaz.")

    with _db_baglan() as conn:
        cols = _tablo_kolonlari(conn, "Musteriler")
        if kayit_id is None:
            mevcut = conn.execute(
                "SELECT Id FROM Musteriler WHERE LOWER(TRIM(CariKod)) = LOWER(?)",
                (cari_kod,),
            ).fetchone()
            if mevcut:
                raise ValueError(f"'{cari_kod}' cari kodu zaten kayıtlı.")

            alan_degerleri = [
                ("CariKod", cari_kod),
                ("Grubu", str(veri.get("Grubu") or "GENEL").strip()),
                ("Unvan", unvan),
                ("VergiDairesi", str(veri.get("VergiDairesi") or "").strip()),
                ("VergiNo", str(veri.get("VergiNo") or "").strip()),
                ("Telefon", str(veri.get("Telefon") or "").strip()),
                ("Eposta", str(veri.get("Eposta") or "").strip()),
                ("Mahalle", str(veri.get("Mahalle") or "").strip()),
                ("Cadde", str(veri.get("Cadde") or "").strip()),
                ("Sokak", str(veri.get("Sokak") or "").strip()),
                ("KapiNo", str(veri.get("KapiNo") or "").strip()),
                ("Ilce", str(veri.get("Ilce") or "").strip()),
                ("Il", str(veri.get("Il") or "").strip()),
                ("Yetkili", str(veri.get("Yetkili") or "").strip()),
            ]
            aktif = [(k, v) for k, v in alan_degerleri if k in cols]
            placeholders = ", ".join("?" for _ in aktif)
            kolon_listesi = ", ".join(k for k, _ in aktif)
            conn.execute(
                f"INSERT INTO Musteriler ({kolon_listesi}) VALUES ({placeholders})",
                tuple(v for _, v in aktif),
            )
        else:
            mevcut = conn.execute(
                "SELECT Id FROM Musteriler WHERE LOWER(TRIM(CariKod)) = LOWER(?) AND Id <> ?",
                (cari_kod, int(kayit_id)),
            ).fetchone()
            if mevcut:
                raise ValueError(f"'{cari_kod}' cari kodu başka bir kayıt tarafından kullanılıyor.")

            alan_degerleri = [
                ("CariKod", cari_kod),
                ("Grubu", str(veri.get("Grubu") or "GENEL").strip()),
                ("Unvan", unvan),
                ("VergiDairesi", str(veri.get("VergiDairesi") or "").strip()),
                ("VergiNo", str(veri.get("VergiNo") or "").strip()),
                ("Telefon", str(veri.get("Telefon") or "").strip()),
                ("Eposta", str(veri.get("Eposta") or "").strip()),
                ("Mahalle", str(veri.get("Mahalle") or "").strip()),
                ("Cadde", str(veri.get("Cadde") or "").strip()),
                ("Sokak", str(veri.get("Sokak") or "").strip()),
                ("KapiNo", str(veri.get("KapiNo") or "").strip()),
                ("Ilce", str(veri.get("Ilce") or "").strip()),
                ("Il", str(veri.get("Il") or "").strip()),
                ("Yetkili", str(veri.get("Yetkili") or "").strip()),
            ]
            aktif = [(k, v) for k, v in alan_degerleri if k in cols]
            set_ifadesi = ", ".join(f"{k} = ?" for k, _ in aktif)
            cur = conn.execute(
                f"UPDATE Musteriler SET {set_ifadesi} WHERE Id = ?",
                (*tuple(v for _, v in aktif), int(kayit_id)),
            )
            if cur.rowcount == 0:
                raise ValueError("Güncellenecek cari kayıt bulunamadı.")


def cari_sil(kayit_id: int) -> None:
    with _db_baglan() as conn:
        try:
            cur = conn.execute("DELETE FROM Musteriler WHERE Id = ?", (int(kayit_id),))
            if cur.rowcount == 0:
                raise ValueError("Silinecek cari kayıt bulunamadı.")
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "Bu cariye bağlı fatura, ödeme veya hareket kayıtları olduğu için silinemez."
            ) from exc


def musteri_carileri_bileseni():
    st.subheader("Cari Hesaplar (Müşteri / Tedarikçi)")

    with st.expander("Yeni Cari Hesap Ekle", expanded=False):
        with st.form("yeni_cari_formu", clear_on_submit=True):
            c1, c2, c3 = st.columns(3)
            with c1:
                y_kod = st.text_input("Cari Kodu", value=sonraki_cari_kodu_uret())
            with c2:
                y_grup = st.selectbox("Grubu", options=CARI_GRUPLARI)
            with c3:
                y_yetkili = st.text_input("Yetkili Kişi")

            y_unvan = st.text_input("Ticari Ünvan *", placeholder="Firma veya kişi adı")

            c4, c5, c6 = st.columns(3)
            with c4:
                y_vd = st.text_input("Vergi Dairesi")
            with c5:
                y_vn = st.text_input("Vergi No / TCKN")
            with c6:
                y_tel = st.text_input("Telefon")

            c7, c8, c9 = st.columns(3)
            with c7:
                y_eposta = st.text_input("E-Posta")
            with c8:
                y_ilce = st.text_input("İlçe")
            with c9:
                y_il = st.text_input("İl")

            c10, c11, c12, c13 = st.columns([2, 2, 2, 1])
            with c10:
                y_mah = st.text_input("Mahalle")
            with c11:
                y_cad = st.text_input("Cadde")
            with c12:
                y_sok = st.text_input("Sokak")
            with c13:
                y_kapino = st.text_input("Kapı No")

            if st.form_submit_button("Cari Hesabı Kaydet", type="primary", width="stretch"):
                try:
                    cari_kaydet({
                        "CariKod": y_kod,
                        "Grubu": y_grup,
                        "Unvan": y_unvan,
                        "VergiDairesi": y_vd,
                        "VergiNo": y_vn,
                        "Telefon": y_tel,
                        "Eposta": y_eposta,
                        "Mahalle": y_mah,
                        "Cadde": y_cad,
                        "Sokak": y_sok,
                        "KapiNo": y_kapino,
                        "Ilce": y_ilce,
                        "Il": y_il,
                        "Yetkili": y_yetkili,
                    })
                    st.success("Yeni cari hesap kaydedildi.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    f1, f2 = st.columns([2, 1])
    with f1:
        arama = st.text_input("Cari Ara", placeholder="Ünvan, cari kodu, telefon, il veya ilçe...")
    with f2:
        grup_filtre = st.selectbox("Grup Filtresi", options=["Tümü"] + CARI_GRUPLARI)

    try:
        kayitlar = carileri_getir(arama=arama, grup=grup_filtre)
    except Exception as exc:
        st.error(f"Cari kayıtları okunamadı:\n{exc}")
        return

    st.metric("Listelenen Cari Sayısı", len(kayitlar))

    if kayitlar:
        tablo = [
            {
                "Cari Kodu": k["CariKod"],
                "Grubu": k["Grubu"],
                "Ticari Ünvan": k["Unvan"],
                "Yetkili": k["Yetkili"],
                "Telefon": k["Telefon"],
                "Vergi No": k["VergiNo"],
                "Adres": k["Adres"],
            }
            for k in kayitlar
        ]
        st.dataframe(tablo, width="stretch", hide_index=True)

        secenek_map = {
            f"{k['CariKod']} • {k['Unvan']}": k
            for k in kayitlar
        }
        secili_etiket = st.selectbox("Düzenle / Sil İçin Cari Seçin", options=list(secenek_map.keys()))
        secili = secenek_map[secili_etiket]
        secili_id = int(secili["Id"])

        with st.expander("Seçili Cari Hesabı Düzenle"):
            with st.form("cari_duzenle_formu"):
                d1, d2, d3 = st.columns(3)
                with d1:
                    d_kod = st.text_input("Cari Kodu", value=str(secili["CariKod"] or ""), key="d_cari_kod")
                with d2:
                    mevcut_grup = str(secili["Grubu"] or "GENEL")
                    g_idx = CARI_GRUPLARI.index(mevcut_grup) if mevcut_grup in CARI_GRUPLARI else 0
                    d_grup = st.selectbox("Grubu", options=CARI_GRUPLARI, index=g_idx, key="d_cari_grup")
                with d3:
                    d_yetkili = st.text_input("Yetkili Kişi", value=str(secili["Yetkili"] or ""), key="d_cari_yetkili")

                d_unvan = st.text_input("Ticari Ünvan *", value=str(secili["Unvan"] or ""), key="d_cari_unvan")

                d4, d5, d6 = st.columns(3)
                with d4:
                    d_vd = st.text_input("Vergi Dairesi", value=str(secili["VergiDairesi"] or ""), key="d_cari_vd")
                with d5:
                    d_vn = st.text_input("Vergi No / TCKN", value=str(secili["VergiNo"] or ""), key="d_cari_vn")
                with d6:
                    d_tel = st.text_input("Telefon", value=str(secili["Telefon"] or ""), key="d_cari_tel")

                d7, d8, d9 = st.columns(3)
                with d7:
                    d_eposta = st.text_input("E-Posta", value=str(secili["Eposta"] or ""), key="d_cari_eposta")
                with d8:
                    d_ilce = st.text_input("İlçe", value=str(secili["Ilce"] or ""), key="d_cari_ilce")
                with d9:
                    d_il = st.text_input("İl", value=str(secili["Il"] or ""), key="d_cari_il")

                d10, d11, d12, d13 = st.columns([2, 2, 2, 1])
                with d10:
                    d_mah = st.text_input("Mahalle", value=str(secili["Mahalle"] or ""), key="d_cari_mah")
                with d11:
                    d_cad = st.text_input("Cadde", value=str(secili["Cadde"] or ""), key="d_cari_cad")
                with d12:
                    d_sok = st.text_input("Sokak", value=str(secili["Sokak"] or ""), key="d_cari_sok")
                with d13:
                    d_kapino = st.text_input("Kapı No", value=str(secili["KapiNo"] or ""), key="d_cari_kapino")

                if st.form_submit_button("Değişiklikleri Kaydet", width="stretch"):
                    try:
                        cari_kaydet(
                            {
                                "CariKod": d_kod,
                                "Grubu": d_grup,
                                "Unvan": d_unvan,
                                "VergiDairesi": d_vd,
                                "VergiNo": d_vn,
                                "Telefon": d_tel,
                                "Eposta": d_eposta,
                                "Mahalle": d_mah,
                                "Cadde": d_cad,
                                "Sokak": d_sok,
                                "KapiNo": d_kapino,
                                "Ilce": d_ilce,
                                "Il": d_il,
                                "Yetkili": d_yetkili,
                            },
                            kayit_id=secili_id,
                        )
                        st.success("Cari hesap güncellendi.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        if st.button("Seçili Cari Hesabı Sil", type="secondary", width="stretch"):
            try:
                cari_sil(secili_id)
                st.success("Cari hesap silindi.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
    else:
        st.info("Filtre kriterine uygun cari hesap bulunamadı.")


def main():
    st.set_page_config(
        page_title="Cari Hesaplar",
        page_icon="🏢",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    musteri_carileri_bileseni()


if __name__ == "__main__":
    main()