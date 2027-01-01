# -*- coding: utf-8 -*-
"""İşletme Gider Yönetimi - Mobil Uyumlu Streamlit Modülü (gider_yonetimi_web.py)."""
from __future__ import annotations

import html
import math
import re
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

GIDER_TURLERI = [
    "Kira & Aidat",
    "Elektrik / Su / İnternet",
    "Personel & Yemek",
    "Yakıt & Nakliye",
    "Vergi & Muhasebe",
    "Diğer Giderler",
]


def _quote_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Geçersiz SQL tanımlayıcısı: {name!r}")
    return f'"{name}"'


def _resolve_dsn() -> str:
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
        return ConnectionPool(
            dsn,
            min_size=1,
            max_size=5,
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


def _tr_lower(metin: str) -> str:
    return (
        str(metin or "")
        .replace("İ", "i")
        .replace("I", "ı")
        .lower()
    )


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


def _metni_sayiya_cevir(deger: str | float | int | None) -> float:
    if deger is None or isinstance(deger, bool):
        return 0.0
    if isinstance(deger, (int, float)):
        return float(deger) if math.isfinite(float(deger)) else 0.0
    ham = str(deger).strip().replace("₺", "").replace("TL", "").strip()
    if not ham:
        return 0.0
    if "," in ham:
        parcalar = ham.split(",", 1)
        tam_kisim = re.sub(r"[^\d]", "", parcalar[0]) or "0"
        kurus_kisim = re.sub(r"[^\d]", "", parcalar[1])[:2]
        return float(f"{tam_kisim}.{kurus_kisim}") if kurus_kisim else float(tam_kisim)
    if "." in ham:
        nokta_parcalar = ham.split(".")
        if len(nokta_parcalar) == 2 and nokta_parcalar[1].isdigit() and len(nokta_parcalar[1]) in (1, 2):
            return float(ham)
        if all(p.isdigit() for p in nokta_parcalar):
            return float("".join(nokta_parcalar))
    temiz = re.sub(r"[^\d]", "", ham)
    return float(temiz) if temiz else 0.0


def _tarih_objesi(tarih_degeri: str | date | datetime | None) -> date | None:
    if not tarih_degeri:
        return None
    if isinstance(tarih_degeri, datetime):
        return tarih_degeri.date()
    if isinstance(tarih_degeri, date):
        return tarih_degeri
    s = str(tarih_degeri).strip()
    if not s:
        return None
    aday = s[:10]
    for kalip in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(aday, kalip).date()
        except ValueError:
            continue
    return None


def _tr_tarih(tarih_degeri: str | date | datetime | None) -> str:
    d_obj = _tarih_objesi(tarih_degeri)
    return d_obj.strftime("%d.%m.%Y") if d_obj else str(tarih_degeri or "")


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


def _gider_ekle(tarih_val: date, kategori: str, aciklama: str, tutar: float) -> bool:
    try:
        tutar_num = float(tutar)
    except (TypeError, ValueError):
        tutar_num = 0.0
    if not math.isfinite(tutar_num) or tutar_num <= 0:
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
            degerler: list[Any] = [tarih_val.strftime("%Y-%m-%d"), tutar_num]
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


def _gider_guncelle(gider_id: int, tarih_val: date, kategori: str, aciklama: str, tutar: float) -> bool:
    if isinstance(gider_id, bool):
        return False
    try:
        gid = int(gider_id)
        tutar_num = float(tutar)
    except (TypeError, ValueError):
        return False
    if gid <= 0 or not math.isfinite(tutar_num) or tutar_num <= 0:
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

            set_parcalari = [f"{_quote_ident(c_tarih)} = %s", f"{_quote_ident(c_tutar)} = %s"]
            degerler: list[Any] = [tarih_val.strftime("%Y-%m-%d"), tutar_num]
            if c_kat:
                set_parcalari.append(f"{_quote_ident(c_kat)} = %s")
                degerler.append(kategori.strip() or "Genel Gider")
            if c_acik:
                set_parcalari.append(f"{_quote_ident(c_acik)} = %s")
                degerler.append(aciklama.strip())
            degerler.append(gid)

            cur = conn.cursor()
            try:
                cur.execute(f"UPDATE public.{gt_q} SET {', '.join(set_parcalari)} WHERE id = %s", degerler)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
            return True
    except Exception as exc:
        st.error(f"Gider güncellenemedi: {exc}")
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


def _giderleri_getir(limit: int = 100) -> tuple[list[dict[str, Any]], float, int, str]:
    kayitlar: list[dict[str, Any]] = []
    toplam = 0.0
    try:
        with get_connection() as conn:
            gider_tablo = _gider_tablosu_hazirla(conn)
            gt_q = _quote_ident(gider_tablo)
            kols = _tablo_kolonlari(conn, gider_tablo)
            c_tarih = _kolon_sec(kols, ("tarih", "islem_tarihi", "date"))
            c_kat = _kolon_sec(kols, ("kategori", "gider_turu", "tur", "baslik"))
            c_acik = _kolon_sec(kols, ("aciklama", "not", "detay"))
            c_tutar = _kolon_sec(kols, ("tutar", "miktar", "ucret"))

            if not c_tutar:
                return [], 0.0, 0, ""

            cur = conn.cursor()
            try:
                cur.execute(f"SELECT * FROM public.{gt_q}")
                rows = [dict(r) for r in cur.fetchall()]
            finally:
                cur.close()

            rows.sort(
                key=lambda x: _tarih_objesi(x.get(c_tarih)) or date.min if c_tarih else date.min,
                reverse=True,
            )

            for r in rows:
                try:
                    tutar_val = abs(float(r.get(c_tutar) or 0.0))
                except (TypeError, ValueError):
                    tutar_val = 0.0
                toplam += tutar_val
                tarih_raw = r.get(c_tarih) if c_tarih else None
                kayitlar.append(
                    {
                        "id": r.get("id"),
                        "tarih_iso": str(tarih_raw or "")[:10],
                        "tarih": _tr_tarih(tarih_raw) if c_tarih else "",
                        "kategori": str(r.get(c_kat) or "Genel Gider") if c_kat else "Genel Gider",
                        "aciklama": str(r.get(c_acik) or "") if c_acik else "",
                        "tutar": tutar_val,
                    }
                )
        toplam_adet = len(kayitlar)
        return kayitlar[:limit], toplam, toplam_adet, ""
    except Exception as exc:
        return [], 0.0, 0, str(exc)


def _gideri_duzenlemeye_al(item: dict[str, Any]) -> None:
    st.session_state["gy_secili_id"] = item.get("id")
    st.session_state["gy_sil_onay_liste_id"] = None
    st.session_state["gy_liste_acik"] = True
    st.session_state["gy_gider_tarih"] = _tarih_objesi(item.get("tarih_iso") or item.get("tarih")) or date.today()
    kat = str(item.get("kategori") or "Diğer Giderler")
    if kat not in GIDER_TURLERI:
        GIDER_TURLERI.append(kat)
    st.session_state["gy_gider_kat"] = kat
    st.session_state["gy_gider_tutar"] = _tr_sayi(float(item.get("tutar") or 0.0))
    st.session_state["gy_gider_acik"] = str(item.get("aciklama") or "")


def _gider_onizleme_ac(gider_id: int) -> None:
    st.session_state["gy_onizleme_id"] = int(gider_id)


def _gider_onizleme_kapat() -> None:
    st.session_state["gy_onizleme_id"] = None


def _gider_tam_ekran_onizleme_goster(item: dict[str, Any]) -> None:
    esc = html.escape
    gid = esc(str(item.get("id") or "-"))
    kat = esc(item.get("kategori") or "Genel Gider")
    tarih = esc(item.get("tarih") or "-")
    acik = esc(item.get("aciklama") or "-")
    tutar_str = _tr_sayi(item.get("tutar") or 0.0)

    st.markdown(
        """
        <style>
        @keyframes gySlideInRight {
            from { transform: translateX(100%); opacity: 0.4; }
            to { transform: translateX(0); opacity: 1; }
        }
        .gy-fatura-overlay {
            position: fixed !important;
            inset: 0 !important;
            left: 0 !important;
            width: 100vw !important;
            max-width: 100vw !important;
            z-index: 99990 !important;
            background: #f4f6f8 !important;
            overflow-y: auto !important;
            padding: 10px 8px 130px 8px !important;
            animation: gySlideInRight 0.28s ease-out;
        }
        .gy-fatura-kagit {
            max-width: 720px !important;
            width: 100% !important;
            margin: 48px auto 30px auto !important;
            background: #ffffff;
            border-radius: 12px;
            padding: 16px 14px !important;
            box-shadow: 0 6px 24px rgba(15, 23, 42, 0.12);
            color: #0f172a;
        }
        .gy-ft-baslik {
            font-size: 18px;
            font-weight: 800;
            color: #0f3a47;
            border-bottom: 3px solid #0F8A72;
            padding-bottom: 6px;
            margin-bottom: 14px;
        }
        .gy-ft-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 12.5px;
            margin-bottom: 14px;
        }
        .gy-ft-tablo th, .gy-ft-tablo td {
            border: 1px solid #cbd5e1;
            padding: 8px 10px;
            text-align: left;
        }
        .gy-ft-tablo th {
            background: #164e63;
            color: #ffffff;
            width: 35%;
        }
        div[class*="st-key-gy_onizleme_kapat"] {
            position: fixed !important;
            top: 10px !important;
            right: 10px !important;
            left: auto !important;
            width: auto !important;
            z-index: 2147483647 !important;
        }
        div[class*="st-key-gy_onizleme_kapat"] button {
            min-width: 96px !important;
            height: 34px !important;
            min-height: 34px !important;
            background: #0f4c5c !important;
            color: #ffffff !important;
            border: 1px solid #0b3a46 !important;
            border-radius: 8px !important;
            padding: 0 12px !important;
            font-size: 12px !important;
            font-weight: 700 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    with st.container():
        st.button("‹ Geri Dön", key="gy_onizleme_kapat", on_click=_gider_onizleme_kapat)

    st.markdown(
        f"""
        <div class="gy-fatura-overlay"><div class="gy-fatura-kagit">
            <div class="gy-ft-baslik">💸 İŞLETME GİDER DETAYI</div>
            <table class="gy-ft-tablo">
                <tr><th>Kayıt No</th><td>#{gid}</td></tr>
                <tr><th>Gider Türü</th><td>{kat}</td></tr>
                <tr><th>İşlem Tarihi</th><td>{tarih}</td></tr>
                <tr><th>Açıklama</th><td>{acik}</td></tr>
                <tr><th>Tutar</th><td><b>{tutar_str} ₺</b></td></tr>
            </table>
        </div></div>
        """,
        unsafe_allow_html=True,
    )


def _gider_canli_para_formati_aktif_et() -> None:
    components.html(
        r"""
        <script>
        (function() {
            const win = window.parent;
            const doc = win.document;

            function etiketMetni(input) {
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                return (lbl?.textContent || lbl?.innerText || "").trim();
            }

            function tutarKutusuMu(input) {
                return input && input.tagName === "INPUT" && etiketMetni(input).includes("Gider Tutarı");
            }

            function nativeInputSet(input, value) {
                const proto = win.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) setter.call(input, value);
                else input.value = value;
                if (input._valueTracker) input._valueTracker.setValue("");
                input.dispatchEvent(new win.Event("input", { bubbles: true }));
            }

            function degeriFormatla(rawVal, blurTamamla = false) {
                let val = String(rawVal || "").replace(/[^0-9.,]/g, "");
                if (!val) return "";

                const virgulIndex = val.lastIndexOf(",");
                if (virgulIndex !== -1) {
                    const tamKisim = val.slice(0, virgulIndex);
                    let kurusRakam = val.slice(virgulIndex + 1).replace(/\D/g, "").slice(0, 2);
                    let safRakam = tamKisim.replace(/\D/g, "");
                    if (safRakam.length > 1 && safRakam.startsWith("0")) {
                        safRakam = safRakam.replace(/^0+/, "") || "0";
                    }
                    const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                    if (blurTamamla) {
                        if (!safRakam && !kurusRakam) return "";
                        return (formatliTam || "0") + "," + kurusRakam.padEnd(2, "0");
                    }
                    return (safRakam || kurusRakam) ? ((formatliTam || "0") + "," + kurusRakam) : "0,";
                }

                const noktaParcalar = val.split(".");
                if (noktaParcalar.length === 2 && /^\d{1,2}$/.test(noktaParcalar[1]) && !val.endsWith(".")) {
                    const tamRakam = (noktaParcalar[0].replace(/\D/g, "").replace(/^0+/, "") || "0")
                        .replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                    const kurusNet = blurTamamla ? noktaParcalar[1].padEnd(2, "0") : noktaParcalar[1];
                    return tamRakam + "," + kurusNet;
                }

                let safRakam = val.replace(/\D/g, "");
                if (!safRakam) return "";
                if (safRakam.length > 1 && safRakam.startsWith("0")) {
                    safRakam = safRakam.replace(/^0+/, "") || "0";
                }
                const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                return blurTamamla ? (formatliTam + ",00") : formatliTam;
            }

            function formatlaKutuyu(input, blurTamamla = false) {
                if (!input || input.dataset.gyFormatYaziyor === "1") return;
                const eskiDeger = input.value;
                const yeniDeger = degeriFormatla(eskiDeger, blurTamamla);
                if (eskiDeger !== yeniDeger) {
                    input.dataset.gyFormatYaziyor = "1";
                    const eskiUzunluk = eskiDeger.length;
                    const imlec = typeof input.selectionStart === "number" ? input.selectionStart : yeniDeger.length;
                    nativeInputSet(input, yeniDeger);
                    try {
                        if (typeof input.setSelectionRange === "function") {
                            const yeniPos = Math.max(0, Math.min(imlec + (yeniDeger.length - eskiUzunluk), yeniDeger.length));
                            input.setSelectionRange(yeniPos, yeniPos);
                        }
                    } catch (_) {}
                    win.setTimeout(() => { delete input.dataset.gyFormatYaziyor; }, 0);
                }
            }

            doc.querySelectorAll('div[data-testid="stTextInput"] input').forEach(inp => {
                if (tutarKutusuMu(inp)) {
                    inp.setAttribute("inputmode", "decimal");
                    inp.style.textOverflow = "clip";
                }
            });

            if (!win.__gyParaKurulu) {
                win.__gyParaKurulu = true;
                doc.addEventListener("input", function(e) {
                    if (!e || e.isTrusted === false) return;
                    if (!tutarKutusuMu(e.target)) return;
                    formatlaKutuyu(e.target, false);
                }, true);
                doc.addEventListener("blur", function(e) {
                    if (!tutarKutusuMu(e.target)) return;
                    formatlaKutuyu(e.target, true);
                }, true);
                doc.addEventListener("change", function(e) {
                    if (!tutarKutusuMu(e.target)) return;
                    formatlaKutuyu(e.target, true);
                }, true);
            }
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def _stil_uygula() -> None:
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
        .block-container {
            max-width: 680px !important;
            padding-top: 1.1rem !important;
            padding-bottom: 5.5rem !important;
        }
        .gy-banner {
            background: linear-gradient(135deg, #236477 0%, #154654 100%);
            border-radius: 18px;
            padding: 1.05rem 1.25rem;
            color: #ffffff;
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 0.75rem;
            margin-bottom: 1rem;
            box-shadow: 0 8px 20px -6px rgba(21, 70, 84, 0.35);
        }
        .gy-banner-sub {
            font-size: 0.78rem;
            color: #bae6fd;
            font-weight: 600;
        }
        .gy-banner-title {
            font-size: 1.18rem;
            font-weight: 900;
            letter-spacing: 0.02em;
            margin-top: 0.1rem;
        }
        .gy-tarih-pill {
            background: rgba(255, 255, 255, 0.16);
            border: 1px solid rgba(255, 255, 255, 0.25);
            color: #ffffff;
            font-size: 0.78rem;
            font-weight: 700;
            padding: 0.32rem 0.75rem;
            border-radius: 999px;
            white-space: nowrap;
        }
        .gy-baslik {
            font-size: 1.32rem;
            font-weight: 800;
            color: #0f172a;
            margin: 0 0 0.75rem 0;
            display: flex;
            align-items: center;
            gap: 0.45rem;
            line-height: 1.2;
        }
        div[data-testid="stButton"] > button {
            border-radius: 12px !important;
            height: 2.85rem !important;
            min-height: 2.85rem !important;
            font-weight: 700 !important;
            font-size: 0.96rem !important;
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
        }
        div[data-testid="stButton"] > button[kind="primary"] {
            background: linear-gradient(135deg, #236477 0%, #154654 100%) !important;
            border: none !important;
        }

        /* GIDER LISTESI: ARAMA + GORUNUM MENUSU */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_gorunum"]) > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_gorunum"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
        }

        /* GIDER LISTESI KARTLARI */
        [class*="st-key-gy_liste_kart_"] {
            background: linear-gradient(90deg,
                #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important;
            border: 1px solid #cfe2ee !important;
            border-left: 4px solid #0F8A72 !important;
            border-radius: 9px !important;
            padding: 7px 10px !important;
            min-height: 62px !important;
            margin-bottom: 5px !important;
            box-shadow: 0 2px 6px rgba(15,23,42,.04) !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"] {
            display: flex !important;
            flex-wrap: nowrap !important;
            align-items: flex-start !important;
            gap: 6px !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            align-self: flex-start !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stMarkdownContainer"] p {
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
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gider_kart_onizle_"] {
            height: 19px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: flex-start !important;
            width: 100% !important;
        }
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gider_kart_onizle_"] button {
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
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gider_kart_onizle_"] button:hover {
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

        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:first-child,
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
            margin-left: auto !important;
            text-align: right !important;
        }

        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_sil_"]) {
            margin-top: 3px !important;
            align-items: center !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_sil_"]) > div[data-testid="column"]:first-child,
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_sil_"]) > div[data-testid="stColumn"]:first-child {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 0 !important;
            margin-left: 0 !important;
            margin-right: auto !important;
            text-align: left !important;
        }
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_sil_"]) > div[data-testid="column"]:last-child,
        [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-gy_liste_sil_"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 auto !important;
            width: auto !important;
            margin-left: auto !important;
            text-align: right !important;
        }

        @media screen and (max-width: 480px) {
            [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
            [class*="st-key-gy_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
                flex: 0 0 112px !important;
                width: 112px !important;
                min-width: 112px !important;
                max-width: 112px !important;
            }
            [class*="st-key-gy_liste_kart_"] [class*="st-key-gider_kart_onizle_"] button {
                font-size: .74rem !important;
                width: auto !important;
                min-width: 0 !important;
            }
        }

        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_sil_"] {
            display: flex !important;
            justify-content: flex-start !important;
            align-items: center !important;
            width: auto !important;
            margin-left: 0 !important;
            margin-right: auto !important;
        }
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_sil_"] > div,
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_sil_"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            border-radius: 0 !important;
            padding: 2px 0 !important;
            margin: 3px auto 0 0 !important;
            min-height: 22px !important;
            height: 22px !important;
            width: auto !important;
            color: #dc2626 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
            line-height: 18px !important;
            justify-content: flex-start !important;
            text-align: left !important;
        }
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_sil_"] button:hover,
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_sil_"] button:focus {
            background: transparent !important;
            border: none !important;
            color: #b91c1c !important;
            box-shadow: none !important;
        }
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_duzenle_"] {
            display: flex !important;
            justify-content: flex-end !important;
            width: auto !important;
            margin-left: auto !important;
        }
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_duzenle_"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            border-radius: 0 !important;
            padding: 2px 0 !important;
            margin: 3px 0 0 auto !important;
            min-height: 22px !important;
            height: 22px !important;
            width: auto !important;
            color: #087b74 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
            line-height: 18px !important;
            justify-content: flex-end !important;
            text-align: right !important;
        }
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_duzenle_"] button:hover,
        [class*="st-key-gy_liste_kart_"] [class*="st-key-gy_liste_duzenle_"] button:focus {
            background: transparent !important;
            border: none !important;
            color: #087b74 !important;
            box-shadow: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def gider_yonetimi_bileseni(
    kullanici_adi: str = "Ayhan Arslan",
    show_header: bool = True,
    show_bottom_nav: bool = True,
) -> None:
    _stil_uygula()
    bugun = date.today()

    kayitlar, toplam, toplam_adet, hata = _giderleri_getir()
    onizleme_id = st.session_state.get("gy_onizleme_id")
    if onizleme_id is not None:
        secili_kayit = next((x for x in kayitlar if x.get("id") is not None and int(x["id"]) == int(onizleme_id)), None)
        if secili_kayit:
            _gider_tam_ekran_onizleme_goster(secili_kayit)
            return
        st.session_state["gy_onizleme_id"] = None

    secili_id = st.session_state.get("gy_secili_id")
    duzenleme_aktif = bool(secili_id)

    if show_header:
        st.markdown(
            f"""
            <div class="gy-banner">
                <div>
                    <div class="gy-banner-sub">Hoş Geldin {html.escape(kullanici_adi)} • Stok, Cari &amp; Finans</div>
                    <div class="gy-banner-title">STOK TAKİP PROGRAMI</div>
                </div>
                <div class="gy-tarih-pill">{_tr_tarih(bugun)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with st.container(border=True):
        st.markdown('<div class="gy-baslik">💸 İşletme Gider Yönetimi</div>', unsafe_allow_html=True)
        st.markdown("#### ✏️ Gider Kaydını Düzenle" if duzenleme_aktif else "#### Gider Girişi")
        st.session_state.setdefault("gy_gider_tarih", bugun)

        # 1. satır: Gider Tarihi | Gider Türü
        c1, c2 = st.columns(2)
        with c1:
            g_tarih = st.date_input("Gider Tarihi", format="DD.MM.YYYY", key="gy_gider_tarih")
        with c2:
            g_kat = st.selectbox("Gider Türü", GIDER_TURLERI, key="gy_gider_kat")

        # 2. satır: Gider Tutarı | Açıklama
        t1, t2 = st.columns(2)
        with t1:
            g_tutar_str = st.text_input(
                "Gider Tutarı (₺)",
                placeholder="0,00",
                key="gy_gider_tutar",
            )
        with t2:
            g_aciklama = st.text_input(
                "Açıklama (İsteğe Bağlı)",
                placeholder="",
                key="gy_gider_acik",
            )
        g_tutar = _metni_sayiya_cevir(g_tutar_str)

        b1, b2 = st.columns(2, gap="small", vertical_alignment="center")
        with b1:
            buton_etiketi = "💾 Gideri Güncelle" if duzenleme_aktif else "💾 Gideri Kaydet"
            if st.button(buton_etiketi, type="primary", use_container_width=True, key="gy_kaydet_btn"):
                if g_tutar <= 0:
                    st.warning("Lütfen 0'dan büyük bir gider tutarı girin.")
                elif duzenleme_aktif:
                    if _gider_guncelle(int(secili_id), g_tarih, g_kat, g_aciklama, g_tutar):
                        st.session_state["gy_secili_id"] = None
                        st.session_state["gy_gider_tutar"] = ""
                        st.session_state["gy_gider_acik"] = ""
                        st.success("İşletme gideri güncellendi.")
                        st.rerun()
                else:
                    if _gider_ekle(g_tarih, g_kat, g_aciklama, g_tutar):
                        st.session_state["gy_gider_tutar"] = ""
                        st.session_state["gy_gider_acik"] = ""
                        st.success("İşletme gideri kaydedildi.")
                        st.rerun()
        with b2:
            if st.button("Temizle", type="secondary", use_container_width=True, key="gy_temizle_btn"):
                st.session_state["gy_secili_id"] = None
                st.session_state["gy_gider_tarih"] = bugun
                st.session_state["gy_gider_kat"] = GIDER_TURLERI[0]
                st.session_state["gy_gider_tutar"] = ""
                st.session_state["gy_gider_acik"] = ""
                st.rerun()

    if hata:
        st.warning(f"Gider listesi okunamadı: {hata}")
    elif kayitlar:
        def _gy_liste_acik_tut() -> None:
            st.session_state["gy_liste_acik"] = True

        with st.expander(
            f"📋 Gider Listesi ({toplam_adet} Kayıt • ₺ {_tr_sayi(toplam)})",
            expanded=bool(st.session_state.get("gy_liste_acik", False)),
        ):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="gy_liste_arama",
                    on_change=_gy_liste_acik_tut,
                )
            with col_menu:
                gorunum_secimi = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="gy_liste_gorunum",
                    on_change=_gy_liste_acik_tut,
                )

            filtre_q = _tr_lower(arama_metni.strip())
            if filtre_q:
                gosterilen_kayitlar = [
                    item
                    for item in kayitlar
                    if filtre_q in _tr_lower(item.get("kategori", ""))
                    or filtre_q in _tr_lower(item.get("aciklama", ""))
                    or filtre_q in _tr_lower(item.get("tarih", ""))
                    or filtre_q in _tr_lower(str(item.get("id") or ""))
                ]
            else:
                gosterilen_kayitlar = kayitlar

            if not gosterilen_kayitlar:
                st.markdown(
                    """<div class="sd-bos-durum" style="background:#f8fafc;border:1px dashed #cbd5e1;border-radius:14px;padding:1.5rem 1rem;text-align:center;color:#475569;margin-top:0.5rem;"><div style="font-size:1.4rem;margin-bottom:0.35rem;">💸</div><div style="font-weight:700;color:#1e293b;font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem;color:#64748b;margin-top:0.2rem;">Arama veya filtre kriterlerine uygun gider kaydı mevcut değil.</div></div>""",
                    unsafe_allow_html=True,
                )
            elif gorunum_secimi == "ÖzelTablo":
                ozet_tablo_satirlari = [
                    {
                        "Gider Türü": str(item.get("kategori") or "-"),
                        "Açıklama": str(item.get("aciklama") or "-"),
                        "Tarih": str(item.get("tarih") or "-"),
                        "Tutar": f"{_tr_sayi(item.get('tutar', 0.0))} ₺",
                    }
                    for item in gosterilen_kayitlar
                ]
                st.dataframe(
                    ozet_tablo_satirlari,
                    width="stretch",
                    hide_index=True,
                    key="gy_ozet_tablo_df",
                )
            else:
                liste_yuksekligi = 420 if len(gosterilen_kayitlar) > 4 else "content"
                with st.container(height=liste_yuksekligi, border=False):
                    for idx, item in enumerate(gosterilen_kayitlar):
                        g_id = int(item["id"]) if item.get("id") is not None else idx
                        aktif_kart = secili_id is not None and int(secili_id) == g_id
                        kat_ad = html.escape(str(item.get("kategori") or "Genel Gider"))
                        acik_ad = html.escape(str(item.get("aciklama") or ""))
                        alt_metin = f"GDR-{g_id:04d} • {acik_ad}" if acik_ad else f"GDR-{g_id:04d} • {kat_ad}"
                        tarih_str = html.escape(str(item.get("tarih") or "-"))
                        tutar_b = item.get("tutar", 0.0)

                        with st.container(border=True, key=f"gy_liste_kart_{g_id}_{idx}"):
                            col_kart, col_ok = st.columns([4.8, 1.7], gap="small")
                            with col_kart:
                                st.markdown(
                                    f"""
                                    <div class="gecmis-kart" style="{'background:#f0fdfa; border-radius:8px;' if aktif_kart else ''}">
                                        <div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;">
                                            <b>{kat_ad}</b>
                                        </div>
                                        <div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">
                                            {alt_metin}
                                        </div>
                                    </div>
                                    """,
                                    unsafe_allow_html=True,
                                )
                            with col_ok:
                                st.button(
                                    f"{_tr_sayi(tutar_b)} ₺ ›",
                                    key=f"gider_kart_onizle_{g_id}_{idx}",
                                    on_click=_gider_onizleme_ac,
                                    args=(g_id,),
                                    help="Gider detayını tam ekran aç",
                                    width="content",
                                )
                                st.markdown(
                                    f'<div class="gecmis-tarih">{tarih_str}</div>',
                                    unsafe_allow_html=True,
                                )

                            eylem_sol, eylem_sag = st.columns([1, 1], gap="small")
                            with eylem_sol:
                                if item.get("id") is not None and st.button(
                                    "🗑 Sil",
                                    key=f"gy_liste_sil_{g_id}_{idx}",
                                    help="Bu kaydı sil",
                                    width="content",
                                ):
                                    st.session_state["gy_liste_acik"] = True
                                    st.session_state["gy_sil_onay_liste_id"] = g_id
                                    st.rerun()
                            with eylem_sag:
                                st.button(
                                    "›  Düzenle",
                                    key=f"gy_liste_duzenle_{g_id}_{idx}",
                                    help="Bu kaydı düzenle",
                                    width="content",
                                    on_click=_gideri_duzenlemeye_al,
                                    args=(item,),
                                )

                            if st.session_state.get("gy_sil_onay_liste_id") == g_id:
                                st.warning(f"**GDR-{g_id:04d}** gider kaydını silmek istediğinize emin misiniz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"conf_liste_gy_{g_id}_{idx}", use_container_width=True):
                                        st.session_state["gy_liste_acik"] = True
                                        st.session_state["gy_sil_onay_liste_id"] = None
                                        if _gider_sil(g_id):
                                            if st.session_state.get("gy_secili_id") == g_id:
                                                st.session_state["gy_secili_id"] = None
                                            st.toast("Gider kaydı silindi.", icon="🗑️")
                                            st.rerun()
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"canc_liste_gy_{g_id}_{idx}", use_container_width=True):
                                        st.session_state["gy_liste_acik"] = True
                                        st.session_state["gy_sil_onay_liste_id"] = None
                                        st.rerun()

    # Alt navigasyon çubuğu (ana uygulamaya query/session yönlendirmesi için)
    if show_bottom_nav:
        nav_cols = st.columns(5)
        hedefler = [
            ("🏠", "Ana Menü", "menu", None),
            ("📦", "Stok Satış", "ekran", "FaturaCikisEkrani"),
            ("📥", "Stok Alış", "ekran", "FaturaGirisEkrani"),
            ("💳", "Tahsilat", "ekran", "Tahsilat_Modulu"),
            ("🏦", "Kasa", "ekran", "Kasa Durumu"),
        ]
        for idx_nav, (col, (ikon, etiket, mod, ekran)) in enumerate(zip(nav_cols, hedefler)):
            with col:
                if st.button(f"{ikon}\n{etiket}", key=f"gy_nav_{idx_nav}", use_container_width=True):
                    st.session_state["sayfa_modu"] = mod
                    if ekran:
                        st.session_state["aktif_ekran"] = ekran
                    st.rerun()

    _gider_canli_para_formati_aktif_et()


def main() -> None:
    st.set_page_config(page_title="STOK TAKİP PROGRAMI • Gider Yönetimi", layout="centered")
    gider_yonetimi_bileseni()


if __name__ == "__main__":
    main()