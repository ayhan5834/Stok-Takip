# -*- coding: utf-8 -*-
"""Stok Raporları (FIFO Maliyet, Gerçekleşen Kâr ve Stok Değeri) - Mobil Uyumlu Web Modülü."""
from __future__ import annotations

import html
import json
import re
from collections import deque
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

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

BASE_DIR = Path(__file__).resolve().parent
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Geçersiz SQL tanımlayıcısı: {name!r}")
    return f'"{name}"'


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


def _tr_upper(ch: str) -> str:
    if ch == "i":
        return "İ"
    if ch == "ı":
        return "I"
    return ch.upper()


def _kelime_ilk_harfler_buyuk(metin: str) -> str:
    s = str(metin or "")
    if not s:
        return ""
    return re.sub(r"(^|[\s/·•\-–(])([^\s/·•\-–(])", lambda m: m.group(1) + _tr_upper(m.group(2)), s)


def _sr_arama_degisti() -> None:
    ham = st.session_state.get("sr_arama", "")
    duz = _kelime_ilk_harfler_buyuk(ham)
    if duz != ham:
        st.session_state["sr_arama"] = duz
    st.session_state["sr_liste_acik"] = bool(str(duz).strip())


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


def _rollback_if_intrans(conn, is_v3: bool) -> None:
    if not is_v3:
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
            _rollback_if_intrans(self._conn, self._is_v3)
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


@st.cache_resource
def get_pg_pool(dsn: str):
    if not dsn or ConnectionPool is None or _PSYCOPG_VER != 3:
        return None
    return ConnectionPool(
        dsn,
        min_size=1,
        max_size=5,
        kwargs={"prepare_threshold": None},
    )


@contextmanager
def get_connection() -> Iterator[Any]:
    """Merkezi havuz üzerinden INTRANS bırakmayan bağlantı sağlar."""
    try:
        from database.db_baglanti import get_connection as ortak_get_connection
    except ImportError:
        ortak_get_connection = None

    if ortak_get_connection is not None:
        with ortak_get_connection() as conn:
            is_v3 = _PSYCOPG_VER == 3 and hasattr(conn, "info")
            if isinstance(conn, _PgConnectionWrapper):
                wrapped = conn
            elif is_v3:
                wrapped = _PgConnectionWrapper(conn, True)
            elif _PSYCOPG2_OK and hasattr(conn, "dsn"):
                wrapped = _PgConnectionWrapper(conn, False)
            else:
                wrapped = conn

            try:
                yield wrapped
            finally:
                _rollback_if_intrans(conn, is_v3)
        return

    dsn = _resolve_dsn()
    if _external_get_db_connection is not None and not dsn:
        conn = _external_get_db_connection()
        if isinstance(conn, _PgConnectionWrapper):
            with conn as wrapped:
                yield wrapped
            return
        if _PSYCOPG_VER == 3 and hasattr(conn, "info"):
            with _PgConnectionWrapper(conn, True) as wrapped:
                yield wrapped
            return
        if _PSYCOPG2_OK and hasattr(conn, "dsn"):
            with _PgConnectionWrapper(conn, False) as wrapped:
                yield wrapped
            return
        yield conn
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
    if tarih_degeri is None or tarih_degeri == "":
        return ""
    if isinstance(tarih_degeri, datetime):
        return tarih_degeri.strftime("%d.%m.%Y")
    if isinstance(tarih_degeri, date):
        return tarih_degeri.strftime("%d.%m.%Y")
    s = str(tarih_degeri).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, kalip).strftime("%d.%m.%Y")
        except ValueError:
            continue
    return str(tarih_degeri)


def _tarih_objesi(tarih_str: str | None) -> date | None:
    if not tarih_str:
        return None
    s = str(tarih_str).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, kalip).date()
        except ValueError:
            continue
    return None


def _guvenli_float(deger: Any) -> float:
    try:
        return float(deger or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _siralama_anahtari(kayit: dict[str, Any]) -> tuple[date, int, str]:
    t_obj = _tarih_objesi(kayit.get("tarih")) or date.min
    tur_oncelik = 0 if kayit.get("tur") == "Alış" else 1
    return (t_obj, tur_oncelik, str(kayit.get("fis_no") or ""))


def _pg_tablolar(cur) -> dict[str, str]:
    cur.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    )
    return {str(r["table_name"]).lower(): str(r["table_name"]) for r in cur.fetchall()}


def _pg_sutunlar(cur, tablo_adi: str) -> list[str]:
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (tablo_adi,),
    )
    return [str(r["column_name"]) for r in cur.fetchall()]


def _sec_ifade(sutunlar: set[str], alias: str, adaylar: tuple[str, ...], varsayilan: str) -> str:
    for aday in adaylar:
        if aday in sutunlar:
            col = _quote_ident(aday)
            return f"COALESCE({alias}.{col}::text, {varsayilan})"
    return varsayilan


def _kayitli_firmalari_cek() -> list[dict[str, str]]:
    firmalar: list[dict[str, str]] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            tablolar = _pg_tablolar(cur)
            if "cariler" not in tablolar:
                return firmalar
            c_tablo = tablolar["cariler"]
            cols = {c.lower() for c in _pg_sutunlar(cur, c_tablo)}
            unvan_col = next((k for k in ("ticari_unvan", "unvan", "cari_unvan", "cari_adi") if k in cols), None)
            if not unvan_col:
                return firmalar
            kod_col = next((k for k in ("cari_kodu", "kod") if k in cols), None)
            sec = [f"{_quote_ident(unvan_col)} AS unvan"]
            sec.append(f"{_quote_ident(kod_col)} AS kod" if kod_col else "'' AS kod")
            cur.execute(f"SELECT {', '.join(sec)} FROM public.{_quote_ident(c_tablo)} ORDER BY 1 ASC LIMIT 200")
            for row in cur.fetchall():
                r = dict(row)
                unvan = _kelime_ilk_harfler_buyuk(str(r.get("unvan") or "").strip())
                if not unvan:
                    continue
                kod = str(r.get("kod") or "").strip()
                alt = kod or "Kayıtlı Firma"
                firmalar.append({"deger": unvan, "alt": alt, "kind": "firma"})
    except Exception:
        return []
    return firmalar


