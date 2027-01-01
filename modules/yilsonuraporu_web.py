# -*- coding: utf-8 -*-
"""STOK TAKİP PROGRAMI - Yıl Sonu Raporu Mobil Web Modülü (Supabase/PostgreSQL)."""
from __future__ import annotations

import html
import re
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_DOWN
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

try:
    import stok_raporlari_web as _stok_raporlari_mod
except ImportError:
    _stok_raporlari_mod = None

AY_ADLARI = [
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
]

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


@st.cache_resource
def get_pg_pool(dsn: str):
    if not dsn or ConnectionPool is None or _PSYCOPG_VER != 3:
        return None
    return ConnectionPool(
        dsn,
        min_size=1,
        max_size=5,
        open=True,
        kwargs={"prepare_threshold": None},
    )


@contextmanager
def get_connection() -> Iterator[Any]:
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


def _tr_sayi(deger: float | int | Decimal | None, ondalik: int = 2) -> str:
    if deger is None:
        return "0,00"
    try:
        sayi = float(deger)
    except (TypeError, ValueError):
        return "0,00"
    fmt = f"{sayi:,.{ondalik}f}"
    return fmt.replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih_coz(deger: Any) -> date | None:
    if not deger:
        return None
    if isinstance(deger, (datetime, date)):
        return deger.date() if isinstance(deger, datetime) else deger
    s = str(deger).strip()[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, kalip).date()
        except ValueError:
            continue
    return None


def _saat_coz(deger: Any) -> str:
    if not deger:
        return "00:00"
    if isinstance(deger, datetime):
        if deger.hour == 0 and deger.minute == 0 and deger.second == 0:
            return "00:00"
        return deger.strftime("%H:%M")
    s = str(deger).strip()
    if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}", s) or re.fullmatch(r"\d{2}[./]\d{2}[./]\d{4}", s):
        return "00:00"
    if "T" in s:
        s = s.split("T", 1)[1]
    elif " " in s:
        s = s.split(" ", 1)[1]
    else:
        return "00:00"
    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", s)
    if not m:
        return "00:00"
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _to_decimal(val: Any) -> Decimal:
    if val is None or val == "":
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


def _tutar_yaziyla_tr(tutar: Decimal) -> str:
    tam = int(abs(tutar).to_integral_value(rounding=ROUND_DOWN))
    kurus = int(((abs(tutar) - Decimal(tam)) * Decimal("100")).to_integral_value(rounding=ROUND_DOWN))

    birler = ["", "Bir", "İki", "Üç", "Dört", "Beş", "Altı", "Yedi", "Sekiz", "Dokuz"]
    onlar = ["", "On", "Yirmi", "Otuz", "Kırk", "Elli", "Altmış", "Yetmiş", "Seksen", "Doksan"]

    def _uc_basamak(n: int) -> str:
        y = n // 100
        o = (n % 100) // 10
        b = n % 10
        parca = []
        if y == 1:
            parca.append("Yüz")
        elif y > 1:
            parca.append(f"{birler[y]} Yüz")
        if o > 0:
            parca.append(onlar[o])
        if b > 0:
            parca.append(birler[b])
        return " ".join(parca)

    if tam == 0:
        metin = "Sıfır Türk Lirası"
    else:
        gruplar = []
        milyar = tam // 1_000_000_000
        milyon = (tam % 1_000_000_000) // 1_000_000
        bin_ = (tam % 1_000_000) // 1_000
        kalan = tam % 1_000

        if milyar:
            gruplar.append(f"{_uc_basamak(milyar)} Milyar")
        if milyon:
            gruplar.append(f"{_uc_basamak(milyon)} Milyon")
        if bin_:
            if bin_ == 1:
                gruplar.append("Bin")
            else:
                gruplar.append(f"{_uc_basamak(bin_)} Bin")
        if kalan:
            gruplar.append(_uc_basamak(kalan))
        metin = f"{' '.join(gruplar)} Türk Lirası"

    if kurus > 0:
        metin += f" {_uc_basamak(kurus)} Kuruş"
    return f"{metin}dır."


def _pg_tablolar(cur) -> dict[str, str]:
    cur.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    )
    return {str(r["table_name"]).lower(): str(r["table_name"]) for r in cur.fetchall()}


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


def _sutun_sec(sutunlar: list[str], adaylar: tuple[str, ...]) -> str | None:
    kucuk = {c.lower(): c for c in sutunlar}
    for aday in adaylar:
        if aday in kucuk:
            return kucuk[aday]
    for aday in adaylar:
        for c_low, c_orig in kucuk.items():
            if aday in c_low:
                return c_orig
    return None


def _stok_anahtari(stok_id: Any, stok_adi: Any) -> str:
    if stok_id is not None and str(stok_id).strip() != "":
        return f"id:{str(stok_id).strip()}"
    if stok_adi is not None and str(stok_adi).strip() != "":
        return f"ad:{str(stok_adi).strip().lower()}"
    return "genel"


def _fifo_aylik_hesapla_ortak(secili_yil: int) -> dict[int, tuple[Decimal, Decimal]] | None:
    if _stok_raporlari_mod is None:
        return None
    fn = getattr(_stok_raporlari_mod, "_rapor_verilerini_yukle", None)
    if not callable(fn):
        return None
    try:
        rapor = fn(date(secili_yil, 1, 1), date(secili_yil, 12, 31))
        hareketler = rapor.get("hareketler") if isinstance(rapor, dict) else None
        if not hareketler:
            return None
        aylik_map: dict[int, list[Decimal]] = {m: [Decimal("0"), Decimal("0")] for m in range(1, 13)}
        for h in hareketler:
            if not isinstance(h, dict):
                continue
            tur = str(h.get("tur") or h.get("islem_turu") or "").lower()
            if "sat" not in tur and "cik" not in tur and "çık" not in tur:
                continue
            t_obj = _tarih_coz(h.get("tarih") or h.get("tarih_iso"))
            if not t_obj or t_obj.year != secili_yil:
                continue
            tutar = abs(_to_decimal(h.get("tutar") or h.get("toplam_tutar")))
            smm = abs(_to_decimal(h.get("smm") or h.get("maliyet_tutari")))
            aylik_map[t_obj.month][0] += tutar
            aylik_map[t_obj.month][1] += smm
        return {m: (v[0], v[1]) for m, v in aylik_map.items()}
    except Exception:
        return None


def _kalem_ozetleri_olustur(
    kalemler: list[dict[str, Any]],
    stok_bilgi_map: dict[str, dict[str, str]],
    varsayilan_ad: str = "",
    varsayilan_tutar: Decimal = Decimal("0"),
) -> tuple[Decimal, list[str], list[dict[str, Any]]]:
    miktar_toplam = Decimal("0")
    birim_ozet: list[str] = []
    fatura_kalemleri: list[dict[str, Any]] = []
    for kr in kalemler:
        k_cols = list(kr.keys())
        k_sid = _sutun_sec(k_cols, ("stok_id",))
        k_sad = _sutun_sec(k_cols, ("stok_adi", "urun_adi", "ad", "mal_hizmet"))
        k_mik = _sutun_sec(k_cols, ("miktar", "adet", "m2", "mtul"))
        k_birim = _sutun_sec(k_cols, ("birim", "olcu_birimi"))
        k_fiyat = _sutun_sec(k_cols, ("birim_fiyat", "fiyat", "satis_fiyati", "alis_fiyati"))
        k_kdv_or = _sutun_sec(k_cols, ("kdv_orani", "kdv", "kdv_oran"))
        k_kdv_tu = _sutun_sec(k_cols, ("kdv_tutari",))
        k_tutar = _sutun_sec(k_cols, ("tutar", "toplam_tutar", "satir_tutari", "mal_hizmet_tutari"))
        sid_val = kr.get(k_sid) if k_sid else None
        sad_val = str(kr.get(k_sad) or "").strip() if k_sad else ""
        key = _stok_anahtari(sid_val, sad_val)
        stok_meta = stok_bilgi_map.get(key) or (
            stok_bilgi_map.get(f"ad:{sad_val.lower()}") if sad_val else {}
        ) or {}
        q_val = abs(_to_decimal(kr.get(k_mik))) if k_mik else Decimal("0")
        miktar_toplam += q_val
        b_ad = str(
            kr.get(k_birim)
            or stok_meta.get("birim")
            or (k_mik if k_mik in ("m2", "mtul", "adet") else "")
            or "Kg"
        ).strip()
        if q_val > 0 and b_ad:
            birim_ozet.append(f"{_tr_sayi(q_val)} {b_ad}")
        satir_tutar = abs(_to_decimal(kr.get(k_tutar))) if k_tutar else Decimal("0")
        birim_fiyat = abs(_to_decimal(kr.get(k_fiyat))) if k_fiyat else Decimal("0")
        if satir_tutar == 0 and q_val > 0 and birim_fiyat > 0:
            satir_tutar = q_val * birim_fiyat
        elif birim_fiyat == 0 and q_val > 0 and satir_tutar > 0:
            birim_fiyat = satir_tutar / q_val
        kdv_oran = abs(_to_decimal(kr.get(k_kdv_or))) if k_kdv_or else Decimal("0")
        kdv_tutar = abs(_to_decimal(kr.get(k_kdv_tu))) if k_kdv_tu else (satir_tutar * kdv_oran / Decimal("100"))
        fatura_kalemleri.append(
            {
                "ad": sad_val or stok_meta.get("ad") or varsayilan_ad or "Kalem",
                "miktar": q_val,
                "birim": b_ad,
                "birim_fiyat": birim_fiyat,
                "kdv_oran": kdv_oran,
                "kdv_tutar": kdv_tutar,
                "tutar": satir_tutar,
            }
        )
    if not fatura_kalemleri and varsayilan_tutar > 0:
        fatura_kalemleri.append(
            {
                "ad": varsayilan_ad or "Kalem",
                "miktar": Decimal("1"),
                "birim": "Adet",
                "birim_fiyat": varsayilan_tutar,
                "kdv_oran": Decimal("0"),
                "kdv_tutar": Decimal("0"),
                "tutar": varsayilan_tutar,
            }
        )
    return miktar_toplam, birim_ozet, fatura_kalemleri


