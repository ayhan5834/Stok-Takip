# -*- coding: utf-8 -*-
"""Mobil uyumlu Ödeme İşlemleri modülü (odeme_modulu_web.py)."""
from __future__ import annotations

import html
import os
import re
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = Path(__file__).resolve().parent
PARA_KURU = Decimal("0.01")

HAREKET_TABLOLARI = (
    "cari_hareketler",
    "alis_faturalari",
    "satis_faturalari",
    "stok_giris_belgeleri",
    "stok_cikis_belgeleri",
    "tahsilatlar",
    "odemeler",
    "kasa_hareketleri",
)


def _tablo_var_mi(conn: sqlite3.Connection, tablo: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE",
        (tablo,),
    ).fetchone()
    return row is not None


def _tablo_satir_sayisi(conn: sqlite3.Connection, tablo: str) -> int:
    if not _tablo_var_mi(conn, tablo):
        return 0
    try:
        row = conn.execute(f'SELECT COUNT(*) AS cnt FROM "{tablo}"').fetchone()
        if row is None:
            return 0
        val = row["cnt"] if isinstance(row, sqlite3.Row) else row[0]
        return int(val or 0)
    except sqlite3.Error:
        return 0


def _tum_db_yollari() -> list[Path]:
    adaylar = [
        "stok_takip.db",
        "muhasebe_stok.db",
        "muhasebe.db",
        "Veritabani.db",
    ]
    yollar: list[Path] = []
    for ad in adaylar:
        yol = BASE_DIR / ad
        if yol.is_file() and yol.resolve() not in {p.resolve() for p in yollar}:
            yollar.append(yol)
    for yol in sorted(BASE_DIR.glob("*.db")):
        if yol.resolve() not in {p.resolve() for p in yollar}:
            yollar.append(yol)
    return yollar


