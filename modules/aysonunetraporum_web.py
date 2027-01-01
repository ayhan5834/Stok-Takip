# -*- coding: utf-8 -*-
"""Ay Sonu İşletme Kâr / Zarar Raporu ve Gider Yönetimi - Mobil Uyumlu Streamlit Modülü."""
from __future__ import annotations

import html
import math
import re
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

import streamlit as st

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
    from database.db_baglanti import get_pool
    return get_pool(dsn)


@contextmanager
def get_connection() -> Iterator[Any]:
    """Merkezi havuz üzerinden INTRANS bırakmayan bağlantı sağlar."""
    dsn = _resolve_dsn()
    try:
        from database.db_baglanti import get_connection as ortak_get_connection
    except ImportError:
        ortak_get_connection = None

    if ortak_get_connection is not None:
        with ortak_get_connection() as conn:
            if isinstance(conn, _PgConnectionWrapper):
                wrapped = conn
                is_v3 = conn._is_v3
            elif _PSYCOPG_VER == 3 and hasattr(conn, "info"):
                wrapped = _PgConnectionWrapper(conn, True, managed_externally=True)
                is_v3 = True
            elif _PSYCOPG2_OK and hasattr(conn, "dsn"):
                wrapped = _PgConnectionWrapper(conn, False, managed_externally=True)
                is_v3 = False
            else:
                wrapped = conn
                is_v3 = _PSYCOPG_VER == 3 and hasattr(conn, "info")

            try:
                yield wrapped
            finally:
                _rollback_if_intrans(conn, is_v3)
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


def _tr_sayi(deger: float | int | None, ondalik: int = 2) -> str:
    if deger is None or isinstance(deger, bool):
        return "0,00"
    try:
        sayi = float(deger)
        if not math.isfinite(sayi):
            return "0,00"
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


def _pg_tablolar(cur) -> dict[str, str]:
    cur.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    )
    return {str(r["table_name"]).lower(): str(r["table_name"]) for r in cur.fetchall()}


