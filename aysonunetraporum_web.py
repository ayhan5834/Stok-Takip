# -*- coding: utf-8 -*-
"""Ay Sonu İşletme Kâr / Zarar Raporu ve Gider Yönetimi - Mobil Uyumlu Streamlit Modülü."""
from __future__ import annotations

import html
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent


def _tr_sayi(deger: float | int | None, ondalik: int = 2) -> str:
    if deger is None:
        return "0,00"
    try:
        sayi = float(deger)
    except (TypeError, ValueError):
        return str(deger)
    fmt = f"{sayi:,.{ondalik}f}"
    return fmt.replace(",", "X").replace(".", ",").replace("X", ".")


def _tr_tarih(tarih_degeri: str | date | datetime | None) -> str:
    if not tarih_degeri:
        return ""
    if isinstance(tarih_degeri, (datetime, date)):
        return tarih_degeri.strftime("%d.%m.%Y")
    s = str(tarih_degeri).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, kalip).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return str(tarih_degeri)


def _db_bul() -> Path | None:
    oncelikli = ["stok_takip.db"]
    for ad in oncelikli:
        p = BASE_DIR / ad
        if p.is_file():
            return p
    db_dosyalari = sorted(BASE_DIR.glob("*.db"))
    return db_dosyalari[0] if db_dosyalari else None


