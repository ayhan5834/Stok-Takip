# -*- coding: utf-8 -*-
"""Mobil uyumlu Ödeme İşlemleri modülü - Tahsilat ile birebir liste/UI (odeme_modulu_web.py)."""
from __future__ import annotations

import html
import json
import os
import re
import traceback
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import streamlit as st
import streamlit.components.v1 as components

try:
    import psycopg
    from psycopg.rows import dict_row
    _PSYCOPG_VER = 3
except ImportError:
    psycopg = None
    dict_row = None
    _PSYCOPG_VER = 0

try:
    from psycopg_pool import ConnectionPool
except ImportError:
    ConnectionPool = None

try:
    import psycopg2
    import psycopg2.extras
    _PSYCOPG2_OK = True
except ImportError:
    psycopg2 = None
    _PSYCOPG2_OK = False

try:
    from db_baglanti import get_db_connection as _external_get_db_connection
except ImportError:
    _external_get_db_connection = None

PARA_KURU = Decimal("0.01")


def _guvenli_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    s = str(val)
    return s.encode("utf-8", errors="replace").decode("utf-8", errors="replace")


def _guvenli_param(val):
    if isinstance(val, (bytes, str)):
        return _guvenli_str(val)
    return val


def tr_lower(metin: str) -> str:
    return (
        _guvenli_str(metin)
        .replace("İ", "i")
        .replace("I", "ı")
        .lower()
    )


def tr_capitalize_word(kelime: str) -> str:
    if not kelime:
        return ""
    kucuk = tr_lower(kelime)
    ilk = kucuk[0]
    if ilk == "i":
        ilk_buyuk = "İ"
    elif ilk == "ı":
        ilk_buyuk = "I"
    else:
        ilk_buyuk = ilk.upper()
    return ilk_buyuk + kucuk[1:]


def baslik_harfleri_buyut(metin: str) -> str:
    temiz = " ".join(_guvenli_str(metin).strip().split())
    if not temiz:
        return ""
    return " ".join(tr_capitalize_word(parca) for parca in temiz.split(" "))


def _resolve_dsn() -> str:
    try:
        val = st.secrets.get("DATABASE_URL", "")
    except Exception:
        val = ""
    if val and str(val).strip():
        return str(val).strip()
    val = os.environ.get("DATABASE_URL", "")
    if val and str(val).strip():
        return str(val).strip()
    for key in ("SUPABASE_DB_URL", "POSTGRES_URL"):
        val = os.environ.get(key)
        if val and str(val).strip():
            return str(val).strip()
    try:
        for key in ("SUPABASE_DB_URL", "POSTGRES_URL", "database_url"):
            val = st.secrets.get(key)
            if val and str(val).strip():
                return str(val).strip()
        for section_name in ("postgres", "supabase", "database", "connections"):
            section = st.secrets.get(section_name)
            if not hasattr(section, "get"):
                continue
            for key in ("url", "database_url", "dsn"):
                val = section.get(key)
                if val and str(val).strip():
                    return str(val).strip()
            for sub_name in ("postgres", "supabase", "database"):
                sub_section = section.get(sub_name)
                if hasattr(sub_section, "get"):
                    for key in ("url", "database_url", "dsn"):
                        val = sub_section.get(key)
                        if val and str(val).strip():
                            return str(val).strip()
    except Exception:
        pass
    return ""