def _gider_tablosu_hazirla(conn: _PgConnectionWrapper) -> str:
    cur = conn.cursor()
    try:
        tablolar = _pg_tablolar(cur)
        for aday in ("giderler", "isletme_giderleri", "gider_kayitlari", "masraflar"):
            if aday in tablolar:
                return tablolar[aday]
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.isletme_giderleri (
                id BIGSERIAL PRIMARY KEY,
                tarih TEXT NOT NULL,
                kategori TEXT DEFAULT 'Genel Gider',
                aciklama TEXT,
                tutar NUMERIC(14, 2) NOT NULL DEFAULT 0
            )
            """
        )
        conn.commit()
        return "isletme_giderleri"
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def _tablo_kolonlari(conn: _PgConnectionWrapper, tablo: str) -> list[str]:
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            """,
            (tablo,),
        )
        return [str(r["column_name"]) for r in cur.fetchall()]
    finally:
        cur.close()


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
    if val is None or val == "" or isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        sayi = float(val)
        return sayi if math.isfinite(sayi) else 0.0
    s = str(val).strip().replace("₺", "").replace("TL", "").strip()
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        sayi = float(s)
        return sayi if math.isfinite(sayi) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _verileri_hesapla(bas_tarih: date, bit_tarih: date) -> dict[str, Any]:
    from collections import defaultdict, deque
    from decimal import Decimal, InvalidOperation

    def _dec(val: Any) -> Decimal:
        if val is None or val == "" or isinstance(val, bool):
            return Decimal("0")
        if isinstance(val, Decimal):
            return val if val.is_finite() else Decimal("0")
        if isinstance(val, (int, float)):
            try:
                d = Decimal(str(val))
                return d if d.is_finite() else Decimal("0")
            except InvalidOperation:
                return Decimal("0")
        s = str(val).strip().replace("₺", "").replace("TL", "").strip()
        if not s:
            return Decimal("0")
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        try:
            d = Decimal(s)
            return d if d.is_finite() else Decimal("0")
        except InvalidOperation:
            return Decimal("0")

    def _stok_key(sid: Any, sad: Any) -> str:
        if sid is not None and str(sid).strip() != "":
            return f"id:{str(sid).strip()}"
        if sad is not None and str(sad).strip() != "":
            return f"ad:{str(sad).strip().lower()}"
        return "genel"

    sonuc: dict[str, Any] = {
        "toplam_alis": 0.0,
        "toplam_satis": 0.0,
        "satilan_mal_maliyeti": 0.0,
        "brut_kar": 0.0,
        "toplam_gider": 0.0,
        "net_kar": 0.0,
        "gider_listesi": [],
        "db_durum": True,
        "hata_mesaji": "",
    }

    bas_str = bas_tarih.strftime("%Y-%m-%d")
    bit_str = bit_tarih.strftime("%Y-%m-%d")
    yil_sonu_str = f"{bit_tarih.year:04d}-12-31"

    try:
        with get_connection() as conn:
            cur = conn.cursor()
            try:
                tablo_map = _pg_tablolar(cur)
                tablolar = list(tablo_map.values())

                stok_maliyet_map: dict[str, Decimal] = {}
                if "stok_kartlari" in tablo_map:
                    sk_tablo = tablo_map["stok_kartlari"]
                    sk_q = _quote_ident(sk_tablo)
                    sk_cols = _tablo_kolonlari(conn, sk_tablo)
                    sk_id_col = _kolon_sec(sk_cols, ("id", "stok_id"))
                    sk_ad_col = _kolon_sec(sk_cols, ("stok_adi", "ad", "isim", "urun_adi"))
                    sk_maliyet_col = _kolon_sec(sk_cols, ("alis_fiyati", "maliyet", "birim_maliyet"))
                    if sk_maliyet_col:
                        cur.execute(f"SELECT * FROM public.{sk_q}")
                        for sk_row in cur.fetchall():
                            sk_d = dict(sk_row)
                            m_fiyat = abs(_dec(sk_d.get(sk_maliyet_col)))
                            if sk_id_col and sk_d.get(sk_id_col) is not None:
                                stok_maliyet_map[f"id:{str(sk_d[sk_id_col]).strip()}"] = m_fiyat
                            if sk_ad_col and sk_d.get(sk_ad_col):
                                stok_maliyet_map[f"ad:{str(sk_d[sk_ad_col]).strip().lower()}"] = m_fiyat

                giris_kalem_by_belge: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for gk_aday in ("stok_giris_kalemleri", "alis_fisi_kalemleri", "fatura_kalemleri"):
                    if gk_aday in tablo_map:
                        gk_q = _quote_ident(tablo_map[gk_aday])
                        cur.execute(f"SELECT * FROM public.{gk_q}")
                        gk_rows = [dict(r) for r in cur.fetchall()]
                        if gk_rows:
                            gk_belge = _kolon_sec(list(gk_rows[0].keys()), ("belge_id", "fatura_id", "fis_id", "giris_id"))
                            if gk_belge:
                                for kr in gk_rows:
                                    if kr.get(gk_belge) is not None:
                                        giris_kalem_by_belge[str(kr[gk_belge])].append(kr)
                        break

                cikis_kalem_by_belge: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for ck_aday in ("stok_cikis_kalemleri", "satis_fisi_kalemleri", "fatura_kalemleri"):
                    if ck_aday in tablo_map:
                        ck_q = _quote_ident(tablo_map[ck_aday])
                        cur.execute(f"SELECT * FROM public.{ck_q}")
                        ck_rows = [dict(r) for r in cur.fetchall()]
                        if ck_rows:
                            ck_belge = _kolon_sec(list(ck_rows[0].keys()), ("belge_id", "fatura_id", "fis_id", "cikis_id"))
                            if ck_belge:
                                for kr in ck_rows:
                                    if kr.get(ck_belge) is not None:
                                        cikis_kalem_by_belge[str(kr[ck_belge])].append(kr)
                        break

                fifo_katmanlar: dict[str, deque[list[Decimal]]] = defaultdict(deque)
                olaylar: list[tuple[str, int, str, Decimal, Decimal, str, list[dict[str, Any]]]] = []
                belge_okundu = False

                belge_kaynaklari = (
                    (("alis_faturalari", "stok_giris_belgeleri", "alis_fisleri"), "alis"),
                    (("satis_faturalari", "stok_cikis_belgeleri", "satis_fisleri"), "satis"),
                )

                for aday_tablolar, yon in belge_kaynaklari:
                    for aday in aday_tablolar:
                        t_adi = tablo_map.get(aday)
                        if not t_adi:
                            continue
                        t_q = _quote_ident(t_adi)
                        kols = _tablo_kolonlari(conn, t_adi)
                        c_tarih = _kolon_sec(kols, ("tarih", "fatura_tarihi", "islem_tarihi", "duzenleme_tarihi", "date"))
                        c_tutar = _kolon_sec(
                            kols,
                            ("kdv_haric_tutar", "ara_toplam", "matrah", "genel_toplam", "toplam_tutar", "odenecek_tutar", "tutar"),
                        )
                        c_id = _kolon_sec(kols, ("id", "belge_id", "fatura_id"))
                        if not c_tutar:
                            continue

                        sorgu = f"SELECT * FROM public.{t_q}"
                        params: list[Any] = []
                        if c_tarih:
                            sorgu += f" WHERE SUBSTRING({_quote_ident(c_tarih)}::text, 1, 10) <= %s"
                            params = [yil_sonu_str]

                        cur.execute(sorgu, params)
                        rows = [dict(r) for r in cur.fetchall()]
                        if not rows:
                            continue

                        belge_okundu = True
                        kalem_map = giris_kalem_by_belge if yon == "alis" else cikis_kalem_by_belge

                        for idx, row in enumerate(rows):
                            t_str = str(row.get(c_tarih) or "")[:10] if c_tarih else bas_str
                            bid_str = str(row.get(c_id)) if (c_id and row.get(c_id) is not None) else ""
                            kalemler = kalem_map.get(bid_str, [])
                            tutar_val = abs(_dec(row.get(c_tutar)))
                            if tutar_val == 0 and kalemler:
                                for kr in kalemler:
                                    kt_col = _kolon_sec(list(kr.keys()), ("tutar", "toplam_tutar", "ara_toplam", "satir_tutari"))
                                    if kt_col:
                                        tutar_val += abs(_dec(kr.get(kt_col)))
                            miktar_top = Decimal("0")
                            for kr in kalemler:
                                km_col = _kolon_sec(list(kr.keys()), ("miktar", "adet", "m2", "mtul"))
                                if km_col:
                                    miktar_top += abs(_dec(kr.get(km_col)))
                            olaylar.append((t_str, idx, yon, tutar_val, miktar_top, "", kalemler))
                        break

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
                        ht_q = _quote_ident(hareket_tablo)
                        kols = _tablo_kolonlari(conn, hareket_tablo)
                        c_tarih = _kolon_sec(kols, ("tarih", "fatura_tarihi", "islem_tarihi", "date"))
                        c_tur = _kolon_sec(kols, ("islem_turu", "tur", "tip", "fatura_turu", "yon"))
                        c_tutar = _kolon_sec(kols, ("kdv_haric_tutar", "ara_toplam", "matrah", "tutar", "toplam_tutar", "genel_toplam"))
                        c_miktar = _kolon_sec(kols, ("miktar", "adet", "m2", "mtul"))
                        c_sid = _kolon_sec(kols, ("stok_id",))
                        c_sad = _kolon_sec(kols, ("stok_adi", "urun_adi", "ad"))
                        if c_tur and c_tutar:
                            sorgu = f"SELECT * FROM public.{ht_q}"
                            params = []
                            if c_tarih:
                                sorgu += f" WHERE SUBSTRING({_quote_ident(c_tarih)}::text, 1, 10) <= %s"
                                params = [yil_sonu_str]
                            cur.execute(sorgu, params)
                            for idx, row in enumerate(cur.fetchall()):
                                d = dict(row)
                                tur_val = str(d.get(c_tur) or "").lower()
                                t_str = str(d.get(c_tarih) or "")[:10] if c_tarih else bas_str
                                tutar_val = abs(_dec(d.get(c_tutar)))
                                miktar_val = abs(_dec(d.get(c_miktar))) if c_miktar else Decimal("0")
                                s_key = _stok_key(d.get(c_sid) if c_sid else None, d.get(c_sad) if c_sad else None)
                                if any(k in tur_val for k in ("alış", "alis", "giriş", "giris")):
                                    olaylar.append((t_str, idx, "alis", tutar_val, miktar_val, s_key, []))
                                elif any(k in tur_val for k in ("satış", "satis", "çıkış", "cikis")):
                                    olaylar.append((t_str, idx, "satis", tutar_val, miktar_val, s_key, []))

                yon_oncelik = {"alis": 0, "satis": 1}
                olaylar.sort(key=lambda x: (x[0], yon_oncelik.get(x[2], 9), x[1]))

                alis_top = Decimal("0")
                satis_top = Decimal("0")
                smm_top = Decimal("0")

                for t_str, _, yon, tutar_val, miktar_val, s_key, kalemler in olaylar:
                    in_range = (bas_str <= t_str <= bit_str) if t_str else True
                    if yon == "alis":
                        if in_range:
                            alis_top += tutar_val
                        if kalemler:
                            for kr in kalemler:
                                k_cols = list(kr.keys())
                                km_col = _kolon_sec(k_cols, ("miktar", "adet", "m2", "mtul"))
                                kt_col = _kolon_sec(k_cols, ("tutar", "toplam_tutar", "satir_tutari"))
                                kf_col = _kolon_sec(k_cols, ("birim_fiyat", "alis_fiyati", "birim_maliyet", "fiyat"))
                                qty = abs(_dec(kr.get(km_col))) if km_col else Decimal("0")
                                if qty <= 0:
                                    continue
                                if kt_col and _dec(kr.get(kt_col)) > 0:
                                    unit_cost = abs(_dec(kr.get(kt_col))) / qty
                                elif kf_col and _dec(kr.get(kf_col)) > 0:
                                    unit_cost = abs(_dec(kr.get(kf_col)))
                                else:
                                    unit_cost = Decimal("0")
                                key = _stok_key(
                                    kr.get(_kolon_sec(k_cols, ("stok_id",)) or ""),
                                    kr.get(_kolon_sec(k_cols, ("stok_adi", "urun_adi", "ad")) or ""),
                                )
                                fifo_katmanlar[key].append([qty, unit_cost])
                        elif miktar_val > 0:
                            unit_cost = (tutar_val / miktar_val) if tutar_val > 0 else Decimal("0")
                            fifo_katmanlar[s_key].append([miktar_val, unit_cost])
                    else:
                        if in_range:
                            satis_top += tutar_val
                        satir_smm = Decimal("0")
                        if kalemler:
                            for kr in kalemler:
                                k_cols = list(kr.keys())
                                km_col = _kolon_sec(k_cols, ("miktar", "adet", "m2", "mtul"))
                                ks_id = _kolon_sec(k_cols, ("stok_id",))
                                ks_ad = _kolon_sec(k_cols, ("stok_adi", "urun_adi", "ad"))
                                qty = abs(_dec(kr.get(km_col))) if km_col else Decimal("0")
                                if qty <= 0:
                                    continue
                                key = _stok_key(kr.get(ks_id) if ks_id else None, kr.get(ks_ad) if ks_ad else None)
                                kalan = qty
                                q = fifo_katmanlar[key]
                                while kalan > 0 and q:
                                    lot_qty, lot_cost = q[0]
                                    alinan = min(kalan, lot_qty)
                                    satir_smm += alinan * lot_cost
                                    lot_qty -= alinan
                                    kalan -= alinan
                                    if lot_qty <= Decimal("0.000001"):
                                        q.popleft()
                                    else:
                                        q[0][0] = lot_qty
                                if kalan > 0:
                                    fb = stok_maliyet_map.get(key)
                                    if fb is None and ks_ad and kr.get(ks_ad):
                                        fb = stok_maliyet_map.get(f"ad:{str(kr[ks_ad]).strip().lower()}")
                                    satir_smm += kalan * (fb or Decimal("0"))
                        elif miktar_val > 0:
                            kalan = miktar_val
                            q = fifo_katmanlar[s_key]
                            while kalan > 0 and q:
                                lot_qty, lot_cost = q[0]
                                alinan = min(kalan, lot_qty)
                                satir_smm += alinan * lot_cost
                                lot_qty -= alinan
                                kalan -= alinan
                                if lot_qty <= Decimal("0.000001"):
                                    q.popleft()
                                else:
                                    q[0][0] = lot_qty
                            if kalan > 0:
                                satir_smm += kalan * (stok_maliyet_map.get(s_key) or Decimal("0"))
                        if in_range:
                            smm_top += satir_smm

                sonuc["toplam_alis"] = float(alis_top)
                sonuc["toplam_satis"] = float(satis_top)
                sonuc["satilan_mal_maliyeti"] = float(smm_top)

                gider_tablo = _gider_tablosu_hazirla(conn)
                gt_q = _quote_ident(gider_tablo)
                g_kols = _tablo_kolonlari(conn, gider_tablo)
                gc_tarih = _kolon_sec(g_kols, ("tarih", "islem_tarihi", "date"))
                gc_kat = _kolon_sec(g_kols, ("kategori", "gider_turu", "tur", "baslik"))
                gc_acik = _kolon_sec(g_kols, ("aciklama", "not", "detay"))
                gc_tutar = _kolon_sec(g_kols, ("tutar", "miktar", "ucret"))

                if gc_tutar:
                    g_sorgu = f"SELECT * FROM public.{gt_q}"
                    g_params: list[Any] = []
                    if gc_tarih:
                        gc_tarih_q = _quote_ident(gc_tarih)
                        g_sorgu += f" WHERE SUBSTRING({gc_tarih_q}::text, 1, 10) BETWEEN %s AND %s ORDER BY {gc_tarih_q} DESC"
                        g_params = [bas_str, bit_str]
                    cur.execute(g_sorgu, g_params)
                    for grow in cur.fetchall():
                        gd = dict(grow)
                        gt = abs(_to_float(gd.get(gc_tutar)))
                        sonuc["toplam_gider"] += gt
                        sonuc["gider_listesi"].append(
                            {
                                "id": gd.get("id"),
                                "tarih": _tr_tarih(gd.get(gc_tarih)) if gc_tarih else "",
                                "kategori": str(gd.get(gc_kat) or "Genel Gider") if gc_kat else "Genel Gider",
                                "aciklama": str(gd.get(gc_acik) or "") if gc_acik else "",
                                "tutar": gt,
                            }
                        )
            finally:
                cur.close()
    except Exception as exc:
        sonuc["db_durum"] = False
        sonuc["hata_mesaji"] = str(exc)

    sonuc["brut_kar"] = sonuc["toplam_satis"] - sonuc["satilan_mal_maliyeti"]
    sonuc["net_kar"] = sonuc["brut_kar"] - sonuc["toplam_gider"]
    sonuc["kar_marji"] = (
        (sonuc["brut_kar"] / sonuc["toplam_satis"]) * 100.0
        if sonuc["toplam_satis"] > 0
        else 0.0
    )
    return sonuc