def _stok_hareketlerini_cek() -> list[dict[str, Any]]:
    st.session_state["sr_son_hata"] = ""
    kayitlar: list[dict[str, Any]] = []
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            tablolar = _pg_tablolar(cur)

            uyumlu_kaynak_var = (
                "stok_giris_kalemleri" in tablolar or "stok_cikis_kalemleri" in tablolar
            )

            if uyumlu_kaynak_var:
                if "stok_giris_kalemleri" in tablolar:
                    giris_tablo = tablolar["stok_giris_kalemleri"]
                    t_giris = _quote_ident(giris_tablo)
                    g_cols = {c.lower() for c in _pg_sutunlar(cur, giris_tablo)}
                    g_stok_ifade = _sec_ifade(g_cols, "k", ("stok_adi", "urun_adi", "malzeme_adi"), "'İsimsiz Ürün'")
                    g_miktar_ifade = "COALESCE(k.miktar, 0.0)" if "miktar" in g_cols else "0.0"
                    g_birim_ifade = _sec_ifade(g_cols, "k", ("birim", "olcu_birimi"), "'m²'")
                    g_bfiyat_ifade = "COALESCE(k.birim_fiyat, 0.0)" if "birim_fiyat" in g_cols else "0.0"
                    g_tutar_ifade = "COALESCE(k.tutar, 0.0)" if "tutar" in g_cols else "0.0"

                    belge_join = ""
                    belge_no_ifade = "'-'"
                    tarih_ifade = "''"
                    cari_ifade = "''"
                    order_ifade = "k.id ASC" if "id" in g_cols else "1"

                    if "stok_giris_belgeleri" in tablolar and "belge_id" in g_cols:
                        b_tablo = tablolar["stok_giris_belgeleri"]
                        b_cols = {c.lower() for c in _pg_sutunlar(cur, b_tablo)}
                        belge_join = f"LEFT JOIN public.{_quote_ident(b_tablo)} b ON b.id = k.belge_id"
                        belge_no_ifade = _sec_ifade(b_cols, "b", ("belge_no", "fis_no", "fatura_no"), "'-'")
                        tarih_ifade = _sec_ifade(b_cols, "b", ("tarih", "islem_tarihi"), "''")
                        cari_ifade = _sec_ifade(b_cols, "b", ("cari_adi", "cari_unvan", "unvan"), "''")
                        if "tarih" in b_cols:
                            order_ifade = "COALESCE(b.tarih::text, '') ASC, k.id ASC" if "id" in g_cols else "COALESCE(b.tarih::text, '') ASC"
                        elif "islem_tarihi" in b_cols:
                            order_ifade = "COALESCE(b.islem_tarihi::text, '') ASC, k.id ASC" if "id" in g_cols else "COALESCE(b.islem_tarihi::text, '') ASC"

                    cur.execute(
                        f"""
                        SELECT
                            {g_stok_ifade} AS stok_adi,
                            {belge_no_ifade} AS fis_no,
                            {tarih_ifade} AS tarih,
                            {g_miktar_ifade} AS miktar,
                            {g_birim_ifade} AS birim,
                            {g_bfiyat_ifade} AS birim_fiyat,
                            {g_tutar_ifade} AS tutar,
                            {cari_ifade} AS cari
                        FROM public.{t_giris} k
                        {belge_join}
                        ORDER BY {order_ifade}
                        """
                    )
                    for row in cur.fetchall():
                        r = dict(row)
                        miktar = _guvenli_float(r.get("miktar"))
                        tutar = _guvenli_float(r.get("tutar"))
                        birim_fiyat = _guvenli_float(r.get("birim_fiyat"))
                        if birim_fiyat <= 0 and miktar > 0:
                            birim_fiyat = tutar / miktar
                        kayitlar.append({
                            "stok_adi": str(r.get("stok_adi") or "İsimsiz Ürün"),
                            "fis_no": str(r.get("fis_no") or "-"),
                            "tur": "Alış",
                            "tarih": str(r.get("tarih") or ""),
                            "miktar": miktar,
                            "birim": str(r.get("birim") or "m²"),
                            "birim_fiyat": birim_fiyat,
                            "tutar": tutar,
                            "cari": str(r.get("cari") or ""),
                        })

                if "stok_cikis_kalemleri" in tablolar:
                    cikis_tablo = tablolar["stok_cikis_kalemleri"]
                    t_cikis = _quote_ident(cikis_tablo)
                    c_cols = {c.lower() for c in _pg_sutunlar(cur, cikis_tablo)}
                    c_stok_ifade = _sec_ifade(c_cols, "k", ("stok_adi", "urun_adi", "malzeme_adi"), "'İsimsiz Ürün'")
                    c_miktar_ifade = "COALESCE(k.miktar, 0.0)" if "miktar" in c_cols else "0.0"
                    c_birim_ifade = _sec_ifade(c_cols, "k", ("birim", "olcu_birimi"), "'m²'")
                    c_bfiyat_ifade = "COALESCE(k.birim_fiyat, 0.0)" if "birim_fiyat" in c_cols else "0.0"
                    c_tutar_ifade = "COALESCE(k.tutar, 0.0)" if "tutar" in c_cols else "0.0"

                    belge_join = ""
                    belge_no_ifade = "'-'"
                    tarih_ifade = "''"
                    cari_ifade = "''"
                    order_ifade = "k.id ASC" if "id" in c_cols else "1"

                    if "stok_cikis_belgeleri" in tablolar and "belge_id" in c_cols:
                        b_tablo = tablolar["stok_cikis_belgeleri"]
                        b_cols = {c.lower() for c in _pg_sutunlar(cur, b_tablo)}
                        belge_join = f"LEFT JOIN public.{_quote_ident(b_tablo)} b ON b.id = k.belge_id"
                        belge_no_ifade = _sec_ifade(b_cols, "b", ("belge_no", "fis_no", "fatura_no"), "'-'")
                        tarih_ifade = _sec_ifade(b_cols, "b", ("islem_tarihi", "tarih"), "''")
                        cari_ifade = _sec_ifade(b_cols, "b", ("cari_unvan", "cari_adi", "unvan"), "''")
                        if "islem_tarihi" in b_cols:
                            order_ifade = "COALESCE(b.islem_tarihi::text, '') ASC, k.id ASC" if "id" in c_cols else "COALESCE(b.islem_tarihi::text, '') ASC"
                        elif "tarih" in b_cols:
                            order_ifade = "COALESCE(b.tarih::text, '') ASC, k.id ASC" if "id" in c_cols else "COALESCE(b.tarih::text, '') ASC"

                    cur.execute(
                        f"""
                        SELECT
                            {c_stok_ifade} AS stok_adi,
                            {belge_no_ifade} AS fis_no,
                            {tarih_ifade} AS tarih,
                            {c_miktar_ifade} AS miktar,
                            {c_birim_ifade} AS birim,
                            {c_bfiyat_ifade} AS birim_fiyat,
                            {c_tutar_ifade} AS tutar,
                            {cari_ifade} AS cari
                        FROM public.{t_cikis} k
                        {belge_join}
                        ORDER BY {order_ifade}
                        """
                    )
                    for row in cur.fetchall():
                        r = dict(row)
                        miktar = _guvenli_float(r.get("miktar"))
                        tutar = _guvenli_float(r.get("tutar"))
                        birim_fiyat = _guvenli_float(r.get("birim_fiyat"))
                        if birim_fiyat <= 0 and miktar > 0:
                            birim_fiyat = tutar / miktar
                        kayitlar.append({
                            "stok_adi": str(r.get("stok_adi") or "İsimsiz Ürün"),
                            "fis_no": str(r.get("fis_no") or "-"),
                            "tur": "Satış",
                            "tarih": str(r.get("tarih") or ""),
                            "miktar": miktar,
                            "birim": str(r.get("birim") or "m²"),
                            "birim_fiyat": birim_fiyat,
                            "tutar": tutar,
                            "cari": str(r.get("cari") or ""),
                        })

                return kayitlar

            aday_tablolar = [
                t for t in tablolar.values()
                if any(k in t.lower() for k in ("stok_hareket", "fatura", "hareket", "alis", "satis", "stok"))
                and "kart" not in t.lower()
            ]

            for tablo in aday_tablolar:
                sutunlar = _pg_sutunlar(cur, tablo)
                sutun_map = {s.lower(): s for s in sutunlar}

                stok_col = next((sutun_map[k] for k in ("stok_adi", "urun_adi", "malzeme_adi", "stok", "urun") if k in sutun_map), None)
                tutar_col = next((sutun_map[k] for k in ("tutar", "toplam_tutar", "genel_toplam", "net_tutar", "fiyat") if k in sutun_map), None)
                if not stok_col or not tutar_col:
                    continue

                fis_col = next((sutun_map[k] for k in ("belge_no", "fis_no", "fatura_no", "evrak_no", "id") if k in sutun_map), None)
                tur_col = next((sutun_map[k] for k in ("islem_turu", "hareket_turu", "tur", "tip", "fatura_turu") if k in sutun_map), None)
                tarih_col = next((sutun_map[k] for k in ("islem_tarihi", "tarih", "fatura_tarihi", "kayit_tarihi") if k in sutun_map), None)
                miktar_col = next((sutun_map[k] for k in ("miktar", "adet") if k in sutun_map), None)
                birim_col = next((sutun_map[k] for k in ("birim", "olcu_birimi") if k in sutun_map), None)
                bfiyat_col = next((sutun_map[k] for k in ("birim_fiyat", "fiyat") if k in sutun_map), None)
                cari_col = next((sutun_map[k] for k in ("cari_unvan", "cari_adi", "unvan", "firma") if k in sutun_map), None)
                order_col = "id" if "id" in sutun_map else sutunlar[0]

                cur.execute(f"SELECT * FROM public.{_quote_ident(tablo)} ORDER BY {_quote_ident(order_col)} ASC LIMIT 500")
                for row in cur.fetchall():
                    d = dict(row)
                    ham_tur = str(d.get(tur_col, "") or "").strip() if tur_col else ""
                    tur_kucuk = ham_tur.lower()
                    if any(k in tur_kucuk for k in ("satış", "satis", "çıkış", "cikis")):
                        tur = "Satış"
                    elif any(k in tur_kucuk for k in ("alış", "alis", "giriş", "giris")):
                        tur = "Alış"
                    else:
                        tur = ham_tur or ("Alış" if "alis" in tablo.lower() or "giris" in tablo.lower() else "Satış")

                    miktar = _guvenli_float(d.get(miktar_col)) if miktar_col else 0.0
                    tutar = _guvenli_float(d.get(tutar_col))
                    birim_fiyat = _guvenli_float(d.get(bfiyat_col)) if bfiyat_col else 0.0
                    if birim_fiyat <= 0 and miktar > 0:
                        birim_fiyat = tutar / miktar

                    kayitlar.append({
                        "stok_adi": str(d.get(stok_col) or "İsimsiz Ürün"),
                        "fis_no": str(d.get(fis_col) or "-") if fis_col else "-",
                        "tur": tur,
                        "tarih": str(d.get(tarih_col) or "") if tarih_col else "",
                        "miktar": miktar,
                        "birim": str(d.get(birim_col) or "m²") if birim_col else "m²",
                        "birim_fiyat": birim_fiyat,
                        "tutar": tutar,
                        "cari": str(d.get(cari_col) or "") if cari_col else "",
                    })
                if kayitlar:
                    break
    except Exception as exc:
        st.session_state["sr_son_hata"] = str(exc)
        return []

    return kayitlar