class _PgCursorWrapper:
    def __init__(self, cur, is_v3: bool):
        self._cur = cur
        self._is_v3 = is_v3

    @staticmethod
    def _sql_qmark_to_pg(sql: str) -> str:
        out = []
        in_str = False
        i = 0
        n = len(sql)
        while i < n:
            ch = sql[i]
            if ch == "'":
                out.append(ch)
                if in_str and i + 1 < n and sql[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_str = not in_str
            elif ch == "?" and not in_str:
                out.append("%s")
            else:
                out.append(ch)
            i += 1
        return "".join(out)

    def execute(self, sql: str, params=None):
        query = self._sql_qmark_to_pg(sql)
        if params is None:
            self._cur.execute(query)
        else:
            safe_params = tuple(_guvenli_param(p) for p in params)
            self._cur.execute(query, safe_params)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def lastrowid(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        if isinstance(row, dict):
            return row.get("id")
        return row[0]

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _PgConnectionWrapper:
    def __init__(self, conn, is_v3: bool, pool=None):
        self._conn = conn
        self._is_v3 = is_v3
        self._pool = pool
        self._released = False

    def cursor(self):
        if self._is_v3:
            cur = self._conn.cursor(row_factory=dict_row)
        else:
            cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        return _PgCursorWrapper(cur, self._is_v3)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        if self._released:
            return
        self._released = True
        if self._pool is not None:
            self._pool.putconn(self._conn)
        else:
            self._conn.close()

    def __getattr__(self, name):
        return getattr(self._conn, name)


@st.cache_resource
def get_pg_pool(dsn: str):
    if not dsn or ConnectionPool is None or _PSYCOPG_VER != 3:
        return None
    return ConnectionPool(
        dsn,
        min_size=1,
        max_size=5,
        kwargs={
            "row_factory": dict_row,
            "prepare_threshold": None,
            "options": "-c client_encoding=UTF8",
        },
    )


def get_connection():
    dsn = _resolve_dsn()
    if _external_get_db_connection is not None and not dsn:
        conn = _external_get_db_connection()
        if isinstance(conn, _PgConnectionWrapper):
            return conn
        if _PSYCOPG_VER == 3 and hasattr(conn, "info"):
            return _PgConnectionWrapper(conn, True)
        if _PSYCOPG2_OK and hasattr(conn, "dsn"):
            return _PgConnectionWrapper(conn, False)
        return conn

    if not dsn:
        raise RuntimeError("Supabase bağlantı dizesi (DATABASE_URL) bulunamadı.")

    pool = get_pg_pool(dsn)
    if pool is not None:
        return _PgConnectionWrapper(pool.getconn(), True, pool=pool)

    if _PSYCOPG_VER == 3:
        conn = psycopg.connect(dsn, autocommit=False, options="-c client_encoding=UTF8")
        return _PgConnectionWrapper(conn, True)
    if _PSYCOPG2_OK:
        conn = psycopg2.connect(dsn, options="-c client_encoding=UTF8")
        try:
            conn.set_client_encoding("UTF8")
        except Exception:
            pass
        return _PgConnectionWrapper(conn, False)
    raise RuntimeError("psycopg veya psycopg2 kurulu değil.")


def _tablo_var_mi(cur, tablo: str) -> bool:
    cur.execute(
        """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (tablo,),
    )
    return cur.fetchone() is not None


def _kolonlar(cur, tablo: str) -> set[str]:
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (tablo,),
    )
    return {row["column_name"] for row in cur.fetchall()}


def _kolon_bul(cols: set[str], adaylar: tuple[str, ...]) -> str | None:
    for a in adaylar:
        if a in cols:
            return a
    cols_cf = {tr_lower(c): c for c in cols}
    for a in adaylar:
        if tr_lower(a) in cols_cf:
            return cols_cf[tr_lower(a)]
    return None


def _ensure_columns(cur, table_name: str, expected_cols: dict) -> None:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
        raise ValueError(f"Geçersiz tablo adı: {table_name}")
    existing = _kolonlar(cur, table_name)
    for col_name, col_def in expected_cols.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", col_name):
            raise ValueError(f"Geçersiz sütun adı: {col_name}")
        if col_name not in existing:
            cur.execute(f'ALTER TABLE public."{table_name}" ADD COLUMN "{col_name}" {col_def}')


def _decimal_cevir(val, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None or val == "":
        return default
    if isinstance(val, Decimal):
        return val if val.is_finite() else default
    if isinstance(val, (int, float)):
        d = Decimal(str(val))
        return d if d.is_finite() else default

    s = _guvenli_str(val).strip().replace("₺", "").replace("TL", "").replace(" ", "")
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


def format_tr(val) -> str:
    d = _decimal_cevir(val, Decimal("0.00"))
    neg = d < 0
    mutlak = abs(_para_yuvarla(d))
    s = f"{mutlak:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s}"


format_tl = format_tr


def parse_tl(text) -> float:
    return float(_para_yuvarla(abs(_decimal_cevir(text, Decimal("0.00")))))


def _tarih_str_tr(val) -> str:
    if isinstance(val, datetime):
        return val.strftime("%d.%m.%Y")
    if isinstance(val, date):
        return val.strftime("%d.%m.%Y")
    s = _guvenli_str(val).strip()
    if not s:
        return datetime.now().strftime("%d.%m.%Y")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:19], fmt).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return s


def _tarih_date(val) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = _guvenli_str(val).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return datetime.now().date()


@st.cache_resource
def init_db() -> None:
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.cariler (
                id BIGSERIAL PRIMARY KEY,
                cari_kodu TEXT UNIQUE NOT NULL,
                unvan TEXT NOT NULL,
                ticari_unvan TEXT,
                grup TEXT DEFAULT 'Müşteri',
                grubu TEXT DEFAULT 'GENEL',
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
                adres TEXT,
                bakiye NUMERIC(14, 2) DEFAULT 0,
                guncelleme_tarihi DATE DEFAULT CURRENT_DATE,
                olusturma_zamani TIMESTAMPTZ DEFAULT NOW()
            )
            """
        )

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.odemeler (
                id BIGSERIAL PRIMARY KEY,
                makbuz_no TEXT UNIQUE NOT NULL,
                tarih TEXT NOT NULL,
                vade_tarihi TEXT,
                cari_id BIGINT,
                cari_unvan TEXT NOT NULL,
                odeme_yontemi TEXT NOT NULL,
                tutar NUMERIC(14, 2) NOT NULL DEFAULT 0,
                aciklama TEXT,
                bakiye_etkisi NUMERIC(14, 2) DEFAULT 0,
                olusturma_zamani TIMESTAMPTZ DEFAULT NOW()
            )
            """
        )

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.kasa_hareketleri (
                id BIGSERIAL PRIMARY KEY,
                tarih TEXT NOT NULL,
                islem_turu TEXT NOT NULL,
                kanal TEXT,
                belge_no TEXT,
                referans_no TEXT,
                cari_unvan TEXT,
                odeme_yontemi TEXT,
                tutar NUMERIC(14, 2) NOT NULL DEFAULT 0,
                aciklama TEXT,
                olusturma_zamani TIMESTAMPTZ DEFAULT NOW()
            )
            """
        )

        _ensure_columns(
            cur,
            "odemeler",
            {
                "makbuz_no": "TEXT",
                "tarih": "TEXT",
                "vade_tarihi": "TEXT",
                "cari_id": "BIGINT",
                "cari_unvan": "TEXT",
                "odeme_yontemi": "TEXT",
                "tutar": "NUMERIC(14, 2) DEFAULT 0",
                "aciklama": "TEXT",
                "bakiye_etkisi": "NUMERIC(14, 2) DEFAULT 0",
            },
        )
        _ensure_columns(
            cur,
            "kasa_hareketleri",
            {
                "kanal": "TEXT",
                "belge_no": "TEXT",
                "referans_no": "TEXT",
                "cari_unvan": "TEXT",
                "odeme_yontemi": "TEXT",
                "tutar": "NUMERIC(14, 2) DEFAULT 0",
                "aciklama": "TEXT",
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


@st.cache_data(ttl=120)
def _carileri_yukle() -> list[dict]:
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    try:
        if not _tablo_var_mi(cur, "cariler"):
            return []
        cols = _kolonlar(cur, "cariler")
        c_kod = _kolon_bul(cols, ("cari_kodu", "CariKod"))
        c_unvan = _kolon_bul(cols, ("ticari_unvan", "unvan", "cari_adi"))
        c_grubu = _kolon_bul(cols, ("grubu", "grup"))
        c_bakiye = _kolon_bul(cols, ("bakiye",))
        if not c_unvan:
            return []

        sec = [
            "id",
            f"COALESCE({c_kod}, '') AS cari_kodu" if c_kod else "'' AS cari_kodu",
            f"COALESCE({c_unvan}, '') AS unvan",
            f"COALESCE({c_grubu}, 'GENEL') AS grubu" if c_grubu else "'GENEL' AS grubu",
            f"COALESCE({c_bakiye}, 0) AS bakiye" if c_bakiye else "0 AS bakiye",
        ]
        cur.execute(
            f"SELECT {', '.join(sec)} FROM public.cariler "
            f"WHERE {c_unvan} IS NOT NULL AND TRIM({c_unvan}) <> '' "
            f"ORDER BY LOWER(TRIM({c_unvan})) ASC"
        )
        rows = cur.fetchall()

        kayitlar: list[dict] = []
        gorulen: set[str] = set()
        for r in rows:
            unvan = baslik_harfleri_buyut(_guvenli_str(r.get("unvan")).strip())
            if not unvan:
                continue
            key = tr_lower(unvan)
            if key in gorulen:
                continue
            gorulen.add(key)
            kayitlar.append(
                {
                    "id": r.get("id"),
                    "cari_kodu": _guvenli_str(r.get("cari_kodu")).strip(),
                    "unvan": unvan,
                    "grubu": _guvenli_str(r.get("grubu") or "GENEL").strip().upper(),
                    "bakiye": float(_decimal_cevir(r.get("bakiye"), Decimal("0.00"))),
                }
            )
        return kayitlar
    finally:
        cur.close()
        conn.close()


def _cari_bakiye_guncelle(cur, cari_id, cari_unvan: str, degisim_tutar: float) -> None:
    if not _tablo_var_mi(cur, "cariler"):
        raise RuntimeError("Cari tablosu bulunamadı.")
    cols = _kolonlar(cur, "cariler")
    c_bakiye = _kolon_bul(cols, ("bakiye",))
    c_unvan = _kolon_bul(cols, ("ticari_unvan", "unvan", "cari_adi"))
    if not c_bakiye or not c_unvan:
        raise RuntimeError("Cari bakiye veya ünvan alanı bulunamadı.")
    unvan_temiz = _guvenli_str(cari_unvan).strip()
    if not unvan_temiz:
        raise RuntimeError("Cari ünvanı boş olamaz.")

    if cari_id is not None:
        cur.execute(
            f"SELECT id FROM public.cariler WHERE id = ? AND LOWER(TRIM({c_unvan})) = LOWER(TRIM(?))",
            (int(cari_id), unvan_temiz),
        )
    else:
        cur.execute(
            f"SELECT id FROM public.cariler WHERE LOWER(TRIM({c_unvan})) = LOWER(TRIM(?))",
            (unvan_temiz,),
        )
    rows = cur.fetchall()
    if len(rows) != 1:
        raise RuntimeError("Cari kaydı bulunamadı veya ünvan birden fazla kayıtta var. İşlem iptal edildi.")
    cur.execute(
        f"UPDATE public.cariler SET {c_bakiye} = ROUND(COALESCE({c_bakiye}, 0)::numeric + ?::numeric, 2), guncelleme_tarihi = CURRENT_DATE WHERE id = ?",
        (degisim_tutar, rows[0]["id"]),
    )


def _sonraki_makbuz_no(cur) -> str:
    yil = datetime.now().year
    prefix = f"ODM-{yil}-"
    cols = _kolonlar(cur, "odemeler")
    c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
    if not c_makbuz:
        return f"{prefix}0001"
    cur.execute(
        f"SELECT {c_makbuz} AS mno FROM public.odemeler WHERE {c_makbuz} LIKE ?",
        (f"{prefix}%",),
    )
    max_num = 0
    for r in cur.fetchall():
        mno = _guvenli_str(r.get("mno")).strip()
        m = re.search(r"(\d+)$", mno)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{prefix}{max_num + 1:04d}"


def sonraki_makbuz_no() -> str:
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    try:
        return _sonraki_makbuz_no(cur)
    finally:
        cur.close()
        conn.close()


def kanal_eslestir(yontem: str) -> str:
    y = tr_lower(yontem)
    if "nakit" in y:
        return "Nakit Kasa"
    if "havale" in y or "eft" in y or "banka" in y:
        return "Banka / Havale"
    if "kredi" in y or "pos" in y or "kart" in y:
        return "POS / Kredi Kartı"
    return "Çek / Senet"


def _kasa_kaydi_ekle(cur, tarih_str: str, cari_unvan: str, odeme_yontemi: str, makbuz_no: str, tutar: float, aciklama: str) -> None:
    if not _tablo_var_mi(cur, "kasa_hareketleri"):
        return
    cols = _kolonlar(cur, "kasa_hareketleri")
    kanal = kanal_eslestir(odeme_yontemi)
    kasa_acik = baslik_harfleri_buyut(aciklama) or f"Ödeme - {makbuz_no}"
    veri_adaylari: dict[str, object] = {
        "tarih": _guvenli_str(tarih_str),
        "islem_turu": "ÇIKIŞ",
        "kanal": _guvenli_str(kanal),
        "cari_unvan": _guvenli_str(cari_unvan),
        "referans_no": _guvenli_str(makbuz_no),
        "belge_no": _guvenli_str(makbuz_no),
        "odeme_yontemi": _guvenli_str(odeme_yontemi),
        "tutar": tutar,
        "aciklama": _guvenli_str(kasa_acik),
    }
    hedef_kolonlar = [k for k in veri_adaylari if k in cols]
    if not hedef_kolonlar or "tutar" not in hedef_kolonlar:
        return
    placeholders = ", ".join("?" for _ in hedef_kolonlar)
    kolon_sql = ", ".join(f'"{k}"' for k in hedef_kolonlar)
    degerler = [_guvenli_param(veri_adaylari[k]) for k in hedef_kolonlar]
    cur.execute(f'INSERT INTO public.kasa_hareketleri ({kolon_sql}) VALUES ({placeholders})', degerler)


def _kasa_kaydi_sil(cur, makbuz_no: str) -> None:
    makbuz_no = _guvenli_str(makbuz_no).strip()
    if not makbuz_no or not _tablo_var_mi(cur, "kasa_hareketleri"):
        return
    cols = _kolonlar(cur, "kasa_hareketleri")
    ref_col = _kolon_bul(cols, ("referans_no", "belge_no"))
    if not ref_col:
        return
    tur_col = _kolon_bul(cols, ("islem_turu",))
    if tur_col:
        cur.execute(
            f'DELETE FROM public.kasa_hareketleri '
            f'WHERE "{ref_col}" = %s '
            f'AND (strpos(lower(coalesce("{tur_col}", \'\')), \'cikis\') > 0 '
            f'OR strpos(lower(coalesce("{tur_col}", \'\')), \'çıkış\') > 0 '
            f'OR strpos(lower(coalesce("{tur_col}", \'\')), \'cıkıs\') > 0 '
            f'OR strpos(lower(coalesce("{tur_col}", \'\')), \'çikis\') > 0)',
            (makbuz_no,),
        )
    else:
        cur.execute(f'DELETE FROM public.kasa_hareketleri WHERE "{ref_col}" = %s', (makbuz_no,))


def odeme_kaydet(makbuz_no: str, tarih, cari_id, cari_unvan: str, odeme_yontemi: str, tutar: float, aciklama: str) -> tuple[bool, str]:
    init_db()
    tarih_str = _tarih_str_tr(tarih)
    unvan_temiz = baslik_harfleri_buyut(cari_unvan)
    yontem_temiz = _guvenli_str(odeme_yontemi or "Nakit").strip()
    acik_temiz = baslik_harfleri_buyut(aciklama)
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)
    bakiye_etkisi_flt = float(tutar_dec)

    conn = get_connection()
    cur = conn.cursor()
    try:
        cols = _kolonlar(cur, "odemeler")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
        makbuz_aday = _guvenli_str(makbuz_no).strip() or _sonraki_makbuz_no(cur)
        cur.execute(
            f'SELECT 1 FROM public.odemeler WHERE LOWER(TRIM(COALESCE("{c_makbuz}", \'\'))) = LOWER(TRIM(?)) LIMIT 1',
            (makbuz_aday,),
        )
        if cur.fetchone():
            makbuz_aday = _sonraki_makbuz_no(cur)

        veri_adaylari: dict[str, object] = {
            "makbuz_no": makbuz_aday,
            "tarih": tarih_str,
            "vade_tarihi": tarih_str,
            "cari_id": cari_id,
            "cari_unvan": unvan_temiz,
            "odeme_yontemi": yontem_temiz,
            "tutar": tutar_net,
            "bakiye_etkisi": bakiye_etkisi_flt,
            "aciklama": acik_temiz,
        }
        hedef_kolonlar = [k for k in veri_adaylari if k in cols]
        placeholders = ", ".join("?" for _ in hedef_kolonlar)
        kolon_sql = ", ".join(f'"{k}"' for k in hedef_kolonlar)
        degerler = [_guvenli_param(veri_adaylari[k]) for k in hedef_kolonlar]

        cur.execute(f'INSERT INTO public.odemeler ({kolon_sql}) VALUES ({placeholders})', degerler)
        _kasa_kaydi_ekle(cur, tarih_str, unvan_temiz, yontem_temiz, makbuz_aday, tutar_net, acik_temiz)
        _cari_bakiye_guncelle(cur, cari_id, unvan_temiz, bakiye_etkisi_flt)
        conn.commit()
        _carileri_yukle.clear()
        return True, f"{makbuz_aday} kaydedildi ve kasa/cari bakiyeleri güncellendi."
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, f"Ödeme kaydı sırasında hata oluştu: {_guvenli_str(exc)}"
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def odeme_guncelle(odeme_id: int, makbuz_no: str, tarih, cari_id, cari_unvan: str, odeme_yontemi: str, tutar: float, aciklama: str) -> tuple[bool, str]:
    init_db()
    tarih_str = _tarih_str_tr(tarih)
    unvan_temiz = baslik_harfleri_buyut(cari_unvan)
    yontem_temiz = _guvenli_str(odeme_yontemi or "Nakit").strip()
    acik_temiz = baslik_harfleri_buyut(aciklama)
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)
    bakiye_etkisi_flt = float(tutar_dec)

    conn = get_connection()
    cur = conn.cursor()
    adim = "baslangic"
    try:
        adim = "eski_kayit_oku"
        cols = _kolonlar(cur, "odemeler")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
        c_cari_id = "cari_id" if "cari_id" in cols else None

        cur.execute("SELECT * FROM public.odemeler WHERE id = ?", (int(odeme_id),))
        eski = cur.fetchone()
        if not eski:
            return False, "Güncellenecek ödeme kaydı bulunamadı."

        eski_makbuz = _guvenli_str(eski.get(c_makbuz)).strip() if c_makbuz else ""
        eski_unvan = _guvenli_str(eski.get(c_unvan)).strip() if c_unvan else ""
        eski_etki = float(_para_yuvarla(_decimal_cevir(eski.get(c_etki), Decimal("0.00")))) if c_etki else 0.0
        eski_cari_id = eski.get(c_cari_id) if c_cari_id else None

        adim = "eski_kasa_sil"
        _kasa_kaydi_sil(cur, eski_makbuz)

        adim = "eski_cari_bakiye_geri_al"
        _cari_bakiye_guncelle(cur, eski_cari_id, eski_unvan, -eski_etki)

        adim = "makbuz_kontrol"
        makbuz_aday = _guvenli_str(makbuz_no).strip() or eski_makbuz or _sonraki_makbuz_no(cur)
        cur.execute(
            f'SELECT 1 FROM public.odemeler WHERE id <> ? AND LOWER(TRIM(COALESCE("{c_makbuz}", \'\'))) = LOWER(TRIM(?)) LIMIT 1',
            (int(odeme_id), makbuz_aday),
        )
        if cur.fetchone():
            makbuz_aday = _sonraki_makbuz_no(cur)

        veri_adaylari: dict[str, object] = {
            "makbuz_no": makbuz_aday,
            "tarih": tarih_str,
            "vade_tarihi": tarih_str,
            "cari_id": cari_id,
            "cari_unvan": _guvenli_str(unvan_temiz),
            "odeme_yontemi": _guvenli_str(yontem_temiz),
            "tutar": tutar_net,
            "bakiye_etkisi": bakiye_etkisi_flt,
            "aciklama": _guvenli_str(acik_temiz),
        }
        hedef_kolonlar = [k for k in veri_adaylari if k in cols]
        set_sql = ", ".join(f'"{k}" = ?' for k in hedef_kolonlar)
        degerler = [_guvenli_param(veri_adaylari[k]) for k in hedef_kolonlar] + [int(odeme_id)]

        adim = "odeme_update"
        cur.execute(f"UPDATE public.odemeler SET {set_sql} WHERE id = ?", degerler)

        adim = "yeni_kasa_ekle"
        _kasa_kaydi_ekle(cur, tarih_str, _guvenli_str(unvan_temiz), yontem_temiz, makbuz_aday, tutar_net, _guvenli_str(acik_temiz))

        adim = "yeni_cari_bakiye_guncelle"
        _cari_bakiye_guncelle(cur, cari_id, _guvenli_str(unvan_temiz), bakiye_etkisi_flt)

        adim = "commit"
        conn.commit()
        _carileri_yukle.clear()
        return True, f"{makbuz_aday} güncellendi ve kasa/cari bakiyeleri düzeltildi."
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        parcalar = []
        for a in getattr(exc, "args", ()):
            if isinstance(a, bytes):
                parcalar.append(a.decode("utf-8", errors="replace"))
            else:
                parcalar.append(_guvenli_str(a))
        detay = " | ".join(parcalar) if parcalar else _guvenli_str(exc)
        try:
            tb = traceback.format_exc()
            satir = _guvenli_str(tb.splitlines()[-1]) if tb.splitlines() else detay
        except Exception:
            satir = detay
        return False, f"Güncelleme hatası [{adim}] ({type(exc).__name__}): {detay} | {satir}"
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def odeme_sil(odeme_id: int) -> tuple[bool, str]:
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cols = _kolonlar(cur, "odemeler")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
        c_cari_id = "cari_id" if "cari_id" in cols else None

        cur.execute("SELECT * FROM public.odemeler WHERE id = ?", (int(odeme_id),))
        row = cur.fetchone()
        if not row:
            return False, "Silinecek ödeme kaydı bulunamadı."

        makbuz_no = _guvenli_str(row.get(c_makbuz)).strip() if c_makbuz else ""
        unvan = _guvenli_str(row.get(c_unvan)).strip() if c_unvan else ""
        etki_val = float(_para_yuvarla(_decimal_cevir(row.get(c_etki), Decimal("0.00")))) if c_etki else 0.0
        cari_id = row.get(c_cari_id) if c_cari_id else None

        _kasa_kaydi_sil(cur, makbuz_no)
        _cari_bakiye_guncelle(cur, cari_id, unvan, -etki_val)
        cur.execute("DELETE FROM public.odemeler WHERE id = ?", (int(odeme_id),))
        conn.commit()
        _carileri_yukle.clear()
        return True, f"{makbuz_no or 'Kayıt'} silindi ve kasa/cari etkileri geri alındı."
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, f"Silme sırasında hata oluştu: {_guvenli_str(exc)}"
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def _odemeleri_yukle(limit: int = 200) -> tuple[list[dict], dict[str, Decimal]]:
    init_db()
    bugun_tr = datetime.now().strftime("%d.%m.%Y")
    bugun_iso = datetime.now().strftime("%Y-%m-%d")

    conn = get_connection()
    cur = conn.cursor()
    try:
        cols = _kolonlar(cur, "odemeler")
        c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
        c_tarih = _kolon_bul(cols, ("tarih", "islem_tarihi"))
        c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
        c_yontem = _kolon_bul(cols, ("odeme_yontemi", "islem_turu"))
        c_tutar = _kolon_bul(cols, ("tutar",))
        c_acik = _kolon_bul(cols, ("aciklama",))
        c_cari_id = "cari_id" if "cari_id" in cols else None

        tutar_expr = f'COALESCE("{c_tutar}", 0)' if c_tutar else "0"
        cur.execute(f"SELECT COALESCE(SUM({tutar_expr}), 0) AS s FROM public.odemeler")
        toplam_odeme = _decimal_cevir((cur.fetchone() or {}).get("s"))

        if c_tarih:
            cur.execute(
                f"SELECT COALESCE(SUM({tutar_expr}), 0) AS s FROM public.odemeler WHERE TRIM({c_tarih}) IN (?, ?)",
                (bugun_tr, bugun_iso),
            )
            bugun_odeme = _decimal_cevir((cur.fetchone() or {}).get("s"))
        else:
            bugun_odeme = Decimal("0.00")

        toplam_borc = Decimal("0.00")
        if _tablo_var_mi(cur, "cariler"):
            c_cols = _kolonlar(cur, "cariler")
            c_bak = _kolon_bul(c_cols, ("bakiye",))
            if c_bak:
                cur.execute(f"SELECT COALESCE(SUM({c_bak}), 0) AS s FROM public.cariler WHERE {c_bak} < 0")
                toplam_borc = abs(_decimal_cevir((cur.fetchone() or {}).get("s")))

        cur.execute("SELECT * FROM public.odemeler ORDER BY id DESC LIMIT ?", (int(limit),))
        rows = cur.fetchall()
        kayitlar: list[dict] = []
        for r in rows:
            tutar_d = _decimal_cevir(r.get(c_tutar), Decimal("0.00")) if c_tutar else Decimal("0.00")
            kayitlar.append(
                {
                    "id": r.get("id"),
                    "cari_id": r.get(c_cari_id) if c_cari_id else None,
                    "makbuz_no": _guvenli_str(r.get(c_makbuz) or "-").strip() if c_makbuz else "-",
                    "tarih": _tarih_str_tr(r.get(c_tarih)) if c_tarih else bugun_tr,
                    "cari_unvan": baslik_harfleri_buyut(_guvenli_str(r.get(c_unvan) or "-").strip()) if c_unvan else "-",
                    "odeme_yontemi": _guvenli_str(r.get(c_yontem) or "Nakit").strip() if c_yontem else "Nakit",
                    "tutar": float(tutar_d),
                    "aciklama": baslik_harfleri_buyut(_guvenli_str(r.get(c_acik) or "").strip()) if c_acik else "",
                }
            )
        return kayitlar, {
            "toplam": _para_yuvarla(toplam_odeme),
            "bugun": _para_yuvarla(bugun_odeme),
            "kalan_borc": _para_yuvarla(toplam_borc),
        }
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def canli_para_formati_aktif_et(rev: int = 0, oturum_id: int = 0) -> None:
    components.html(
        r"""
        <script>
        (function () {
            const doc = window.parent.document;
            const win = window.parent;
            if (win.__odmParaFormatHandler) doc.removeEventListener("input", win.__odmParaFormatHandler, true);
            if (win.__odmParaFocusHandler) doc.removeEventListener("focusin", win.__odmParaFocusHandler, true);
            if (win.__odmParaBlurHandler) doc.removeEventListener("focusout", win.__odmParaBlurHandler, true);

            function tutarAlaniMi(input) {
                return input && input.tagName === "INPUT" &&
                    input.getAttribute("placeholder") === "0,00" &&
                    !!input.closest('[class*="st-key-odm_tutar_"]');
            }
            function degerAta(input, yeniDeger) {
                const eski = input.value;
                const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, "value")?.set;
                if (setter) setter.call(input, yeniDeger);
                else input.value = yeniDeger;
                if (input._valueTracker) input._valueTracker.setValue(eski);
                input.dispatchEvent(new win.Event("input", { bubbles: true }));
            }
            function durumGuncelle(input) {
                if (!tutarAlaniMi(input)) return;
                const wrap = input.closest('[data-testid="stTextInput"]');
                const raw = String(input.value || "").trim();
                const aktif = doc.activeElement === input || (raw && raw !== "0,00");
                if (wrap) wrap.classList.toggle("odm-tutar-aktif", !!aktif);
            }
            function formatla(e) {
                if (!e.isTrusted || !tutarAlaniMi(e.target)) return;
                const input = e.target;
                const eski = input.value;
                const imlec = input.selectionStart == null ? eski.length : input.selectionStart;
                const val = eski.replace(/[^0-9.,]/g, "");
                const virgulIdx = val.lastIndexOf(",");
                let tamKisim = val, kurusKismi = "";
                if (virgulIdx !== -1) {
                    tamKisim = val.slice(0, virgulIdx);
                    kurusKismi = "," + val.slice(virgulIdx + 1).replace(/\D/g, "").slice(0, 2);
                } else {
                    const m = val.match(/\.(\d{1,2})$/);
                    if (m) { tamKisim = val.slice(0, -m[0].length); kurusKismi = "," + m[1]; }
                }
                let rakam = tamKisim.replace(/\D/g, "").replace(/^0+(?=\d)/, "");
                if (!rakam && kurusKismi) rakam = "0";
                const yeni = rakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + kurusKismi;
                if (eski !== yeni) {
                    const oncesiRakam = (eski.slice(0, imlec).match(/\d/g) || []).length;
                    const kurusta = eski.slice(0, imlec).includes(",");
                    degerAta(input, yeni);
                    let pos = 0, say = 0;
                    while (pos < yeni.length && say < oncesiRakam) { if (/\d/.test(yeni[pos])) say++; pos++; }
                    if (kurusta && yeni.includes(",")) pos = Math.max(pos, yeni.indexOf(",") + 1);
                    try { input.setSelectionRange(pos, pos); } catch (_) {}
                }
                durumGuncelle(input);
            }
            win.__odmParaFormatHandler = formatla;
            doc.addEventListener("input", formatla, true);
            win.__odmParaFocusHandler = e => { if (tutarAlaniMi(e.target)) { e.target.setAttribute("inputmode", "decimal"); durumGuncelle(e.target); } };
            doc.addEventListener("focusin", win.__odmParaFocusHandler, true);
            win.__odmParaBlurHandler = e => { if (tutarAlaniMi(e.target)) setTimeout(() => durumGuncelle(e.target), 0); };
            doc.addEventListener("focusout", win.__odmParaBlurHandler, true);
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def acilir_oneri_listesini_aktif_et(cari_onerileri: list[dict], rev: int = 0, oturum_id: int = 0) -> None:
    cari_js = json.dumps(cari_onerileri if isinstance(cari_onerileri, list) else [], ensure_ascii=False).replace("<", "\\u003c")
    tag = f"{oturum_id}:{rev}"
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const cariList = {cari_js};
            const revTag = "{tag}";
            if (!doc.getElementById("odm-acilir-oneri-stil")) {{
                const style = doc.createElement("style");
                style.id = "odm-acilir-oneri-stil";
                style.textContent = `
                    .acilir-oneri-menu {{ position:fixed!important; z-index:99998!important; background:#2c3e50!important; border:1px solid #4a587f!important; border-radius:10px!important; box-shadow:0 12px 28px rgba(15,23,42,.35)!important; max-height:240px!important; overflow-y:auto!important; padding:4px 0!important; }}
                    .acilir-oneri-oge {{ padding:8px 12px!important; cursor:pointer!important; color:#f8fafc!important; border-bottom:1px solid rgba(255,255,255,.08)!important; font-size:12.5px!important; }}
                    .acilir-oneri-oge:last-child {{ border-bottom:none!important; }}
                    .acilir-oneri-oge:hover {{ background:#164e63!important; }}
                    .acilir-oneri-baslik {{ font-weight:700!important; color:#fff!important; display:block!important; }}
                    .acilir-oneri-alt {{ font-size:11px!important; color:#cbd5e1!important; display:block!important; margin-top:2px!important; }}
                `;
                doc.head.appendChild(style);
            }}
            function trKucuk(s) {{ return String(s || "").replace(/İ/g,"i").replace(/I/g,"ı").toLowerCase(); }}
            function trBaslik(str) {{
                return String(str || "").split(/(\\s+)/).map(p => {{
                    if (/^\\s+$/.test(p) || !p) return p;
                    const low = p.replace(/İ/g,"i").replace(/I/g,"ı").toLocaleLowerCase("tr-TR");
                    const ilk = low.charAt(0);
                    return (ilk === "i" ? "İ" : (ilk === "ı" ? "I" : ilk.toLocaleUpperCase("tr-TR"))) + low.slice(1);
                }}).join("");
            }}
            function nativeDegerAta(inp, val) {{
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
                if (setter) setter.call(inp, val); else inp.value = val;
                if (inp._valueTracker) inp._valueTracker.setValue("");
                inp.dispatchEvent(new Event("input", {{ bubbles: true }}));
                inp.dispatchEvent(new Event("change", {{ bubbles: true }}));
            }}
            function kapat() {{ doc.getElementById("odm-aktif-acilir-oneri-menu")?.remove(); }}
            function goster(inp) {{
                kapat();
                const q = trKucuk(inp.value).trim();
                const eslesen = (q ? cariList.filter(x => trKucuk(x.unvan).includes(q) || trKucuk(x.kod).includes(q) || trKucuk(x.grup).includes(q)) : cariList).slice(0, 8);
                if (!eslesen.length) return;
                const rect = inp.getBoundingClientRect();
                if (!rect.width) return;
                const menu = doc.createElement("div");
                menu.id = "odm-aktif-acilir-oneri-menu";
                menu.className = "acilir-oneri-menu";
                menu.style.left = Math.max(8, rect.left) + "px";
                menu.style.top = (rect.bottom + 4) + "px";
                menu.style.width = Math.max(rect.width, 240) + "px";
                eslesen.forEach(item => {{
                    const div = doc.createElement("div");
                    div.className = "acilir-oneri-oge";
                    const altTxt = [item.kod, item.grup, item.bakiye_txt].filter(Boolean).join(" • ");
                    div.innerHTML = `<span class="acilir-oneri-baslik">${{item.unvan}}</span><span class="acilir-oneri-alt">${{altTxt}}</span>`;
                    div.addEventListener("pointerdown", e => {{ e.preventDefault(); e.stopPropagation(); nativeDegerAta(inp, item.unvan); kapat(); }});
                    menu.appendChild(div);
                }});
                doc.body.appendChild(menu);
            }}
            function bagla() {{
                doc.querySelectorAll('[data-testid="stTextInput"] input').forEach(inp => {{
                    const wrap = inp.closest('[data-testid="stTextInput"]');
                    const lblText = wrap?.querySelector("label")?.textContent || "";
                    const ph = inp.getAttribute("placeholder") || "";
                    const isCariInput = lblText.includes("Müşteri / Ünvan");
                    const isAciklama = lblText.includes("Açıklama");
                    const isAra = ph.includes("Ara");
                    if (!isCariInput && !isAciklama && !isAra) return;
                    if (inp.dataset.odmOneriRev === revTag) return;
                    inp.dataset.odmOneriRev = revTag;
                    inp.addEventListener("input", () => {{
                        const bas = inp.selectionStart ?? inp.value.length;
                        const son = inp.selectionEnd ?? inp.value.length;
                        const yeni = trBaslik(inp.value);
                        if (yeni !== inp.value) {{ nativeDegerAta(inp, yeni); try {{ inp.setSelectionRange(bas, son); }} catch (_) {{}} }}
                        if (isCariInput) goster(inp);
                    }});
                    inp.addEventListener("focus", () => {{ if (isCariInput) goster(inp); }});
                    inp.addEventListener("click", () => {{ if (isCariInput) goster(inp); }});
                }});
            }}
            if (window.parent.__odmOneriDocClick) doc.removeEventListener("pointerdown", window.parent.__odmOneriDocClick, true);
            window.parent.__odmOneriDocClick = e => {{
                const m = doc.getElementById("odm-aktif-acilir-oneri-menu");
                if (!m || m.contains(e.target) || e.target?.tagName === "INPUT") return;
                kapat();
            }};
            doc.addEventListener("pointerdown", window.parent.__odmOneriDocClick, true);
            if (window.parent.__odmOneriObs) window.parent.__odmOneriObs.disconnect();
            kapat(); bagla();
            const obs = new MutationObserver(bagla);
            if (doc.body) obs.observe(doc.body, {{ childList: true, subtree: true }});
            window.parent.__odmOneriObs = obs;
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _odeme_detay_icerigi_ciz(item: dict) -> None:
    unvan = html.escape(baslik_harfleri_buyut(item.get("cari_unvan") or "-"))
    makbuz = html.escape(item.get("makbuz_no") or "-")
    tarih = html.escape(item.get("tarih") or "-")
    yontem = html.escape(item.get("odeme_yontemi") or "Nakit")
    tutar = html.escape(format_tr(item.get("tutar") or 0.0))
    acik = html.escape(baslik_harfleri_buyut(item.get("aciklama") or "-") or "-")
    st.markdown(
        f"""
        <div class="sg-detay-panel">
          <div class="sg-detay-baslik"><span>ÖDEME MAKBUZU</span><span>Tarih: {tarih}</span></div>
          <div class="sg-detay-bilgi"><span>Makbuz No: <b>{makbuz}</b></span><span>Yöntem: <b>{yontem}</b></span></div>
          <div class="sg-detay-bilgi"><span>Cari: <b>{unvan}</b></span><span style="color:#0f766e"><b>KASA / CARİ İŞLENDİ</b></span></div>
          <div class="sg-detay-cizgi"></div>
          <table class="sg-detay-tablo">
            <thead><tr><th>Alan</th><th>Bilgi</th><th>Tutar</th></tr></thead>
            <tbody>
              <tr><td><b>Açıklama</b></td><td>{acik}</td><td>₺ {tutar}</td></tr>
              <tr><td><b>Ödeme Kanalı</b></td><td>{html.escape(kanal_eslestir(yontem))}</td><td>₺ {tutar}</td></tr>
            </tbody>
          </table>
          <table class="sg-detay-ozet"><tbody>
            <tr><td>Ödeme Tutarı</td><td>₺ {tutar}</td></tr>
          </tbody></table>
        </div>
        """,
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Ödeme Detayı")
    def _odeme_tam_ekran_dialog(item: dict):
        _odeme_detay_icerigi_ciz(item)


def odeme_tam_ekran_ac(item: dict) -> None:
    if hasattr(st, "dialog"):
        _odeme_tam_ekran_dialog(item)
    else:
        st.session_state["odm_tam_ekran_kayit"] = item
        st.rerun()


def apply_styles() -> None:
    st.markdown(
        """
        <style>
        *, *::before, *::after {
            box-sizing: border-box !important;
        }

        html, body, .stApp {
            overflow-x: hidden !important;
            max-width: 100vw !important;
            background-color: #f4f6f8;
        }

        .main .block-container {
            padding-bottom: 5.5rem !important;
        }

        input, select, textarea {
            font-size: 16px !important;
        }

        div[data-testid="stVerticalBlock"] > div {
            gap: 0.42rem;
        }

        div[data-testid="stHorizontalBlock"] {
            display: flex !important;
            flex-wrap: nowrap !important;
            align-items: center !important;
            width: 100% !important;
            max-width: 100% !important;
            gap: 0.35rem !important;
            box-sizing: border-box !important;
        }

        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            flex: 1 1 0% !important;
            width: 0 !important;
            min-width: 0 !important;
            max-width: 100% !important;
            box-sizing: border-box !important;
        }

        div[data-testid="stTextInput"],
        div[data-testid="stDateInput"],
        div[data-testid="stSelectbox"],
        div[data-baseweb="input"],
        div[data-baseweb="select"] {
            width: 100% !important;
            max-width: 100% !important;
            min-width: 0 !important;
            box-sizing: border-box !important;
        }

        .sg-hero-box {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%);
            border-radius: 16px;
            padding: 14px 12px;
            color: #ffffff;
            margin-bottom: 10px;
            box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16);
            width: 100%;
            min-width: 0;
        }

        .sg-hero-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            align-items: center;
            gap: 6px;
            width: 100%;
            margin-top: 10px;
        }

        .sg-hero-col {
            text-align: center;
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 10px;
            padding: 8px 4px;
            min-width: 0;
        }

        .sg-hero-lbl {
            font-size: 10.5px;
            color: #ccfbf1;
            margin-bottom: 2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .sg-hero-val {
            font-size: 13.5px;
            font-weight: 700;
            letter-spacing: -0.2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .sg-header-bar {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 10px 14px;
            margin-bottom: 10px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
        }

        .genel-toplam-kart {
            background: #ecfdf5;
            border: 1.5px solid #0f766e;
            border-radius: 11px;
            padding: 9px 12px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin: 8px 0 10px 0;
            gap: 8px;
        }

        .genel-toplam-sol {
            font-size: 0.74rem;
            color: #334155;
            line-height: 1.4;
        }

        .genel-toplam-sag {
            font-size: 1.15rem;
            font-weight: 800;
            color: #0f766e;
            white-space: nowrap;
        }

        div[data-testid="stTextInput"] label,
        div[data-testid="stDateInput"] label,
        div[data-testid="stSelectbox"] label {
            font-size: 0.74rem !important;
            font-weight: 600 !important;
            color: #334155 !important;
            margin-bottom: 2px !important;
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
        }

        div[data-testid="stTextInput"] input,
        div[data-testid="stDateInput"] input {
            padding: 0.38rem 0.48rem !important;
            border-radius: 8px !important;
            border: 1px solid #cbd5e1 !important;
            background-color: #ffffff !important;
            min-width: 0 !important;
        }

        div[data-baseweb="select"] > div {
            padding-left: 0.35rem !important;
            padding-right: 0.35rem !important;
            min-height: 36px !important;
            border-radius: 8px !important;
        }

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
        }

        div.stButton > button[kind="primary"],
        div.stButton > button[data-testid="stBaseButton-primary"] {
            background-color: #164e63 !important;
            border-color: #164e63 !important;
            color: #ffffff !important;
            font-weight: 700 !important;
            opacity: 1 !important;
            border-radius: 8px !important;
        }

        div.stButton > button[kind="primary"]:hover,
        div.stButton > button[data-testid="stBaseButton-primary"]:hover {
            background-color: #0f766e !important;
            border-color: #0f766e !important;
            color: #ffffff !important;
        }

        div.stButton > button[kind="secondary"],
        div.stButton > button[data-testid="stBaseButton-secondary"],
        div.stButton > button:disabled {
            background-color: #ffffff !important;
            border-color: #cbd5e1 !important;
            color: #0f172a !important;
            font-weight: 600 !important;
            opacity: 1 !important;
            border-radius: 8px !important;
        }

        div.stButton > button[kind="secondary"],
        div.stButton > button[data-testid="stBaseButton-secondary"] {
            height: 30px !important;
            min-height: 30px !important;
            padding: 0 6px !important;
            line-height: 1 !important;
        }

        div.stButton > button:disabled {
            color: #94a3b8 !important;
            cursor: not-allowed !important;
        }

        .odm-tutar-aktif input {
            font-size: 1.05rem !important;
            font-weight: 700 !important;
            background-color: #f0fdfa !important;
            border-color: #0f766e !important;
        }

        [class*="st-key-odm_liste_kart_"] {
            background: linear-gradient(90deg, #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important;
            border: 1px solid #cfe2ee !important;
            border-left: 4px solid #0F8A72 !important;
            border-radius: 9px !important;
            padding: 7px 10px !important;
            min-height: 62px !important;
            margin-bottom: 5px !important;
            box-shadow: 0 2px 6px rgba(15,23,42,.04) !important;
        }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
        }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] {
            align-items: flex-start !important;
            gap: 6px !important;
        }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            align-self: flex-start !important;
        }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stMarkdownContainer"] p {
            margin: 0 !important;
        }
        .gecmis-kart {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
            margin: 0 !important;
        }
        .gecmis-kart > div:first-child {
            font-size: .78rem;
            height: 19px;
            line-height: 19px;
        }
        .gecmis-kart > div:nth-child(2) {
            margin-top: 6px !important;
            height: 16px;
            line-height: 16px;
        }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_kart_sec_"] {
            height: 19px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: flex-start !important;
            width: 100% !important;
        }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_kart_sec_"] button {
            height: 19px !important;
            min-height: 19px !important;
            max-height: 19px !important;
            padding: 0 !important;
            margin: 0 0 0 auto !important;
            border: 0 !important;
            box-shadow: none !important;
            background: transparent !important;
            color: #087b74 !important;
            font-size: .78rem !important;
            font-weight: 800 !important;
            line-height: 19px !important;
            white-space: nowrap !important;
            display: inline-flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
            text-align: right !important;
            width: auto !important;
            min-width: 0 !important;
            max-width: none !important;
        }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_kart_sec_"] button:hover {
            color: #0F8A72 !important;
            background: transparent !important;
        }
        .gecmis-tarih {
            font-size: .69rem !important;
            color: #64748b !important;
            text-align: right !important;
            width: 100% !important;
            white-space: nowrap !important;
            height: 16px !important;
            line-height: 16px !important;
            margin: 6px 0 0 !important;
        }

        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:first-child,
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
            margin-left: auto !important;
            text-align: right !important;
        }

        @media screen and (max-width: 480px) {
            [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
            [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
                flex: 0 0 112px !important;
                width: 112px !important;
                min-width: 112px !important;
                max-width: 112px !important;
            }
            [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_kart_sec_"] button {
                font-size: .74rem !important;
                width: auto !important;
                min-width: 0 !important;
            }
        }

        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"],
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] details,
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] summary {
            border: none !important;
            box-shadow: none !important;
            outline: none !important;
            background: transparent !important;
            border-radius: 0 !important;
        }
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] summary {
            padding: 2px 0 !important;
            min-height: 22px !important;
            color: #087b74 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
        }
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] details > div {
            padding: 4px 0 0 !important;
        }

        .sg-detay-panel {
            background: #fff;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 12px;
            color: #0f172a;
            font-size: .72rem;
            overflow-x: auto;
        }
        .sg-detay-baslik {display:flex; justify-content:space-between; gap:8px; font-weight:800;}
        .sg-detay-bilgi {display:flex; justify-content:space-between; gap:8px; margin-top:5px;}
        .sg-detay-cizgi {border-top:1px dashed #cbd5e1; margin:11px 0;}
        .sg-detay-tablo {width:100%; border-collapse:collapse; font-size:.70rem;}
        .sg-detay-tablo th {background:#164e63; color:#fff; padding:9px 6px; text-align:left;}
        .sg-detay-tablo td {background:#fff; border:1px solid #e2e8f0; padding:9px 6px;}
        .sg-detay-tablo th:nth-child(3), .sg-detay-tablo td:nth-child(3) {text-align:right;}
        .sg-detay-tablo th:first-child {border-radius:6px 0 0 0;}
        .sg-detay-ozet {width:75%; margin:12px 0 0 auto; border-collapse:collapse; font-size:.7rem;}
        .sg-detay-ozet td {border:1px solid #e2e8f0; padding:7px 6px;}
        .sg-detay-ozet td:last-child {text-align:right; font-weight:700;}
        .sg-detay-ozet tr:last-child td {background:#e2e8f0; font-weight:800;}

        [class*="st-key-odm_detay_buyut_"] button {
            width: 26px !important;
            min-width: 26px !important;
            max-width: 26px !important;
            height: 25px !important;
            min-height: 25px !important;
            padding: 0 !important;
            line-height: 1 !important;
            font-size: 17px !important;
            border: 1px solid #cbd5e1 !important;
            border-radius: 7px !important;
            background: #fff !important;
            color: #164e63 !important;
        }
        [class*="st-key-odm_detay_buyut_"] {display:flex !important; justify-content:flex-end !important;}
        [class*="st-key-odm_liste_kart_"] .sg-detay-tarih {
            font-size: 11px !important;
            white-space: nowrap !important;
            text-align: right !important;
            font-weight: 700 !important;
            line-height: 25px !important;
        }
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] {
            align-items: center !important;
            flex-wrap: nowrap !important;
            gap: 3px !important;
        }
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:first-child,
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important; width: auto !important; min-width: 0 !important;
        }
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(2),
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(2) {
            flex: 0 0 130px !important; width: 130px !important; min-width: 0 !important;
        }
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
        [class*="st-key-odm_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
            flex: 0 0 28px !important; width:28px !important; min-width:28px !important;
            max-width:28px !important; padding: 0 !important; margin-left: 0 !important;
        }

        details summary {
            outline: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _form_durumunu_hazirla(rev: int):
    k_makbuz = f"odm_makbuz_{rev}"
    k_tarih = f"odm_tarih_{rev}"
    k_musteri = f"odm_musteri_unvan_{rev}"
    k_yontem = f"odm_odeme_yontemi_{rev}"
    k_tutar = f"odm_tutar_{rev}"
    k_aciklama = f"odm_aciklama_{rev}"

    st.session_state.setdefault(k_makbuz, sonraki_makbuz_no())
    st.session_state.setdefault(k_tarih, datetime.now().date())
    st.session_state.setdefault(k_musteri, "")
    st.session_state.setdefault(k_yontem, "Nakit")
    st.session_state.setdefault(k_tutar, "")
    st.session_state.setdefault(k_aciklama, "")
    return k_makbuz, k_tarih, k_musteri, k_yontem, k_tutar, k_aciklama


def modulu_yeniden_baslat(bildirim: tuple[str, str] | None = None) -> None:
    silinecek = [
        k for k in st.session_state.keys()
        if str(k).startswith((
            "odm_makbuz_", "odm_tarih_", "odm_musteri_unvan_", "odm_odeme_yontemi_",
            "odm_tutar_", "odm_aciklama_",
        ))
    ]
    for k in silinecek:
        del st.session_state[k]
    st.session_state["odm_oturum_id"] = int(st.session_state.get("odm_oturum_id", 0)) + 1
    st.session_state["odm_form_rev"] = 0
    st.session_state["odm_secili_id"] = None
    st.session_state["odm_sil_onay_form"] = False
    if bildirim:
        st.session_state["odm_bildirim"] = bildirim


def odeme_modulu_bileseni() -> None:
    init_db()
    apply_styles()

    st.session_state.setdefault("odm_oturum_id", 0)
    st.session_state.setdefault("odm_form_rev", 0)
    st.session_state.setdefault("odm_secili_id", None)
    st.session_state.setdefault("odm_sil_onay_form", False)
    st.session_state.setdefault("odm_tam_ekran_kayit", None)

    if st.session_state.get("odm_tam_ekran_kayit") and not hasattr(st, "dialog"):
        with st.container(border=True):
            b_sol, b_sag = st.columns([5.2, 1.4], gap="small")
            with b_sol:
                st.markdown("### 🖥️ Ödeme Detayı")
            with b_sag:
                if st.button("✖ Kapat", key="odm_tam_ekran_kapat", use_container_width=True):
                    st.session_state["odm_tam_ekran_kayit"] = None
                    st.rerun()
            _odeme_detay_icerigi_ciz(st.session_state["odm_tam_ekran_kayit"])

    if st.session_state.get("odm_bildirim"):
        tur_msg, icerik_msg = st.session_state.pop("odm_bildirim")
        (st.success if tur_msg == "ok" else (st.warning if tur_msg == "warn" else st.error))(icerik_msg)

    odemeler, ozet = _odemeleri_yukle(limit=200)
    cariler = _carileri_yukle()

    def formu_temizle():
        yeni_rev = int(st.session_state["odm_form_rev"]) + 1
        st.session_state["odm_form_rev"] = yeni_rev
        st.session_state["odm_secili_id"] = None
        st.session_state["odm_sil_onay_form"] = False
        st.session_state[f"odm_makbuz_{yeni_rev}"] = sonraki_makbuz_no()
        st.session_state[f"odm_tarih_{yeni_rev}"] = datetime.now().date()
        st.session_state[f"odm_musteri_unvan_{yeni_rev}"] = ""
        st.session_state[f"odm_odeme_yontemi_{yeni_rev}"] = "Nakit"
        st.session_state[f"odm_tutar_{yeni_rev}"] = ""
        st.session_state[f"odm_aciklama_{yeni_rev}"] = ""

    def odemeyi_forma_aktar(odeme_id: int):
        kayit = next((t for t in odemeler if int(t["id"]) == int(odeme_id)), None)
        if not kayit:
            return
        yeni_rev = int(st.session_state["odm_form_rev"]) + 1
        st.session_state["odm_form_rev"] = yeni_rev
        st.session_state["odm_secili_id"] = int(kayit["id"])
        st.session_state["odm_sil_onay_form"] = False

        yontem_secenekleri = ["Nakit", "Havale / EFT", "Kredi Kartı", "Çek / Senet"]
        yontem_kayit = kayit.get("odeme_yontemi") or "Nakit"
        if yontem_kayit not in yontem_secenekleri:
            for ys in yontem_secenekleri:
                if tr_lower(ys) in tr_lower(yontem_kayit) or tr_lower(yontem_kayit) in tr_lower(ys):
                    yontem_kayit = ys
                    break
            else:
                yontem_kayit = "Nakit"

        st.session_state[f"odm_makbuz_{yeni_rev}"] = kayit.get("makbuz_no") or sonraki_makbuz_no()
        st.session_state[f"odm_tarih_{yeni_rev}"] = _tarih_date(kayit.get("tarih"))
        st.session_state[f"odm_musteri_unvan_{yeni_rev}"] = baslik_harfleri_buyut(kayit.get("cari_unvan") or "")
        st.session_state[f"odm_odeme_yontemi_{yeni_rev}"] = yontem_kayit
        st.session_state[f"odm_tutar_{yeni_rev}"] = format_tr(kayit.get("tutar") or 0.0)
        st.session_state[f"odm_aciklama_{yeni_rev}"] = baslik_harfleri_buyut(kayit.get("aciklama") or "")

    rev = int(st.session_state["odm_form_rev"])
    oturum_id = int(st.session_state["odm_oturum_id"])
    k_makbuz, k_tarih, k_musteri, k_yontem, k_tutar, k_aciklama = _form_durumunu_hazirla(rev)
    secili_id = st.session_state.get("odm_secili_id")
    duzenleme_aktif = bool(secili_id)

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">💸 Ödeme İşlemleri</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Ödeme girişi, kasa çıkışları ve cari bakiye düşümü</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{len(odemeler)}<br><span style="font-size:10px; font-weight:400;">Makbuz</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Toplam Ödeme</div><div class="sg-hero-val">₺ {format_tr(ozet["toplam"])}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün</div><div class="sg-hero-val">₺ {format_tr(ozet["bugun"])}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Kalan Borç</div><div class="sg-hero-val">₺ {format_tr(ozet["kalan_borc"])}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar">
<span style="font-weight:700; color:#0f172a;">🧾 Ödeme Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Makbuz No</span>
</div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        st.markdown("#### ✏️ Düzenleme" if duzenleme_aktif else "Ödeme Girişi")

        c1, c2 = st.columns(2, gap="small")
        with c1:
            makbuz_no = st.text_input("Makbuz No", key=k_makbuz)
        with c2:
            tarih_dt = st.date_input("Tarih", format="DD.MM.YYYY", key=k_tarih)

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

        cari_unvan_map: dict[str, dict] = {tr_lower(c["unvan"]): c for c in cariler}
        cari_unvan = baslik_harfleri_buyut(musteri_unvan)
        eslesen_cari = cari_unvan_map.get(tr_lower(cari_unvan)) if cari_unvan else None
        cari_id = eslesen_cari["id"] if eslesen_cari else None
        tutar_val = parse_tl(tutar_str)

        st.markdown(
            f"""
            <div class="genel-toplam-kart">
                <div class="genel-toplam-sol">
                    Makbuz: <b>{html.escape((makbuz_no or "").strip() or "-")}</b><br/>
                    Yöntem: <b>{html.escape(odeme_yontemi)}</b>
                </div>
                <div class="genel-toplam-sag">{format_tr(tutar_val)} ₺</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        s1_c1, s1_c2 = st.columns(2, gap="small")
        s2_c1, s2_c2 = st.columns(2, gap="small")

        with s1_c1:
            if st.button("💾 Kaydet", type="primary" if not duzenleme_aktif else "secondary", disabled=duzenleme_aktif, use_container_width=True, key=f"odm_kaydet_{rev}"):
                if not cari_unvan:
                    st.warning("Lütfen müşteri / ünvan yazın veya öneri listesinden seçin.")
                elif tutar_val <= 0:
                    st.warning("Lütfen 0'dan büyük geçerli bir ödeme tutarı girin.")
                else:
                    ok, msg = odeme_kaydet((makbuz_no or "").strip(), tarih_dt, cari_id, cari_unvan, odeme_yontemi, tutar_val, (aciklama or "").strip())
                    if ok:
                        modulu_yeniden_baslat(("ok", msg))
                        st.rerun()
                    else:
                        st.error(msg)

        with s1_c2:
            if st.button("✏️ Düzenle", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"odm_duzenle_{rev}"):
                if not cari_unvan:
                    st.warning("Lütfen müşteri / ünvan yazın veya öneri listesinden seçin.")
                elif tutar_val <= 0:
                    st.warning("Lütfen 0'dan büyük geçerli bir ödeme tutarı girin.")
                else:
                    ok, msg = odeme_guncelle(int(secili_id), (makbuz_no or "").strip(), tarih_dt, cari_id, cari_unvan, odeme_yontemi, tutar_val, (aciklama or "").strip())
                    if ok:
                        modulu_yeniden_baslat(("ok", msg))
                        st.rerun()
                    else:
                        st.error(msg)

        with s2_c1:
            if st.button("🗑️ Sil", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"odm_sil_form_{rev}"):
                st.session_state["odm_sil_onay_form"] = True
                st.rerun()

        with s2_c2:
            if st.button("🧹 Temizle", type="secondary", use_container_width=True, key=f"odm_temizle_{rev}"):
                formu_temizle()
                st.rerun()

        if duzenleme_aktif and st.session_state.get("odm_sil_onay_form"):
            st.warning(f"**{makbuz_no}** makbuzunu silmek istediğinize emin misiniz?")
            o1, o2 = st.columns(2, gap="small")
            with o1:
                if st.button("✅ Onayla", type="primary", key=f"conf_form_odm_{rev}", use_container_width=True):
                    ok, msg = odeme_sil(int(secili_id))
                    if ok:
                        modulu_yeniden_baslat(("warn", msg))
                        st.rerun()
                    else:
                        st.error(msg)
            with o2:
                if st.button("✖ Vazgeç", type="secondary", key=f"canc_form_odm_{rev}", use_container_width=True):
                    st.session_state["odm_sil_onay_form"] = False
                    st.rerun()

    if odemeler:
        with st.expander(f"📋 Son Ödemeler ({len(odemeler)} Kayıt)", expanded=False):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="odm_liste_arama",
                )
            with col_menu:
                gorunum_secimi = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="odm_liste_gorunum",
                )

            filtre_q = tr_lower((arama_metni or "").strip())
            if filtre_q:
                gosterilen = [
                    x for x in odemeler
                    if filtre_q in tr_lower(x.get("cari_unvan", ""))
                    or filtre_q in tr_lower(x.get("makbuz_no", ""))
                    or filtre_q in tr_lower(x.get("odeme_yontemi", ""))
                    or filtre_q in tr_lower(x.get("tarih", ""))
                    or filtre_q in tr_lower(x.get("aciklama", ""))
                ]
            else:
                gosterilen = odemeler

            if not gosterilen:
                st.info("Arama kriterine uygun kayıt bulunamadı.")
            elif gorunum_secimi == "ÖzelTablo":
                satirlar_html = "".join(
                    f"<tr>"
                    f"<td><b>{html.escape(str(item.get('cari_unvan') or '-'))}</b></td>"
                    f"<td>{html.escape(str(item.get('makbuz_no') or '-'))}</td>"
                    f"<td>{html.escape(str(item.get('tarih') or '-'))}</td>"
                    f"<td style='text-align:right;font-weight:700;'>{format_tr(item.get('tutar', 0))} ₺</td>"
                    f"</tr>"
                    for item in gosterilen
                )
                st.markdown(
                    f"""
                    <div class="sg-detay-panel">
                      <table class="sg-detay-tablo">
                        <thead>
                          <tr><th>Cari</th><th>Makbuz No</th><th>Tarih</th><th style="text-align:right;">Tutar</th></tr>
                        </thead>
                        <tbody>{satirlar_html}</tbody>
                      </table>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                liste_yuksekligi = 420 if len(gosterilen) > 4 else "content"
                with st.container(height=liste_yuksekligi, border=False):
                    for item in gosterilen:
                        item_id = int(item["id"])
                        aktif_kart = secili_id is not None and int(secili_id) == item_id
                        unvan_txt = html.escape(baslik_harfleri_buyut(item.get("cari_unvan") or "-"))
                        makbuz_txt = html.escape(item.get("makbuz_no") or "-")
                        yontem_txt = html.escape(item.get("odeme_yontemi") or "Nakit")
                        tarih_txt = html.escape(item.get("tarih") or "-")
                        tutar_val_item = item.get("tutar", 0)

                        with st.container(border=True, key=f"odm_liste_kart_{item_id}"):
                            col_kart, col_ok = st.columns([4.8, 1.7], gap="small")
                            with col_kart:
                                st.markdown(
                                    f"""
                                    <div class="gecmis-kart" style="{'background:#f0fdfa; border-radius:8px;' if aktif_kart else ''}">
                                        <div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;">
                                            <b>{unvan_txt}</b>
                                        </div>
                                        <div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">
                                            {makbuz_txt} • {yontem_txt}
                                        </div>
                                    </div>
                                    """,
                                    unsafe_allow_html=True,
                                )
                            with col_ok:
                                st.button(
                                    f"{format_tr(tutar_val_item)} ₺ ›",
                                    key=f"odm_kart_sec_{item_id}",
                                    on_click=odemeyi_forma_aktar,
                                    args=(item_id,),
                                    help="Ödemeyi düzenlemek için forma aktar",
                                    use_container_width=False,
                                )
                                st.markdown(
                                    f'<div class="gecmis-tarih">{tarih_txt}</div>',
                                    unsafe_allow_html=True,
                                )

                            with st.expander("Detay & İşlem", expanded=False):
                                baslik_col, tarih_col, buyut_col = st.columns([1.0, 1.25, 0.24], gap="small")
                                with baslik_col:
                                    st.markdown(f'<div style="font-size:11px;font-weight:800;white-space:nowrap;line-height:25px">{yontem_txt.upper()}</div>', unsafe_allow_html=True)
                                with tarih_col:
                                    st.markdown(f'<div class="sg-detay-tarih">İşlem: {tarih_txt}</div>', unsafe_allow_html=True)
                                with buyut_col:
                                    if st.button("⛶", key=f"odm_detay_buyut_{item_id}", help="Ödeme detayını büyüt"):
                                        odeme_tam_ekran_ac(item)
                                _odeme_detay_icerigi_ciz(item)
    else:
        with st.expander("📋 Son Ödemeler (0 Kayıt)", expanded=False):
            st.info("Henüz ödeme kaydı bulunmuyor.")

    cari_onerileri = [
        {"unvan": c["unvan"], "kod": c["cari_kodu"], "grup": c["grubu"], "bakiye_txt": f"₺ {format_tr(c['bakiye'])}"}
        for c in cariler
    ]
    canli_para_formati_aktif_et(rev, oturum_id)
    acilir_oneri_listesini_aktif_et(cari_onerileri, rev, oturum_id)


def main() -> None:
    st.set_page_config(page_title="Ödeme İşlemleri", page_icon="💸", layout="wide", initial_sidebar_state="collapsed")
    odeme_modulu_bileseni()


if __name__ == "__main__":
    main()