def _gider_ekle(tarih_val: date, kategori: str, aciklama: str, tutar: float) -> bool:
    tutar_num = _to_float(tutar)
    if tutar_num <= 0:
        st.warning("Lütfen 0'dan büyük bir gider tutarı girin.")
        return False
    try:
        with get_connection() as conn:
            gider_tablo = _gider_tablosu_hazirla(conn)
            gt_q = _quote_ident(gider_tablo)
            kols = _tablo_kolonlari(conn, gider_tablo)
            c_tarih = _kolon_sec(kols, ("tarih", "islem_tarihi")) or "tarih"
            c_kat = _kolon_sec(kols, ("kategori", "gider_turu", "tur"))
            c_acik = _kolon_sec(kols, ("aciklama", "not", "detay"))
            c_tutar = _kolon_sec(kols, ("tutar", "miktar")) or "tutar"

            alanlar = [c_tarih, c_tutar]
            degerler: list[Any] = [tarih_val.strftime("%Y-%m-%d"), float(tutar_num)]
            if c_kat:
                alanlar.append(c_kat)
                degerler.append(kategori.strip() or "Genel Gider")
            if c_acik:
                alanlar.append(c_acik)
                degerler.append(aciklama.strip())

            yer_tutucular = ", ".join(["%s"] * len(alanlar))
            kolon_str = ", ".join(_quote_ident(a) for a in alanlar)
            cur = conn.cursor()
            try:
                cur.execute(f"INSERT INTO public.{gt_q} ({kolon_str}) VALUES ({yer_tutucular})", degerler)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
            return True
    except Exception as exc:
        st.error(f"Gider kaydedilemedi: {exc}")
        return False


def _gider_sil(gider_id: int) -> bool:
    if isinstance(gider_id, bool):
        return False
    try:
        gid = int(gider_id)
        if gid <= 0:
            return False
        with get_connection() as conn:
            gider_tablo = _gider_tablosu_hazirla(conn)
            gt_q = _quote_ident(gider_tablo)
            cur = conn.cursor()
            try:
                cur.execute(f"DELETE FROM public.{gt_q} WHERE id = %s", (gid,))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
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

    if not veri.get("db_durum") and veri.get("hata_mesaji"):
        st.warning(f"Veritabanı okuma uyarısı: {veri['hata_mesaji']}")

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