def _fifo_analizi_hesapla(kayitlar: list[dict[str, Any]]) -> tuple[dict[str, dict[str, float]], list[dict[str, Any]]]:
    """Kronolojik FIFO (İlk Giren İlk Çıkar) ile ürün bazlı stok, SMM ve gerçekleşen kâr üretir."""
    sirali = sorted(kayitlar, key=_siralama_anahtari)
    partiler: dict[str, deque[list[float]]] = {}
    urun_ozet: dict[str, dict[str, float]] = {}
    zengin_kayitlar: list[dict[str, Any]] = []

    for k in sirali:
        ad = k["stok_adi"]
        tur = k["tur"]
        miktar = max(0.0, _guvenli_float(k["miktar"]))
        tutar = _guvenli_float(k["tutar"])
        birim_fiyat = _guvenli_float(k["birim_fiyat"])
        if birim_fiyat <= 0 and miktar > 0:
            birim_fiyat = tutar / miktar

        d = urun_ozet.setdefault(
            ad,
            {
                "alis_tutar": 0.0,
                "satis_tutar": 0.0,
                "alis_miktar": 0.0,
                "satis_miktar": 0.0,
                "smm": 0.0,
                "kalan_miktar": 0.0,
                "kalan_deger": 0.0,
                "gerceklesen_kar": 0.0,
            },
        )
        q = partiler.setdefault(ad, deque())

        kopya = dict(k)
        if tur == "Alış":
            if miktar > 0:
                q.append([miktar, birim_fiyat])
            d["alis_tutar"] += tutar
            d["alis_miktar"] += miktar
            kopya["maliyet_tutar"] = tutar
            kopya["satir_kar"] = 0.0
        elif tur == "Satış":
            kalan_dusulecek = miktar
            smm = 0.0
            while kalan_dusulecek > 1e-9 and q:
                parti_miktar, parti_fiyat = q[0]
                kullanilan = min(parti_miktar, kalan_dusulecek)
                smm += kullanilan * parti_fiyat
                parti_miktar -= kullanilan
                kalan_dusulecek -= kullanilan
                if parti_miktar <= 1e-9:
                    q.popleft()
                else:
                    q[0][0] = parti_miktar

            if kalan_dusulecek > 1e-9:
                eksik_maliyet = kalan_dusulecek * birim_fiyat
                smm += eksik_maliyet

            satir_kar = tutar - smm
            d["satis_tutar"] += tutar
            d["satis_miktar"] += miktar
            d["smm"] += smm
            d["gerceklesen_kar"] += satir_kar
            kopya["maliyet_tutar"] = smm
            kopya["satir_kar"] = satir_kar
        else:
            kopya["maliyet_tutar"] = 0.0
            kopya["satir_kar"] = 0.0

        zengin_kayitlar.append(kopya)

    for ad, d in urun_ozet.items():
        q = partiler.get(ad, deque())
        d["kalan_miktar"] = sum(p[0] for p in q)
        d["kalan_deger"] = sum(p[0] * p[1] for p in q)

    zengin_kayitlar.sort(key=_siralama_anahtari, reverse=True)
    return urun_ozet, zengin_kayitlar