def _baglan(db_yolu: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_yolu), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def _gider_tablosu_hazirla(conn: sqlite3.Connection) -> str:
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tablolar = [r[0] for r in cur.fetchall()]
    for aday in ("giderler", "isletme_giderleri", "gider_kayitlari", "masraflar"):
        for t in tablolar:
            if t.lower() == aday:
                return t
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS isletme_giderleri (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarih TEXT NOT NULL,
            kategori TEXT DEFAULT 'Genel Gider',
            aciklama TEXT,
            tutar REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    return "isletme_giderleri"


def _tablo_kolonlari(conn: sqlite3.Connection, tablo: str) -> list[str]:
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info([{tablo}])")
    return [r[1] for r in cur.fetchall()]


def _kolon_sec(kolonlar: list[str], adaylar: tuple[str, ...]) -> str | None:
    alt_harita = {k.lower(): k for k in kolonlar}
    for aday in adaylar:
        if aday in alt_harita:
            return alt_harita[aday]
    for aday in adaylar:
        for k_low, k_orig in alt_harita.items():
            if aday in k_low:
                return k_orig
    return None


def _to_float(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("₺", "").replace("TL", "").strip()
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _verileri_hesapla(bas_tarih: date, bit_tarih: date) -> dict[str, Any]:
    sonuc: dict[str, Any] = {
        "toplam_alis": 0.0,
        "toplam_satis": 0.0,
        "satilan_mal_maliyeti": 0.0,
        "brut_kar": 0.0,
        "toplam_gider": 0.0,
        "net_kar": 0.0,
        "gider_listesi": [],
        "db_durum": True,
    }
    db_yolu = _db_bul()
    if db_yolu is None:
        sonuc["db_durum"] = False
        return sonuc

    bas_str = bas_tarih.strftime("%Y-%m-%d")
    bit_str = bit_tarih.strftime("%Y-%m-%d")

    try:
        with _baglan(db_yolu) as conn:
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tablolar = [r[0] for r in cur.fetchall()]
            tablo_map = {t.lower(): t for t in tablolar}

            # 1a) Öncelik: mevcut fatura / stok belge tabloları
            belge_okundu = False
            belge_kaynaklari = (
                (("alis_faturalari", "stok_giris_belgeleri"), "alis"),
                (("satis_faturalari", "stok_cikis_belgeleri"), "satis"),
            )
            for aday_tablolar, yon in belge_kaynaklari:
                for aday in aday_tablolar:
                    t_adi = tablo_map.get(aday)
                    if not t_adi:
                        continue
                    kols = _tablo_kolonlari(conn, t_adi)
                    c_tarih = _kolon_sec(kols, ("tarih", "fatura_tarihi", "islem_tarihi", "date"))
                    c_tutar = _kolon_sec(
                        kols,
                        ("kdv_haric_tutar", "ara_toplam", "matrah", "genel_toplam", "toplam_tutar", "tutar"),
                    )
                    if not c_tutar:
                        continue
                    sorgu = f"SELECT * FROM [{t_adi}]"
                    params: list[Any] = []
                    if c_tarih:
                        sorgu += f" WHERE substr([{c_tarih}], 1, 10) BETWEEN ? AND ?"
                        params = [bas_str, bit_str]
                    cur.execute(sorgu, params)
                    rows = cur.fetchall()
                    if rows:
                        belge_okundu = True
                    kalem_tablo = None
                    if yon == "satis" and "stok_cikis_kalemleri" in tablo_map:
                        kalem_tablo = tablo_map["stok_cikis_kalemleri"]
                    elif yon == "alis" and "stok_giris_kalemleri" in tablo_map:
                        kalem_tablo = tablo_map["stok_giris_kalemleri"]

                    stok_maliyet_map: dict[str, float] = {}
                    if yon == "satis" and kalem_tablo and "stok_kartlari" in tablo_map:
                        sk_tablo = tablo_map["stok_kartlari"]
                        sk_cols = _tablo_kolonlari(conn, sk_tablo)
                        sk_id_col = _kolon_sec(sk_cols, ("id", "stok_id"))
                        sk_ad_col = _kolon_sec(sk_cols, ("stok_adi", "ad", "isim", "urun_adi"))
                        sk_maliyet_col = _kolon_sec(sk_cols, ("alis_fiyati", "maliyet", "birim_maliyet"))
                        if sk_maliyet_col:
                            cur.execute(f"SELECT * FROM [{sk_tablo}]")
                            for sk_row in cur.fetchall():
                                m_fiyat = _to_float(sk_row[sk_maliyet_col])
                                if sk_id_col and sk_row[sk_id_col] is not None:
                                    stok_maliyet_map[f"id:{sk_row[sk_id_col]}"] = m_fiyat
                                if sk_ad_col and sk_row[sk_ad_col]:
                                    stok_maliyet_map[f"ad:{str(sk_row[sk_ad_col]).strip().lower()}"] = m_fiyat

                    belge_id_col = _kolon_sec(kols, ("id", "belge_id"))
                    for row in rows:
                        tutar_val = abs(_to_float(row[c_tutar]))
                        if yon == "alis":
                            sonuc["toplam_alis"] += tutar_val
                        else:
                            sonuc["toplam_satis"] += tutar_val
                            if kalem_tablo and belge_id_col and row[belge_id_col] is not None:
                                k_cols = _tablo_kolonlari(conn, kalem_tablo)
                                k_belge_col = _kolon_sec(k_cols, ("belge_id", "fatura_id", "cikis_id"))
                                k_miktar_col = _kolon_sec(k_cols, ("miktar", "adet", "m2", "mtul"))
                                k_stok_id_col = _kolon_sec(k_cols, ("stok_id",))
                                k_stok_ad_col = _kolon_sec(k_cols, ("stok_adi", "urun_adi", "ad"))
                                k_maliyet_col = _kolon_sec(k_cols, ("alis_fiyati", "birim_maliyet", "maliyet"))
                                if k_belge_col and k_miktar_col:
                                    cur.execute(
                                        f"SELECT * FROM [{kalem_tablo}] WHERE [{k_belge_col}] = ?",
                                        (row[belge_id_col],),
                                    )
                                    for k_row in cur.fetchall():
                                        miktar_val = abs(_to_float(k_row[k_miktar_col]))
                                        birim_maliyet = 0.0
                                        if k_maliyet_col and _to_float(k_row[k_maliyet_col]) > 0:
                                            birim_maliyet = _to_float(k_row[k_maliyet_col])
                                        elif k_stok_id_col and f"id:{k_row[k_stok_id_col]}" in stok_maliyet_map:
                                            birim_maliyet = stok_maliyet_map[f"id:{k_row[k_stok_id_col]}"]
                                        elif k_stok_ad_col and k_row[k_stok_ad_col]:
                                            birim_maliyet = stok_maliyet_map.get(
                                                f"ad:{str(k_row[k_stok_ad_col]).strip().lower()}", 0.0
                                            )
                                        sonuc["satilan_mal_maliyeti"] += miktar_val * birim_maliyet

            # 1b) Fallback: eski hareket tabloları
            if not belge_okundu:
                hareket_tablo = None
                for aday in ("stok_hareketleri", "fatura_detay", "faturalar", "stok_hareket", "hareketler"):
                    for t in tablolar:
                        if aday in t.lower():
                            hareket_tablo = t
                            break
                    if hareket_tablo:
                        break

                if hareket_tablo:
                    kols = _tablo_kolonlari(conn, hareket_tablo)
                    c_tarih = _kolon_sec(kols, ("tarih", "fatura_tarihi", "islem_tarihi", "date"))
                    c_tur = _kolon_sec(kols, ("islem_turu", "tur", "tip", "fatura_turu", "yon"))
                    c_tutar = _kolon_sec(
                        kols,
                        ("kdv_haric_tutar", "ara_toplam", "matrah", "tutar", "toplam_tutar", "genel_toplam"),
                    )
                    c_maliyet = _kolon_sec(kols, ("maliyet", "maliyet_tutari", "birim_maliyet", "alis_tutari"))
                    c_miktar = _kolon_sec(kols, ("miktar", "adet"))

                    if c_tur and c_tutar:
                        sorgu = f"SELECT * FROM [{hareket_tablo}]"
                        params = []
                        if c_tarih:
                            sorgu += f" WHERE substr([{c_tarih}], 1, 10) BETWEEN ? AND ?"
                            params = [bas_str, bit_str]
                        cur.execute(sorgu, params)
                        for row in cur.fetchall():
                            tur_val = str(row[c_tur] or "").lower()
                            tutar_val = abs(_to_float(row[c_tutar]))

                            if any(k in tur_val for k in ("alış", "alis", "giriş", "giris")):
                                sonuc["toplam_alis"] += tutar_val
                            elif any(k in tur_val for k in ("satış", "satis", "çıkış", "cikis")):
                                sonuc["toplam_satis"] += tutar_val
                                if c_maliyet and row[c_maliyet] is not None:
                                    m_val = _to_float(row[c_maliyet])
                                    if "birim" in c_maliyet.lower() and c_miktar:
                                        m_val *= _to_float(row[c_miktar]) or 1.0
                                    sonuc["satilan_mal_maliyeti"] += m_val

            # 2) İşletme giderlerini çekme
            gider_tablo = _gider_tablosu_hazirla(conn)
            g_kols = _tablo_kolonlari(conn, gider_tablo)
            gc_tarih = _kolon_sec(g_kols, ("tarih", "islem_tarihi", "date"))
            gc_kat = _kolon_sec(g_kols, ("kategori", "gider_turu", "tur", "baslik"))
            gc_acik = _kolon_sec(g_kols, ("aciklama", "not", "detay"))
            gc_tutar = _kolon_sec(g_kols, ("tutar", "miktar", "ucret"))

            if gc_tutar:
                g_sorgu = f"SELECT * FROM [{gider_tablo}]"
                g_params: list[Any] = []
                if gc_tarih:
                    g_sorgu += f" WHERE substr([{gc_tarih}], 1, 10) BETWEEN ? AND ? ORDER BY [{gc_tarih}] DESC"
                    g_params = [bas_str, bit_str]
                cur.execute(g_sorgu, g_params)
                for grow in cur.fetchall():
                    gt = abs(_to_float(grow[gc_tutar]))
                    sonuc["toplam_gider"] += gt
                    sonuc["gider_listesi"].append(
                        {
                            "id": grow["id"] if "id" in grow.keys() else None,
                            "tarih": _tr_tarih(grow[gc_tarih]) if gc_tarih else "",
                            "kategori": str(grow[gc_kat] or "Genel Gider") if gc_kat else "Genel Gider",
                            "aciklama": str(grow[gc_acik] or "") if gc_acik else "",
                            "tutar": gt,
                        }
                    )
    except Exception:
        pass

    sonuc["brut_kar"] = sonuc["toplam_satis"] - sonuc["satilan_mal_maliyeti"]
    sonuc["net_kar"] = sonuc["brut_kar"] - sonuc["toplam_gider"]
    sonuc["kar_marji"] = (
        (sonuc["brut_kar"] / sonuc["toplam_satis"]) * 100.0
        if sonuc["toplam_satis"] > 0
        else 0.0
    )
    return sonuc


def _gider_ekle(tarih_val: date, kategori: str, aciklama: str, tutar: float) -> bool:
    db_yolu = _db_bul()
    if db_yolu is None:
        db_yolu = BASE_DIR / "stok_takip.db"
    try:
        with _baglan(db_yolu) as conn:
            gider_tablo = _gider_tablosu_hazirla(conn)
            kols = _tablo_kolonlari(conn, gider_tablo)
            c_tarih = _kolon_sec(kols, ("tarih", "islem_tarihi")) or "tarih"
            c_kat = _kolon_sec(kols, ("kategori", "gider_turu", "tur"))
            c_acik = _kolon_sec(kols, ("aciklama", "not", "detay"))
            c_tutar = _kolon_sec(kols, ("tutar", "miktar")) or "tutar"

            alanlar = [c_tarih, c_tutar]
            degerler: list[Any] = [tarih_val.strftime("%Y-%m-%d"), float(tutar)]
            if c_kat:
                alanlar.append(c_kat)
                degerler.append(kategori.strip() or "Genel Gider")
            if c_acik:
                alanlar.append(c_acik)
                degerler.append(aciklama.strip())

            soru_isaretleri = ", ".join(["?"] * len(alanlar))
            kolon_str = ", ".join(f"[{a}]" for a in alanlar)
            conn.execute(f"INSERT INTO [{gider_tablo}] ({kolon_str}) VALUES ({soru_isaretleri})", degerler)
            conn.commit()
            return True
    except Exception as exc:
        st.error(f"Gider kaydedilemedi: {exc}")
        return False


def _gider_sil(gider_id: int) -> bool:
    db_yolu = _db_bul()
    if db_yolu is None:
        return False
    try:
        with _baglan(db_yolu) as conn:
            gider_tablo = _gider_tablosu_hazirla(conn)
            conn.execute(f"DELETE FROM [{gider_tablo}] WHERE id = ?", (int(gider_id),))
            conn.commit()
            return True
    except Exception as exc:
        st.error(f"Gider silinemedi: {exc}")
        return False


def _stil_uygula() -> None:
    st.markdown(
        """
        <style>
        .asr-wrap div[data-testid="stHorizontalBlock"] {
            display: grid !important;
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
            gap: 0.5rem !important;
        }
        .asr-wrap div[data-testid="stHorizontalBlock"] > div {
            width: 100% !important;
            min-width: 0 !important;
        }
        .asr-hero {
            background: linear-gradient(135deg, #236477 0%, #154654 100%);
            border-radius: 16px;
            padding: 1.05rem 1.15rem;
            color: #ffffff;
            box-shadow: 0 8px 20px -6px rgba(21, 70, 84, 0.38);
            margin-bottom: 0.75rem;
            position: relative;
            overflow: hidden;
        }
        .asr-hero-ust {
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 0.76rem;
            color: #bae6fd;
            font-weight: 700;
            letter-spacing: 0.03em;
        }
        .asr-hero-rozet {
            padding: 0.18rem 0.55rem;
            border-radius: 999px;
            font-size: 0.70rem;
            font-weight: 800;
        }
        .asr-hero-tutar {
            font-size: 1.65rem;
            font-weight: 900;
            margin: 0.3rem 0 0.15rem 0;
            letter-spacing: -0.02em;
            font-variant-numeric: tabular-nums;
        }
        .asr-hero-alt {
            font-size: 0.73rem;
            color: #e2e8f0;
            opacity: 0.92;
        }
        .asr-kpi-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.55rem;
            margin-bottom: 0.75rem;
        }
        .asr-kpi-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 13px;
            padding: 0.72rem 0.8rem;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
        }
        .asr-kpi-etiket {
            font-size: 0.71rem;
            font-weight: 700;
            color: #64748b;
            margin-bottom: 0.22rem;
            line-height: 1.2;
        }
        .asr-kpi-deger {
            font-size: 1.02rem;
            font-weight: 800;
            color: #0f172a;
            font-variant-numeric: tabular-nums;
        }
        .asr-sol-yesil { border-left: 4px solid #0d9488; }
        .asr-sol-mavi { border-left: 4px solid #2563eb; }
        .asr-sol-turuncu { border-left: 4px solid #ea580c; }
        .asr-sol-kirmizi { border-left: 4px solid #e11d48; }
        .asr-gider-kart {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #e11d48;
            border-radius: 12px;
            padding: 0.65rem 0.8rem;
            margin-bottom: 0.45rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 0.5rem;
        }
        .asr-gider-baslik {
            font-size: 0.82rem;
            font-weight: 700;
            color: #0f172a;
        }
        .asr-gider-alt {
            font-size: 0.72rem;
            color: #64748b;
            margin-top: 2px;
        }
        .asr-gider-tutar {
            font-size: 0.88rem;
            font-weight: 800;
            color: #e11d48;
            white-space: nowrap;
            font-variant-numeric: tabular-nums;
        }
        .asr-bilgi-not {
            background: #eff6ff;
            border: 1px solid #bfdbfe;
            color: #1e3a8a;
            border-radius: 12px;
            padding: 0.7rem 0.85rem;
            font-size: 0.76rem;
            line-height: 1.45;
            margin-top: 0.45rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def gider_yonetimi_bileseni() -> None:
    """Ana menüden doğrudan Gider Yönetimi açıldığında çalışır."""
    _stil_uygula()
    st.markdown("<div class='asr-wrap'>", unsafe_allow_html=True)
    st.markdown("### 💸 İşletme Gider Yönetimi")
    _gider_formu_ve_listesi(varsayilan_acik=True)
    st.markdown("</div>", unsafe_allow_html=True)


def _gider_formu_ve_listesi(varsayilan_acik: bool = False, gider_listesi: list[dict[str, Any]] | None = None) -> None:
    with st.expander("➕ Yeni İşletme Gideri Ekle", expanded=varsayilan_acik):
        c1, c2 = st.columns(2)
        with c1:
            g_tarih = st.date_input("Gider Tarihi", value=date.today(), format="DD.MM.YYYY", key="asr_gider_tarih")
        with c2:
            g_kat = st.selectbox(
                "Gider Türü",
                ["Kira & Aidat", "Elektrik / Su / İnternet", "Personel & Yemek", "Yakıt & Nakliye", "Vergi & Muhasebe", "Diğer Giderler"],
                key="asr_gider_kat",
            )
        g_tutar = st.number_input("Gider Tutarı (₺)", min_value=0.0, step=50.0, format="%.2f", key="asr_gider_tutar")
        g_aciklama = st.text_input("Açıklama (İsteğe Bağlı)", placeholder="Örn: Dükkan elektrik faturası", key="asr_gider_acik")
        if st.button("💾 Gideri Kaydet", type="primary", key="asr_gider_kaydet_btn", use_container_width=True):
            if g_tutar <= 0:
                st.warning("Lütfen 0'dan büyük bir gider tutarı girin.")
            elif _gider_ekle(g_tarih, g_kat, g_aciklama, g_tutar):
                st.success("İşletme gideri başarıyla kaydedildi.")
                st.rerun()

    if gider_listesi:
        st.markdown(
            f"<div style='font-size:0.78rem; font-weight:800; color:#475569; margin:0.4rem 0;'>Dönem Gider Kalemleri ({len(gider_listesi)} Kayıt)</div>",
            unsafe_allow_html=True,
        )
        for idx, item in enumerate(gider_listesi):
            acik = f" • {html.escape(item['aciklama'])}" if item.get("aciklama") else ""
            col_k, col_s = st.columns([0.84, 0.16])
            with col_k:
                st.markdown(
                    f"""
                    <div class="asr-gider-kart">
                        <div>
                            <div class="asr-gider-baslik">{html.escape(item['kategori'])}</div>
                            <div class="asr-gider-alt">{html.escape(item['tarih'])}{acik}</div>
                        </div>
                        <div class="asr-gider-tutar">-{_tr_sayi(item['tutar'])} ₺</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with col_s:
                if item.get("id") is not None and st.button("🗑️", key=f"asr_gider_sil_{item['id']}_{idx}", use_container_width=True):
                    if _gider_sil(int(item["id"])):
                        st.rerun()


def ay_sonu_raporu_bileseni() -> None:
    """Ay Sonu İşletme Kâr / Zarar Raporu ana bileşeni."""
    _stil_uygula()
    st.markdown("<div class='asr-wrap'>", unsafe_allow_html=True)

    bugun = date.today()
    ay_basi = bugun.replace(day=1)

    st.markdown(
        "<div style='font-size:1.15rem; font-weight:800; color:#0f172a; margin-bottom:0.45rem;'>📊 Ay Sonu İşletme Kâr / Zarar</div>",
        unsafe_allow_html=True,
    )

    col1, col2 = st.columns(2)
    with col1:
        bas_tarih = st.date_input("Başlangıç Tarihi", value=ay_basi, format="DD.MM.YYYY", key="asr_bas_tarih")
    with col2:
        bit_tarih = st.date_input("Bitiş Tarihi", value=bugun, format="DD.MM.YYYY", key="asr_bit_tarih")

    if bas_tarih > bit_tarih:
        st.error("Başlangıç tarihi bitiş tarihinden büyük olamaz.")
        st.markdown("</div>", unsafe_allow_html=True)
        return

    btn_col1, btn_col2 = st.columns(2)
    with btn_col1:
        if st.button("🔄 Raporla", type="primary", key="asr_raporla_btn", use_container_width=True):
            st.rerun()
    with btn_col2:
        gider_goster = st.toggle("💸 Gider Yönetimi", value=False, key="asr_gider_toggle")

    veri = _verileri_hesapla(bas_tarih, bit_tarih)

    if gider_goster:
        _gider_formu_ve_listesi(varsayilan_acik=True, gider_listesi=veri["gider_listesi"])

    net_kar = veri["net_kar"]
    brut_kar = veri["brut_kar"]

    if net_kar > 0:
        durum_metni = "NET KÂR"
        rozet_stil = "background:rgba(16,185,129,0.22); color:#6ee7b7; border:1px solid rgba(110,231,183,0.4);"
        tutar_renk = "#6ee7b7"
    elif net_kar < 0:
        durum_metni = "NET ZARAR"
        rozet_stil = "background:rgba(244,63,94,0.25); color:#fda4af; border:1px solid rgba(253,164,175,0.4);"
        tutar_renk = "#fda4af"
    else:
        durum_metni = "DENGEDE"
        rozet_stil = "background:rgba(255,255,255,0.16); color:#f8fafc; border:1px solid rgba(255,255,255,0.28);"
        tutar_renk = "#ffffff"

    brut_renk = "#0d9488" if brut_kar >= 0 else "#e11d48"

    st.markdown(
        f"""
        <div class="asr-hero">
            <div class="asr-hero-ust">
                <span>İŞLETME NET KÂRI</span>
                <span class="asr-hero-rozet" style="{rozet_stil}">{durum_metni}</span>
            </div>
            <div class="asr-hero-tutar" style="color:{tutar_renk};">{_tr_sayi(net_kar)} ₺</div>
            <div class="asr-hero-alt">{_tr_tarih(bas_tarih)} – {_tr_tarih(bit_tarih)} Dönem Özeti</div>
        </div>

        <div class="asr-kpi-grid">
            <div class="asr-kpi-kart asr-sol-yesil">
                <div class="asr-kpi-etiket">Toplam Satış (KDV Hariç)</div>
                <div class="asr-kpi-deger" style="color:#0d9488;">{_tr_sayi(veri['toplam_satis'])} ₺</div>
            </div>
            <div class="asr-kpi-kart asr-sol-mavi">
                <div class="asr-kpi-etiket">Toplam Alış (KDV Hariç)</div>
                <div class="asr-kpi-deger" style="color:#1d4ed8;">{_tr_sayi(veri['toplam_alis'])} ₺</div>
            </div>
            <div class="asr-kpi-kart asr-sol-turuncu">
                <div class="asr-kpi-etiket">Satılan Malın Maliyeti</div>
                <div class="asr-kpi-deger">{_tr_sayi(veri['satilan_mal_maliyeti'])} ₺</div>
            </div>
            <div class="asr-kpi-kart asr-sol-yesil">
                <div class="asr-kpi-etiket">Brüt Kâr</div>
                <div class="asr-kpi-deger" style="color:{brut_renk};">{_tr_sayi(brut_kar)} ₺</div>
            </div>
        </div>

        <div class="asr-kpi-kart asr-sol-kirmizi" style="display:flex; justify-content:space-between; align-items:center;">
            <div>
                <div class="asr-kpi-etiket" style="margin-bottom:0;">Toplam İşletme Gideri</div>
                <div style="font-size:0.70rem; color:#94a3b8;">{len(veri['gider_listesi'])} gider kaydı</div>
            </div>
            <div class="asr-kpi-deger" style="color:#e11d48; font-size:1.12rem;">{_tr_sayi(veri['toplam_gider'])} ₺</div>
        </div>

        <div class="asr-bilgi-not">
            <strong>Hesaplama Formülü:</strong> KDV hariç net satış − satılan malın maliyeti − seçilen dönemde kaydedilmiş işletme giderleri. Fatura/stok belge tabloları varsa önce onlar okunur.
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("</div>", unsafe_allow_html=True)