@st.cache_data(ttl=120)
def _yillik_veri_hesapla(secili_yil: int) -> tuple[list[dict[str, Any]], bool, dict[int, dict[str, list[dict[str, Any]]]]]:
    bugun = date.today()
    aylik: list[dict[str, Any]] = []
    aylik_hareketler: dict[int, dict[str, list[dict[str, Any]]]] = {
        m: {"alis": [], "satis": []} for m in range(1, 13)
    }
    for ay_no in range(1, 13):
        if secili_yil < bugun.year or (secili_yil == bugun.year and ay_no < bugun.month):
            durum = "Tamamlandı"
        elif secili_yil == bugun.year and ay_no == bugun.month:
            durum = "Devam Ediyor"
        else:
            durum = "Bekleniyor"
        aylik.append(
            {
                "ay_no": ay_no,
                "ay_adi": AY_ADLARI[ay_no - 1],
                "alis": Decimal("0"),
                "satis": Decimal("0"),
                "smm": Decimal("0"),
                "brut_kar": Decimal("0"),
                "gider": Decimal("0"),
                "net_kar": Decimal("0"),
                "durum": durum,
            }
        )
    yil_sonu_str = f"{secili_yil:04d}-12-31"
    db_durum = True
    ortak_satis_smm = _fifo_aylik_hesapla_ortak(secili_yil)
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            try:
                tablo_map = _pg_tablolar(cur)
                tablolar = list(tablo_map.values())
                stok_maliyet_map: dict[str, Decimal] = {}
                stok_bilgi_map: dict[str, dict[str, str]] = {}
                if "stok_kartlari" in tablo_map:
                    sk_tablo = tablo_map["stok_kartlari"]
                    q_sk = _quote_ident(sk_tablo)
                    sk_cols = _tablo_kolonlari(conn, sk_tablo)
                    sk_id = _sutun_sec(sk_cols, ("id", "stok_id"))
                    sk_ad = _sutun_sec(sk_cols, ("stok_adi", "ad", "isim", "urun_adi"))
                    sk_mal = _sutun_sec(sk_cols, ("alis_fiyati", "maliyet", "birim_maliyet"))
                    sk_birim = _sutun_sec(sk_cols, ("birim", "olcu_birimi"))
                    cur.execute(f"SELECT * FROM public.{q_sk}")
                    for sk_row in cur.fetchall():
                        sk_d = dict(sk_row)
                        ad_str = str(sk_d.get(sk_ad) or "").strip() if sk_ad else ""
                        birim_str = str(sk_d.get(sk_birim) or "").strip() if sk_birim else ""
                        bilgi = {"ad": ad_str, "birim": birim_str}
                        if sk_id and sk_d.get(sk_id) is not None:
                            stok_bilgi_map[f"id:{str(sk_d[sk_id]).strip()}"] = bilgi
                        if ad_str:
                            stok_bilgi_map[f"ad:{ad_str.lower()}"] = bilgi
                        if sk_mal:
                            mf = abs(_to_decimal(sk_d.get(sk_mal)))
                            if sk_id and sk_d.get(sk_id) is not None:
                                stok_maliyet_map[f"id:{str(sk_d[sk_id]).strip()}"] = mf
                            if ad_str:
                                stok_maliyet_map[f"ad:{ad_str.lower()}"] = mf
                giris_kalem_by_belge: dict[str, list[dict[str, Any]]] = defaultdict(list)
                if "stok_giris_kalemleri" in tablo_map:
                    gk_tablo = tablo_map["stok_giris_kalemleri"]
                    q_gk = _quote_ident(gk_tablo)
                    cur.execute(f"SELECT * FROM public.{q_gk}")
                    gk_rows = [dict(r) for r in cur.fetchall()]
                    if gk_rows:
                        gk_cols = list(gk_rows[0].keys())
                        gk_belge = _sutun_sec(gk_cols, ("belge_id", "fatura_id", "giris_id"))
                        if gk_belge:
                            for kr in gk_rows:
                                bid = kr.get(gk_belge)
                                if bid is not None:
                                    giris_kalem_by_belge[str(bid)].append(kr)
                cikis_kalem_by_belge: dict[str, list[dict[str, Any]]] = defaultdict(list)
                if "stok_cikis_kalemleri" in tablo_map:
                    ck_tablo = tablo_map["stok_cikis_kalemleri"]
                    q_ck = _quote_ident(ck_tablo)
                    cur.execute(f"SELECT * FROM public.{q_ck}")
                    ck_rows = [dict(r) for r in cur.fetchall()]
                    if ck_rows:
                        ck_cols = list(ck_rows[0].keys())
                        ck_belge = _sutun_sec(ck_cols, ("belge_id", "fatura_id", "cikis_id"))
                        if ck_belge:
                            for kr in ck_rows:
                                bid = kr.get(ck_belge)
                                if bid is not None:
                                    cikis_kalem_by_belge[str(bid)].append(kr)
                fifo_katmanlar: dict[str, deque[list[Decimal]]] = defaultdict(deque)
                olaylar: list[tuple[date, int, str, Decimal, Decimal, str, list[dict[str, Any]], dict[str, Any]]] = []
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
                        q_t = _quote_ident(t_adi)
                        cols = _tablo_kolonlari(conn, t_adi)
                        col_tarih = _sutun_sec(cols, ("tarih", "fatura_tarihi", "islem_tarihi", "date"))
                        col_tutar = _sutun_sec(
                            cols,
                            ("kdv_haric_tutar", "ara_toplam", "matrah", "genel_toplam", "toplam_tutar", "tutar"),
                        )
                        col_id = _sutun_sec(cols, ("id", "belge_id"))
                        col_no = _sutun_sec(cols, ("belge_no", "fatura_no", "fis_no", "evrak_no", "no"))
                        col_tur = _sutun_sec(cols, ("belge_turu", "fatura_turu", "tur"))
                        col_cari = _sutun_sec(
                            cols,
                            ("cari_adi", "musteri_adi", "tedarikci_adi", "firma_adi", "unvan", "cari", "aciklama"),
                        )
                        col_adres = _sutun_sec(cols, ("adres", "cari_adres"))
                        col_vergi = _sutun_sec(cols, ("vergi_no", "vkn", "tckn", "vergi_dairesi"))
                        col_tel = _sutun_sec(cols, ("telefon", "tel", "gsm"))
                        col_iskonto = _sutun_sec(cols, ("iskonto", "indirim", "toplam_iskonto"))
                        col_kdv = _sutun_sec(cols, ("kdv_tutari", "toplam_kdv"))
                        col_kdv_or = _sutun_sec(cols, ("kdv_orani", "kdv"))
                        col_saat = _sutun_sec(cols, ("olusturma_zamani", "created_at", "saat"))
                        sorgu = f"SELECT * FROM public.{q_t}"
                        params: list[Any] = []
                        if col_tarih:
                            q_tarih = _quote_ident(col_tarih)
                            sorgu += f" WHERE SUBSTRING({q_tarih}::text, 1, 10) <= %s"
                            params = [yil_sonu_str]
                        cur.execute(sorgu, params)
                        rows = [dict(r) for r in cur.fetchall()]
                        if rows:
                            belge_okundu = True
                            for idx, row in enumerate(rows):
                                raw_tarih = row.get(col_tarih) if col_tarih else None
                                t_obj = _tarih_coz(raw_tarih) if col_tarih else date(secili_yil, 1, 1)
                                if not t_obj or t_obj.year > secili_yil:
                                    continue
                                saat_kaynak = row.get(col_saat) if col_saat else raw_tarih
                                saat_str = _saat_coz(saat_kaynak)
                                bid_str = str(row.get(col_id)) if (col_id and row.get(col_id) is not None) else ""
                                kalemler = (
                                    giris_kalem_by_belge.get(bid_str, [])
                                    if yon == "alis"
                                    else cikis_kalem_by_belge.get(bid_str, [])
                                )
                                tutar_val = abs(_to_decimal(row.get(col_tutar))) if col_tutar else Decimal("0")
                                ilk_kalem_ad = ""
                                if kalemler:
                                    k_ad = _sutun_sec(list(kalemler[0].keys()), ("stok_adi", "urun_adi", "ad"))
                                    if k_ad:
                                        ilk_kalem_ad = str(kalemler[0].get(k_ad) or "").strip()
                                miktar_toplam, birim_ozet, fatura_kalemleri = _kalem_ozetleri_olustur(
                                    kalemler,
                                    stok_bilgi_map,
                                    varsayilan_ad=ilk_kalem_ad or ("Alış Kalemi" if yon == "alis" else "Satış Kalemi"),
                                    varsayilan_tutar=tutar_val,
                                )
                                if kalemler and tutar_val == 0:
                                    tutar_val = sum((_to_decimal(fk.get("tutar")) for fk in fatura_kalemleri), Decimal("0"))
                                belge_no = str(row.get(col_no) or (f"#{bid_str}" if bid_str else f"#{idx + 1}")).strip()
                                belge_turu = str(row.get(col_tur) or "").strip() if col_tur else ""
                                cari_adi = str(row.get(col_cari) or "").strip()
                                kart_baslik = ilk_kalem_ad or cari_adi or ("Tedarikçi" if yon == "alis" else "Müşteri")
                                iskonto_val = abs(_to_decimal(row.get(col_iskonto))) if col_iskonto else Decimal("0")
                                kdv_or_val = abs(_to_decimal(row.get(col_kdv_or))) if col_kdv_or else Decimal("0")
                                kdv_val = abs(_to_decimal(row.get(col_kdv))) if col_kdv else sum(
                                    (_to_decimal(fk.get("kdv_tutar")) for fk in fatura_kalemleri), Decimal("0")
                                )
                                if kdv_or_val > 0:
                                    for fk in fatura_kalemleri:
                                        if _to_decimal(fk.get("kdv_oran")) == 0:
                                            fk["kdv_oran"] = kdv_or_val
                                            fk["kdv_tutar"] = _to_decimal(fk.get("tutar")) * kdv_or_val / Decimal("100")
                                meta = {
                                    "id": f"{yon}:{t_obj.year}:{t_obj.month}:{belge_no}:{idx}",
                                    "yon": yon,
                                    "belge_turu": belge_turu,
                                    "tarih": t_obj.strftime("%d.%m.%Y"),
                                    "saat": saat_str,
                                    "belge_no": belge_no,
                                    "cari": kart_baslik,
                                    "cari_unvan": cari_adi or ("Tedarikçi" if yon == "alis" else "Müşteri"),
                                    "cari_adres": str(row.get(col_adres) or "-").strip() if col_adres else "-",
                                    "cari_vergi": str(row.get(col_vergi) or "-").strip() if col_vergi else "-",
                                    "cari_tel": str(row.get(col_tel) or "-").strip() if col_tel else "-",
                                    "miktar_metin": ", ".join(birim_ozet[:2]) if birim_ozet else (f"{_tr_sayi(miktar_toplam)} br" if miktar_toplam > 0 else f"{len(kalemler)} kalem" if kalemler else "Belge"),
                                    "tutar": tutar_val,
                                    "iskonto": iskonto_val,
                                    "kdv_oran": kdv_or_val,
                                    "kdv_tutar": kdv_val,
                                    "kalemler": fatura_kalemleri,
                                }
                                olaylar.append((t_obj, idx, yon, tutar_val, miktar_toplam, "", kalemler, meta))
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
                        q_ht = _quote_ident(hareket_tablo)
                        cols = _tablo_kolonlari(conn, hareket_tablo)
                        col_tarih = _sutun_sec(cols, ("tarih", "fatura_tarihi", "islem_tarihi", "date"))
                        col_tur = _sutun_sec(cols, ("islem_turu", "tur", "tip", "fatura_turu", "yon"))
                        col_tutar = _sutun_sec(
                            cols,
                            ("kdv_haric_tutar", "ara_toplam", "matrah", "tutar", "toplam_tutar", "genel_toplam"),
                        )
                        col_miktar = _sutun_sec(cols, ("miktar", "adet", "m2", "mtul"))
                        col_birim = _sutun_sec(cols, ("birim", "olcu_birimi"))
                        col_maliyet = _sutun_sec(cols, ("maliyet", "maliyet_tutari", "birim_maliyet", "alis_tutari"))
                        col_stok_id = _sutun_sec(cols, ("stok_id",))
                        col_stok_ad = _sutun_sec(cols, ("stok_adi", "urun_adi", "ad"))
                        col_no = _sutun_sec(cols, ("belge_no", "fatura_no", "fis_no", "id"))
                        col_cari = _sutun_sec(cols, ("cari_adi", "musteri_adi", "tedarikci_adi", "aciklama"))
                        if col_tur and col_tutar:
                            sorgu = f"SELECT * FROM public.{q_ht}"
                            params = []
                            if col_tarih:
                                q_tarih = _quote_ident(col_tarih)
                                sorgu += f" WHERE SUBSTRING({q_tarih}::text, 1, 10) <= %s"
                                params = [yil_sonu_str]
                            cur.execute(sorgu, params)
                            for idx, row in enumerate(cur.fetchall()):
                                d = dict(row)
                                raw_tarih = d.get(col_tarih) if col_tarih else None
                                t_obj = _tarih_coz(raw_tarih) if col_tarih else date(secili_yil, 1, 1)
                                if not t_obj or t_obj.year > secili_yil:
                                    continue
                                saat_str = _saat_coz(raw_tarih)
                                tur_val = str(d.get(col_tur) or "").lower()
                                tutar_val = abs(_to_decimal(d.get(col_tutar)))
                                miktar_val = abs(_to_decimal(d.get(col_miktar))) if col_miktar else Decimal("0")
                                maliyet_val = abs(_to_decimal(d.get(col_maliyet))) if col_maliyet else Decimal("0")
                                sid_val = d.get(col_stok_id) if col_stok_id else None
                                sad_val = str((d.get(col_stok_ad) if col_stok_ad else None) or "").strip()
                                s_key = _stok_anahtari(sid_val, sad_val)
                                stok_meta = stok_bilgi_map.get(s_key) or (
                                    stok_bilgi_map.get(f"ad:{sad_val.lower()}") if sad_val else {}
                                ) or {}
                                birim_str = str((d.get(col_birim) if col_birim else None) or stok_meta.get("birim") or "Kg").strip()
                                cari_adi = str((d.get(col_cari) if col_cari else None) or "").strip()
                                belge_no = str((d.get(col_no) if col_no else None) or f"#{idx + 1}").strip()
                                birim_fiyat = (tutar_val / miktar_val) if miktar_val > 0 else tutar_val
                                kalem_satiri = [
                                    {
                                        "ad": sad_val or cari_adi or "Kalem",
                                        "miktar": miktar_val if miktar_val > 0 else Decimal("1"),
                                        "birim": birim_str,
                                        "birim_fiyat": birim_fiyat,
                                        "kdv_oran": Decimal("0"),
                                        "kdv_tutar": Decimal("0"),
                                        "tutar": tutar_val,
                                    }
                                ]
                                if any(k in tur_val for k in ("alış", "alis", "giriş", "giris")):
                                    meta = {
                                        "id": f"alis:{t_obj.year}:{t_obj.month}:{belge_no}:{idx}",
                                        "yon": "alis",
                                        "belge_turu": "FATURASIZ ALIŞ",
                                        "tarih": t_obj.strftime("%d.%m.%Y"),
                                        "saat": saat_str,
                                        "belge_no": belge_no,
                                        "cari": sad_val or cari_adi or "Tedarikçi",
                                        "cari_unvan": cari_adi or "Tedarikçi",
                                        "cari_adres": "-",
                                        "cari_vergi": "-",
                                        "cari_tel": "-",
                                        "miktar_metin": f"{_tr_sayi(miktar_val)} {birim_str}" if miktar_val > 0 else "Hareket",
                                        "tutar": tutar_val,
                                        "iskonto": Decimal("0"),
                                        "kdv_oran": Decimal("0"),
                                        "kdv_tutar": Decimal("0"),
                                        "kalemler": kalem_satiri,
                                    }
                                    olaylar.append((t_obj, idx, "alis", tutar_val, miktar_val, s_key, [], meta))
                                elif any(k in tur_val for k in ("satış", "satis", "çıkış", "cikis")):
                                    meta = {
                                        "id": f"satis:{t_obj.year}:{t_obj.month}:{belge_no}:{idx}",
                                        "yon": "satis",
                                        "belge_turu": "FATURASIZ SATIŞ",
                                        "tarih": t_obj.strftime("%d.%m.%Y"),
                                        "saat": saat_str,
                                        "belge_no": belge_no,
                                        "cari": sad_val or cari_adi or "Müşteri",
                                        "cari_unvan": cari_adi or "Müşteri",
                                        "cari_adres": "-",
                                        "cari_vergi": "-",
                                        "cari_tel": "-",
                                        "miktar_metin": f"{_tr_sayi(miktar_val)} {birim_str}" if miktar_val > 0 else "Hareket",
                                        "tutar": tutar_val,
                                        "iskonto": Decimal("0"),
                                        "kdv_oran": Decimal("0"),
                                        "kdv_tutar": Decimal("0"),
                                        "kalemler": kalem_satiri,
                                    }
                                    olaylar.append((t_obj, idx, "satis", tutar_val, miktar_val, s_key, [], meta))
                                if maliyet_val > 0 and t_obj.year == secili_yil:
                                    if col_maliyet and "birim" in col_maliyet.lower() and miktar_val > 0:
                                        aylik[t_obj.month - 1]["smm"] += maliyet_val * miktar_val
                                    else:
                                        aylik[t_obj.month - 1]["smm"] += maliyet_val
                yon_oncelik = {"alis": 0, "satis": 1}
                olaylar.sort(key=lambda x: (x[0], yon_oncelik.get(x[2], 9), x[1]))
                for t_obj, _, yon, tutar_val, miktar_val, s_key, kalemler, meta in olaylar:
                    in_year = t_obj.year == secili_yil
                    ay_idx = t_obj.month - 1
                    ay_no = t_obj.month
                    if yon == "alis":
                        if in_year:
                            aylik[ay_idx]["alis"] += tutar_val
                            aylik_hareketler[ay_no]["alis"].append(meta)
                        if kalemler:
                            for kr in kalemler:
                                k_cols = list(kr.keys())
                                k_mik = _sutun_sec(k_cols, ("miktar", "adet", "m2", "mtul"))
                                k_tutar = _sutun_sec(k_cols, ("tutar", "toplam_tutar", "satir_tutari"))
                                k_fiyat = _sutun_sec(k_cols, ("birim_fiyat", "alis_fiyati", "birim_maliyet", "fiyat"))
                                k_sid = _sutun_sec(k_cols, ("stok_id",))
                                k_sad = _sutun_sec(k_cols, ("stok_adi", "urun_adi", "ad"))
                                qty = abs(_to_decimal(kr.get(k_mik))) if k_mik else Decimal("0")
                                if qty <= 0:
                                    continue
                                if k_tutar and abs(_to_decimal(kr.get(k_tutar))) > 0:
                                    unit_cost = abs(_to_decimal(kr.get(k_tutar))) / qty
                                elif k_fiyat and abs(_to_decimal(kr.get(k_fiyat))) > 0:
                                    unit_cost = abs(_to_decimal(kr.get(k_fiyat)))
                                else:
                                    unit_cost = Decimal("0")
                                key = _stok_anahtari(
                                    kr.get(k_sid) if k_sid else None,
                                    kr.get(k_sad) if k_sad else None,
                                )
                                fifo_katmanlar[key].append([qty, unit_cost])
                        elif miktar_val > 0:
                            unit_cost = (tutar_val / miktar_val) if tutar_val > 0 else Decimal("0")
                            fifo_katmanlar[s_key].append([miktar_val, unit_cost])
                    else:
                        if in_year:
                            aylik[ay_idx]["satis"] += tutar_val
                            aylik_hareketler[ay_no]["satis"].append(meta)
                        if kalemler:
                            for kr in kalemler:
                                k_cols = list(kr.keys())
                                k_mik = _sutun_sec(k_cols, ("miktar", "adet", "m2", "mtul"))
                                k_sid = _sutun_sec(k_cols, ("stok_id",))
                                k_sad = _sutun_sec(k_cols, ("stok_adi", "urun_adi", "ad"))
                                k_mal = _sutun_sec(k_cols, ("alis_fiyati", "birim_maliyet", "maliyet"))
                                qty = abs(_to_decimal(kr.get(k_mik))) if k_mik else Decimal("0")
                                if qty <= 0:
                                    continue
                                key = _stok_anahtari(
                                    kr.get(k_sid) if k_sid else None,
                                    kr.get(k_sad) if k_sad else None,
                                )
                                kalan = qty
                                satir_smm = Decimal("0")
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
                                    fallback_cost = stok_maliyet_map.get(key)
                                    if fallback_cost is None and k_sad and kr.get(k_sad):
                                        fallback_cost = stok_maliyet_map.get(f"ad:{str(kr.get(k_sad)).strip().lower()}")
                                    if fallback_cost is None and k_mal:
                                        fallback_cost = abs(_to_decimal(kr.get(k_mal)))
                                    satir_smm += kalan * (fallback_cost or Decimal("0"))
                                if in_year:
                                    aylik[ay_idx]["smm"] += satir_smm
                        elif miktar_val > 0:
                            kalan = miktar_val
                            satir_smm = Decimal("0")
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
                            if in_year:
                                aylik[ay_idx]["smm"] += satir_smm
                if ortak_satis_smm is not None and not belge_okundu:
                    for ay_no, (o_satis, o_smm) in ortak_satis_smm.items():
                        if o_satis > 0 or o_smm > 0:
                            aylik[ay_no - 1]["satis"] = o_satis
                            aylik[ay_no - 1]["smm"] = o_smm
                gider_tablo = None
                for aday in ("giderler", "isletme_giderleri", "gider_kayitlari", "masraflar"):
                    if aday in tablo_map:
                        gider_tablo = tablo_map[aday]
                        break
                if gider_tablo:
                    q_gt = _quote_ident(gider_tablo)
                    cols = _tablo_kolonlari(conn, gider_tablo)
                    col_tarih = _sutun_sec(cols, ("tarih", "gider_tarihi", "islem_tarihi", "date"))
                    col_tutar = _sutun_sec(cols, ("tutar", "miktar", "toplam", "gider_tutari"))
                    if col_tutar:
                        yil_bas = f"{secili_yil:04d}-01-01"
                        sorgu = f"SELECT * FROM public.{q_gt}"
                        params = []
                        if col_tarih:
                            q_tarih = _quote_ident(col_tarih)
                            sorgu += f" WHERE SUBSTRING({q_tarih}::text, 1, 10) BETWEEN %s AND %s"
                            params = [yil_bas, yil_sonu_str]
                        cur.execute(sorgu, params)
                        for row in cur.fetchall():
                            d = dict(row)
                            t_obj = _tarih_coz(d.get(col_tarih)) if col_tarih else None
                            if col_tarih and (not t_obj or t_obj.year != secili_yil):
                                continue
                            ay_idx = (t_obj.month - 1) if t_obj else 0
                            aylik[ay_idx]["gider"] += abs(_to_decimal(d.get(col_tutar)))
            finally:
                cur.close()
    except Exception:
        db_durum = False
    for h in aylik:
        h["brut_kar"] = h["satis"] - h["smm"]
        h["net_kar"] = h["brut_kar"] - h["gider"]
        h["alis"] = float(h["alis"])
        h["satis"] = float(h["satis"])
        h["smm"] = float(h["smm"])
        h["brut_kar"] = float(h["brut_kar"])
        h["gider"] = float(h["gider"])
        h["net_kar"] = float(h["net_kar"])
    return aylik, db_durum, aylik_hareketler