def _stil_ekle():
    st.markdown(
        """
        <style>
        .sr-baslik-kutu { display: flex; align-items: center; justify-content: space-between; margin-bottom: 0.65rem; }
        .sr-baslik-sol { display: flex; align-items: center; gap: 0.55rem; }
        .sr-baslik-ikon { width: 38px; height: 38px; border-radius: 11px; background: linear-gradient(135deg, #236477 0%, #174957 100%); display: flex; align-items: center; justify-content: center; color: #ffffff; box-shadow: 0 4px 10px rgba(35, 100, 119, 0.25); }
        .sr-baslik-metin { font-size: 1.15rem; font-weight: 800; color: #0f172a; line-height: 1.15; }
        .sr-baslik-alt { font-size: 0.72rem; color: #64748b; font-weight: 600; }
        .sr-kayit-rozet { background: #eff6ff; color: #1e3a8a; border: 1px solid #bfdbfe; padding: 0.25rem 0.6rem; border-radius: 999px; font-size: 0.74rem; font-weight: 800; }
        .sr-kpi-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.55rem; margin: 0.55rem 0 0.75rem 0; }
        .sr-kpi-kart { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; padding: 0.65rem 0.75rem; display: flex; flex-direction: column; gap: 3px; }
        .sr-kpi-kart.alis { border-left: 4px solid #f97316; background: #fff7ed; }
        .sr-kpi-kart.satis { border-left: 4px solid #2563eb; background: #eff6ff; }
        .sr-kpi-kart.stok { border-left: 4px solid #0f766e; background: #f0fdfa; }
        .sr-kpi-kart.kar { border-left: 4px solid #16a34a; background: #f0fdf4; }
        .sr-kpi-kart.zarar { border-left: 4px solid #dc2626; background: #fef2f2; }
        .sr-kpi-etiket { font-size: 0.71rem; font-weight: 700; color: #475569; }
        .sr-kpi-deger { font-size: 1.02rem; font-weight: 800; color: #0f172a; font-variant-numeric: tabular-nums; }
        .sr-kpi-alt { font-size: 0.68rem; font-weight: 700; }
        .sr-liste-ust { display: flex; align-items: center; justify-content: space-between; margin: 0.45rem 0 0.4rem 0; padding: 0 0.1rem; font-size: 0.74rem; font-weight: 700; color: #334155; }
        .sr-liste-ipucu { font-size: 0.69rem; font-weight: 700; color: #0f766e; background: #f0fdfa; border: 1px solid #99f6e4; padding: 0.16rem 0.5rem; border-radius: 999px; }
        .sr-hareket-kart { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 0.72rem 0.85rem; margin-bottom: 0.55rem; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04); }
        .sr-hareket-kart:last-child { margin-bottom: 0; }
        .sr-hareket-ust { display: flex; justify-content: space-between; align-items: flex-start; gap: 0.5rem; margin-bottom: 0.35rem; }
        .sr-urun-adi { font-size: 0.88rem; font-weight: 800; color: #0f172a; line-height: 1.25; }
        .sr-tur-rozet { padding: 0.18rem 0.55rem; border-radius: 999px; font-size: 0.68rem; font-weight: 800; white-space: nowrap; }
        .sr-tur-rozet.alis { background: #ffedd5; color: #c2410c; }
        .sr-tur-rozet.satis { background: #dbeafe; color: #1d4ed8; }
        .sr-hareket-orta { display: flex; flex-wrap: wrap; gap: 0.45rem; font-size: 0.73rem; color: #64748b; font-weight: 600; margin-bottom: 0.4rem; }
        .sr-hareket-alt { display: flex; justify-content: space-between; align-items: center; border-top: 1px dashed #e2e8f0; padding-top: 0.38rem; font-size: 0.76rem; }
        .sr-tutar-vurgulu { font-size: 0.92rem; font-weight: 800; color: #0f172a; font-variant-numeric: tabular-nums; }
        .sr-satir-kar { font-size: 0.71rem; font-weight: 700; margin-top: 0.28rem; text-align: right; }
        @media (max-width: 900px) {
            [data-testid="stHorizontalBlock"] { display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr)) !important; gap: 0.45rem !important; }
            [data-testid="stHorizontalBlock"] > div { width: 100% !important; min-width: 0 !important; flex: none !important; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def stok_raporlari_bileseni(liste_varsayilan_acik: bool = False) -> None:
    _stil_ekle()

    tum_kayitlar = _stok_hareketlerini_cek()
    kayitli_firmalar = _kayitli_firmalari_cek()

    st.markdown(
        f"""
        <div class="sr-baslik-kutu">
            <div class="sr-baslik-sol">
                <div class="sr-baslik-ikon">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                        <line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>
                    </svg>
                </div>
                <div>
                    <div class="sr-baslik-metin">Stok Raporları</div>
                    <div class="sr-baslik-alt">FIFO Maliyet, SMM ve Gerçekleşen Kâr</div>
                </div>
            </div>
            <div class="sr-kayit-rozet">{len(tum_kayitlar)} Toplam</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    son_hata = str(st.session_state.get("sr_son_hata") or "").strip()
    if son_hata:
        st.warning(f"Stok hareketleri okunurken hata oluştu: {son_hata}")

    c_ara, c_tur = st.columns([1.4, 1.0], gap="small")
    with c_ara:
        with st.container(key="sr_arama_kutu"):
            arama_ham = st.text_input(
                "Stok Adı, Firma veya Fiş No Ara",
                placeholder="",
                key="sr_arama",
                on_change=_sr_arama_degisti,
            )
    with c_tur:
        islem_turu = st.selectbox(
            "İşlem Türü",
            options=["Hepsi", "Alış", "Satış"],
            key="sr_islem_turu",
        )

    arama_duz = _kelime_ilk_harfler_buyuk(arama_ham)
    arama_metni = arama_duz.strip().lower()

    tarih_filtre_aktif = st.checkbox("Tarih Aralığı Filtresi", value=False, key="sr_tarih_aktif")

    bugun = date.today()
    ay_basi = bugun.replace(day=1)
    c_bas, c_bit = st.columns(2, gap="small")
    with c_bas:
        baslangic_tarihi = st.date_input(
            "Başlangıç Tarihi",
            value=ay_basi,
            format="DD.MM.YYYY",
            disabled=not tarih_filtre_aktif,
            key="sr_baslangic",
        )
    with c_bit:
        bitis_tarihi = st.date_input(
            "Bitiş Tarihi",
            value=bugun,
            format="DD.MM.YYYY",
            disabled=not tarih_filtre_aktif,
            key="sr_bitis",
        )

    urun_ozet_tum, zengin_tum = _fifo_analizi_hesapla(tum_kayitlar)

    filtrelenmis: list[dict[str, Any]] = []
    for k in zengin_tum:
        if arama_metni:
            hedef = f"{k['stok_adi']} {k['fis_no']} {k['cari']}".lower()
            if arama_metni not in hedef:
                continue
        if islem_turu != "Hepsi" and k["tur"] != islem_turu:
            continue
        if tarih_filtre_aktif:
            t_obj = _tarih_objesi(k["tarih"])
            if t_obj is not None and not (baslangic_tarihi <= t_obj <= bitis_tarihi):
                continue
        filtrelenmis.append(k)

    alis_kayitlari = [k for k in filtrelenmis if k["tur"] == "Alış"]
    satis_kayitlari = [k for k in filtrelenmis if k["tur"] == "Satış"]

    alis_toplam = sum(k["tutar"] for k in alis_kayitlari)
    satis_toplam = sum(k["tutar"] for k in satis_kayitlari)
    smm_toplam = sum(k.get("maliyet_tutar", 0.0) for k in satis_kayitlari)
    gerceklesen_kar = satis_toplam - smm_toplam
    nakit_farki = satis_toplam - alis_toplam

    filtrelenmis_urunler = {k["stok_adi"] for k in filtrelenmis}
    kalan_stok_degeri = sum(
        urun_ozet_tum[ad]["kalan_deger"]
        for ad in filtrelenmis_urunler
        if ad in urun_ozet_tum
    )
    kalan_stok_miktar = sum(
        urun_ozet_tum[ad]["kalan_miktar"]
        for ad in filtrelenmis_urunler
        if ad in urun_ozet_tum
    )

    kar_sinif = "kar" if gerceklesen_kar >= 0 else "zarar"
    kar_renk = "#16a34a" if gerceklesen_kar >= 0 else "#dc2626"
    kar_etiket = "↑ Gerçekleşen Kâr" if gerceklesen_kar >= 0 else "↓ Gerçekleşen Zarar"

    st.markdown(
        f"""
        <div class="sr-kpi-grid">
            <div class="sr-kpi-kart {kar_sinif}">
                <span class="sr-kpi-etiket">Gerçekleşen Kâr / Zarar</span>
                <span class="sr-kpi-deger" style="color:{kar_renk};">{_tr_sayi(gerceklesen_kar)} ₺</span>
                <span class="sr-kpi-alt" style="color:{kar_renk};">{kar_etiket} · SMM: {_tr_sayi(smm_toplam)} ₺</span>
            </div>
            <div class="sr-kpi-kart stok">
                <span class="sr-kpi-etiket">Elde Kalan Stok Değeri</span>
                <span class="sr-kpi-deger" style="color:#0f766e;">{_tr_sayi(kalan_stok_degeri)} ₺</span>
                <span class="sr-kpi-alt" style="color:#0f766e;">Kalan: {_tr_sayi(kalan_stok_miktar)} birim</span>
            </div>
            <div class="sr-kpi-kart alis">
                <span class="sr-kpi-etiket">Alış Genel Toplam</span>
                <span class="sr-kpi-deger">{_tr_sayi(alis_toplam)} ₺</span>
                <span class="sr-kpi-alt" style="color:#c2410c;">{len(alis_kayitlari)} Alış Kaydı</span>
            </div>
            <div class="sr-kpi-kart satis">
                <span class="sr-kpi-etiket">Satış Genel Toplam</span>
                <span class="sr-kpi-deger">{_tr_sayi(satis_toplam)} ₺</span>
                <span class="sr-kpi-alt" style="color:#1d4ed8;">{len(satis_kayitlari)} Satış Kaydı</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("📊 Alış, SMM ve Stok Kırılım Detayları", expanded=False):
        alis_miktar = sum(k["miktar"] for k in alis_kayitlari)
        satis_miktar = sum(k["miktar"] for k in satis_kayitlari)
        nakit_renk = "#16a34a" if nakit_farki >= 0 else "#dc2626"

        detay_satirlari = [
            ("Alış İşlem Adedi", f"{len(alis_kayitlari)} adet ({_tr_sayi(alis_miktar)} birim) — {_tr_sayi(alis_toplam)} ₺", "#0f172a"),
            ("Satış İşlem Adedi", f"{len(satis_kayitlari)} adet ({_tr_sayi(satis_miktar)} birim) — {_tr_sayi(satis_toplam)} ₺", "#0f172a"),
            ("Satılan Malın Maliyeti (FIFO SMM)", f"{_tr_sayi(smm_toplam)} ₺", "#0f172a"),
            ("Gerçekleşen Kâr / Zarar (Satış - SMM)", f"{_tr_sayi(gerceklesen_kar)} ₺", kar_renk),
            ("Nakit / Fatura Farkı (Satış - Alış)", f"{_tr_sayi(nakit_farki)} ₺", nakit_renk),
        ]
        detay_html = "".join(
            f"<tr>"
            f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;color:#334155;font-weight:600;'>{html.escape(baslik)}</td>"
            f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:800;color:{renk};font-variant-numeric:tabular-nums;white-space:nowrap;'>{html.escape(deger)}</td>"
            f"</tr>"
            for baslik, deger, renk in detay_satirlari
        )
        st.markdown(
            f"<table style='width:100%;border-collapse:collapse;font-size:12.5px;margin-bottom:8px;'><tbody>{detay_html}</tbody></table>",
            unsafe_allow_html=True,
        )

        if filtrelenmis_urunler:
            satirlar = []
            for ad in sorted(
                filtrelenmis_urunler,
                key=lambda x: urun_ozet_tum.get(x, {}).get("gerceklesen_kar", 0.0),
                reverse=True,
            ):
                d = urun_ozet_tum.get(ad, {})
                g_kar = d.get("gerceklesen_kar", 0.0)
                renk = "#16a34a" if g_kar >= 0 else "#dc2626"
                satirlar.append(
                    f"<tr>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;font-weight:700;'>{html.escape(ad)}</td>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;'>{_tr_sayi(d.get('kalan_miktar', 0.0))}</td>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;'>{_tr_sayi(d.get('kalan_deger', 0.0))} ₺</td>"
                    f"<td style='padding:5px 6px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:800;color:{renk};font-variant-numeric:tabular-nums;white-space:nowrap;'>{_tr_sayi(g_kar)} ₺</td>"
                    f"</tr>"
                )
            st.markdown(
                "<div style='overflow-x:auto;margin-top:6px;'><table style='width:100%;border-collapse:collapse;font-size:12px;'>"
                "<thead><tr style='background:#164e63;color:#fff;'>"
                "<th style='padding:6px;text-align:left;'>Ürün</th>"
                "<th style='padding:6px;text-align:right;'>Kalan</th>"
                "<th style='padding:6px;text-align:right;'>Stok Değeri</th>"
                "<th style='padding:6px;text-align:right;'>Kâr/Zarar</th>"
                "</tr></thead><tbody>" + "".join(satirlar) + "</tbody></table></div>",
                unsafe_allow_html=True,
            )

    liste_acik = bool(liste_varsayilan_acik) or bool(arama_metni) or bool(st.session_state.get("sr_liste_acik", False))
    with st.expander(f"📋 Hareket Listesi ({len(filtrelenmis)} Kayıt)", expanded=liste_acik):
        if not filtrelenmis:
            st.info("Seçili kriterlere uygun stok hareket kaydı bulunamadı.")
        else:
            gosterilen = filtrelenmis[:500]
            kaydir_ipucu = "5+ Kayıt Kaydırılabilir" if len(gosterilen) > 5 else f"{len(gosterilen)} Kayıt"
            st.markdown(
                f'<div class="sr-liste-ust"><span>Hareket Listesi ({len(gosterilen)})</span><span class="sr-liste-ipucu">{kaydir_ipucu}</span></div>',
                unsafe_allow_html=True,
            )

            liste_kutusu = st.container(height=680 if len(gosterilen) > 5 else "content", border=True)
            with liste_kutusu:
                for k in gosterilen:
                    tur_sinif = "alis" if k["tur"] == "Alış" else "satis"
                    tarih_goster = _tr_tarih(k["tarih"]) or "-"
                    miktar_bilgi = f"{_tr_sayi(k['miktar'])} {html.escape(k['birim'])}" if k["miktar"] else "-"
                    cari_temiz = _kelime_ilk_harfler_buyuk(str(k.get("cari") or "").strip())
                    cari_bilgi = f"<span>• {html.escape(cari_temiz)}</span>" if cari_temiz else ""

                    kar_satiri = ""
                    if k["tur"] == "Satış":
                        satir_kar = _guvenli_float(k.get("satir_kar"))
                        maliyet_tutar = _guvenli_float(k.get("maliyet_tutar"))
                        s_renk = "#16a34a" if satir_kar >= 0 else "#dc2626"
                        kar_satiri = (
                            f"<div class='sr-satir-kar' style='color:{s_renk};'>"
                            f"SMM: {_tr_sayi(maliyet_tutar)} ₺ · Satış Kârı: {_tr_sayi(satir_kar)} ₺"
                            f"</div>"
                        )

                    kart_html = (
                        f'<div class="sr-hareket-kart">'
                        f'<div class="sr-hareket-ust">'
                        f'<span class="sr-urun-adi">{html.escape(_kelime_ilk_harfler_buyuk(k["stok_adi"]))}</span>'
                        f'<span class="sr-tur-rozet {tur_sinif}">{html.escape(k["tur"])}</span>'
                        f'</div>'
                        f'<div class="sr-hareket-orta">'
                        f'<span>Fiş: #{html.escape(k["fis_no"])}</span>'
                        f'<span>• {tarih_goster}</span>'
                        f'{cari_bilgi}'
                        f'</div>'
                        f'<div class="sr-hareket-alt">'
                        f'<span style="color:#475569; font-weight:600;">Miktar: <strong>{miktar_bilgi}</strong></span>'
                        f'<span class="sr-tutar-vurgulu">{_tr_sayi(k["tutar"])} ₺</span>'
                        f'</div>'
                        f'{kar_satiri}'
                        f'</div>'
                    )
                    st.markdown(kart_html, unsafe_allow_html=True)

    # Açılır öneri listesi: önce kayıtlı firmalar (Stok Çıkışı ile uyumlu)
    oneri_kayitlari: list[dict[str, str]] = []
    gorulen: set[str] = set()

    for f in kayitli_firmalar:
        key_f = f"firma|{f['deger'].casefold()}"
        if key_f not in gorulen:
            gorulen.add(key_f)
            oneri_kayitlari.append({"deger": f["deger"], "alt": f["alt"], "kind": "firma"})

    for k in tum_kayitlar:
        cari_lbl = _kelime_ilk_harfler_buyuk(str(k.get("cari") or "").strip())
        if cari_lbl:
            key_c = f"firma|{cari_lbl.casefold()}"
            if key_c not in gorulen:
                gorulen.add(key_c)
                oneri_kayitlari.append({"deger": cari_lbl, "alt": "Hareket Firması", "kind": "firma"})

    for k in tum_kayitlar:
        stok_lbl = _kelime_ilk_harfler_buyuk(str(k.get("stok_adi") or "").strip())
        if stok_lbl:
            key_s = f"stok|{stok_lbl.casefold()}"
            if key_s not in gorulen:
                gorulen.add(key_s)
                oneri_kayitlari.append({"deger": stok_lbl, "alt": f"Stok • {k.get('birim') or 'm²'}", "kind": "stok"})
        fis_lbl = str(k.get("fis_no") or "").strip()
        cari_lbl = _kelime_ilk_harfler_buyuk(str(k.get("cari") or "").strip())
        if fis_lbl and fis_lbl != "-":
            key_fi = f"fis|{fis_lbl.casefold()}"
            if key_fi not in gorulen:
                gorulen.add(key_fi)
                oneri_kayitlari.append({
                    "deger": fis_lbl,
                    "alt": f"{cari_lbl or stok_lbl} • {k.get('tur') or ''}".strip(" •"),
                    "kind": "fis",
                })

    oneri_json = json.dumps(oneri_kayitlari[:120], ensure_ascii=False)
    components.html(
        f"""
        <script>
        (function () {{
          const doc = window.parent.document;
          const items = {oneri_json};

          function trTitleCase(str) {{
            if (!str) return str;
            return str.replace(/(^|[\\s/·•\\-–(])([^\\s/·•\\-–(])/g, (_, sep, ch) => {{
              let up = ch.toLocaleUpperCase("tr-TR");
              if (ch === "i") up = "İ";
              if (ch === "ı") up = "I";
              return sep + up;
            }});
          }}

          function findSearchInput() {{
            const wrap = doc.querySelector(".st-key-sr_arama_kutu");
            return wrap ? wrap.querySelector("input[type='text']") : null;
          }}

          function ensureMenu(input) {{
            let menu = doc.getElementById("sr-kayitli-oneri-menu");
            if (!menu) {{
              menu = doc.createElement("div");
              menu.id = "sr-kayitli-oneri-menu";
              menu.style.cssText = [
                "position:fixed",
                "z-index:999985",
                "background:#0f242c",
                "border:1px solid #334155",
                "border-radius:10px",
                "box-shadow:0 12px 28px rgba(2,6,23,0.35)",
                "max-height:240px",
                "overflow-y:auto",
                "display:none",
                "padding:4px 0"
              ].join(";");
              doc.body.appendChild(menu);
            }}
            const rect = input.getBoundingClientRect();
            const menuW = Math.min(Math.max(rect.width, 220), 340);
            menu.style.left = rect.left + "px";
            menu.style.top = (rect.bottom + 4) + "px";
            menu.style.width = menuW + "px";
            return menu;
          }}

          function setNativeValue(input, val) {{
            const setter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, "value").set;
            setter.call(input, val);
            input.dispatchEvent(new Event("input", {{ bubbles: true }}));
            input.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", code: "Enter", keyCode: 13, bubbles: true }}));
            input.dispatchEvent(new Event("change", {{ bubbles: true }}));
          }}

          function renderMenu(input) {{
            const eskiCariMenu = doc.getElementById("cr-kayitli-oneri-menu");
            if (eskiCariMenu) eskiCariMenu.style.display = "none";

            const menu = ensureMenu(input);
            const q = (input.value || "").trim().toLocaleLowerCase("tr-TR");
            let matches = items.filter((it) => {{
              if (!q) return it.kind === "firma";
              return (it.deger || "").toLocaleLowerCase("tr-TR").includes(q)
                  || (it.alt || "").toLocaleLowerCase("tr-TR").includes(q);
            }});
            if (!q && !matches.length) {{
              matches = items.slice(0, 8);
            }}
            const finalMatches = matches.slice(0, 8);
            if (!finalMatches.length) {{
              menu.style.display = "none";
              return;
            }}

            menu.innerHTML = finalMatches.map((it) => `
              <div class="sr-sug-row" data-val="${{it.deger.replace(/"/g, "&quot;")}}" style="padding:8px 12px;cursor:pointer;border-bottom:1px solid rgba(148,163,184,0.16);">
                <div style="font-size:13px;font-weight:700;color:#f8fafc;">${{it.deger}}</div>
                <div style="font-size:11px;color:#94a3b8;">${{it.alt || ""}}</div>
              </div>
            `).join("");
            menu.style.display = "block";

            menu.querySelectorAll(".sr-sug-row").forEach((row) => {{
              row.onmouseenter = () => {{ row.style.background = "rgba(255,255,255,0.08)"; }};
              row.onmouseleave = () => {{ row.style.background = "transparent"; }};
              row.onmousedown = (ev) => {{
                ev.preventDefault();
                const val = trTitleCase(row.getAttribute("data-val") || "");
                setNativeValue(input, val);
                menu.style.display = "none";
              }};
            }});
          }}

          const input = findSearchInput();
          if (input && !input.dataset.srBound) {{
            input.dataset.srBound = "1";
            input.addEventListener("input", () => {{
              const fixed = trTitleCase(input.value);
              if (fixed !== input.value) {{
                const pos = input.selectionStart;
                input.value = fixed;
                if (pos !== null) input.setSelectionRange(pos, pos);
              }}
              renderMenu(input);
            }});
            input.addEventListener("focus", () => renderMenu(input));
            doc.addEventListener("click", (ev) => {{
              const menu = doc.getElementById("sr-kayitli-oneri-menu");
              if (!menu) return;
              if (!menu.contains(ev.target) && ev.target !== input) {{
                menu.style.display = "none";
              }}
            }});
          }}
        }})();
        </script>
        """,
        height=0,
        width=0,
    )