def _veritabani_bul() -> Path:
    mevcut_yollar = _tum_db_yollari()
    if not mevcut_yollar:
        return BASE_DIR / "stok_takip.db"

    en_iyi_yol = mevcut_yollar[0]
    en_yuksek_skor = -1

    for yol in mevcut_yollar:
        try:
            conn = sqlite3.connect(str(yol), timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            hareket_top = sum(_tablo_satir_sayisi(conn, t) for t in HAREKET_TABLOLARI)
            cari_say = _tablo_satir_sayisi(conn, "cariler")
            conn.close()
            skor = hareket_top * 10 + cari_say
            if skor > en_yuksek_skor:
                en_yuksek_skor = skor
                en_iyi_yol = yol
        except sqlite3.Error:
            continue

    return en_iyi_yol


DB_PATH: Path = _veritabani_bul()


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    hedef = db_path or DB_PATH
    hedef.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(hedef), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.create_function("LOWER", 1, lambda v: v.casefold() if isinstance(v, str) else v)
    return conn


def _pragma_satir_sozluk(r) -> dict:
    if isinstance(r, sqlite3.Row):
        return {
            "cid": r["cid"],
            "name": r["name"],
            "type": r["type"],
            "notnull": r["notnull"],
            "dflt_value": r["dflt_value"],
            "pk": r["pk"],
        }
    return {
        "cid": r[0],
        "name": r[1],
        "type": r[2],
        "notnull": r[3],
        "dflt_value": r[4],
        "pk": r[5],
    }


def _kolon_bilgileri(conn: sqlite3.Connection, tablo: str) -> list[dict]:
    return [_pragma_satir_sozluk(r) for r in conn.execute(f'PRAGMA table_info("{tablo}")').fetchall()]


def _kolonlar(conn: sqlite3.Connection, tablo: str) -> set[str]:
    return {str(_pragma_satir_sozluk(r)["name"]) for r in conn.execute(f'PRAGMA table_info("{tablo}")').fetchall()}


def _kolon_bul(cols: set[str], adaylar: tuple[str, ...]) -> str | None:
    for a in adaylar:
        if a in cols:
            return a
    cols_cf = {c.casefold(): c for c in cols}
    for a in adaylar:
        if a.casefold() in cols_cf:
            return cols_cf[a.casefold()]
    return None


def _decimal_cevir(val, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None or val == "":
        return default
    if isinstance(val, Decimal):
        return val if val.is_finite() else default
    if isinstance(val, (int, float)):
        d = Decimal(str(val))
        return d if d.is_finite() else default

    s = str(val).strip().replace("₺", "").replace("TL", "").replace(" ", "")
    if not s:
        return default
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s:
        parcalar = s.split(".")
        if len(parcalar) > 2 or (len(parcalar) == 2 and len(parcalar[1]) == 3):
            s = s.replace(".", "")

    try:
        d = Decimal(s)
        return d if d.is_finite() else default
    except InvalidOperation:
        return default


def _para_yuvarla(val: Decimal) -> Decimal:
    return val.quantize(PARA_KURU, rounding=ROUND_HALF_UP)


def init_db():
    global DB_PATH
    DB_PATH = _veritabani_bul()

    with get_connection(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cariler (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cari_kodu TEXT UNIQUE,
                grubu TEXT DEFAULT 'GENEL',
                ticari_unvan TEXT NOT NULL,
                yetkili_kisi TEXT,
                vergi_dairesi TEXT,
                vergi_no TEXT,
                telefon TEXT,
                eposta TEXT,
                il TEXT,
                ilce TEXT,
                mahalle TEXT,
                cadde TEXT,
                sokak TEXT,
                kapi_no TEXT,
                bakiye REAL DEFAULT 0.0
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS odemeler (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                makbuz_no TEXT UNIQUE,
                fis_no TEXT,
                tarih TEXT NOT NULL,
                cari_id INTEGER,
                cari_unvan TEXT NOT NULL,
                odeme_yontemi TEXT NOT NULL,
                tutar REAL NOT NULL,
                aciklama TEXT,
                bakiye_etkisi REAL DEFAULT 0.0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS kasa_hareketleri (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tarih TEXT NOT NULL,
                islem_turu TEXT NOT NULL,
                kanal TEXT NOT NULL,
                cari_unvan TEXT,
                referans_no TEXT,
                tutar REAL NOT NULL,
                aciklama TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        o_cols = _kolonlar(conn, "odemeler")
        if "bakiye_etkisi" not in o_cols:
            conn.execute('ALTER TABLE "odemeler" ADD COLUMN "bakiye_etkisi" REAL DEFAULT 0.0')
        if "fis_no" not in o_cols:
            conn.execute('ALTER TABLE "odemeler" ADD COLUMN "fis_no" TEXT')

        conn.commit()


def _tablodan_carileri_cek(db_dosyasi: Path, tablo_adi: str) -> list[dict]:
    if not db_dosyasi or not os.path.exists(db_dosyasi):
        return []
    conn = sqlite3.connect(str(db_dosyasi), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if not _tablo_var_mi(conn, tablo_adi):
        conn.close()
        return []

    sutunlar = _kolonlar(conn, tablo_adi)
    unvan_col = _kolon_bul(sutunlar, ("unvan", "ticari_unvan", "musteri_adi", "cari_adi", "ad"))
    if not unvan_col:
        conn.close()
        return []

    yetkili_col = _kolon_bul(sutunlar, ("yetkili", "yetkili_kisi", "yetkili_adi", "ilgili_kisi", "sorumlu"))
    kod_col = _kolon_bul(sutunlar, ("cari_kodu", "CariKod"))
    bakiye_col = _kolon_bul(sutunlar, ("bakiye",))

    sec_parcalari = [
        "id" if "id" in sutunlar else "rowid AS id",
        f'COALESCE("{kod_col}", \'\') AS cari_kodu' if kod_col else "'' AS cari_kodu",
        f'COALESCE("{unvan_col}", \'\') AS unvan',
        f'COALESCE("{yetkili_col}", \'\') AS yetkili' if yetkili_col else "'' AS yetkili",
        f'COALESCE("{bakiye_col}", 0.0) AS bakiye' if bakiye_col else "0.0 AS bakiye",
    ]
    rows = conn.execute(
        f'SELECT {", ".join(sec_parcalari)} FROM "{tablo_adi}" '
        f'WHERE "{unvan_col}" IS NOT NULL AND TRIM("{unvan_col}") != \'\' '
        f'ORDER BY TRIM("{unvan_col}") COLLATE NOCASE ASC'
    ).fetchall()
    conn.close()

    kayitlar: list[dict] = []
    for r in rows:
        unvan_temiz = str(r["unvan"] or "").strip()
        yetkili_temiz = str(r["yetkili"] or "").strip()
        kayitlar.append(
            {
                "id": r["id"],
                "cari_kodu": str(r["cari_kodu"] or "").strip(),
                "unvan": unvan_temiz,
                "yetkili": yetkili_temiz,
                "hedef_isim": unvan_temiz or yetkili_temiz,
                "bakiye": float(_decimal_cevir(r["bakiye"], Decimal("0.00"))),
            }
        )
    return kayitlar


def get_musteri_carileri_web() -> list[dict]:
    aday_kaynaklar = [
        (DB_PATH, "cariler"),
        (DB_PATH, "mustericarileri_web"),
        (DB_PATH, "musteri_carileri"),
        (BASE_DIR / "stok_takip.db", "cariler"),
        (BASE_DIR / "muhasebe_stok.db", "cariler"),
        (BASE_DIR / "muhasebe.db", "cariler"),
    ]
    gorulen_yol_tablo: set[tuple[str, str]] = set()
    for db_dosyasi, tablo_adi in aday_kaynaklar:
        if not db_dosyasi.exists():
            continue
        anahtar = (str(db_dosyasi.resolve()), tablo_adi.casefold())
        if anahtar in gorulen_yol_tablo:
            continue
        gorulen_yol_tablo.add(anahtar)
        kayitlar = _tablodan_carileri_cek(db_dosyasi, tablo_adi)
        if kayitlar:
            return kayitlar
    return []


def _cari_bakiyesini_guncelle(cari_id, cari_unvan: str, degisim_tutar: float):
    unvan_temiz = (cari_unvan or "").strip()
    if cari_id is None and not unvan_temiz:
        return

    aday_kaynaklar = [
        (DB_PATH, "cariler"),
        (DB_PATH, "mustericarileri_web"),
        (DB_PATH, "musteri_carileri"),
        (BASE_DIR / "stok_takip.db", "cariler"),
        (BASE_DIR / "muhasebe_stok.db", "cariler"),
        (BASE_DIR / "muhasebe.db", "cariler"),
    ]
    gorulen_yol_tablo: set[tuple[str, str]] = set()
    for db_dosyasi, tablo_adi in aday_kaynaklar:
        if not db_dosyasi or not os.path.exists(db_dosyasi):
            continue
        anahtar = (str(db_dosyasi.resolve()), tablo_adi.casefold())
        if anahtar in gorulen_yol_tablo:
            continue
        gorulen_yol_tablo.add(anahtar)

        conn = sqlite3.connect(str(db_dosyasi), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.create_function("LOWER", 1, lambda v: v.casefold() if isinstance(v, str) else v)
        if _tablo_var_mi(conn, tablo_adi):
            sutunlar = _kolonlar(conn, tablo_adi)
            bakiye_col = _kolon_bul(sutunlar, ("bakiye",))
            if bakiye_col:
                unvan_col = _kolon_bul(sutunlar, ("unvan", "ticari_unvan", "musteri_adi", "cari_adi", "ad"))
                if cari_id is not None and unvan_col:
                    conn.execute(
                        f'UPDATE "{tablo_adi}" SET "{bakiye_col}" = COALESCE("{bakiye_col}", 0.0) + ? '
                        f'WHERE id = ? OR TRIM("{unvan_col}") = TRIM(?) COLLATE NOCASE',
                        (degisim_tutar, cari_id, unvan_temiz),
                    )
                elif cari_id is not None:
                    conn.execute(
                        f'UPDATE "{tablo_adi}" SET "{bakiye_col}" = COALESCE("{bakiye_col}", 0.0) + ? WHERE id = ?',
                        (degisim_tutar, cari_id),
                    )
                elif unvan_col and unvan_temiz:
                    conn.execute(
                        f'UPDATE "{tablo_adi}" SET "{bakiye_col}" = COALESCE("{bakiye_col}", 0.0) + ? '
                        f'WHERE TRIM("{unvan_col}") = TRIM(?) COLLATE NOCASE',
                        (degisim_tutar, unvan_temiz),
                    )
                conn.commit()
        conn.close()


def format_tl(val) -> str:
    d = _decimal_cevir(val, Decimal("0.00"))
    neg = d < 0
    mutlak = abs(_para_yuvarla(d))
    s = f"{mutlak:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s}"


def parse_tl(text) -> float:
    return float(_para_yuvarla(abs(_decimal_cevir(text, Decimal("0.00")))))


def _kullanilmis_makbuz_numaralari(prefix: str) -> set[str]:
    mevcut: set[str] = set()
    for db_yol in _tum_db_yollari():
        try:
            conn = sqlite3.connect(str(db_yol), timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            if _tablo_var_mi(conn, "odemeler"):
                cols = _kolonlar(conn, "odemeler")
                no_kolonlari = [c for c in ("makbuz_no", "fis_no", "belge_no") if c in cols]
                for col in no_kolonlari:
                    for r in conn.execute(
                        f'SELECT "{col}" AS m_no FROM "odemeler" WHERE UPPER(COALESCE("{col}", \'\')) LIKE ?',
                        (f"{prefix.upper()}%",),
                    ).fetchall():
                        no_str = str(r["m_no"] or "").strip().upper()
                        if no_str:
                            mevcut.add(no_str)
            conn.close()
        except sqlite3.Error:
            continue
    return mevcut


def makbuz_no_kayitli_mi(makbuz_no: str) -> bool:
    temiz = (makbuz_no or "").strip().upper()
    if not temiz:
        return False
    for db_yol in _tum_db_yollari():
        try:
            conn = sqlite3.connect(str(db_yol), timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            if _tablo_var_mi(conn, "odemeler"):
                cols = _kolonlar(conn, "odemeler")
                no_kolonlari = [c for c in ("makbuz_no", "fis_no", "belge_no") if c in cols]
                for col in no_kolonlari:
                    row = conn.execute(
                        f'SELECT 1 FROM "odemeler" WHERE UPPER(TRIM("{col}")) = ? LIMIT 1',
                        (temiz,),
                    ).fetchone()
                    if row:
                        conn.close()
                        return True
            conn.close()
        except sqlite3.Error:
            continue
    return False


def sonraki_makbuz_no() -> str:
    init_db()
    yil = datetime.now().year
    prefix = f"ODM-{yil}-"
    mevcut_nolar = _kullanilmis_makbuz_numaralari(prefix)

    max_num = 0
    for mno in mevcut_nolar:
        m = re.search(r"(\d+)$", mno)
        if m:
            n = int(m.group(1))
            if n > max_num:
                max_num = n

    aday_no = max_num + 1
    while f"{prefix}{aday_no:04d}".upper() in mevcut_nolar:
        aday_no += 1
    return f"{prefix}{aday_no:04d}"


def kanal_eslestir(yontem: str) -> str:
    y = (yontem or "").casefold()
    if "nakit" in y:
        return "Nakit Kasa"
    if "havale" in y or "eft" in y or "banka" in y:
        return "Banka / Havale"
    if "kredi" in y or "pos" in y or "kart" in y:
        return "POS / Kredi Kartı"
    return "Çek / Senet"


def _dinamik_insert(conn: sqlite3.Connection, tablo: str, oncelikli_veri: dict[str, object], varsayilan_no: str = ""):
    kolon_bilgi = _kolon_bilgileri(conn, tablo)
    kolon_adlari = {k["name"] for k in kolon_bilgi}
    veri_sozlugu: dict[str, object] = {}

    for k_ad, deger in oncelikli_veri.items():
        if k_ad in kolon_adlari:
            veri_sozlugu[k_ad] = deger

    for k_info in kolon_bilgi:
        k_ad = k_info["name"]
        if k_ad in veri_sozlugu:
            continue
        if int(k_info.get("pk") or 0) > 0:
            continue
        if int(k_info.get("notnull") or 0) == 1 and k_info.get("dflt_value") is None:
            tip_cf = str(k_info.get("type") or "").casefold()
            if "int" in tip_cf:
                veri_sozlugu[k_ad] = 0
            elif "real" in tip_cf or "floa" in tip_cf or "doub" in tip_cf or "num" in tip_cf or "dec" in tip_cf:
                veri_sozlugu[k_ad] = 0.0
            else:
                veri_sozlugu[k_ad] = varsayilan_no if "no" in k_ad.casefold() else ""

    alan_listesi = list(veri_sozlugu.keys())
    yer_tutucular = ", ".join("?" for _ in alan_listesi)
    kolon_ifadeleri = ", ".join(f'"{c}"' for c in alan_listesi)
    conn.execute(
        f'INSERT INTO "{tablo}" ({kolon_ifadeleri}) VALUES ({yer_tutucular})',
        [veri_sozlugu[c] for c in alan_listesi],
    )


def odeme_kaydet(makbuz_no: str, tarih: str, cari_id, cari_unvan: str, odeme_yontemi: str, tutar: float, aciklama: str) -> str:
    init_db()
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)
    bakiye_etkisi_flt = float(-tutar_dec)
    unvan_temiz = (cari_unvan or "").strip()
    yontem_temiz = (odeme_yontemi or "Nakit").strip()
    acik_temiz = (aciklama or "").strip()
    makbuz_temiz = (makbuz_no or "").strip() or sonraki_makbuz_no()

    if makbuz_no_kayitli_mi(makbuz_temiz):
        raise sqlite3.IntegrityError(f"Makbuz numarası zaten kayıtlı: {makbuz_temiz}")

    with get_connection(DB_PATH) as conn:
        odeme_veri: dict[str, object] = {
            "makbuz_no": makbuz_temiz,
            "fis_no": makbuz_temiz,
            "belge_no": makbuz_temiz,
            "tarih": tarih,
            "cari_id": cari_id,
            "cari_unvan": unvan_temiz,
            "firma_unvani": unvan_temiz,
            "unvan": unvan_temiz,
            "odeme_yontemi": yontem_temiz,
            "islem_turu": yontem_temiz,
            "tutar": tutar_net,
            "aciklama": acik_temiz,
            "bakiye_etkisi": bakiye_etkisi_flt,
        }
        _dinamik_insert(conn, "odemeler", odeme_veri, varsayilan_no=makbuz_temiz)

        if _tablo_var_mi(conn, "kasa_hareketleri"):
            kanal = kanal_eslestir(yontem_temiz)
            kasa_veri: dict[str, object] = {
                "tarih": tarih,
                "islem_turu": "ÇIKIŞ",
                "kanal": kanal,
                "odeme_yontemi": yontem_temiz,
                "odeme_kanali": kanal,
                "cari_unvan": unvan_temiz,
                "referans_no": makbuz_temiz,
                "belge_no": makbuz_temiz,
                "tutar": tutar_net,
                "aciklama": acik_temiz or f"Ödeme - {makbuz_temiz}",
            }
            _dinamik_insert(conn, "kasa_hareketleri", kasa_veri, varsayilan_no=makbuz_temiz)

        conn.commit()

    _cari_bakiyesini_guncelle(cari_id, unvan_temiz, bakiye_etkisi_flt)
    return makbuz_temiz


def odeme_sil(odeme_id: int):
    init_db()
    with get_connection(DB_PATH) as conn:
        cols = _kolonlar(conn, "odemeler")
        c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
        row = conn.execute('SELECT * FROM "odemeler" WHERE id = ?', (odeme_id,)).fetchone()
        if not row:
            return

        tutar_val = float(_para_yuvarla(abs(_decimal_cevir(row["tutar"], Decimal("0.00")))))
        etki_val = float(_para_yuvarla(_decimal_cevir(row[c_etki], Decimal("0.00")))) if c_etki else 0.0
        geri_alinacak = -etki_val if etki_val != 0.0 else tutar_val

        ref_no = None
        for no_col in ("makbuz_no", "fis_no", "belge_no"):
            if no_col in cols and row[no_col]:
                ref_no = row[no_col]
                break

        if ref_no and _tablo_var_mi(conn, "kasa_hareketleri"):
            k_cols = _kolonlar(conn, "kasa_hareketleri")
            k_ref = _kolon_bul(k_cols, ("referans_no", "belge_no"))
            k_tur = _kolon_bul(k_cols, ("islem_turu",))
            if k_ref and k_tur:
                conn.execute(
                    f'DELETE FROM "kasa_hareketleri" WHERE "{k_ref}" = ? '
                    f'AND (LOWER(COALESCE("{k_tur}", \'\')) LIKE \'%çıkış%\' OR LOWER(COALESCE("{k_tur}", \'\')) LIKE \'%cikis%\')',
                    (ref_no,),
                )
            elif k_ref:
                conn.execute(f'DELETE FROM "kasa_hareketleri" WHERE "{k_ref}" = ?', (ref_no,))

        conn.execute('DELETE FROM "odemeler" WHERE id = ?', (odeme_id,))
        conn.commit()

    _cari_bakiyesini_guncelle(row["cari_id"], row["cari_unvan"], geri_alinacak)


def canli_para_formati_aktif_et():
    components.html(
        """
        <script>
        const doc = window.parent.document;

        function nativeInputSet(input, value) {
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
            setter.call(input, value);
            input.dispatchEvent(new Event("input", { bubbles: true }));
        }

        function formatla(e) {
            if (e.isTrusted === false) return;
            const input = e.target;
            let val = input.value;
            val = val.replace(/[^0-9.,]/g, '');

            let kurusKismi = '';
            let tamKisim = val;

            const kurusMatch = val.match(/([.,])(\d{0,2})$/);
            if (kurusMatch) {
                const ayrac = kurusMatch[1];
                const rakamlar = kurusMatch[2];
                const oncesi = val.slice(0, val.length - kurusMatch[0].length);
                if (ayrac === ',' || rakamlar.length < 3) {
                    tamKisim = oncesi;
                    kurusKismi = ',' + rakamlar;
                }
            }

            let safRakam = tamKisim.replace(/\D/g, '');
            if (safRakam.length > 1 && safRakam.startsWith('0')) {
                safRakam = safRakam.replace(/^0+/, '') || '0';
            }
            const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
            const yeniDeger = (safRakam || kurusKismi) ? (formatliTam + kurusKismi) : '';

            if (input.value !== yeniDeger) {
                nativeInputSet(input, yeniDeger);
            }
        }

        function bagla() {
            const kutular = doc.querySelectorAll('input[placeholder="0,00"]');
            kutular.forEach(input => {
                if (!input.dataset.formatBagli) {
                    input.dataset.formatBagli = "true";
                    input.setAttribute("inputmode", "decimal");
                    input.addEventListener("input", formatla);
                }
            });
        }

        bagla();
        const observer = new MutationObserver(bagla);
        if (doc.body) {
            observer.observe(doc.body, { childList: true, subtree: true });
        }
        </script>
        """,
        height=0,
        width=0,
    )


def inject_odeme_css():
    st.markdown("""
<style>
* {
    box-sizing: border-box !important;
}
html, body, .stApp {
    overflow-x: hidden !important;
    max-width: 100vw !important;
}
.main .block-container {
    max-width: 100% !important;
    padding-left: 0.75rem !important;
    padding-right: 0.75rem !important;
}
.odm-title {
    font-size: 1.38rem;
    font-weight: 800;
    color: #162129;
    margin: 4px 0 12px 0;
}
.odm-hero {
    background: linear-gradient(135deg, #1b5263 0%, #24677b 100%);
    border-radius: 14px;
    padding: 14px 12px;
    color: #ffffff;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    box-shadow: 0 4px 14px rgba(27,82,99,0.18);
    margin-bottom: 14px;
}
.odm-hero-col {
    flex: 1;
    min-width: 0;
    text-align: center;
}
.odm-hero-lbl {
    font-size: 0.72rem;
    color: #cce4eb;
    margin-bottom: 3px;
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.odm-hero-val {
    font-size: 0.98rem;
    font-weight: 800;
    color: #ffffff;
    letter-spacing: -0.2px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-variant-numeric: tabular-nums;
}
.odm-sec-head {
    font-size: 1.05rem;
    font-weight: 800;
    color: #162129;
    margin: 14px 0 8px 0;
}
.odm-card {
    background: #ffffff;
    border: 1px solid #e1e8ed;
    border-radius: 14px;
    padding: 12px 13px;
    box-shadow: 0 2px 6px rgba(15,23,42,0.04);
    margin-bottom: 10px;
    min-width: 0;
}
.odm-badge {
    display: inline-block;
    font-size: 0.68rem;
    font-weight: 800;
    letter-spacing: 0.3px;
    padding: 3px 8px;
    border-radius: 6px;
    color: #ffffff;
    margin-bottom: 6px;
    text-transform: uppercase;
}
.odm-badge-havale { background: #0284c7; }
.odm-badge-nakit { background: #16a34a; }
.odm-badge-kart { background: #7c3aed; }
.odm-badge-cek { background: #d97706; }
.odm-name {
    font-size: 0.96rem;
    font-weight: 800;
    color: #162129;
    line-height: 1.25;
    word-break: break-word;
}
.odm-sub {
    font-size: 0.78rem;
    color: #5b6b79;
    margin: 2px 0 8px 0;
    word-break: break-word;
}
.odm-amt-pill {
    display: inline-block;
    background: #fee2e2;
    color: #b91c1c;
    font-size: 0.80rem;
    font-weight: 800;
    padding: 4px 10px;
    border-radius: 8px;
    font-variant-numeric: tabular-nums;
}
div[data-baseweb="select"] > div,
div[data-baseweb="select"] span,
div[data-testid="stTextInput"] input,
label {
    min-width: 0 !important;
}
div[data-baseweb="select"] span {
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    white-space: nowrap !important;
}
div[data-testid="stButton"] > button[kind="primary"],
div[data-testid="stButton"] > button[data-testid="stBaseButton-primary"] {
    background-color: #1b5263 !important;
    color: #ffffff !important;
    border: none !important;
    border-radius: 10px !important;
    font-weight: 700 !important;
    padding: 0.62rem 1rem !important;
    width: 100% !important;
}
div[data-testid="stButton"] > button[kind="primary"]:hover,
div[data-testid="stButton"] > button[data-testid="stBaseButton-primary"]:hover {
    background-color: #143f4d !important;
    color: #ffffff !important;
}

@media screen and (max-width: 480px) {
    .main .block-container {
        padding-left: 6px !important;
        padding-right: 6px !important;
    }
    [data-testid="stHorizontalBlock"] {
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        gap: 6px !important;
        width: 100% !important;
    }
    [data-testid="stHorizontalBlock"] > div {
        flex: 1 1 0 !important;
        min-width: 0 !important;
    }
    .odm-title { font-size: 1.15rem !important; }
    .odm-hero { padding: 10px 8px !important; border-radius: 12px !important; gap: 4px !important; }
    .odm-hero-lbl { font-size: 0.62rem !important; }
    .odm-hero-val { font-size: 0.78rem !important; }
    .odm-card { padding: 9px 10px !important; border-radius: 11px !important; }
    .odm-name { font-size: 0.82rem !important; }
    .odm-sub { font-size: 0.68rem !important; }
    .odm-amt-pill { font-size: 0.70rem !important; padding: 3px 7px !important; }
    div[data-testid="stTextInput"] input,
    div[data-baseweb="select"] > div,
    div[data-baseweb="select"] span,
    label {
        font-size: 0.78rem !important;
    }
    div.stButton > button {
        width: 100% !important;
        min-width: 0 !important;
        font-size: 0.75rem !important;
        padding: 5px 4px !important;
    }
}
</style>
""", unsafe_allow_html=True)


def badge_class_for(yontem: str) -> str:
    y = (yontem or "").casefold()
    if "nakit" in y:
        return "odm-badge-nakit"
    if "havale" in y or "eft" in y or "banka" in y:
        return "odm-badge-havale"
    if "kredi" in y or "pos" in y or "kart" in y:
        return "odm-badge-kart"
    return "odm-badge-cek"


def odeme_modulu_bileseni():
    init_db()
    inject_odeme_css()

    if "odm_form_rev" not in st.session_state:
        st.session_state["odm_form_rev"] = 0
    if "odm_onceki_cari" not in st.session_state:
        st.session_state["odm_onceki_cari"] = "— Cari Seçin —"

    rev = int(st.session_state["odm_form_rev"])
    k_makbuz = f"odm_makbuz_{rev}"
    k_tarih = f"odm_tarih_{rev}"
    k_cari = f"odm_cari_sec_{rev}"
    k_musteri = f"odm_musteri_unvan_{rev}"
    k_yontem = f"odm_odeme_yontemi_{rev}"
    k_tutar = f"odm_tutar_{rev}"
    k_aciklama = f"odm_aciklama_{rev}"

    if k_makbuz not in st.session_state:
        st.session_state[k_makbuz] = sonraki_makbuz_no()
    if k_tarih not in st.session_state:
        st.session_state[k_tarih] = datetime.now().date()
    if k_cari not in st.session_state:
        st.session_state[k_cari] = "— Cari Seçin —"
    if k_musteri not in st.session_state:
        st.session_state[k_musteri] = ""
    if k_yontem not in st.session_state:
        st.session_state[k_yontem] = "Nakit"
    if k_tutar not in st.session_state:
        st.session_state[k_tutar] = "0,00"
    if k_aciklama not in st.session_state:
        st.session_state[k_aciklama] = ""

    if "_odm_bildirim" in st.session_state and st.session_state["_odm_bildirim"]:
        tur_msg, icerik_msg = st.session_state.pop("_odm_bildirim")
        if tur_msg == "success":
            st.success(icerik_msg)
        elif tur_msg == "warning":
            st.warning(icerik_msg)
        else:
            st.error(icerik_msg)

    bugun_str = datetime.now().strftime("%d.%m.%Y")

    with get_connection(DB_PATH) as conn:
        o_cols = _kolonlar(conn, "odemeler")
        no_col_gosterim = _kolon_bul(o_cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
        toplam_odeme = float(
            _para_yuvarla(
                _decimal_cevir(
                    conn.execute('SELECT COALESCE(SUM(tutar), 0.0) AS toplam FROM "odemeler"').fetchone()["toplam"]
                )
            )
        )
        bugun_odeme = float(
            _para_yuvarla(
                _decimal_cevir(
                    conn.execute(
                        'SELECT COALESCE(SUM(tutar), 0.0) AS bugun FROM "odemeler" WHERE tarih = ?',
                        (bugun_str,),
                    ).fetchone()["bugun"]
                )
            )
        )
        kalan_borc = 0.0
        if _tablo_var_mi(conn, "cariler"):
            c_cols = _kolonlar(conn, "cariler")
            c_bak = _kolon_bul(c_cols, ("bakiye",))
            if c_bak:
                kalan_borc = float(
                    _para_yuvarla(
                        abs(
                            _decimal_cevir(
                                conn.execute(
                                    f'SELECT COALESCE(SUM("{c_bak}"), 0.0) AS borc FROM "cariler" WHERE "{c_bak}" < 0'
                                ).fetchone()["borc"]
                            )
                        )
                    )
                )

        odemeler = [dict(r) for r in conn.execute('SELECT * FROM "odemeler" ORDER BY id DESC LIMIT 20').fetchall()]

    cariler = get_musteri_carileri_web()

    st.markdown('<div class="odm-title">Ödeme İşlemleri</div>', unsafe_allow_html=True)

    hero_html = (
        '<div class="odm-hero">'
        '<div class="odm-hero-col"><div class="odm-hero-lbl">Toplam Ödeme:</div>'
        f'<div class="odm-hero-val">₺ {format_tl(toplam_odeme)}</div></div>'
        '<div class="odm-hero-col"><div class="odm-hero-lbl">Bugün:</div>'
        f'<div class="odm-hero-val">₺ {format_tl(bugun_odeme)}</div></div>'
        '<div class="odm-hero-col"><div class="odm-hero-lbl">Kalan Borç:</div>'
        f'<div class="odm-hero-val">₺ {format_tl(kalan_borc)}</div></div>'
        "</div>"
    )
    st.markdown(hero_html, unsafe_allow_html=True)

    with st.container(border=True):
        st.markdown('<div class="odm-sec-head" style="margin-top:0;">Yeni Ödeme Kaydı</div>', unsafe_allow_html=True)

        c1, c2 = st.columns([1.35, 0.85], gap="small")
        with c1:
            m_col1, m_col2 = st.columns([3.4, 1.0], gap="small")
            with m_col1:
                makbuz_no = st.text_input(
                    "Makbuz No (Otomatik / Manuel)",
                    placeholder="Boş bırakırsanız otomatik üretilir",
                    key=k_makbuz,
                )
            with m_col2:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                if st.button("↻", help="Yeni otomatik makbuz no üret", key=f"odm_oto_no_{rev}"):
                    yeni_rev = rev + 1
                    st.session_state["odm_form_rev"] = yeni_rev
                    st.session_state[f"odm_makbuz_{yeni_rev}"] = sonraki_makbuz_no()
                    st.session_state[f"odm_tarih_{yeni_rev}"] = tarih_dt if "tarih_dt" in locals() else datetime.now().date()
                    st.session_state[f"odm_cari_sec_{yeni_rev}"] = st.session_state.get(k_cari, "— Cari Seçin —")
                    st.session_state[f"odm_musteri_unvan_{yeni_rev}"] = st.session_state.get(k_musteri, "")
                    st.session_state[f"odm_odeme_yontemi_{yeni_rev}"] = st.session_state.get(k_yontem, "Nakit")
                    st.session_state[f"odm_tutar_{yeni_rev}"] = st.session_state.get(k_tutar, "0,00")
                    st.session_state[f"odm_aciklama_{yeni_rev}"] = st.session_state.get(k_aciklama, "")
                    st.rerun()
        with c2:
            tarih_dt = st.date_input("Tarih", format="DD.MM.YYYY", key=k_tarih)

        c3, c4 = st.columns(2, gap="small")
        cari_secenekleri = ["— Cari Seçin —"]
        cari_map: dict[str, dict] = {}
        for c in cariler:
            etiket = f"{c['unvan']} ({c['cari_kodu']})" if c["cari_kodu"] else c["unvan"]
            if etiket not in cari_map:
                cari_secenekleri.append(etiket)
                cari_map[etiket] = c

        with c3:
            secilen_cari_etiket = st.selectbox("Cari Hesap", options=cari_secenekleri, key=k_cari)
            if secilen_cari_etiket != st.session_state["odm_onceki_cari"]:
                st.session_state["odm_onceki_cari"] = secilen_cari_etiket
                if secilen_cari_etiket in cari_map:
                    st.session_state[k_musteri] = cari_map[secilen_cari_etiket]["hedef_isim"]
                else:
                    st.session_state[k_musteri] = ""
                st.rerun()

        with c4:
            musteri_unvan = st.text_input("Müşteri / Ünvan", placeholder="", key=k_musteri)

        c5, c6 = st.columns(2, gap="small")
        with c5:
            odeme_yontemi = st.selectbox(
                "Ödeme Yöntemi",
                options=["Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"],
                key=k_yontem,
            )
        with c6:
            tutar_str = st.text_input("Tutar (₺)", placeholder="0,00", key=k_tutar)

        aciklama = st.text_input("Açıklama (Opsiyonel)", placeholder="", key=k_aciklama)

        kaydet_btn = st.button(
            "Ödemeyi Kaydet",
            type="primary",
            use_container_width=True,
            key=f"odm_kaydet_{rev}",
        )

        if kaydet_btn:
            tutar_val = parse_tl(tutar_str)
            secili_cari_obj = cari_map.get(secilen_cari_etiket)
            yazilan_isim = (musteri_unvan or "").strip()

            if yazilan_isim:
                cari_unvan = yazilan_isim
                cari_id = secili_cari_obj["id"] if secili_cari_obj else None
            elif secili_cari_obj:
                cari_unvan = secili_cari_obj["hedef_isim"]
                cari_id = secili_cari_obj["id"]
            else:
                cari_unvan = ""
                cari_id = None

            if not cari_unvan:
                st.warning("Lütfen bir cari hesap seçin veya müşteri / ünvan yazın.")
            elif tutar_val <= 0:
                st.warning("Lütfen 0'dan büyük geçerli bir ödeme tutarı girin.")
            else:
                tarih_str = tarih_dt.strftime("%d.%m.%Y")
                girilen_no = (makbuz_no or "").strip()
                makbuz_adayi = girilen_no if girilen_no else sonraki_makbuz_no()

                try:
                    kaydedilen_no = odeme_kaydet(
                        makbuz_no=makbuz_adayi,
                        tarih=tarih_str,
                        cari_id=cari_id,
                        cari_unvan=cari_unvan,
                        odeme_yontemi=odeme_yontemi,
                        tutar=tutar_val,
                        aciklama=(aciklama or "").strip(),
                    )
                    yeni_rev = rev + 1
                    st.session_state["odm_form_rev"] = yeni_rev
                    st.session_state["odm_onceki_cari"] = "— Cari Seçin —"
                    st.session_state[f"odm_makbuz_{yeni_rev}"] = sonraki_makbuz_no()
                    st.session_state[f"odm_tarih_{yeni_rev}"] = datetime.now().date()
                    st.session_state[f"odm_cari_sec_{yeni_rev}"] = "— Cari Seçin —"
                    st.session_state[f"odm_musteri_unvan_{yeni_rev}"] = ""
                    st.session_state[f"odm_odeme_yontemi_{yeni_rev}"] = "Nakit"
                    st.session_state[f"odm_tutar_{yeni_rev}"] = "0,00"
                    st.session_state[f"odm_aciklama_{yeni_rev}"] = ""
                    st.session_state["_odm_bildirim"] = (
                        "success",
                        f"{cari_unvan} için ({kaydedilen_no}) ₺ {format_tl(tutar_val)} ödeme kaydedildi.",
                    )
                    st.rerun()
                except sqlite3.IntegrityError:
                    yeni_otomatik = sonraki_makbuz_no()
                    st.warning(
                        f"'{makbuz_adayi}' numarası zaten kayıtlı. Lütfen kutuya manuel farklı bir numara girin "
                        f"veya ↻ butonuna basarak '{yeni_otomatik}' numarasına geçip tekrar deneyin."
                    )

    st.markdown('<div class="odm-sec-head" style="margin-top:0.85rem;">Son Ödemeler</div>', unsafe_allow_html=True)

    if not odemeler:
        st.info("Henüz kayıtlı ödeme işlemi bulunmuyor. Yukarıdaki formdan ilk ödemenizi kaydedebilirsiniz.")
    else:
        for i in range(0, len(odemeler), 2):
            cols = st.columns(2, gap="small")
            for j in range(2):
                if i + j < len(odemeler):
                    item = odemeler[i + j]
                    b_cls = badge_class_for(item.get("odeme_yontemi"))
                    yontem_txt = html.escape((item.get("odeme_yontemi") or "NAKİT").upper())
                    unvan_txt = html.escape(str(item.get("cari_unvan") or "-"))
                    ham_no = item.get(no_col_gosterim) or item.get("makbuz_no") or item.get("fis_no") or "-"
                    makbuz_txt = html.escape(str(ham_no))
                    tarih_txt = html.escape(str(item.get("tarih") or "-"))
                    tutar_txt = html.escape(format_tl(item.get("tutar")))
                    acik_html = (
                        f'<div class="odm-sub" style="margin-top:-4px;">{html.escape(str(item["aciklama"]))}</div>'
                        if item.get("aciklama")
                        else ""
                    )
                    card_html = (
                        f'<div class="odm-card">'
                        f'<span class="odm-badge {b_cls}">{yontem_txt}</span>'
                        f'<div class="odm-name">{unvan_txt}</div>'
                        f'<div class="odm-sub">Makbuz: {makbuz_txt} • {tarih_txt}</div>'
                        f"{acik_html}"
                        f'<span class="odm-amt-pill">₺ {tutar_txt}</span>'
                        f"</div>"
                    )
                    with cols[j]:
                        st.markdown(card_html, unsafe_allow_html=True)
                        if st.button("Sil", key=f"del_odm_{item['id']}", use_container_width=True):
                            odeme_sil(int(item["id"]))
                            st.rerun()

    canli_para_formati_aktif_et()


def main():
    st.set_page_config(page_title="Ödeme İşlemleri", page_icon="💸", layout="centered")
    odeme_modulu_bileseni()


if __name__ == "__main__":
    main()