def _fatura_kapat():
    st.session_state.pop("ysr_secili_fatura", None)


def _ay_detay_kapat():
    st.session_state.pop("ysr_aktif_ay", None)


def _fatura_ekrani_goster(fatura: dict[str, Any], secili_yil: int, ay_no: int) -> None:
    yon = str(fatura.get("yon") or "alis")
    baslik_kutusu = "TEDARİKÇİ / SATICI" if yon == "alis" else "MÜŞTERİ / ALICI"
    varsayilan_tur = "FATURASIZ ALIŞ" if yon == "alis" else "FATURASIZ SATIŞ"
    fis_basligi = html.escape(str(fatura.get("belge_turu") or varsayilan_tur).upper())
    cari_unvan = html.escape(str(fatura.get("cari_unvan") or fatura.get("cari") or "-"))
    cari_adres = html.escape(str(fatura.get("cari_adres") or "-"))
    cari_vergi = html.escape(str(fatura.get("cari_vergi") or "-"))
    cari_tel = html.escape(str(fatura.get("cari_tel") or "-"))
    fatura_no = html.escape(str(fatura.get("belge_no") or "-"))
    tarih = html.escape(str(fatura.get("tarih") or "-"))
    saat = html.escape(str(fatura.get("saat") or "00:00"))
    kalemler = fatura.get("kalemler") or []
    satirlar_html = []
    mal_hizmet_top = Decimal("0")
    kdv_top = Decimal("0")
    for k in kalemler:
        ad = html.escape(str(k.get("ad") or "Kalem"))
        mik = _to_decimal(k.get("miktar"))
        birim = html.escape(str(k.get("birim") or "Kg"))
        fiyat = _to_decimal(k.get("birim_fiyat"))
        kdv_or = _to_decimal(k.get("kdv_oran"))
        kdv_tu = _to_decimal(k.get("kdv_tutar"))
        tutar = _to_decimal(k.get("tutar"))
        if tutar == 0 and mik > 0 and fiyat > 0:
            tutar = mik * fiyat
        mal_hizmet_top += tutar
        kdv_top += kdv_tu
        satirlar_html.append(
            f"<tr>"
            f"<td>{ad}</td>"
            f"<td style='text-align:center;'>{_tr_sayi(mik)}</td>"
            f"<td style='text-align:center;'>{birim}</td>"
            f"<td style='text-align:right;'>{_tr_sayi(fiyat)}</td>"
            f"<td style='text-align:center;'>%{_tr_sayi(kdv_or)}</td>"
            f"<td style='text-align:right;'>{_tr_sayi(kdv_tu)}</td>"
            f"<td style='text-align:right;'>{_tr_sayi(tutar)}</td>"
            f"</tr>"
        )
    if not satirlar_html:
        tutar = _to_decimal(fatura.get("tutar"))
        mal_hizmet_top = tutar
        satirlar_html.append(
            f"<tr>"
            f"<td>{html.escape(str(fatura.get('cari') or 'Kalem'))}</td>"
            f"<td style='text-align:center;'>1,00</td>"
            f"<td style='text-align:center;'>Adet</td>"
            f"<td style='text-align:right;'>{_tr_sayi(tutar)}</td>"
            f"<td style='text-align:center;'>%0,00</td>"
            f"<td style='text-align:right;'>0,00</td>"
            f"<td style='text-align:right;'>{_tr_sayi(tutar)}</td>"
            f"</tr>"
        )
    iskonto = _to_decimal(fatura.get("iskonto"))
    if fatura.get("kdv_tutar") is not None and _to_decimal(fatura.get("kdv_tutar")) > 0:
        kdv_top = _to_decimal(fatura.get("kdv_tutar"))
    vergiler_dahil = max(Decimal("0"), mal_hizmet_top - iskonto + kdv_top)
    kdv_oran_etiket = _tr_sayi(fatura.get("kdv_oran") if fatura.get("kdv_oran") else (kalemler[0].get("kdv_oran") if kalemler else 0))
    yaziyla_tutar = html.escape(_tutar_yaziyla_tr(vergiler_dahil))
    st.markdown(
        """
        <style>
        @keyframes ysrSlideInRight {
            from { transform: translateX(100%); opacity: 0.4; }
            to { transform: translateX(0); opacity: 1; }
        }
        header, footer, nav, [data-testid="stHeader"] { display: none !important; }
        .ysr-fatura-overlay { position: fixed !important; inset: 0 !important; left: 0 !important; width: 100vw !important; max-width: 100vw !important; z-index: 99990 !important; background: #f4f6f8 !important; overflow-y: auto !important; padding: 10px 8px 130px 8px !important; animation: ysrSlideInRight 0.28s ease-out; }
        .ysr-fatura-kagit { max-width: 960px !important; width: 100% !important; margin: 48px auto 30px auto !important; background: #ffffff; border-radius: 12px; padding: 16px 14px !important; box-shadow: 0 6px 24px rgba(15, 23, 42, 0.12); color: #0f172a; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
        .ysr-ft-alici-kutu { border: 1.5px solid #334155; border-radius: 10px; overflow: hidden; margin-bottom: 14px; }
        .ysr-ft-alici-baslik { background: #f1f5f9; padding: 6px 10px; font-weight: 700; font-size: 12px; border-bottom: 1px solid #cbd5e1; color: #0f172a; }
        .ysr-ft-alici-govde { padding: 8px 10px; font-size: 11.5px; line-height: 1.45; }
        .ysr-ft-orta { display: flex !important; flex-direction: row !important; justify-content: space-between !important; align-items: center !important; gap: 8px !important; margin-bottom: 14px !important; flex-wrap: nowrap !important; }
        .ysr-ft-tur { font-size: 16px !important; font-weight: 800; color: #0f3a47; letter-spacing: 0.2px; border-bottom: 3px solid #0f766e; padding-bottom: 3px; white-space: nowrap !important; }
        .ysr-ft-bilgi-kutu { border: 1.5px solid #334155; border-left: 4px solid #0f766e; border-radius: 8px; padding: 6px 8px; font-size: 10.5px; line-height: 1.45; background: #ffffff; min-width: 0 !important; flex-shrink: 1 !important; }
        .ysr-ft-bilgi-satir { display: flex !important; justify-content: space-between !important; gap: 8px !important; white-space: nowrap !important; }
        .ysr-ft-bilgi-etiket { font-weight: 700; color: #1e293b; }
        .ysr-ft-bilgi-deger { text-align: right; color: #0f172a; }
        .ysr-ft-tablo-wrap { width: 100%; overflow-x: auto; margin-bottom: 14px; }
        .ysr-ft-tablo { width: 100% !important; border-collapse: collapse; font-size: 9.5px !important; table-layout: auto !important; }
        .ysr-ft-tablo th { background: #0f4c5c; color: #ffffff; padding: 6px 3px !important; border: 1px solid #0f4c5c; font-weight: 700; text-align: center; line-height: 1.2; }
        .ysr-ft-tablo td { padding: 6px 3px !important; border: 1px solid #cbd5e1; color: #0f172a; white-space: nowrap; }
        .ysr-ft-ozet-kutu { width: 58% !important; max-width: 310px !important; margin-left: auto; border: 1.2px solid #334155; border-radius: 8px; overflow: hidden; margin-bottom: 10px; }
        .ysr-ft-ozet-tablo { width: 100%; border-collapse: collapse; font-size: 9.8px; }
        .ysr-ft-ozet-tablo td { padding: 4px 6px; border-bottom: 1px solid #cbd5e1; }
        .ysr-ft-ozet-tablo td:first-child { text-align: right; color: #1e293b; font-weight: 500; }
        .ysr-ft-ozet-tablo td:last-child { text-align: right; font-weight: 700; white-space: nowrap; }
        .ysr-ft-ozet-tablo tr:last-child td { border-bottom: none; font-size: 11px; font-weight: 800; color: #0f766e; background: #f0fdfa; }
        .ysr-ft-alt-bilgi { display: flex !important; justify-content: space-between !important; align-items: flex-end !important; gap: 8px !important; margin: 10px 0 14px 0 !important; font-size: 11px !important; }
        .ysr-ft-aksiyonlar { display: grid !important; grid-template-columns: repeat(3, minmax(0, 1fr)) !important; gap: 6px !important; margin-top: 10px !important; padding-bottom: 8px !important; }
        .ysr-ft-btn { border: 1.5px solid #0f4c5c; border-radius: 8px; padding: 9px 4px !important; text-align: center; font-size: 11.5px !important; font-weight: 700; cursor: pointer; background: #ffffff; color: #0f172a; white-space: nowrap !important; }
        .ysr-ft-btn-koyu { background: #0f4c5c; color: #ffffff; }
        div[class*="st-key-ysr_fatura_geri"] { position: fixed !important; top: 10px !important; right: 10px !important; left: auto !important; width: auto !important; z-index: 2147483647 !important; }
        div[class*="st-key-ysr_fatura_geri"] button { min-width: 96px !important; height: 34px !important; min-height: 34px !important; background: #ffffff !important; color: #0f172a !important; border: 1px solid #cbd5e1 !important; border-radius: 8px !important; padding: 0 12px !important; font-size: 12px !important; font-weight: 700 !important; box-shadow: 0 4px 12px rgba(15, 23, 42, 0.14) !important; }
        @media screen and (min-width: 640px) {
            .ysr-ft-tur { font-size: 21px !important; }
            .ysr-ft-bilgi-kutu { font-size: 12px !important; padding: 8px 12px !important; }
            .ysr-ft-tablo { font-size: 11.5px !important; }
            .ysr-ft-tablo th, .ysr-ft-tablo td { padding: 8px 6px !important; }
            .ysr-ft-ozet-kutu { width: 340px !important; max-width: 340px !important; }
            .ysr-ft-ozet-tablo { font-size: 11px; }
            .ysr-ft-ozet-tablo td { padding: 5px 9px; }
            .ysr-ft-ozet-tablo tr:last-child td { font-size: 13px; }
            .ysr-ft-btn { font-size: 13px !important; padding: 11px 10px !important; }
        }
        @media print {
            div[class*="st-key-ysr_fatura_geri"], .ysr-ft-aksiyonlar { display: none !important; }
            .ysr-fatura-overlay { position: static !important; background: #ffffff !important; padding: 0 !important; }
            .ysr-fatura-kagit { box-shadow: none !important; margin: 0 !important; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    with st.container():
        st.button("‹ Geri Dön", key=f"ysr_fatura_geri_{secili_yil}_{ay_no}", on_click=_fatura_kapat)
    html_icerik = (
        f'<div class="ysr-fatura-overlay"><div class="ysr-fatura-kagit">'
        f'<div class="ysr-ft-alici-kutu"><div class="ysr-ft-alici-baslik">{baslik_kutusu}</div>'
        f'<div class="ysr-ft-alici-govde"><b>{cari_unvan}</b><br/>'
        f'Adres: {cari_adres}<br/>Vergi Dairesi / TCKN-VKN: {cari_vergi}<br/>Tel: {cari_tel}</div></div>'
        f'<div class="ysr-ft-orta"><div class="ysr-ft-tur">{fis_basligi}</div>'
        f'<div class="ysr-ft-bilgi-kutu">'
        f'<div class="ysr-ft-bilgi-satir"><span class="ysr-ft-bilgi-etiket">Fatura No:</span><span class="ysr-ft-bilgi-deger">{fatura_no}</span></div>'
        f'<div class="ysr-ft-bilgi-satir"><span class="ysr-ft-bilgi-etiket">Düzenleme Tarihi:</span><span class="ysr-ft-bilgi-deger">{tarih}</span></div>'
        f'<div class="ysr-ft-bilgi-satir"><span class="ysr-ft-bilgi-etiket">Düzenleme Saati:</span><span class="ysr-ft-bilgi-deger">{saat}</span></div>'
        f'</div></div>'
        f'<div class="ysr-ft-tablo-wrap"><table class="ysr-ft-tablo"><thead><tr>'
        f'<th>Mal / Hizmet</th><th>Miktar</th><th>Birim</th><th>Fiyat</th>'
        f'<th>KDV Oranı</th><th>KDV Tutarı</th><th>Mal Hizmet Tutarı</th>'
        f'</tr></thead><tbody>{"".join(satirlar_html)}</tbody></table></div>'
        f'<div class="ysr-ft-ozet-kutu"><table class="ysr-ft-ozet-tablo">'
        f'<tr><td>Mal Hizmet Toplam Tutarı</td><td>{_tr_sayi(mal_hizmet_top)} TL</td></tr>'
        f'<tr><td>Toplam İskonto</td><td>{_tr_sayi(iskonto)} TL</td></tr>'
        f'<tr><td>Hesaplanan KDV (%{kdv_oran_etiket})</td><td>{_tr_sayi(kdv_top)} TL</td></tr>'
        f'<tr><td>Vergiler Dahil Toplam Tutar</td><td>{_tr_sayi(vergiler_dahil)} TL</td></tr>'
        f'<tr><td>Ödenecek Tutar</td><td>{_tr_sayi(vergiler_dahil)} TL</td></tr>'
        f'</table></div>'
        f'<div class="ysr-ft-alt-bilgi"><div><b>Yalnız:</b> {yaziyla_tutar}</div></div>'
        f'<div class="ysr-ft-aksiyonlar">'
        f'<div class="ysr-ft-btn ysr-ft-btn-koyu" onclick="window.parent.print()">🖨️ Yazdır</div>'
        f'<div class="ysr-ft-btn" onclick="window.parent.print()">⬇️ PDF İndir</div>'
        f'<div class="ysr-ft-btn" onclick="navigator.clipboard?.writeText(window.parent.location.href)">🔗 Paylaş</div>'
        f'</div></div></div>'
    )
    st.markdown(html_icerik, unsafe_allow_html=True)


def _ay_detay_ekrani_goster(
    secili_yil: int,
    ay_no: int,
    satir_ozet: dict[str, Any],
    hareketler: dict[str, list[dict[str, Any]]],
) -> None:
    alis_list = hareketler.get("alis", [])
    satis_list = hareketler.get("satis", [])
    alis_top = sum((_to_decimal(x.get("tutar")) for x in alis_list), Decimal("0"))
    satis_top = sum((_to_decimal(x.get("tutar")) for x in satis_list), Decimal("0"))
    ay_ad = AY_ADLARI[ay_no - 1]
    net_val = _to_decimal(satir_ozet.get("net_kar"))
    net_renk = "#0d9488" if net_val > 0 else ("#e11d48" if net_val < 0 else "#0f172a")

    st.markdown(
        """
        <style>
        @keyframes ysrDetaySlideIn {
            from { transform: translateX(100%); opacity: 0.4; }
            to { transform: translateX(0); opacity: 1; }
        }
        header, footer, nav, [data-testid="stHeader"] { display: none !important; }
        [data-testid="stMainBlockContainer"] { position: fixed !important; inset: 0 !important; width: 100vw !important; max-width: 100vw !important; height: 100dvh !important; overflow-y: auto !important; background: #f4f6f8 !important; z-index: 99985 !important; padding: 3.6rem 1rem 3rem 1rem !important; animation: ysrDetaySlideIn 0.26s ease-out; }
        [data-testid="stMainBlockContainer"] > div[data-testid="stVerticalBlock"] { max-width: 960px !important; margin: 0 auto !important; }
        [data-testid="stMainBlockContainer"] > div[data-testid="stVerticalBlock"] > div:first-child,
        [data-testid="stMainBlockContainer"] > div[data-testid="stVerticalBlock"] > div:last-child:has(button) { display: none !important; }
        div[class*="st-key-ysr_geri_"] { position: fixed !important; top: 12px !important; right: 12px !important; left: auto !important; width: auto !important; z-index: 2147483647 !important; }
        div[class*="st-key-ysr_geri_"] button { min-width: 96px !important; height: 34px !important; min-height: 34px !important; background: #ffffff !important; color: #0f172a !important; border: 1px solid #cbd5e1 !important; border-radius: 8px !important; padding: 0 12px !important; font-size: 12px !important; font-weight: 700 !important; box-shadow: 0 4px 12px rgba(15, 23, 42, 0.14) !important; }
        .ysr-tam-baslik { font-size: 1.15rem; font-weight: 800; color: #0f172a; margin-bottom: 2px; }
        .ysr-tam-alt { font-size: 0.78rem; color: #64748b; margin-bottom: 12px; }
        div[class*="st-key-ysr_fatura_"] { display: flex !important; justify-content: flex-end !important; width: 100% !important; }
        div[class*="st-key-ysr_fatura_"] > div,
        div[class*="st-key-ysr_fatura_"] button,
        div[class*="st-key-ysr_fatura_"] button:hover,
        div[class*="st-key-ysr_fatura_"] button:focus,
        div[class*="st-key-ysr_fatura_"] button:active { background: transparent !important; background-color: transparent !important; border: none !important; box-shadow: none !important; padding: 0 !important; margin: 0 !important; min-height: 22px !important; height: 22px !important; width: 100% !important; display: flex !important; justify-content: flex-end !important; align-items: center !important; text-align: right !important; white-space: nowrap !important; }
        div[class*="st-key-ysr_fatura_"] button > div { width: 100% !important; display: flex !important; justify-content: flex-end !important; }
        div[class*="st-key-ysr_fatura_alis_"] button p { color: #2563eb !important; font-weight: 800 !important; font-size: 0.88rem !important; margin: 0 !important; text-align: right !important; }
        div[class*="st-key-ysr_fatura_satis_"] button p { color: #0d9488 !important; font-weight: 800 !important; font-size: 0.88rem !important; margin: 0 !important; text-align: right !important; }
        .ysr-tam-ozet { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-bottom: 16px; }
        .ysr-tam-kutu { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 10px 10px; }
        .ysr-tam-etiket { font-size: 0.72rem; font-weight: 700; color: #64748b; }
        .ysr-tam-deger { font-size: 0.95rem; font-weight: 800; margin-top: 3px; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.button("‹ Geri Dön", key=f"ysr_geri_{secili_yil}_{ay_no}", on_click=_ay_detay_kapat)
    st.components.v1.html(
        """
        <script>
        (function() {
            const doc = window.parent.document;
            function gizle() {
                doc.querySelectorAll('div[data-testid="stVerticalBlockBorderWrapper"], div[data-testid="stMarkdownContainer"]').forEach(el => {
                    const txt = el.textContent || "";
                    if (txt.includes("Hoş Geldin") && txt.includes("STOK TAKİP PROGRAMI")) {
                        const kart = el.closest('div[data-testid="stVerticalBlockBorderWrapper"]') || el.closest('div[data-testid="stElementContainer"]') || el;
                        kart.style.setProperty("display", "none", "important");
                    }
                });
                doc.querySelectorAll('div[data-testid="stHorizontalBlock"]').forEach(el => {
                    const txt = el.textContent || "";
                    if (txt.includes("Ana Menü") && txt.includes("Stok Satış")) {
                        const navKutu = el.closest('div[data-testid="stVerticalBlockBorderWrapper"]') || el;
                        navKutu.style.setProperty("display", "none", "important");
                    }
                });
            }
            gizle();
            setTimeout(gizle, 50);
            setTimeout(gizle, 200);
        })();
        </script>
        """,
        height=0,
        width=0,
    )

    st.markdown(
        f"""
        <div class="ysr-tam-baslik">{html.escape(ay_ad)} {secili_yil} — Hareket Dökümü</div>
        <div class="ysr-tam-alt">Durum: <b>{html.escape(str(satir_ozet.get('durum') or ''))}</b></div>
        <div class="ysr-tam-ozet">
          <div class="ysr-tam-kutu"><div class="ysr-tam-etiket">Alış ({len(alis_list)})</div><div class="ysr-tam-deger" style="color:#2563eb;">{_tr_sayi(alis_top)} ₺</div></div>
          <div class="ysr-tam-kutu"><div class="ysr-tam-etiket">Satış ({len(satis_list)})</div><div class="ysr-tam-deger" style="color:#0d9488;">{_tr_sayi(satis_top)} ₺</div></div>
          <div class="ysr-tam-kutu"><div class="ysr-tam-etiket">Net Kâr/Zarar</div><div class="ysr-tam-deger" style="color:{net_renk};">{_tr_sayi(net_val)} ₺</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    def _liste_bolumu_render(baslik: str, kayitlar: list[dict[str, Any]], yon: str) -> None:
        vurgu = "#2563eb" if yon == "alis" else "#0d9488"
        top_tutar = sum((_to_decimal(x.get("tutar")) for x in kayitlar), Decimal("0"))
        st.markdown(
            f'<div class="ysr-ekran-baslik" style="border-left:4px solid {vurgu};padding-left:8px;">'
            f'<span>{baslik} ({len(kayitlar)})</span><span>{_tr_sayi(top_tutar)} ₺</span></div>',
            unsafe_allow_html=True,
        )
        if not kayitlar:
            st.markdown(
                f'<div class="ysr-ekran-bos">{html.escape(ay_ad)} {secili_yil} için kayıt yok.</div>',
                unsafe_allow_html=True,
            )
            return
        for idx, k in enumerate(kayitlar):
            cari = html.escape(str(k.get("cari") or "-"))
            tutar = f"{_tr_sayi(k.get('tutar'))} ₺"
            belge_no = html.escape(str(k.get("belge_no") or "-"))
            miktar_metin = html.escape(str(k.get("miktar_metin") or "-"))
            tarih = html.escape(str(k.get("tarih") or "-"))
            with st.container(border=True):
                c_sol, c_sag = st.columns([2.4, 1.4], vertical_alignment="center")
                with c_sol:
                    st.markdown(
                        f'<div class="ysr-ekran-cari">{cari}</div>'
                        f'<div class="ysr-ekran-alt" style="justify-content:flex-start;"><span>{belge_no} • {miktar_metin}</span></div>',
                        unsafe_allow_html=True,
                    )
                with c_sag:
                    if st.button(
                        f"{tutar} ›",
                        key=f"ysr_fatura_{yon}_{secili_yil}_{ay_no}_{idx}",
                        use_container_width=True,
                    ):
                        st.session_state["ysr_secili_fatura"] = k
                        st.rerun()
                    st.markdown(
                        f'<div style="text-align:right;font-size:0.72rem;color:#64748b;margin-top:2px;">{tarih}</div>',
                        unsafe_allow_html=True,
                    )

    _liste_bolumu_render("Alışlar", alis_list, "alis")
    st.markdown('<div style="height:8px;"></div>', unsafe_allow_html=True)
    _liste_bolumu_render("Satışlar", satis_list, "satis")


def _stil_ekle() -> None:
    st.markdown(
        """
        <style>
        *, *::before, *::after { box-sizing: border-box !important; }
        html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; }
        .ysr-hero { background: linear-gradient(135deg, #236477 0%, #154350 100%); color: #ffffff; border-radius: 16px; padding: 1rem 1.15rem; margin-bottom: 0.75rem; box-shadow: 0 6px 16px rgba(21, 67, 80, 0.22); }
        .ysr-hero-ust { display: flex; justify-content: space-between; align-items: center; font-size: 0.78rem; color: #cbd5e1; font-weight: 600; }
        .ysr-rozet { background: rgba(255, 255, 255, 0.18); color: #ffffff; padding: 0.2rem 0.6rem; border-radius: 999px; font-size: 0.72rem; font-weight: 800; }
        .ysr-hero-tutar { font-size: 1.55rem; font-weight: 800; margin-top: 0.25rem; letter-spacing: -0.3px; }
        .ysr-hero-alt { font-size: 0.75rem; color: #bae6fd; margin-top: 0.2rem; }
        .ysr-kpi-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.55rem; margin-bottom: 0.85rem; }
        .ysr-kpi-kart { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; padding: 0.65rem 0.75rem; border-left: 4px solid #236477; }
        .ysr-kpi-etiket { font-size: 0.72rem; font-weight: 700; color: #64748b; }
        .ysr-kpi-deger { font-size: 0.96rem; font-weight: 800; color: #0f172a; margin-top: 2px; font-variant-numeric: tabular-nums; }
        .ysr-ay-ad { font-size: 0.92rem; font-weight: 800; color: #0f172a; white-space: nowrap; }
        .ysr-durum { font-size: 0.7rem; font-weight: 700; padding: 0.18rem 0.55rem; border-radius: 999px; display: inline-flex; align-items: center; white-space: nowrap; }
        .ysr-durum-bekle { background: #f1f5f9; color: #475569; }
        .ysr-satir-grid { display: grid !important; grid-template-columns: repeat(3, minmax(0, 1fr)) !important; width: 100% !important; gap: 0.5rem 0.25rem !important; font-size: 0.74rem; margin-top: 4px; }
        .ysr-satir-grid > div:nth-child(3n+1) { text-align: left !important; }
        .ysr-satir-grid > div:nth-child(3n+2) { text-align: center !important; }
        .ysr-satir-grid > div:nth-child(3n) { text-align: right !important; }
        .ysr-hucre-etiket { color: #64748b; font-size: 0.68rem; font-weight: 600; }
        .ysr-hucre-deger { color: #0f172a; font-weight: 700; font-variant-numeric: tabular-nums; }
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-ysr_durum_"]),
        div[data-testid="stHorizontalBlock"]:has(.ysr-durum-bekle),
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-ysr_fatura_"]) { display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; align-items: center !important; justify-content: space-between !important; gap: 6px !important; }
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-ysr_durum_"]) > div[data-testid="stColumn"],
        div[data-testid="stHorizontalBlock"]:has(.ysr-durum-bekle) > div[data-testid="stColumn"],
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-ysr_fatura_"]) > div[data-testid="stColumn"] { width: auto !important; min-width: 0 !important; flex: 1 1 auto !important; }
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-ysr_durum_"]) > div[data-testid="stColumn"]:last-child,
        div[data-testid="stHorizontalBlock"]:has(.ysr-durum-bekle) > div[data-testid="stColumn"]:last-child,
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-ysr_fatura_"]) > div[data-testid="stColumn"]:last-child { flex: 0 0 auto !important; display: flex !important; flex-direction: column !important; align-items: flex-end !important; justify-content: center !important; }
        div[class*="st-key-ysr_durum_"] { display: flex !important; justify-content: flex-end !important; align-items: center !important; width: 100% !important; }
        div[class*="st-key-ysr_durum_"] button,
        div[class*="st-key-ysr_durum_"] button:hover,
        div[class*="st-key-ysr_durum_"] button:focus,
        div[class*="st-key-ysr_durum_"] button:active { background: transparent !important; background-color: transparent !important; border: none !important; box-shadow: none !important; padding: 0 !important; margin: 0 0 0 auto !important; min-height: 22px !important; height: 22px !important; width: auto !important; min-width: 0 !important; white-space: nowrap !important; font-size: 0.78rem !important; font-weight: 800 !important; color: #087b74 !important; -webkit-text-fill-color: #087b74 !important; display: inline-flex !important; align-items: center !important; justify-content: flex-end !important; }
        div[class*="st-key-ysr_durum_"] button p { white-space: nowrap !important; margin: 0 !important; font-size: 0.78rem !important; font-weight: 800 !important; color: #087b74 !important; }
        .ysr-ekran-baslik { display: flex; justify-content: space-between; align-items: center; font-size: 0.88rem; font-weight: 800; color: #0f172a; border-bottom: 1px solid #e2e8f0; padding-bottom: 0.45rem; margin-bottom: 0.65rem; }
        .ysr-ekran-cari { font-size: 0.84rem; font-weight: 800; color: #0f172a; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .ysr-ekran-alt { display: flex; justify-content: space-between; align-items: center; font-size: 0.72rem; color: #64748b; margin-top: 0.25rem; gap: 0.4rem; }
        .ysr-ekran-bos { background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 12px; padding: 0.75rem; font-size: 0.8rem; color: #64748b; margin-bottom: 0.5rem; }
        .ysr-tablo-sarmal { width: 100%; overflow-x: auto; border-radius: 10px; border: 1px solid #236477; }
        table.ysr-tablo { width: 100%; border-collapse: collapse; font-size: 0.76rem; }
        table.ysr-tablo thead th { background: #236477 !important; color: #ffffff !important; padding: 0.5rem 0.55rem; text-align: left; white-space: nowrap; }
        table.ysr-tablo tbody td { padding: 0.45rem 0.55rem; border-bottom: 1px solid #e2e8f0; color: #0f172a !important; white-space: nowrap; }
        table.ysr-tablo tfoot td { background: #e2e8f0 !important; font-weight: 800; padding: 0.5rem 0.55rem; color: #0f172a !important; white-space: nowrap; }
        .sag { text-align: right !important; font-variant-numeric: tabular-nums; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def yil_sonu_raporu_bileseni() -> None:
    _stil_ekle()
    bugun = date.today()
    yillar = list(range(bugun.year + 1, bugun.year - 6, -1))
    varsayilan_idx = yillar.index(bugun.year) if bugun.year in yillar else 0
    aktif_ay = st.session_state.get("ysr_aktif_ay")
    secili_yil_state = (
        int(aktif_ay[0])
        if isinstance(aktif_ay, tuple) and len(aktif_ay) == 2
        else int(st.session_state.get("ysr_yil_sec", bugun.year))
    )
    aylik_veriler, db_durum, aylik_hareketler = _yillik_veri_hesapla(secili_yil_state)

    secili_fatura = st.session_state.get("ysr_secili_fatura")
    if isinstance(secili_fatura, dict) and isinstance(aktif_ay, tuple) and len(aktif_ay) == 2:
        _fatura_ekrani_goster(secili_fatura, int(aktif_ay[0]), int(aktif_ay[1]))
        return

    if isinstance(aktif_ay, tuple) and len(aktif_ay) == 2:
        ay_no = int(aktif_ay[1])
        satir_ozet = next((x for x in aylik_veriler if int(x["ay_no"]) == ay_no), None)
        if satir_ozet and satir_ozet["durum"] in ("Tamamlandı", "Devam Ediyor"):
            _ay_detay_ekrani_goster(
                secili_yil_state,
                ay_no,
                satir_ozet,
                aylik_hareketler.get(ay_no, {"alis": [], "satis": []}),
            )
            return
        st.session_state.pop("ysr_aktif_ay", None)

    components.html(
        """
        <script>
        (function() {
            const doc = window.parent.document;
            function goster() {
                doc.querySelectorAll('div[data-testid="stVerticalBlockBorderWrapper"], div[data-testid="stElementContainer"]').forEach(el => {
                    const txt = el.textContent || "";
                    if ((txt.includes("Hoş Geldin") && txt.includes("STOK TAKİP PROGRAMI")) || (txt.includes("Ana Menü") && txt.includes("Stok Satış"))) {
                        el.style.removeProperty("display");
                    }
                });
            }
            goster();
            setTimeout(goster, 50);
            setTimeout(goster, 200);
        })();
        </script>
        """,
        height=0,
        width=0,
    )
    if not db_durum:
        st.warning("Supabase (PostgreSQL) veritabanına bağlanılamadı; rapor sıfır olarak gösteriliyor.")
    col_yil, col_gorunum = st.columns([1, 1.3], gap="small")
    with col_yil:
        secili_yil = st.selectbox("Rapor Yılı", yillar, index=varsayilan_idx, key="ysr_yil_sec")
    with col_gorunum:
        gorunum = st.selectbox(
            "Görünüm Türü",
            ["Mobil Kartlar", "Özet Tablo"],
            index=0,
            key="ysr_gorunum_sec",
        )
    if int(secili_yil) != secili_yil_state:
        aylik_veriler, db_durum, aylik_hareketler = _yillik_veri_hesapla(int(secili_yil))
    top_alis = sum(x["alis"] for x in aylik_veriler)
    top_satis = sum(x["satis"] for x in aylik_veriler)
    top_smm = sum(x["smm"] for x in aylik_veriler)
    top_brut = sum(x["brut_kar"] for x in aylik_veriler)
    top_gider = sum(x["gider"] for x in aylik_veriler)
    top_net = sum(x["net_kar"] for x in aylik_veriler)
    if top_net > 0:
        durum_metin = "YILLIK NET KÂR"
    elif top_net < 0:
        durum_metin = "YILLIK NET ZARAR"
    else:
        durum_metin = "DENGEDE"
    genel_durum = "Tamamlandı" if secili_yil < bugun.year else "Devam Ediyor"
    hero_html = (
        f'<div class="ysr-hero"><div class="ysr-hero-ust">'
        f'<span>{secili_yil} Yılı Net Kâr / Zarar</span><span class="ysr-rozet">{durum_metin}</span></div>'
        f'<div class="ysr-hero-tutar">{_tr_sayi(top_net)} ₺</div>'
        f'<div class="ysr-hero-alt">Dönem Durumu: {genel_durum} • Brüt Kâr: {_tr_sayi(top_brut)} ₺</div></div>'
        f'<div class="ysr-kpi-grid">'
        f'<div class="ysr-kpi-kart"><div class="ysr-kpi-etiket">Toplam Satış</div><div class="ysr-kpi-deger">{_tr_sayi(top_satis)} ₺</div></div>'
        f'<div class="ysr-kpi-kart"><div class="ysr-kpi-etiket">Toplam Alış</div><div class="ysr-kpi-deger">{_tr_sayi(top_alis)} ₺</div></div>'
        f'<div class="ysr-kpi-kart"><div class="ysr-kpi-etiket">Satılan Mal Maliyeti</div><div class="ysr-kpi-deger">{_tr_sayi(top_smm)} ₺</div></div>'
        f'<div class="ysr-kpi-kart"><div class="ysr-kpi-etiket">İşletme Gideri</div><div class="ysr-kpi-deger">{_tr_sayi(top_gider)} ₺</div></div>'
        f'</div>'
    )
    st.markdown(hero_html, unsafe_allow_html=True)
    if gorunum == "Mobil Kartlar":
        ay_filtre = st.radio(
            "Filtre",
            ["Tüm Aylar (12)", "Sadece Hareket Olanlar"],
            horizontal=True,
            key="ysr_ay_filtre",
        )
        gosterilecek = aylik_veriler
        if ay_filtre == "Sadece Hareket Olanlar":
            gosterilecek = [
                x
                for x in aylik_veriler
                if any(abs(x[k]) > 0 for k in ("alis", "satis", "smm", "gider", "net_kar"))
            ]
        if not gosterilecek:
            st.info(f"{secili_yil} yılı için henüz finansal hareket kaydı bulunmuyor.")
            return
        for satir in gosterilecek:
            net_renk = "#0d9488" if satir["net_kar"] > 0 else ("#e11d48" if satir["net_kar"] < 0 else "#0f172a")
            ay_no = int(satir["ay_no"])
            tetiklenebilir = satir["durum"] in ("Tamamlandı", "Devam Ediyor")
            with st.container(border=True):
                col_baslik, col_durum = st.columns([1.5, 1.3], vertical_alignment="center")
                with col_baslik:
                    st.markdown(
                        f'<span class="ysr-ay-ad">{html.escape(satir["ay_adi"])} {secili_yil}</span>',
                        unsafe_allow_html=True,
                    )
                with col_durum:
                    if tetiklenebilir:
                        if st.button(
                            f'{satir["durum"]} ›',
                            key=f"ysr_durum_{secili_yil}_{ay_no}",
                            use_container_width=True,
                        ):
                            st.session_state["ysr_aktif_ay"] = (int(secili_yil), ay_no)
                            st.session_state.pop("ysr_secili_fatura", None)
                            st.rerun()
                    else:
                        st.markdown(
                            f'<span class="ysr-durum ysr-durum-bekle">{html.escape(satir["durum"])}</span>',
                            unsafe_allow_html=True,
                        )
                st.markdown(
                    f'<div class="ysr-satir-grid">'
                    f'<div><div class="ysr-hucre-etiket">Toplam Alış</div><div class="ysr-hucre-deger">{_tr_sayi(satir["alis"])} ₺</div></div>'
                    f'<div><div class="ysr-hucre-etiket">Toplam Satış</div><div class="ysr-hucre-deger">{_tr_sayi(satir["satis"])} ₺</div></div>'
                    f'<div><div class="ysr-hucre-etiket">SMM</div><div class="ysr-hucre-deger">{_tr_sayi(satir["smm"])} ₺</div></div>'
                    f'<div><div class="ysr-hucre-etiket">Brüt Kâr</div><div class="ysr-hucre-deger">{_tr_sayi(satir["brut_kar"])} ₺</div></div>'
                    f'<div><div class="ysr-hucre-etiket">İşletme Gideri</div><div class="ysr-hucre-deger">{_tr_sayi(satir["gider"])} ₺</div></div>'
                    f'<div><div class="ysr-hucre-etiket">Net Kâr/Zarar</div><div class="ysr-hucre-deger" style="color:{net_renk};">{_tr_sayi(satir["net_kar"])} ₺</div></div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
    else:
        satirlar_html = [
            f"<tr>"
            f"<td>{html.escape(s['ay_adi'])}</td>"
            f"<td class='sag'>{_tr_sayi(s['alis'])}</td>"
            f"<td class='sag'>{_tr_sayi(s['satis'])}</td>"
            f"<td class='sag'>{_tr_sayi(s['smm'])}</td>"
            f"<td class='sag'>{_tr_sayi(s['brut_kar'])}</td>"
            f"<td class='sag'>{_tr_sayi(s['gider'])}</td>"
            f"<td class='sag'>{_tr_sayi(s['net_kar'])}</td>"
            f"<td style='text-align:center;'>{html.escape(s['durum'])}</td>"
            f"</tr>"
            for s in aylik_veriler
        ]
        tablo_html = (
            f'<div class="ysr-tablo-sarmal"><table class="ysr-tablo"><thead><tr>'
            f'<th>Ay</th><th class="sag">Toplam Alış</th><th class="sag">Toplam Satış</th>'
            f'<th class="sag">SMM</th><th class="sag">Brüt Kâr</th><th class="sag">Gider</th>'
            f'<th class="sag">Net Kâr</th><th style="text-align:center;">Durum</th>'
            f'</tr></thead><tbody>{"".join(satirlar_html)}</tbody><tfoot><tr>'
            f'<td>{secili_yil} TOPLAM</td>'
            f'<td class="sag">{_tr_sayi(top_alis)}</td><td class="sag">{_tr_sayi(top_satis)}</td>'
            f'<td class="sag">{_tr_sayi(top_smm)}</td><td class="sag">{_tr_sayi(top_brut)}</td>'
            f'<td class="sag">{_tr_sayi(top_gider)}</td><td class="sag">{_tr_sayi(top_net)}</td>'
            f'<td style="text-align:center;">{genel_durum}</td>'
            f'</tr></tfoot></table></div>'
        )
        st.markdown(tablo_html, unsafe_allow_html=True)


if __name__ == "__main__":
    st.set_page_config(page_title="Yıl Sonu Raporu", layout="centered")
    yil_sonu_raporu_bileseni()