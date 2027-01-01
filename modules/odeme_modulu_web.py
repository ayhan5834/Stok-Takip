# -*- coding: utf-8 -*-
"""Mobil uyumlu Ödeme İşlemleri modülü - Tahsilat ile birebir liste/UI (odeme_modulu_web.py)."""
from __future__ import annotations

import html
import json
import re
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterator
import streamlit as st
import streamlit.components.v1 as components

try:
    import psycopg
    from psycopg.pq import TransactionStatus
    from psycopg.rows import dict_row
    _PSYCOPG_VER = 3
except ImportError:
    psycopg = None
    TransactionStatus = None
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
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

FIRMA_UNVANI = "ARSLAN MERMER GRANİT"
FIRMA_ALT_UNVAN = "Mermer ve Granit Sanayi ve Ticaret"
FIRMA_ADRES = "İstanbul / Türkiye"
FIRMA_ILETISIM = "V.D. / Vergi No: Belirtilmemiş"


def _quote_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Geçersiz SQL tanımlayıcısı: {name!r}")
    return f'"{name}"'


def tr_lower(metin: str) -> str:
    return (
        str(metin or "")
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


def ilk_harf_buyut(metin: str) -> str:
    temiz = " ".join(str(metin or "").strip().split())
    if not temiz:
        return ""
    return tr_capitalize_word(temiz)


def baslik_harfleri_buyut(metin: str) -> str:
    temiz = " ".join(str(metin or "").strip().split())
    if not temiz:
        return ""
    kisaltmalar = {
        "a.ş": "A.Ş.", "a.ş.": "A.Ş.", "a.s": "A.Ş.", "a.s.": "A.Ş.",
        "aş": "A.Ş.", "as": "A.Ş.", "ltd": "Ltd.", "ltd.": "Ltd.",
        "şti": "Şti.", "şti.": "Şti.", "sti": "Şti.", "sti.": "Şti.",
        "koop": "Koop.", "koop.": "Koop.", "san": "San.", "san.": "San.",
        "tic": "Tic.", "tic.": "Tic.",
    }

    def duzenle(k):
        return kisaltmalar.get(tr_lower(k), tr_capitalize_word(k))

    return " ".join(
        "-".join(duzenle(k) for k in parca.split("-"))
        for parca in temiz.split(" ")
    )


def _resolve_dsn() -> str:
    """Veritabanı adresini merkezi bağlantı katmanından alır."""
    try:
        from database.db_baglanti import get_database_url
    except ImportError as exc:
        raise RuntimeError(
            "Ortak veritabanı modülü bulunamadı. "
            "database/db_baglanti.py dosyasını ve proje kök dizinini kontrol edin."
        ) from exc
    return str(get_database_url() or "").strip()


def _rollback_if_intrans(conn, is_v3: bool) -> None:
    if not is_v3 or conn is None:
        return
    try:
        info = getattr(conn, "info", None)
        status = getattr(info, "transaction_status", None)
        if (
            (TransactionStatus is not None and status == TransactionStatus.INTRANS)
            or (status not in (None, 0) and str(status).endswith("INTRANS"))
        ):
            conn.rollback()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass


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
            self._cur.execute(query, params)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _PgConnectionWrapper:
    def __init__(self, conn, is_v3: bool, pool=None, managed_externally: bool = False):
        self._conn = conn
        self._is_v3 = is_v3
        self._pool = pool
        self._managed_externally = managed_externally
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
        _rollback_if_intrans(self._conn, self._is_v3)
        if self._managed_externally:
            return
        if self._pool is not None:
            self._pool.putconn(self._conn)
        else:
            self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
            else:
                _rollback_if_intrans(self._conn, self._is_v3)
        finally:
            self.close()
        return False

    def __getattr__(self, name):
        return getattr(self._conn, name)


def get_pg_pool(dsn: str):
    try:
        from database.db_baglanti import get_pool
        return get_pool(dsn)
    except ImportError:
        if not dsn or ConnectionPool is None or _PSYCOPG_VER != 3:
            return None
        return ConnectionPool(dsn, min_size=1, max_size=5, kwargs={"prepare_threshold": None})


@contextmanager
def get_connection() -> Iterator:
    dsn = _resolve_dsn()
    try:
        from database.db_baglanti import get_connection as ortak_get_connection
    except ImportError:
        ortak_get_connection = None

    if ortak_get_connection is not None:
        with ortak_get_connection() as conn:
            if isinstance(conn, _PgConnectionWrapper):
                yield conn
                return
            if _PSYCOPG_VER == 3 and hasattr(conn, "info"):
                wrapped = _PgConnectionWrapper(conn, True, managed_externally=True)
                try:
                    yield wrapped
                finally:
                    _rollback_if_intrans(conn, True)
                return
            if _PSYCOPG2_OK and hasattr(conn, "dsn"):
                yield _PgConnectionWrapper(conn, False, managed_externally=True)
                return
            yield conn
        return

    if _external_get_db_connection is not None and not dsn:
        conn = _external_get_db_connection()
        if isinstance(conn, _PgConnectionWrapper):
            with conn:
                yield conn
            return
        if _PSYCOPG_VER == 3 and hasattr(conn, "info"):
            with _PgConnectionWrapper(conn, True) as wrapped:
                yield wrapped
            return
        if _PSYCOPG2_OK and hasattr(conn, "dsn"):
            with _PgConnectionWrapper(conn, False) as wrapped:
                yield wrapped
            return
        try:
            yield conn
        finally:
            conn.close()
        return

    if not dsn:
        raise RuntimeError("Supabase bağlantı dizesi (DATABASE_URL) bulunamadı.")

    pool = get_pg_pool(dsn)
    if pool is not None:
        with _PgConnectionWrapper(pool.getconn(), True, pool=pool) as wrapped:
            yield wrapped
        return

    if _PSYCOPG_VER == 3:
        with _PgConnectionWrapper(psycopg.connect(dsn, autocommit=False, prepare_threshold=None), True) as wrapped:
            yield wrapped
        return
    if _PSYCOPG2_OK:
        with _PgConnectionWrapper(psycopg2.connect(dsn), False) as wrapped:
            yield wrapped
        return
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
    tbl_q = _quote_ident(table_name)
    existing = _kolonlar(cur, table_name)
    for col_name, col_def in expected_cols.items():
        col_q = _quote_ident(col_name)
        if col_name not in existing:
            cur.execute(f"ALTER TABLE public.{tbl_q} ADD COLUMN {col_q} {col_def}")


def _decimal_cevir(val, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None or val == "" or isinstance(val, bool):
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
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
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


def _tutar_yaziyla_tr(val) -> str:
    d = _para_yuvarla(abs(_decimal_cevir(val, Decimal("0.00"))))
    tam = int(d)
    kurus = int((d - Decimal(tam)) * 100)

    birler = ("", "Bir", "İki", "Üç", "Dört", "Beş", "Altı", "Yedi", "Sekiz", "Dokuz")
    onlar = ("", "On", "Yirmi", "Otuz", "Kırk", "Elli", "Altmış", "Yetmiş", "Seksen", "Doksan")
    binlik = ("", "Bin", "Milyon", "Milyar", "Trilyon")

    def uc_basamak(n: int) -> str:
        y = n // 100
        o = (n % 100) // 10
        b = n % 10
        parca = []
        if y == 1:
            parca.append("Yüz")
        elif y > 1:
            parca.append(f"{birler[y]} Yüz")
        if o:
            parca.append(onlar[o])
        if b:
            parca.append(birler[b])
        return " ".join(parca)

    if tam == 0:
        tam_yazi = "Sıfır"
    else:
        gruplar = []
        idx = 0
        kalan = tam
        while kalan > 0:
            g = kalan % 1000
            if g:
                if idx == 1 and g == 1:
                    gruplar.append("Bin")
                else:
                    ek = f" {binlik[idx]}" if idx > 0 else ""
                    gruplar.append(f"{uc_basamak(g)}{ek}")
            kalan //= 1000
            idx += 1
        tam_yazi = " ".join(reversed(gruplar))

    if kurus > 0:
        return f"Yalnız: {tam_yazi} Türk Lirası {kurus:02d} Kuruştur."
    return f"Yalnız: {tam_yazi} Türk Lirasıdır."


def _tarih_str_tr(val) -> str:
    if isinstance(val, datetime):
        return val.strftime("%d.%m.%Y")
    if isinstance(val, date):
        return val.strftime("%d.%m.%Y")
    s = str(val or "").strip()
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
    s = str(val or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return datetime.now().date()


@st.cache_resource
def init_db() -> None:
    with get_connection() as conn:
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


@st.cache_data(ttl=120)
def _carileri_yukle() -> list[dict]:
    init_db()
    with get_connection() as conn:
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

            c_unvan_q = _quote_ident(c_unvan)
            sec = [
                "id",
                f"COALESCE({_quote_ident(c_kod)}, '') AS cari_kodu" if c_kod else "'' AS cari_kodu",
                f"COALESCE({c_unvan_q}, '') AS unvan",
                f"COALESCE({_quote_ident(c_grubu)}, 'GENEL') AS grubu" if c_grubu else "'GENEL' AS grubu",
                f"COALESCE({_quote_ident(c_bakiye)}, 0) AS bakiye" if c_bakiye else "0 AS bakiye",
            ]
            cur.execute(
                f"SELECT {', '.join(sec)} FROM public.cariler "
                f"WHERE {c_unvan_q} IS NOT NULL AND TRIM({c_unvan_q}) <> '' "
                f"ORDER BY LOWER(TRIM({c_unvan_q})) ASC"
            )
            rows = cur.fetchall()

            kayitlar: list[dict] = []
            gorulen: set[str] = set()
            for r in rows:
                row = dict(r)
                unvan = baslik_harfleri_buyut(str(row.get("unvan") or "").strip())
                if not unvan:
                    continue
                key = tr_lower(unvan)
                if key in gorulen:
                    continue
                gorulen.add(key)
                kayitlar.append(
                    {
                        "id": row.get("id"),
                        "cari_kodu": str(row.get("cari_kodu") or "").strip(),
                        "unvan": unvan,
                        "grubu": str(row.get("grubu") or "GENEL").strip().upper(),
                        "bakiye": float(_decimal_cevir(row.get("bakiye"), Decimal("0.00"))),
                    }
                )
            return kayitlar
        finally:
            cur.close()


@st.cache_data(ttl=120)
def _musteri_onerileri_yukle() -> list[dict]:
    """Müşteri kaydı, ödeme (çıkış) ve çıkış belgelerindeki kayıtlı ünvanları birleştirir."""
    cariler = _carileri_yukle()
    oneriler: list[dict] = []
    gorulen: set[str] = set()

    for c in cariler:
        unvan = baslik_harfleri_buyut(c.get("unvan") or "")
        if not unvan:
            continue
        key = tr_lower(unvan)
        if key in gorulen:
            continue
        gorulen.add(key)
        oneriler.append({
            "unvan": unvan,
            "kod": str(c.get("cari_kodu") or "").strip(),
            "grup": str(c.get("grubu") or "Müşteri").strip(),
            "bakiye_txt": f"₺ {format_tr(c.get('bakiye', 0))}",
        })

    with get_connection() as conn:
        cur = conn.cursor()
        try:
            kaynak_sorgular = []
            for tablo, adaylar, etiket in (
                ("odemeler", ("cari_unvan", "firma_unvani"), "Ödeme"),
                ("stok_cikis_belgeleri", ("cari_unvan",), "Çıkış"),
                ("stok_giris_belgeleri", ("cari_unvan",), "Giriş"),
            ):
                if _tablo_var_mi(cur, tablo):
                    t_cols = _kolonlar(cur, tablo)
                    t_unvan = _kolon_bul(t_cols, adaylar)
                    if t_unvan:
                        u_q = _quote_ident(t_unvan)
                        tbl_q = _quote_ident(tablo)
                        kaynak_sorgular.append((
                            f"SELECT DISTINCT TRIM({u_q}) AS unvan FROM public.{tbl_q} WHERE {u_q} IS NOT NULL AND TRIM({u_q}) <> ''",
                            etiket,
                        ))

            for sql, etiket in kaynak_sorgular:
                cur.execute(sql)
                for r in cur.fetchall():
                    unvan = baslik_harfleri_buyut(dict(r).get("unvan") or "")
                    if not unvan:
                        continue
                    key = tr_lower(unvan)
                    if key in gorulen:
                        continue
                    gorulen.add(key)
                    oneriler.append({
                        "unvan": unvan,
                        "kod": "",
                        "grup": etiket,
                        "bakiye_txt": "",
                    })
        finally:
            cur.close()

    return oneriler


def _cari_bakiye_guncelle(cur, cari_id, cari_unvan: str, degisim_tutar: float) -> None:
    if not _tablo_var_mi(cur, "cariler"):
        return
    cols = _kolonlar(cur, "cariler")
    c_bakiye = _kolon_bul(cols, ("bakiye",))
    if not c_bakiye:
        return
    unvan_temiz = (cari_unvan or "").strip()

    if cari_id is not None:
        cur.execute("SELECT id FROM public.cariler WHERE id = ?", (int(cari_id),))
        rows = cur.fetchall()
    elif unvan_temiz:
        sartlar = []
        params = []
        for aday in ("ticari_unvan", "unvan", "cari_adi"):
            if aday in cols:
                sartlar.append(f"LOWER(TRIM(COALESCE({_quote_ident(aday)}, ''))) = LOWER(TRIM(?))")
                params.append(unvan_temiz)
        if not sartlar:
            return
        cur.execute(
            f"SELECT id FROM public.cariler WHERE {' OR '.join(sartlar)}",
            tuple(params),
        )
        rows = cur.fetchall()
    else:
        return

    if len(rows) != 1:
        return

    bak_q = _quote_ident(c_bakiye)
    if "guncelleme_tarihi" in cols:
        cur.execute(
            f"UPDATE public.cariler SET {bak_q} = ROUND(COALESCE({bak_q}, 0)::numeric + ?::numeric, 2), guncelleme_tarihi = CURRENT_DATE WHERE id = ?",
            (degisim_tutar, rows[0]["id"]),
        )
    else:
        cur.execute(
            f"UPDATE public.cariler SET {bak_q} = ROUND(COALESCE({bak_q}, 0)::numeric + ?::numeric, 2) WHERE id = ?",
            (degisim_tutar, rows[0]["id"]),
        )


def _sonraki_makbuz_no(cur) -> str:
    yil = datetime.now().year
    prefix = f"ODM-{yil}-"
    cols = _kolonlar(cur, "odemeler")
    c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
    if not c_makbuz:
        return f"{prefix}0001"
    m_q = _quote_ident(c_makbuz)
    cur.execute(
        f"SELECT {m_q} AS mno FROM public.odemeler WHERE {m_q} LIKE ?",
        (f"{prefix}%",),
    )
    max_num = 0
    for r in cur.fetchall():
        mno = str(dict(r).get("mno") or "").strip()
        m = re.search(r"(\d+)$", mno)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{prefix}{max_num + 1:04d}"


def sonraki_makbuz_no() -> str:
    init_db()
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            return _sonraki_makbuz_no(cur)
        finally:
            cur.close()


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
    kasa_acik = ilk_harf_buyut(aciklama) or f"Ödeme - {makbuz_no}"
    veri_adaylari: dict[str, object] = {
        "tarih": tarih_str,
        "islem_turu": "ÇIKIŞ",
        "kanal": kanal,
        "cari_unvan": cari_unvan,
        "referans_no": makbuz_no,
        "belge_no": makbuz_no,
        "odeme_yontemi": odeme_yontemi,
        "tutar": tutar,
        "aciklama": kasa_acik,
    }
    hedef_kolonlar = [k for k in veri_adaylari if k in cols]
    if not hedef_kolonlar or "tutar" not in hedef_kolonlar:
        return
    placeholders = ", ".join("?" for _ in hedef_kolonlar)
    kolon_sql = ", ".join(_quote_ident(k) for k in hedef_kolonlar)
    degerler = [veri_adaylari[k] for k in hedef_kolonlar]
    cur.execute(f"INSERT INTO public.kasa_hareketleri ({kolon_sql}) VALUES ({placeholders})", degerler)


def _kasa_kaydi_sil(cur, makbuz_no: str) -> None:
    makbuz_no = str(makbuz_no or "").strip()
    if not makbuz_no or not _tablo_var_mi(cur, "kasa_hareketleri"):
        return
    cols = _kolonlar(cur, "kasa_hareketleri")
    ref_col = _kolon_bul(cols, ("referans_no", "belge_no"))
    if not ref_col:
        return
    ref_q = _quote_ident(ref_col)
    tur_col = _kolon_bul(cols, ("islem_turu",))
    if tur_col:
        tur_q = _quote_ident(tur_col)
        cur.execute(
            f"DELETE FROM public.kasa_hareketleri "
            f"WHERE {ref_q} = ? "
            f"AND (strpos(lower(coalesce({tur_q}, '')), 'cikis') > 0 "
            f"OR strpos(lower(coalesce({tur_q}, '')), 'çıkış') > 0 "
            f"OR strpos(lower(coalesce({tur_q}, '')), 'cıkıs') > 0 "
            f"OR strpos(lower(coalesce({tur_q}, '')), 'çikis') > 0)",
            (makbuz_no,),
        )
    else:
        cur.execute(f"DELETE FROM public.kasa_hareketleri WHERE {ref_q} = ?", (makbuz_no,))


def odeme_kaydet(makbuz_no: str, tarih, cari_id, cari_unvan: str, odeme_yontemi: str, tutar: float, aciklama: str) -> tuple[bool, str, str]:
    init_db()
    tarih_str = _tarih_str_tr(tarih)
    unvan_temiz = baslik_harfleri_buyut(cari_unvan)
    yontem_temiz = (odeme_yontemi or "Nakit").strip()
    acik_temiz = ilk_harf_buyut(aciklama)
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)
    bakiye_etkisi_flt = float(tutar_dec)

    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cols = _kolonlar(cur, "odemeler")
            c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
            m_q = _quote_ident(c_makbuz)
            makbuz_aday = (makbuz_no or "").strip() or _sonraki_makbuz_no(cur)
            cur.execute(
                f"SELECT 1 FROM public.odemeler WHERE LOWER(TRIM(COALESCE({m_q}, ''))) = LOWER(TRIM(?)) LIMIT 1",
                (makbuz_aday,),
            )
            if cur.fetchone():
                makbuz_aday = _sonraki_makbuz_no(cur)

            veri_adaylari: dict[str, object] = {
                "makbuz_no": makbuz_aday,
                "tarih": tarih_str,
                "cari_id": cari_id,
                "cari_unvan": unvan_temiz,
                "odeme_yontemi": yontem_temiz,
                "tutar": tutar_net,
                "bakiye_etkisi": bakiye_etkisi_flt,
                "aciklama": acik_temiz,
            }
            hedef_kolonlar = [k for k in veri_adaylari if k in cols]
            placeholders = ", ".join("?" for _ in hedef_kolonlar)
            kolon_sql = ", ".join(_quote_ident(k) for k in hedef_kolonlar)
            degerler = [veri_adaylari[k] for k in hedef_kolonlar]

            cur.execute(f"INSERT INTO public.odemeler ({kolon_sql}) VALUES ({placeholders})", degerler)
            _kasa_kaydi_ekle(cur, tarih_str, unvan_temiz, yontem_temiz, makbuz_aday, tutar_net, acik_temiz)
            _cari_bakiye_guncelle(cur, cari_id, unvan_temiz, bakiye_etkisi_flt)
            conn.commit()
            _carileri_yukle.clear()
            _musteri_onerileri_yukle.clear()
            return True, f"{makbuz_aday} kaydedildi ve kasa/cari bakiyeleri güncellendi.", makbuz_aday
        except Exception as exc:
            conn.rollback()
            return False, f"Ödeme kaydı sırasında hata oluştu: {exc}", makbuz_no or ""
        finally:
            cur.close()


def odeme_guncelle(odeme_id: int, makbuz_no: str, tarih, cari_id, cari_unvan: str, odeme_yontemi: str, tutar: float, aciklama: str) -> tuple[bool, str]:
    init_db()
    tarih_str = _tarih_str_tr(tarih)
    unvan_temiz = baslik_harfleri_buyut(cari_unvan)
    yontem_temiz = (odeme_yontemi or "Nakit").strip()
    acik_temiz = ilk_harf_buyut(aciklama)
    tutar_dec = _para_yuvarla(abs(_decimal_cevir(tutar, Decimal("0.00"))))
    tutar_net = float(tutar_dec)
    bakiye_etkisi_flt = float(tutar_dec)

    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cols = _kolonlar(cur, "odemeler")
            c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no")) or "makbuz_no"
            m_q = _quote_ident(c_makbuz)
            c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
            c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
            c_cari_id = "cari_id" if "cari_id" in cols else None

            cur.execute("SELECT * FROM public.odemeler WHERE id = ?", (int(odeme_id),))
            eski_row = cur.fetchone()
            if not eski_row:
                conn.rollback()
                return False, "Güncellenecek ödeme kaydı bulunamadı."
            eski = dict(eski_row)

            eski_makbuz = str(eski.get(c_makbuz) or "").strip() if c_makbuz else ""
            eski_unvan = str(eski.get(c_unvan) or "").strip() if c_unvan else ""
            eski_etki = float(_para_yuvarla(_decimal_cevir(eski.get(c_etki), Decimal("0.00")))) if c_etki else 0.0
            eski_cari_id = eski.get(c_cari_id) if c_cari_id else None

            _kasa_kaydi_sil(cur, eski_makbuz)
            _cari_bakiye_guncelle(cur, eski_cari_id, eski_unvan, -eski_etki)

            makbuz_aday = (makbuz_no or "").strip() or eski_makbuz or _sonraki_makbuz_no(cur)
            cur.execute(
                f"SELECT 1 FROM public.odemeler WHERE id <> ? AND LOWER(TRIM(COALESCE({m_q}, ''))) = LOWER(TRIM(?)) LIMIT 1",
                (int(odeme_id), makbuz_aday),
            )
            if cur.fetchone():
                makbuz_aday = _sonraki_makbuz_no(cur)

            veri_adaylari: dict[str, object] = {
                "makbuz_no": makbuz_aday,
                "tarih": tarih_str,
                "cari_id": cari_id,
                "cari_unvan": unvan_temiz,
                "odeme_yontemi": yontem_temiz,
                "tutar": tutar_net,
                "bakiye_etkisi": bakiye_etkisi_flt,
                "aciklama": acik_temiz,
            }
            hedef_kolonlar = [k for k in veri_adaylari if k in cols]
            set_sql = ", ".join(f"{_quote_ident(k)} = ?" for k in hedef_kolonlar)
            degerler = [veri_adaylari[k] for k in hedef_kolonlar] + [int(odeme_id)]

            cur.execute(f"UPDATE public.odemeler SET {set_sql} WHERE id = ?", degerler)
            _kasa_kaydi_ekle(cur, tarih_str, unvan_temiz, yontem_temiz, makbuz_aday, tutar_net, acik_temiz)
            _cari_bakiye_guncelle(cur, cari_id, unvan_temiz, bakiye_etkisi_flt)
            conn.commit()
            _carileri_yukle.clear()
            _musteri_onerileri_yukle.clear()
            return True, f"{makbuz_aday} güncellendi ve kasa/cari bakiyeleri düzeltildi."
        except Exception as exc:
            conn.rollback()
            return False, f"Güncelleme sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def odeme_sil(odeme_id: int) -> tuple[bool, str]:
    init_db()
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cols = _kolonlar(cur, "odemeler")
            c_makbuz = _kolon_bul(cols, ("makbuz_no", "fis_no", "belge_no"))
            c_unvan = _kolon_bul(cols, ("cari_unvan", "firma_unvani"))
            c_etki = _kolon_bul(cols, ("bakiye_etkisi",))
            c_cari_id = "cari_id" if "cari_id" in cols else None

            cur.execute("SELECT * FROM public.odemeler WHERE id = ?", (int(odeme_id),))
            raw = cur.fetchone()
            if not raw:
                conn.rollback()
                return False, "Silinecek ödeme kaydı bulunamadı."
            row = dict(raw)

            makbuz_no = str(row.get(c_makbuz) or "").strip() if c_makbuz else ""
            unvan = str(row.get(c_unvan) or "").strip() if c_unvan else ""
            etki_val = float(_para_yuvarla(_decimal_cevir(row.get(c_etki), Decimal("0.00")))) if c_etki else 0.0
            cari_id = row.get(c_cari_id) if c_cari_id else None

            _kasa_kaydi_sil(cur, makbuz_no)
            _cari_bakiye_guncelle(cur, cari_id, unvan, -etki_val)
            cur.execute("DELETE FROM public.odemeler WHERE id = ?", (int(odeme_id),))
            conn.commit()
            _carileri_yukle.clear()
            _musteri_onerileri_yukle.clear()
            return True, f"{makbuz_no or 'Kayıt'} silindi ve kasa/cari etkileri geri alındı."
        except Exception as exc:
            conn.rollback()
            return False, f"Silme sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def _odemeleri_yukle(limit: int = 200) -> tuple[list[dict], dict[str, Decimal]]:
    init_db()
    bugun_tr = datetime.now().strftime("%d.%m.%Y")
    bugun_iso = datetime.now().strftime("%Y-%m-%d")

    with get_connection() as conn:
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

            tutar_expr = f"COALESCE({_quote_ident(c_tutar)}, 0)" if c_tutar else "0"
            cur.execute(f"SELECT COALESCE(SUM({tutar_expr}), 0) AS s FROM public.odemeler")
            toplam_odeme = _decimal_cevir((dict(cur.fetchone() or {})).get("s"))

            if c_tarih:
                t_q = _quote_ident(c_tarih)
                cur.execute(
                    f"SELECT COALESCE(SUM({tutar_expr}), 0) AS s FROM public.odemeler WHERE TRIM({t_q}) IN (?, ?)",
                    (bugun_tr, bugun_iso),
                )
                bugun_odeme = _decimal_cevir((dict(cur.fetchone() or {})).get("s"))
            else:
                bugun_odeme = Decimal("0.00")

            toplam_borc = Decimal("0.00")
            if _tablo_var_mi(cur, "cariler"):
                c_cols = _kolonlar(cur, "cariler")
                c_bak = _kolon_bul(c_cols, ("bakiye",))
                if c_bak:
                    bak_q = _quote_ident(c_bak)
                    cur.execute(f"SELECT COALESCE(SUM({bak_q}), 0) AS s FROM public.cariler WHERE {bak_q} < 0")
                    toplam_borc = abs(_decimal_cevir((dict(cur.fetchone() or {})).get("s")))

            cur.execute("SELECT * FROM public.odemeler ORDER BY id DESC LIMIT ?", (int(limit),))
            rows = cur.fetchall()
            kayitlar: list[dict] = []
            for raw in rows:
                r = dict(raw)
                tutar_d = _decimal_cevir(r.get(c_tutar), Decimal("0.00")) if c_tutar else Decimal("0.00")
                kayitlar.append(
                    {
                        "id": r.get("id"),
                        "cari_id": r.get(c_cari_id) if c_cari_id else None,
                        "makbuz_no": str(r.get(c_makbuz) or "-").strip() if c_makbuz else "-",
                        "tarih": _tarih_str_tr(r.get(c_tarih)) if c_tarih else bugun_tr,
                        "cari_unvan": baslik_harfleri_buyut(str(r.get(c_unvan) or "-").strip()) if c_unvan else "-",
                        "odeme_yontemi": str(r.get(c_yontem) or "Nakit").strip() if c_yontem else "Nakit",
                        "tutar": float(tutar_d),
                        "aciklama": ilk_harf_buyut(str(r.get(c_acik) or "").strip()) if c_acik else "",
                    }
                )
            return kayitlar, {
                "toplam": _para_yuvarla(toplam_odeme),
                "bugun": _para_yuvarla(bugun_odeme),
                "kalan_borc": _para_yuvarla(toplam_borc),
            }
        finally:
            cur.close()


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
    """Çıkış ekranındaki müşteri yazı mantığıyla kayıtlı müşteri öneri listesini aktif eder."""
    cari_js = json.dumps(cari_onerileri if isinstance(cari_onerileri, list) else [], ensure_ascii=False).replace("<", "\\u003c")
    components.html(
        f"""
        <script>
        (function () {{
            const win = window.parent;
            const doc = win.document;
            const cariList = {cari_js};
            const sahip = "odm-eslesik-oneri-cari";
            if (win[sahip] && win[sahip].temizle) win[sahip].temizle();
            const kontrol = new AbortController();
            const durum = {{ cariList, temizle: () => {{ kontrol.abort(); kapat(); }} }};
            win[sahip] = durum;

            if (!doc.getElementById("odm-acilir-oneri-stil")) {{
                const style = doc.createElement("style");
                style.id = "odm-acilir-oneri-stil";
                style.textContent = `
                    .acilir-oneri-menu {{ position:fixed!important; z-index:99998!important; background:#2c3e50!important; border:1px solid #4a587f!important; border-radius:10px!important; box-shadow:0 12px 28px rgba(15,23,42,.35)!important; max-height:240px!important; overflow-y:auto!important; padding:4px 0!important; box-sizing:border-box!important; }}
                    .acilir-oneri-oge {{ display:block!important; width:100%!important; border:0!important; padding:8px 12px!important; cursor:pointer!important; color:#f8fafc!important; background:transparent!important; text-align:left!important; border-bottom:1px solid rgba(255,255,255,.08)!important; font-size:12.5px!important; }}
                    .acilir-oneri-oge:last-child {{ border-bottom:none!important; }}
                    .acilir-oneri-oge:hover, .acilir-oneri-oge:focus {{ background:#164e63!important; outline:2px solid #80d0dd!important; }}
                    .acilir-oneri-baslik {{ font-weight:700!important; color:#fff!important; display:block!important; }}
                    .acilir-oneri-alt {{ font-size:11px!important; color:#cbd5e1!important; display:block!important; margin-top:2px!important; }}
                `;
                doc.head.appendChild(style);
            }}

            const wrap = el => el && el.closest?.('[data-testid="stTextInput"]');
            const cariInputMu = el => {{
                if (!el || el.tagName !== "INPUT") return false;
                const lbl = wrap(el)?.querySelector("label")?.textContent || "";
                return lbl.includes("Müşteri / Ünvan");
            }};
            const aciklamaInputMu = el => {{
                if (!el || el.tagName !== "INPUT") return false;
                const lbl = wrap(el)?.querySelector("label")?.textContent || "";
                return lbl.includes("Açıklama");
            }};
            const aramaInputMu = el => {{
                if (!el || el.tagName !== "INPUT") return false;
                return !!el.closest('[class*="st-key-odm_liste_arama"]');
            }};

            function kucuk(v) {{
                return String(v || "").replace(/İ/g, "i").replace(/I/g, "ı").toLocaleLowerCase("tr-TR");
            }}
            const kisaltmalar = {{
                "a.ş": "A.Ş.", "a.ş.": "A.Ş.", "a.s": "A.Ş.", "a.s.": "A.Ş.",
                "aş": "A.Ş.", "as": "A.Ş.", "ltd": "Ltd.", "ltd.": "Ltd.",
                "şti": "Şti.", "şti.": "Şti.", "sti": "Şti.", "sti.": "Şti.",
                "koop": "Koop.", "koop.": "Koop.", "san": "San.", "san.": "San.",
                "tic": "Tic.", "tic.": "Tic."
            }};
            function kelimeBuyut(parca) {{
                const k = kucuk(parca);
                if (!k) return "";
                if (Object.prototype.hasOwnProperty.call(kisaltmalar, k)) return kisaltmalar[k];
                return (k[0] === "i" ? "İ" : k[0] === "ı" ? "I" : k[0].toLocaleUpperCase("tr-TR")) + k.slice(1);
            }}
            function baslik(v) {{
                return String(v || "").split(/(\\s+)/).map(parca =>
                    parca.trim() ? parca.split("-").map(kelimeBuyut).join("-") : parca
                ).join("");
            }}
            function ilkHarf(v) {{
                const s = String(v || "");
                const m = s.match(/^(\\s*)(\\S)(.*)$/s);
                if (!m) return s;
                const ch = m[2];
                const k = kucuk(ch);
                const buyuk = k === "i" ? "İ" : k === "ı" ? "I" : ch.toLocaleUpperCase("tr-TR");
                return m[1] + buyuk + m[3];
            }}
            function ata(el, value) {{
                const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, "value")?.set;
                if (setter) setter.call(el, value); else el.value = value;
                if (el._valueTracker) el._valueTracker.setValue("");
                el.dispatchEvent(new win.Event("input", {{ bubbles: true }}));
                el.dispatchEvent(new win.Event("change", {{ bubbles: true }}));
            }}
            function kapat() {{ doc.getElementById("odm-aktif-acilir-oneri-menu")?.remove(); }}

            function goster(el) {{
                kapat();
                if (!cariInputMu(el)) return;
                const q = kucuk(el.value).trim();
                if (!q) return;
                const eslesen = durum.cariList
                    .filter(x => kucuk(x.unvan).includes(q) || kucuk(x.kod).includes(q))
                    .slice(0, 8);
                if (!eslesen.length) return;
                const r = el.getBoundingClientRect();
                if (!r.width) return;
                const menu = doc.createElement("div");
                menu.id = "odm-aktif-acilir-oneri-menu";
                menu.className = "acilir-oneri-menu";
                const w = Math.min(Math.max(r.width, 240), doc.documentElement.clientWidth - 16);
                menu.style.width = w + "px";
                menu.style.left = Math.max(8, Math.min(r.left, doc.documentElement.clientWidth - w - 8)) + "px";
                menu.style.top = (r.bottom + 4) + "px";
                for (const item of eslesen) {{
                    const btn = doc.createElement("button");
                    btn.type = "button";
                    btn.className = "acilir-oneri-oge";
                    const title = doc.createElement("span");
                    title.className = "acilir-oneri-baslik";
                    title.textContent = item.unvan;
                    const alt = doc.createElement("span");
                    alt.className = "acilir-oneri-alt";
                    alt.textContent = [item.kod, item.grup, item.bakiye_txt].filter(Boolean).join(" • ");
                    btn.append(title, alt);
                    btn.addEventListener("pointerdown", e => e.preventDefault());
                    btn.addEventListener("click", () => {{ ata(el, baslik(item.unvan)); kapat(); }});
                    menu.appendChild(btn);
                }}
                doc.body.appendChild(menu);
            }}

            doc.addEventListener("focusin", e => {{ if (cariInputMu(e.target)) goster(e.target); }}, {{ signal: kontrol.signal }});
            doc.addEventListener("input", e => {{
                const el = e.target;
                if (!e.isTrusted) return;
                if (aciklamaInputMu(el) || aramaInputMu(el)) {{
                    if ((e.inputType || "").startsWith("delete") || e.inputType === "historyUndo" || e.isComposing) return;
                    const once = el.selectionStart;
                    const yeni = ilkHarf(el.value);
                    if (yeni !== el.value) {{
                        ata(el, yeni);
                        try {{ el.setSelectionRange(once, once); }} catch (_) {{}}
                    }}
                    return;
                }}
                if (!cariInputMu(el)) return;
                if ((e.inputType || "").startsWith("delete") || e.inputType === "historyUndo") {{ kapat(); return; }}
                if (!e.isComposing) {{
                    const once = el.selectionStart;
                    const yeni = baslik(el.value);
                    if (yeni !== el.value) {{
                        ata(el, yeni);
                        try {{ el.setSelectionRange(once, once); }} catch (_) {{}}
                    }}
                }}
                goster(el);
            }}, {{ signal: kontrol.signal }});
            doc.addEventListener("focusout", e => {{
                if (cariInputMu(e.target)) {{
                    const el = e.target;
                    const yeni = baslik(el.value);
                    if (yeni && yeni !== el.value) ata(el, yeni);
                    setTimeout(() => {{
                        if (win[sahip] === durum && !doc.getElementById("odm-aktif-acilir-oneri-menu")?.contains(doc.activeElement)) kapat();
                    }}, 150);
                }} else if (aciklamaInputMu(e.target) || aramaInputMu(e.target)) {{
                    const el = e.target;
                    const yeni = ilkHarf(el.value);
                    if (yeni && yeni !== el.value) ata(el, yeni);
                }}
            }}, {{ signal: kontrol.signal }});
            doc.addEventListener("pointerdown", e => {{
                const menu = doc.getElementById("odm-aktif-acilir-oneri-menu");
                if (menu && !menu.contains(e.target) && !cariInputMu(e.target)) kapat();
            }}, {{ capture: true, signal: kontrol.signal }});
            win.addEventListener("scroll", kapat, {{ capture: true, signal: kontrol.signal }});
            if (cariInputMu(doc.activeElement)) goster(doc.activeElement);
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _odeme_detay_icerigi_ciz(item: dict) -> None:
    unvan = html.escape(baslik_harfleri_buyut(item.get("cari_unvan") or "Ön Ödeme"))
    makbuz = html.escape(item.get("makbuz_no") or "-")
    tarih = html.escape(item.get("tarih") or "-")
    saat = datetime.now().strftime("%H:%M")
    yontem = html.escape(item.get("odeme_yontemi") or "Nakit")
    tutar = html.escape(format_tr(item.get("tutar") or 0.0))
    yazi_tutar = html.escape(_tutar_yaziyla_tr(item.get("tutar") or 0.0))
    acik = html.escape(ilk_harf_buyut(item.get("aciklama") or "") or "Ödeme Makbuzu")

    st.markdown(
        f"""
        <div class="tm-makbuz-kagit">
          <div class="tm-makbuz-ust">
            <div class="tm-firma-blok">
              <div class="tm-firma-ad">
                <span class="tm-logo-rozet">❖</span>
                <span>{html.escape(FIRMA_UNVANI)}</span>
              </div>
              <div class="tm-firma-alt">
                {html.escape(FIRMA_ALT_UNVAN)}<br/>
                {html.escape(FIRMA_ADRES)}<br/>
                {html.escape(FIRMA_ILETISIM)}
              </div>
            </div>
            <div class="tm-belge-blok">
              <div class="tm-belge-baslik">ÖDEME MAKBUZU</div>
              <div class="tm-belge-meta">
                <div><b>Makbuz No:</b> {makbuz}</div>
                <div><b>Tarih:</b> {tarih}</div>
                <div><b>Saat:</b> {saat}</div>
              </div>
            </div>
          </div>

          <div class="tm-hitap">
            Sayın <b>{unvan}</b> firmasına aşağıda dökümü yazılı ödeme yapılmıştır.
          </div>

          <table class="tm-tablo">
            <thead>
              <tr>
                <th>Ödeme Türü</th>
                <th>Açıklama / Evrak No</th>
                <th>Vade Tarihi</th>
                <th style="text-align:right;">Tutar</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>{yontem}</td>
                <td>{acik}</td>
                <td>{tarih}</td>
                <td style="text-align:right;font-weight:700;">{tutar} TL</td>
              </tr>
              <tr class="tm-bos-satir">
                <td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td>
              </tr>
            </tbody>
          </table>

          <div class="tm-alt-ozet">
            <div class="tm-yalniz">{yazi_tutar}</div>
            <div class="tm-toplam-kutu">
              <span>TOPLAM ÖDEME:</span>
              <b>{tutar} TL</b>
            </div>
          </div>

          <div class="tm-dipnot">
            Muhasebe Yazılımı • Bu makbuz ödeme amacıyla düzenlenmiştir.
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _odeme_makbuz_tam_ekran_goster(item: dict) -> None:
    unvan = html.escape(baslik_harfleri_buyut(item.get("cari_unvan") or "Ön Ödeme"))
    makbuz = html.escape(item.get("makbuz_no") or "-")
    tarih = html.escape(item.get("tarih") or "-")
    saat = datetime.now().strftime("%H:%M")
    yontem = html.escape(item.get("odeme_yontemi") or "Nakit")
    tutar = html.escape(format_tr(item.get("tutar") or 0.0))
    yazi_tutar = html.escape(_tutar_yaziyla_tr(item.get("tutar") or 0.0))
    acik = html.escape(ilk_harf_buyut(item.get("aciklama") or "") or f"Ödeme Makbuzu ({makbuz})")

    st.markdown(
        """
        <style>
        @keyframes odmSlideInRight {
            from { transform: translateX(100%); opacity: 0.4; }
            to { transform: translateX(0); opacity: 1; }
        }
        .odm-makbuz-overlay {
            position: fixed !important;
            inset: 0 !important;
            left: 0 !important;
            width: 100vw !important;
            max-width: 100vw !important;
            height: 100vh !important;
            z-index: 99990 !important;
            background: #f4f6f8 !important;
            overflow-y: auto !important;
            padding: 14px 10px 80px 10px !important;
            animation: odmSlideInRight 0.25s ease-out;
        }
        .odm-makbuz-kagit {
            max-width: 820px !important;
            width: 100% !important;
            margin: 44px auto 24px auto !important;
            background: #ffffff;
            border: 1px solid #cbd5e1;
            border-radius: 12px;
            padding: 20px;
            box-shadow: 0 8px 26px rgba(15, 23, 42, 0.14);
            color: #0f172a;
            font-size: 12.5px;
        }
        .odm-ft-aksiyonlar {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 10px;
            margin-top: 18px;
        }
        .odm-ft-btn {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 6px;
            height: 40px;
            border-radius: 8px;
            border: 1px solid #cbd5e1;
            background: #ffffff;
            color: #0f172a;
            font-weight: 700;
            font-size: 13px;
            cursor: pointer;
        }
        .odm-ft-btn-koyu {
            background: #164e63;
            border-color: #164e63;
            color: #ffffff;
        }
        div[class*="st-key-odm_makbuz_kapat"] {
            position: fixed !important;
            top: 10px !important;
            right: 10px !important;
            left: auto !important;
            width: auto !important;
            z-index: 2147483647 !important;
        }
        div[class*="st-key-odm_makbuz_kapat"] button {
            min-width: 104px !important;
            height: 34px !important;
            min-height: 34px !important;
            background: #0f4c5c !important;
            color: #ffffff !important;
            border: 1px solid #0b3a46 !important;
            border-radius: 8px !important;
            padding: 0 12px !important;
            font-size: 12px !important;
            font-weight: 700 !important;
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.22) !important;
        }
        @media print {
            div[class*="st-key-odm_makbuz_kapat"], .odm-ft-aksiyonlar { display: none !important; }
            .odm-makbuz-overlay { position: static !important; background: #fff !important; padding: 0 !important; }
            .odm-makbuz-kagit { box-shadow: none !important; margin: 0 !important; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if st.button("‹ Geri Dön", key="odm_makbuz_kapat"):
        st.session_state["odm_makbuz_acik"] = False
        st.session_state["odm_makbuz_kayit"] = None
        st.rerun()

    st.markdown(
        f"""
        <div class="odm-makbuz-overlay">
          <div class="odm-makbuz-kagit">
            <div class="tm-makbuz-ust">
              <div class="tm-firma-blok">
                <div class="tm-firma-ad"><span class="tm-logo-rozet">❖</span><span>{html.escape(FIRMA_UNVANI)}</span></div>
                <div class="tm-firma-alt">{html.escape(FIRMA_ALT_UNVAN)}<br/>{html.escape(FIRMA_ADRES)}<br/>{html.escape(FIRMA_ILETISIM)}</div>
              </div>
              <div class="tm-belge-blok">
                <div class="tm-belge-baslik">ÖDEME MAKBUZU</div>
                <div class="tm-belge-meta"><div><b>Makbuz No:</b> {makbuz}</div><div><b>Tarih:</b> {tarih}</div><div><b>Saat:</b> {saat}</div></div>
              </div>
            </div>
            <div class="tm-hitap">Sayın <b>{unvan}</b> firmasına aşağıda dökümü yazılı ödeme yapılmıştır.</div>
            <table class="tm-tablo">
              <thead><tr><th>Ödeme Türü</th><th>Açıklama / Evrak No</th><th>Vade Tarihi</th><th style="text-align:right;">Tutar</th></tr></thead>
              <tbody>
                <tr><td>{yontem}</td><td>{acik}</td><td>{tarih}</td><td style="text-align:right;font-weight:700;">{tutar} TL</td></tr>
                <tr class="tm-bos-satir"><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td></tr>
              </tbody>
            </table>
            <div class="tm-alt-ozet">
              <div class="tm-yalniz">{yazi_tutar}</div>
              <div class="tm-toplam-kutu"><span>TOPLAM ÖDEME:</span><b>{tutar} TL</b></div>
            </div>
            <div class="odm-ft-aksiyonlar">
              <div class="odm-ft-btn" onclick="window.print()">🖨️ Yazdır</div>
              <div class="odm-ft-btn odm-ft-btn-koyu" onclick="window.print()">⬇️ PDF İndir</div>
              <div class="odm-ft-btn" onclick="if(navigator.share){{navigator.share({{title:'{makbuz}',text:'{unvan} - {tutar} TL'}});}}else{{alert('Paylaşım bu tarayıcıda desteklenmiyor.');}}">🔗 Paylaş</div>
            </div>
            <div class="tm-dipnot">Muhasebe Yazılımı • Bu makbuz ödeme amacıyla düzenlenmiştir.</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Ödeme Detayı")
    def _odeme_tam_ekran_dialog(item: dict):
        _odeme_detay_icerigi_ciz(item)

    @st.dialog("Ödeme İşlem Sonucu")
    def odeme_kayit_sonuc_dialog():
        sonuc = st.session_state.get("odm_kayit_sonucu")
        if not sonuc:
            return
        basarili = bool(sonuc.get("ok"))
        renk = "#0f766e" if basarili else "#b91c1c"
        arka = "#ecfdf5" if basarili else "#fef2f2"
        simge = "✓" if basarili else "!"
        baslik = "Kayıt Başarıyla Tamamlandı" if basarili else "Kayıt Tamamlanamadı"
        mesaj = html.escape(str(sonuc.get("mesaj") or ""))
        makbuz = html.escape(str(sonuc.get("makbuz_no") or ""))
        makbuz_html = (
            f'<div style="margin-top:14px;padding:10px;border-radius:9px;background:#f1f5f9;color:#0f172a;font-size:13px;">Makbuz No: <b>{makbuz}</b></div>'
            if basarili else ""
        )
        st.markdown(
            f"""<div style="text-align:center;padding:12px 6px 16px;">
            <div style="display:grid;place-items:center;width:60px;height:60px;margin:0 auto 12px;border-radius:50%;background:{arka};color:{renk};font-size:34px;font-weight:800;">{simge}</div>
            <div style="font-size:19px;font-weight:800;color:{renk};">{baslik}</div>
            <div style="margin-top:10px;font-size:13px;color:#475569;overflow-wrap:anywhere;">{mesaj}</div>
            {makbuz_html}</div>""",
            unsafe_allow_html=True,
        )
        if st.button("Tamam", type="primary", use_container_width=True, key="odm_kayit_tamam"):
            st.session_state["odm_kayit_sonucu"] = None
            if basarili:
                modulu_yeniden_baslat()
            st.rerun()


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
        *, *::before, *::after { box-sizing: border-box !important; }
        html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; background-color: #f4f6f8; }
        .main .block-container { padding-bottom: 5.5rem !important; transition: transform 0.28s cubic-bezier(0.22, 1, 0.36, 1) !important; }
        .tm-sayfa-kaydir { transform: translateX(-100%) !important; }

        .tm-makbuz-kagit { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 6px; padding: 20px; color: #0f172a; font-size: 12.5px; }
        .tm-makbuz-ust { display: flex; justify-content: space-between; gap: 16px; padding-bottom: 14px; border-bottom: 1.5px solid #cbd5e1; }
        .tm-firma-ad { display: flex; align-items: center; gap: 8px; font-size: 17px; font-weight: 800; color: #0f172a; }
        .tm-logo-rozet { color: #0f766e; font-size: 20px; }
        .tm-firma-alt { margin-top: 6px; font-size: 11px; color: #475569; line-height: 1.45; }
        .tm-belge-blok { text-align: right; min-width: 180px; }
        .tm-belge-baslik { display: inline-block; border: 1.5px solid #0f172a; padding: 5px 10px; font-weight: 800; font-size: 12.5px; letter-spacing: 0.4px; }
        .tm-belge-meta { margin-top: 8px; font-size: 11.5px; line-height: 1.5; }
        .tm-hitap { margin: 16px 0 12px; font-size: 12.5px; }
        .tm-tablo { width: 100%; border-collapse: collapse; font-size: 12px; }
        .tm-tablo th, .tm-tablo td { border: 1px solid #94a3b8; padding: 8px 10px; }
        .tm-tablo th { background: #f1f5f9; text-align: left; font-weight: 700; }
        .tm-bos-satir td { height: 34px; }
        .tm-alt-ozet { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-top: 12px; }
        .tm-yalniz { font-size: 12px; font-weight: 600; padding-top: 6px; }
        .tm-toplam-kutu { border: 1.5px solid #0f172a; padding: 8px 12px; display: flex; gap: 14px; background: #f8fafc; white-space: nowrap; }
        .tm-dipnot { margin-top: 24px; padding-top: 10px; border-top: 1px dashed #cbd5e1; text-align: center; font-size: 11px; color: #64748b; }

        input, select, textarea { font-size: 16px !important; }
        div[data-testid="stVerticalBlock"] > div { gap: 0.42rem; }
        div[data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: nowrap !important; align-items: center !important; width: 100% !important; max-width: 100% !important; gap: 0.35rem !important; }
        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] { flex: 1 1 0% !important; width: 0 !important; min-width: 0 !important; max-width: 100% !important; }

        .sg-hero-box { background: linear-gradient(135deg, #164e63 0%, #0f766e 100%); border-radius: 16px; padding: 14px 12px; color: #ffffff; margin-bottom: 10px; box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16); width: 100%; min-width: 0; }
        .sg-hero-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); align-items: center; gap: 6px; width: 100%; margin-top: 10px; }
        .sg-hero-col { text-align: center; background: rgba(255, 255, 255, 0.12); border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 10px; padding: 8px 4px; min-width: 0; }
        .sg-hero-lbl { font-size: 10.5px; color: #ccfbf1; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-hero-val { font-size: 13.5px; font-weight: 700; letter-spacing: -0.2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-header-bar { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 10px 14px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04); }

        .genel-toplam-kart { background: #ecfdf5; border: 1.5px solid #0f766e; border-radius: 11px; padding: 9px 12px; display: flex; justify-content: space-between; align-items: center; margin: 8px 0 10px 0; gap: 8px; }
        .genel-toplam-sol { font-size: 0.74rem; color: #334155; line-height: 1.4; }
        .genel-toplam-sag { font-size: 1.15rem; font-weight: 800; color: #0f766e; white-space: nowrap; }

        div[data-testid="stTextInput"] label, div[data-testid="stDateInput"] label, div[data-testid="stSelectbox"] label { font-size: 0.74rem !important; font-weight: 600 !important; color: #334155 !important; margin-bottom: 2px !important; white-space: nowrap !important; overflow: hidden !important; text-overflow: ellipsis !important; }
        div[data-testid="stTextInput"] input, div[data-testid="stDateInput"] input { padding: 0.38rem 0.48rem !important; border-radius: 8px !important; border: 1px solid #cbd5e1 !important; background-color: #ffffff !important; min-width: 0 !important; }
        div[data-baseweb="select"] > div { padding-left: 0.35rem !important; padding-right: 0.35rem !important; min-height: 36px !important; border-radius: 8px !important; }

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="stColumn"]:first-child { flex: 1 1 auto !important; width: auto !important; min-width: 0 !important; }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_gorunum"]) > div[data-testid="stColumn"]:last-child { flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important; }

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_kaydet_"]) button { height: 36px !important; min-height: 36px !important; max-height: 36px !important; width: 100% !important; padding: 0 6px !important; font-size: 0.76rem !important; white-space: nowrap !important; }
        div.stButton > button[kind="primary"], div.stButton > button[data-testid="stBaseButton-primary"] { background-color: #164e63 !important; border-color: #164e63 !important; color: #ffffff !important; font-weight: 700 !important; border-radius: 8px !important; }
        div.stButton > button[secondary], div.stButton > button[kind="secondary"], div.stButton > button[data-testid="stBaseButton-secondary"], div.stButton > button:disabled { background-color: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important; font-weight: 600 !important; border-radius: 8px !important; }
        div.stButton > button:disabled { color: #94a3b8 !important; cursor: not-allowed !important; }
        .odm-tutar-aktif input { font-size: 1.05rem !important; font-weight: 700 !important; background-color: #f0fdfa !important; border-color: #0f766e !important; }

        [class*="st-key-odm_liste_kart_"] { background: linear-gradient(90deg, #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important; border: 1px solid #cfe2ee !important; border-left: 4px solid #0F8A72 !important; border-radius: 9px !important; padding: 7px 10px !important; min-height: 62px !important; margin-bottom: 5px !important; box-shadow: 0 2px 6px rgba(15,23,42,.04) !important; }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] { background: transparent !important; border: 0 !important; padding: 0 !important; }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] { align-items: flex-start !important; gap: 6px !important; }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stVerticalBlock"] { gap: 0 !important; }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stMarkdownContainer"] p { margin: 0 !important; }
        .gecmis-kart { background: transparent !important; border: 0 !important; padding: 0 !important; margin: 0 !important; }
        .gecmis-kart > div:first-child { font-size: .78rem; height: 19px; line-height: 19px; }
        .gecmis-kart > div:nth-child(2) { margin-top: 6px !important; height: 16px; line-height: 16px; }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:first-child,
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child { flex: 1 1 auto !important; width: auto !important; min-width: 0 !important; }
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child { flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important; margin-left: auto !important; text-align: right !important; }

        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_sil_"]) > div[data-testid="column"]:first-child,
        [class*="st-key-odm_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-odm_liste_sil_"]) > div[data-testid="stColumn"]:first-child { flex: 0 0 auto !important; width: auto !important; min-width: 0 !important; margin-left: 0 !important; margin-right: auto !important; text-align: left !important; }

        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_kart_sec_"] { height: 19px !important; display: flex !important; justify-content: flex-end !important; align-items: flex-start !important; width: 100% !important; }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_kart_sec_"] button { height: 19px !important; min-height: 19px !important; max-height: 19px !important; padding: 0 !important; margin: 0 0 0 auto !important; border: 0 !important; box-shadow: none !important; background: transparent !important; color: #087b74 !important; font-size: .78rem !important; font-weight: 800 !important; line-height: 19px !important; white-space: nowrap !important; display: inline-flex !important; justify-content: flex-end !important; align-items: center !important; text-align: right !important; width: auto !important; min-width: 0 !important; max-width: none !important; }
        .gecmis-tarih { font-size: .69rem !important; color: #64748b !important; text-align: right !important; width: 100% !important; white-space: nowrap !important; height: 16px !important; line-height: 16px !important; margin: 6px 0 0 !important; }

        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_duzenle_"],
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_sil_"] { display: flex !important; align-items: center !important; width: auto !important; }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_duzenle_"] { justify-content: flex-end !important; margin-left: auto !important; }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_sil_"] { justify-content: flex-start !important; margin-left: 0 !important; margin-right: auto !important; }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_sil_"] > div,
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_sil_"] button { margin-left: 0 !important; margin-right: auto !important; justify-content: flex-start !important; text-align: left !important; }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_duzenle_"] button,
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_sil_"] button { background: transparent !important; border: none !important; box-shadow: none !important; border-radius: 0 !important; padding: 2px 0 !important; margin: 3px 0 0 !important; min-height: 22px !important; height: 22px !important; width: auto !important; font-size: .72rem !important; font-weight: 700 !important; line-height: 18px !important; white-space: nowrap !important; }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_sil_"] button { color: #dc2626 !important; justify-content: flex-start !important; text-align: left !important; }
        [class*="st-key-odm_liste_kart_"] [class*="st-key-odm_liste_duzenle_"] button { color: #087b74 !important; justify-content: flex-end !important; text-align: right !important; margin-left: auto !important; }
        details summary { outline: none !important; }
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
    st.session_state["odm_sil_onay_liste_id"] = None
    st.session_state["odm_makbuz_acik"] = False
    st.session_state["odm_makbuz_kayit"] = None
    st.session_state["odm_liste_acik"] = True
    if bildirim:
        st.session_state["odm_bildirim"] = bildirim


def odeme_modulu_bileseni() -> None:
    init_db()
    apply_styles()

    st.session_state.setdefault("odm_oturum_id", 0)
    st.session_state.setdefault("odm_form_rev", 0)
    st.session_state.setdefault("odm_secili_id", None)
    st.session_state.setdefault("odm_sil_onay_form", False)
    st.session_state.setdefault("odm_sil_onay_liste_id", None)
    st.session_state.setdefault("odm_tam_ekran_kayit", None)
    st.session_state.setdefault("odm_kayit_sonucu", None)
    st.session_state.setdefault("odm_makbuz_kayit", None)
    st.session_state.setdefault("odm_makbuz_acik", False)
    st.session_state.setdefault("odm_liste_acik", False)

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
    if st.session_state.get("odm_makbuz_acik") and isinstance(st.session_state.get("odm_makbuz_kayit"), dict):
        _odeme_makbuz_tam_ekran_goster(st.session_state["odm_makbuz_kayit"])
        return
    cariler = _carileri_yukle()
    cari_onerileri = _musteri_onerileri_yukle()

    def _odeme_makbuz_onizleme_ac(odeme_id: int):
        kayit = next((t for t in odemeler if int(t["id"]) == int(odeme_id)), None)
        if not kayit:
            return
        st.session_state["odm_makbuz_kayit"] = dict(kayit)
        st.session_state["odm_makbuz_acik"] = True

    def formu_temizle():
        yeni_rev = int(st.session_state["odm_form_rev"]) + 1
        st.session_state["odm_form_rev"] = yeni_rev
        st.session_state["odm_secili_id"] = None
        st.session_state["odm_sil_onay_form"] = False
        st.session_state["odm_sil_onay_liste_id"] = None
        st.session_state["odm_makbuz_acik"] = False
        st.session_state["odm_makbuz_kayit"] = None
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
        st.session_state["odm_sil_onay_liste_id"] = None
        st.session_state["odm_liste_acik"] = True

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
        st.session_state[f"odm_aciklama_{yeni_rev}"] = ilk_harf_buyut(kayit.get("aciklama") or "")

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

        s1_c1, s1_c2, s2_c1, s2_c2 = st.columns(4, gap="small")

        with s1_c1:
            if st.button("💾 Kaydet", type="primary" if not duzenleme_aktif else "secondary", disabled=duzenleme_aktif, use_container_width=True, key=f"odm_kaydet_{rev}"):
                if tutar_val <= 0:
                    st.session_state["odm_kayit_sonucu"] = {
                        "ok": False,
                        "mesaj": "Lütfen 0'dan büyük geçerli bir ödeme tutarı girin.",
                        "makbuz_no": "",
                    }
                    st.rerun()
                else:
                    cari_kayit_adi = cari_unvan or "Ön Ödeme"
                    ok, msg, kaydedilen_makbuz = odeme_kaydet(
                        (makbuz_no or "").strip(), tarih_dt, cari_id, cari_kayit_adi, odeme_yontemi, tutar_val, (aciklama or "").strip()
                    )
                    st.session_state["odm_kayit_sonucu"] = {
                        "ok": ok,
                        "mesaj": msg,
                        "makbuz_no": kaydedilen_makbuz if ok else "",
                    }
                    st.rerun()

        with s1_c2:
            if st.button("✏️ Düzenle", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"odm_duzenle_{rev}"):
                if tutar_val <= 0:
                    st.warning("Lütfen 0'dan büyük geçerli bir ödeme tutarı girin.")
                else:
                    cari_kayit_adi = cari_unvan or "Ön Ödeme"
                    ok, msg = odeme_guncelle(int(secili_id), (makbuz_no or "").strip(), tarih_dt, cari_id, cari_kayit_adi, odeme_yontemi, tutar_val, (aciklama or "").strip())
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
        def _odm_liste_acik_tut():
            st.session_state["odm_liste_acik"] = True

        with st.expander(
            f"📋 Son Ödemeler ({len(odemeler)} Kayıt)",
            expanded=bool(st.session_state.get("odm_liste_acik", False)),
        ):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="odm_liste_arama",
                    on_change=_odm_liste_acik_tut,
                )
            with col_menu:
                gorunum_secimi = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="odm_liste_gorunum",
                    on_change=_odm_liste_acik_tut,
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
                st.markdown(
                    """<div class="sd-bos-durum" style="background:#f8fafc;border:1px dashed #cbd5e1;border-radius:14px;padding:1.5rem 1rem;text-align:center;color:#475569;margin-top:0.5rem;"><div style="font-size:1.4rem;margin-bottom:0.35rem;">📦</div><div style="font-weight:700;color:#1e293b;font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem;color:#64748b;margin-top:0.2rem;">Arama veya filtre kriterlerine uygun ödeme kaydı mevcut değil.</div></div>""",
                    unsafe_allow_html=True,
                )
            elif gorunum_secimi == "ÖzelTablo":
                odm_ozet_tablo_satirlari = [
                    {
                        "Cari": baslik_harfleri_buyut(item.get("cari_unvan") or "-"),
                        "Makbuz No": str(item.get("makbuz_no") or "-"),
                        "Yöntem": str(item.get("odeme_yontemi") or "Nakit"),
                        "Tarih": str(item.get("tarih") or "-"),
                        "Tutar": f"{format_tr(item.get('tutar', 0))} ₺",
                    }
                    for item in gosterilen
                ]
                st.dataframe(
                    odm_ozet_tablo_satirlari,
                    width="stretch",
                    hide_index=True,
                    key="odm_ozet_tablo_df",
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
                                    on_click=_odeme_makbuz_onizleme_ac,
                                    args=(item_id,),
                                    help="Makbuz önizlemesini aç",
                                    use_container_width=False,
                                )
                                st.markdown(
                                    f'<div class="gecmis-tarih">{tarih_txt}</div>',
                                    unsafe_allow_html=True,
                                )
                            b_l_sil, _, b_l_duz = st.columns([1.0, 2.6, 1.4], gap="small")
                            with b_l_sil:
                                if st.button(
                                    "🗑 Sil",
                                    key=f"odm_liste_sil_{item_id}",
                                    help="Bu kaydı sil",
                                    use_container_width=False,
                                ):
                                    st.session_state["odm_liste_acik"] = True
                                    st.session_state["odm_sil_onay_liste_id"] = item_id
                                    st.rerun()
                            with b_l_duz:
                                st.button(
                                    "Düzenle ›",
                                    key=f"odm_liste_duzenle_{item_id}",
                                    help="Bu kaydı düzenle",
                                    use_container_width=False,
                                    on_click=odemeyi_forma_aktar,
                                    args=(item_id,),
                                )

                            if st.session_state.get("odm_sil_onay_liste_id") == item_id:
                                st.warning(f"**{makbuz_txt}** makbuzunu silmek istediğinize emin misiniz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"conf_liste_odm_{item_id}", use_container_width=True):
                                        st.session_state["odm_liste_acik"] = True
                                        st.session_state["odm_sil_onay_liste_id"] = None
                                        ok, msg = odeme_sil(item_id)
                                        if ok:
                                            modulu_yeniden_baslat(("warn", msg))
                                            st.rerun()
                                        else:
                                            st.error(msg)
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"canc_liste_odm_{item_id}", use_container_width=True):
                                        st.session_state["odm_liste_acik"] = True
                                        st.session_state["odm_sil_onay_liste_id"] = None
                                        st.rerun()

    if st.session_state.get("odm_kayit_sonucu") is not None and hasattr(st, "dialog"):
        odeme_kayit_sonuc_dialog()

    canli_para_formati_aktif_et(rev, oturum_id)
    acilir_oneri_listesini_aktif_et(cari_onerileri, rev, oturum_id)


def main() -> None:
    st.set_page_config(page_title="Ödeme İşlemleri", page_icon="💸", layout="wide", initial_sidebar_state="collapsed")
    odeme_modulu_bileseni()


if __name__ == "__main__":
    main()
