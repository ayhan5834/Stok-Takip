import html
import math
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Iterator

import streamlit as st

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
if ROOT_DIR and ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

DB_PATH = os.path.join(BASE_DIR, "stok_takip.db")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

GIDER_TURLERI = [
    "Maaş",
    "Avans",
    "SGK / Prim",
    "Yemek",
    "Yol / Ulaşım",
    "Mesai / İkramiye",
    "Diğer",
]
ODEME_YONTEMLERI = ["Nakit", "Havale / EFT", "Kredi Kartı", "Çek"]


def _quote_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Geçersiz SQL tanımlayıcısı: {name!r}")
    return f'"{name}"'


def _database_url() -> str:
    try:
        from database.db_baglanti import get_database_url
        url = str(get_database_url() or "").strip()
        if url:
            return url
    except Exception:
        pass

    env_url = str(os.environ.get("DATABASE_URL", "") or "").strip()
    if env_url:
        return env_url

    try:
        return str(st.secrets.get("DATABASE_URL", "") or "").strip()
    except Exception:
        return ""


def _postgres_mu() -> bool:
    return _database_url().startswith(("postgres://", "postgresql://"))


def _qmark_to_pg(sql: str) -> str:
    out, in_str, i, n = [], False, 0, len(sql)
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


def _exec(cur, sql: str, params=None):
    query = _qmark_to_pg(sql) if _postgres_mu() else sql
    if params is None:
        cur.execute(query)
    else:
        cur.execute(query, params)
    return cur


def _rollback_if_intrans(connection) -> None:
    if connection is None:
        return
    try:
        info = getattr(connection, "info", None)
        status = getattr(info, "transaction_status", None)
        if status is not None and (
            str(status).endswith("INTRANS") or str(status).endswith("INERROR")
        ):
            connection.rollback()
    except Exception:
        try:
            connection.rollback()
        except Exception:
            pass


class _PgCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql: str, params=None):
        query = _qmark_to_pg(sql)
        self._cursor.execute(query, params if params is not None else ())
        return self

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def close(self):
        try:
            self._cursor.close()
        except Exception:
            pass


class _PgConn:
    def __init__(self, connection):
        self._connection = connection

    def cursor(self):
        return _PgCursor(self._connection.cursor())

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def close(self):
        _rollback_if_intrans(self._connection)
        self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            try:
                self.rollback()
            except Exception:
                pass
        self.close()
        return False


@contextmanager
def _get_conn() -> Iterator[Any]:
    if _postgres_mu():
        try:
            from database.db_baglanti import get_connection as ortak_get_connection
        except Exception:
            ortak_get_connection = None

        if ortak_get_connection is not None:
            with ortak_get_connection() as conn:
                try:
                    yield conn
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise
                else:
                    # Havuza dönmeden önce açık okuma transaction'ını kapat
                    if getattr(conn, "autocommit", False) is False:
                        try:
                            info = getattr(conn, "info", None)
                            status = getattr(info, "transaction_status", None)
                            if status is not None and str(status).endswith("INTRANS"):
                                conn.rollback()
                        except Exception:
                            pass
            return

def _table_exists(cur, table_name: str) -> bool:
    if _postgres_mu():
        row = _exec(
            cur,
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = ?",
            (table_name,),
        ).fetchone()
        return row is not None
    row = _exec(
        cur,
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _safe_float(val) -> float:
    if val is None or isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        num = float(val)
        return num if math.isfinite(num) else 0.0
    s = str(val).strip().replace("₺", "").replace("TL", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        num = float(s)
        return num if math.isfinite(num) else 0.0
    except ValueError:
        return 0.0


def _fmt_tl(amount) -> str:
    val = _safe_float(amount)
    sign = "-" if val < 0 else ""
    abs_val = abs(val)
    formatted = f"{abs_val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}{formatted} ₺"


def _fmt_num(amount) -> str:
    val = _safe_float(amount)
    sign = "-" if val < 0 else ""
    abs_val = abs(val)
    return sign + f"{abs_val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _parse_date(val) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if val:
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(str(val)[:10], fmt).date()
            except ValueError:
                pass
    return date.today()


@st.cache_resource
def init_personel_gider_db():
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            if _postgres_mu():
                _exec(
                    cur,
                    """
                    CREATE TABLE IF NOT EXISTS public.personel_giderleri (
                        id BIGSERIAL PRIMARY KEY,
                        tarih DATE NOT NULL DEFAULT CURRENT_DATE,
                        donem TEXT NOT NULL,
                        personel_adi TEXT NOT NULL,
                        gorev TEXT DEFAULT '',
                        gider_turu TEXT NOT NULL DEFAULT 'Maaş',
                        odeme_yontemi TEXT NOT NULL DEFAULT 'Nakit',
                        tutar NUMERIC(14, 2) NOT NULL DEFAULT 0,
                        aciklama TEXT DEFAULT '',
                        olusturma_zamani TIMESTAMPTZ DEFAULT NOW()
                    )
                    """,
                )
            else:
                _exec(
                    cur,
                    """
                    CREATE TABLE IF NOT EXISTS personel_giderleri (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        tarih TEXT NOT NULL,
                        donem TEXT NOT NULL,
                        personel_adi TEXT NOT NULL,
                        gorev TEXT DEFAULT '',
                        gider_turu TEXT NOT NULL DEFAULT 'Maaş',
                        odeme_yontemi TEXT NOT NULL DEFAULT 'Nakit',
                        tutar REAL NOT NULL DEFAULT 0,
                        aciklama TEXT DEFAULT '',
                        olusturma_zamani TEXT DEFAULT CURRENT_TIMESTAMP
                    )
                    """,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()


def _personel_isim_onerileri(cur) -> list[str]:
    isimler = set()
    for tbl, col in (
        ("personel_giderleri", "personel_adi"),
        ("personeller", "ad_soyad"),
        ("personeller", "adi_soyadi"),
    ):
        if not _table_exists(cur, tbl):
            continue
        tbl_q = _quote_ident(tbl)
        col_q = _quote_ident(col)
        try:
            rows = _exec(
                cur,
                f"SELECT DISTINCT {col_q} AS ad FROM {tbl_q} WHERE {col_q} IS NOT NULL AND TRIM({col_q}) <> ''",
            ).fetchall()
            for r in rows:
                d = dict(r)
                ad = str(d.get("ad") or "").strip()
                if ad:
                    isimler.add(ad)
        except Exception:
            pass
    return sorted(isimler, key=str.casefold)


@st.cache_data(ttl=60)
def _giderleri_yukle(donem: str):
    init_personel_gider_db()
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            tbl = "public.personel_giderleri" if _postgres_mu() else "personel_giderleri"
            _exec(
                cur,
                f"SELECT * FROM {tbl} WHERE donem = ? ORDER BY tarih DESC, id DESC",
                (donem,),
            )
            rows = cur.fetchall()
            kayitlar = []
            for r in rows:
                d = dict(r)
                d["tarih_dt"] = _parse_date(d.get("tarih"))
                d["tutar_num"] = _safe_float(d.get("tutar"))
                kayitlar.append(d)
            oneriler = _personel_isim_onerileri(cur)
            return kayitlar, oneriler
        finally:
            cur.close()


def personel_gider_kaydet(veri: dict, kayit_id=None):
    personel_adi = " ".join(str(veri.get("personel_adi") or "").strip().split())
    if not personel_adi:
        return False, "Lütfen personel adı girin."

    tutar = _safe_float(veri.get("tutar"))
    if tutar <= 0:
        return False, "Tutar 0'dan büyük olmalıdır."

    tarih_dt = _parse_date(veri.get("tarih"))
    donem = tarih_dt.strftime("%Y-%m")
    gorev = str(veri.get("gorev") or "").strip()
    gider_turu = str(veri.get("gider_turu") or "Maaş").strip()
    odeme_yontemi = str(veri.get("odeme_yontemi") or "Nakit").strip()
    aciklama = str(veri.get("aciklama") or "").strip()

    init_personel_gider_db()
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            tbl = "public.personel_giderleri" if _postgres_mu() else "personel_giderleri"
            tarih_param = tarih_dt if _postgres_mu() else tarih_dt.isoformat()
            if kayit_id is not None:
                _exec(
                    cur,
                    f"""
                    UPDATE {tbl}
                    SET tarih = ?, donem = ?, personel_adi = ?, gorev = ?,
                        gider_turu = ?, odeme_yontemi = ?, tutar = ?, aciklama = ?
                    WHERE id = ?
                    """,
                    (
                        tarih_param, donem, personel_adi, gorev,
                        gider_turu, odeme_yontemi, tutar, aciklama, int(kayit_id),
                    ),
                )
                msg = f"{personel_adi} gider kaydı güncellendi."
            else:
                _exec(
                    cur,
                    f"""
                    INSERT INTO {tbl} (
                        tarih, donem, personel_adi, gorev,
                        gider_turu, odeme_yontemi, tutar, aciklama
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tarih_param, donem, personel_adi, gorev,
                        gider_turu, odeme_yontemi, tutar, aciklama,
                    ),
                )
                msg = f"{personel_adi} ({_fmt_tl(tutar)}) gideri kaydedildi."
            conn.commit()
            _giderleri_yukle.clear()
            return True, msg
        except Exception as exc:
            conn.rollback()
            return False, f"Kayıt sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def personel_gider_sil(kayit_id: int):
    init_personel_gider_db()
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            tbl = "public.personel_giderleri" if _postgres_mu() else "personel_giderleri"
            _exec(cur, f"DELETE FROM {tbl} WHERE id = ?", (int(kayit_id),))
            conn.commit()
            _giderleri_yukle.clear()
            return True, "Personel gider kaydı silindi."
        except Exception as exc:
            conn.rollback()
            return False, f"Silme sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def _kayit_detay_html(k: dict) -> str:
    esc = lambda v: html.escape(str(v if v is not None else ""))
    ad = esc(k.get("personel_adi") or "-")
    tur = esc(k.get("gider_turu") or "Maaş")
    odeme = esc(k.get("odeme_yontemi") or "Nakit")
    gorev = esc(k.get("gorev") or "-")
    acik = esc(k.get("aciklama") or "-")
    donem = esc(k.get("donem") or "-")
    tarih_fmt = esc(k["tarih_dt"].strftime("%d.%m.%Y"))
    tutar_fmt = _fmt_tl(k["tutar_num"])
    return f"""
    <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:12px;color:#0f172a;font-size:.82rem;">
      <div style="display:flex;justify-content:space-between;font-weight:800;">
        <span>{ad}</span><span>{tarih_fmt}</span>
      </div>
      <div style="display:flex;justify-content:space-between;margin-top:6px;color:#475569;">
        <span>Dönem: <b>{donem}</b></span><span>Tür: <b>{tur}</b></span>
      </div>
      <div style="display:flex;justify-content:space-between;margin-top:4px;color:#475569;">
        <span>Görev: <b>{gorev}</b></span><span>Ödeme: <b>{odeme}</b></span>
      </div>
      <div style="margin-top:6px;color:#334155;">Açıklama: {acik}</div>
      <div style="border-top:1px dashed #cbd5e1;margin:10px 0;"></div>
      <div style="display:flex;justify-content:space-between;font-weight:800;color:#0f766e;font-size:.95rem;">
        <span>Tutar</span><span>{tutar_fmt}</span>
      </div>
    </div>
    """


if hasattr(st, "dialog"):
    @st.dialog("Personel Gider Detayı")
    def _pg_detay_dialog(k: dict):
        st.markdown(_kayit_detay_html(k), unsafe_allow_html=True)


def _apply_styles():
    st.markdown(
        """
        <style>
        .pg-hero {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%);
            border-radius: 16px;
            padding: 14px 12px;
            color: #ffffff;
            margin-bottom: 10px;
            box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16);
        }
        .pg-hero-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 6px;
            margin-top: 10px;
        }
        .pg-hero-col {
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 10px;
            padding: 8px 4px;
            text-align: center;
        }
        .pg-hero-lbl { font-size: 10.5px; color: #ccfbf1; }
        .pg-hero-val { font-size: 13.5px; font-weight: 700; color: #ffffff; margin-top: 2px; }

        /* LİSTE: ARAMA + GÖRÜNÜM MENÜSÜ (alış ile bire bir) */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
        }

        /* LİSTE KARTLARI (alış ile bire bir) */
        [class*="st-key-pg_liste_kart_"] {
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
        [class*="st-key-pg_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"] {
            align-items: flex-start !important;
            gap: 6px !important;
            flex-wrap: nowrap !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stMarkdownContainer"] p {
            margin: 0 !important;
        }
        .pg-gecmis-kart {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
            margin: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_kart_tutar_"] {
            height: 19px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: flex-start !important;
            width: 100% !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_kart_tutar_"] button {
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
            width: auto !important;
            min-width: 0 !important;
        }
        .pg-gecmis-tarih {
            font-size: .69rem !important;
            color: #64748b !important;
            text-align: right !important;
            width: 100% !important;
            white-space: nowrap !important;
            height: 16px !important;
            line-height: 16px !important;
            margin: 6px 0 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:first-child,
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
            margin-left: auto !important;
            text-align: right !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) {
            margin-top: 3px !important;
            align-items: center !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="column"]:first-child,
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="stColumn"]:first-child {
            flex: 0 0 auto !important;
            width: auto !important;
            margin-right: auto !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="column"]:last-child,
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 auto !important;
            width: auto !important;
            margin-left: auto !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_liste_sil_"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            padding: 2px 0 !important;
            min-height: 22px !important;
            height: 22px !important;
            width: auto !important;
            color: #dc2626 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_liste_duzenle_"] {
            display: flex !important;
            justify-content: flex-end !important;
            width: 100% !important;
            margin-left: auto !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_liste_duzenle_"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            padding: 2px 0 !important;
            margin-left: auto !important;
            min-height: 22px !important;
            height: 22px !important;
            width: auto !important;
            color: #087b74 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
            justify-content: flex-end !important;
            text-align: right !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def personel_gider_bileseni():
    _apply_styles()

    st.session_state.setdefault("pg_form_rev", 0)
    st.session_state.setdefault("pg_duzenle_id", None)
    st.session_state.setdefault("pg_sil_onay_id", None)
    st.session_state.setdefault("pg_liste_acik", False)

    bugun = date.today()
    varsayilan_donem = bugun.strftime("%Y-%m")

    col_baslik, col_donem, col_yenile = st.columns([2.2, 1.3, 0.9], gap="small")
    with col_baslik:
        st.markdown("### 🧾 Personel Giderleri")
    with col_donem:
        donem = st.text_input(
            "Dönem",
            value=varsayilan_donem,
            max_chars=7,
            label_visibility="collapsed",
            help="YYYY-AA formatında dönem",
            key="pg_donem_input",
        ).strip() or varsayilan_donem
    with col_yenile:
        if st.button("🔄 Yenile", key="pg_yenile_btn", use_container_width=True):
            _giderleri_yukle.clear()
            st.rerun()

    if st.session_state.get("pg_bildirim"):
        tur, msg = st.session_state.pop("pg_bildirim")
        (st.success if tur == "ok" else st.error)(msg)

    try:
        kayitlar, oneriler = _giderleri_yukle(donem)
    except Exception as exc:
        st.error(f"Personel giderleri okunamadı: {exc}")
        return

    toplam_gider = sum(x["tutar_num"] for x in kayitlar)
    maas_toplam = sum(x["tutar_num"] for x in kayitlar if x.get("gider_turu") == "Maaş")
    avans_toplam = sum(x["tutar_num"] for x in kayitlar if x.get("gider_turu") == "Avans")

    st.markdown(
        f"""
        <div class="pg-hero">
            <div style="display:flex; justify-content:space-between; align-items:center;">
                <div>
                    <div style="font-size:1rem; font-weight:800;">Dönem Gider Özeti ({html.escape(donem)})</div>
                    <div style="font-size:0.78rem; color:#ccfbf1;">Maaş, avans, SGK ve yan hak gider takibi</div>
                </div>
                <div style="background:rgba(255,255,255,0.16); padding:6px 10px; border-radius:10px; font-weight:800; font-size:0.85rem;">
                    {len(kayitlar)} Kayıt
                </div>
            </div>
            <div class="pg-hero-grid">
                <div class="pg-hero-col">
                    <div class="pg-hero-lbl">Toplam Gider</div>
                    <div class="pg-hero-val">{_fmt_tl(toplam_gider)}</div>
                </div>
                <div class="pg-hero-col">
                    <div class="pg-hero-lbl">Maaş</div>
                    <div class="pg-hero-val">{_fmt_tl(maas_toplam)}</div>
                </div>
                <div class="pg-hero-col">
                    <div class="pg-hero-lbl">Avans</div>
                    <div class="pg-hero-val">{_fmt_tl(avans_toplam)}</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    rev = st.session_state["pg_form_rev"]
    duzenle_id = st.session_state.get("pg_duzenle_id")
    st.session_state.setdefault(f"pg_tarih_{rev}", bugun)

    def _formu_sifirla():
        yeni_rev = st.session_state["pg_form_rev"] + 1
        st.session_state["pg_form_rev"] = yeni_rev
        st.session_state["pg_duzenle_id"] = None
        st.session_state["pg_sil_onay_id"] = None
        st.session_state[f"pg_tarih_{yeni_rev}"] = bugun

    with st.container(border=True):
        st.markdown(f"#### {'✏️ Gider Düzenle' if duzenle_id else '➕ Yeni Personel Gideri'}")
        f1, f2 = st.columns([1.3, 1.0], gap="small", vertical_alignment="top")
        with f1:
            personel_adi = st.text_input(
                "Personel Adı Soyadı *",
                key=f"pg_ad_{rev}",
                placeholder="",
            )
        with f2:
            tarih_val = st.date_input(
                "Tarih",
                key=f"pg_tarih_{rev}",
                format="DD.MM.YYYY",
            )

        f3, f4, f5 = st.columns([1.1, 1.0, 1.0], gap="small")
        with f3:
            gider_turu = st.selectbox("Gider Türü", GIDER_TURLERI, key=f"pg_tur_{rev}")
        with f4:
            odeme_yontemi = st.selectbox("Ödeme Yöntemi", ODEME_YONTEMLERI, key=f"pg_odeme_{rev}")
        with f5:
            tutar_str = st.text_input("Tutar (₺) *", key=f"pg_tutar_{rev}", placeholder="0,00")

        f6, f7 = st.columns([1.0, 1.4], gap="small")
        with f6:
            gorev = st.text_input("Görev / Unvan", key=f"pg_gorev_{rev}", placeholder="")
        with f7:
            aciklama = st.text_input("Açıklama", key=f"pg_acik_{rev}", placeholder="")

        if oneriler:
            st.caption("Kayıtlı Personeller: " + ", ".join(oneriler[:8]))

        b1, b2 = st.columns([2, 1], gap="small")
        with b1:
            etiket_btn = "Güncelle" if duzenle_id else "Gider Kaydet"
            if st.button(etiket_btn, type="primary", use_container_width=True, key=f"pg_kaydet_{rev}"):
                ok, msg = personel_gider_kaydet(
                    {
                        "tarih": tarih_val,
                        "personel_adi": personel_adi,
                        "gorev": gorev,
                        "gider_turu": gider_turu,
                        "odeme_yontemi": odeme_yontemi,
                        "tutar": tutar_str,
                        "aciklama": aciklama,
                    },
                    kayit_id=duzenle_id,
                )
                if ok:
                    _formu_sifirla()
                    st.session_state["pg_bildirim"] = ("ok", msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b2:
            if st.button("Temizle", type="secondary", use_container_width=True, key=f"pg_temizle_{rev}"):
                _formu_sifirla()
                st.rerun()

    if kayitlar:
        def _pg_liste_acik_tut():
            st.session_state["pg_liste_acik"] = True

        with st.expander(
            f"📋 Personel Gider Listesi ({len(kayitlar)} Kayıt)",
            expanded=bool(st.session_state.get("pg_liste_acik", False)),
        ):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="pg_liste_arama",
                    on_change=_pg_liste_acik_tut,
                )
            with col_menu:
                gorunum_secimi = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="pg_liste_gorunum",
                    on_change=_pg_liste_acik_tut,
                )

            filtre_q = arama_metni.strip().casefold()
            if filtre_q:
                gosterilen = [
                    k for k in kayitlar
                    if filtre_q in str(k.get("personel_adi") or "").casefold()
                    or filtre_q in str(k.get("gider_turu") or "").casefold()
                    or filtre_q in str(k.get("odeme_yontemi") or "").casefold()
                    or filtre_q in str(k.get("gorev") or "").casefold()
                    or filtre_q in str(k.get("aciklama") or "").casefold()
                    or filtre_q in k["tarih_dt"].strftime("%d.%m.%Y").casefold()
                ]
            else:
                gosterilen = kayitlar

            if not gosterilen:
                st.markdown(
                    """<div style="background:#f8fafc;border:1px dashed #cbd5e1;border-radius:14px;padding:1.5rem 1rem;text-align:center;color:#475569;margin-top:0.5rem;"><div style="font-size:1.4rem;margin-bottom:0.35rem;">🧾</div><div style="font-weight:700;color:#1e293b;font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem;color:#64748b;margin-top:0.2rem;">Arama veya filtre kriterlerine uygun gider kaydı mevcut değil.</div></div>""",
                    unsafe_allow_html=True,
                )
            elif gorunum_secimi == "ÖzelTablo":
                tablo_satirlari = [
                    {
                        "Personel": str(k.get("personel_adi") or "-"),
                        "Tarih": k["tarih_dt"].strftime("%d.%m.%Y"),
                        "Tür": str(k.get("gider_turu") or "-"),
                        "Ödeme": str(k.get("odeme_yontemi") or "-"),
                        "Görev": str(k.get("gorev") or "-"),
                        "Tutar": _fmt_num(k["tutar_num"]),
                        "Açıklama": str(k.get("aciklama") or "-"),
                    }
                    for k in gosterilen
                ]
                st.dataframe(
                    tablo_satirlari,
                    width="stretch",
                    hide_index=True,
                    key="pg_ozet_tablo_df",
                )
            else:
                liste_yuksekligi = 420 if len(gosterilen) > 4 else "content"
                with st.container(height=liste_yuksekligi, border=False):
                    for k in gosterilen:
                        k_id = int(k["id"])
                        aktif_kart = duzenle_id is not None and int(duzenle_id) == k_id
                        ad = str(k.get("personel_adi") or "-")
                        tur = str(k.get("gider_turu") or "Maaş")
                        odeme = str(k.get("odeme_yontemi") or "Nakit")
                        gorev = str(k.get("gorev") or "")
                        tarih_str = k["tarih_dt"].strftime("%d.%m.%Y")
                        alt_satir = f"{tur} • {odeme}" + (f" • {gorev}" if gorev else "")

                        with st.container(border=True, key=f"pg_liste_kart_{k_id}"):
                            col_kart, col_ok = st.columns([4.8, 1.7], gap="small")
                            with col_kart:
                                st.markdown(
                                    f"""
                                    <div class="pg-gecmis-kart" style="{'background:#f0fdfa; border-radius:8px;' if aktif_kart else ''}">
                                        <div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;">
                                            <b>{html.escape(ad)}</b>
                                        </div>
                                        <div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">
                                            {html.escape(alt_satir)}
                                        </div>
                                    </div>
                                    """,
                                    unsafe_allow_html=True,
                                )
                            with col_ok:
                                if st.button(
                                    f"{_fmt_num(k['tutar_num'])} ₺ ›",
                                    key=f"pg_kart_tutar_{k_id}",
                                    help="Gider detayını aç",
                                    width="content",
                                ):
                                    st.session_state["pg_liste_acik"] = True
                                    if hasattr(st, "dialog"):
                                        _pg_detay_dialog(k)
                                st.markdown(
                                    f'<div class="pg-gecmis-tarih">{tarih_str}</div>',
                                    unsafe_allow_html=True,
                                )

                            eylem_sol, eylem_sag = st.columns([1, 1], gap="small")
                            with eylem_sol:
                                if st.button(
                                    "🗑 Sil",
                                    key=f"pg_liste_sil_{k_id}",
                                    help="Bu kaydı sil",
                                    width="content",
                                ):
                                    st.session_state["pg_liste_acik"] = True
                                    st.session_state["pg_sil_onay_id"] = k_id
                                    st.rerun()
                            with eylem_sag:
                                if st.button(
                                    "›  Düzenle",
                                    key=f"pg_liste_duzenle_{k_id}",
                                    help="Bu kaydı düzenle",
                                    width="content",
                                ):
                                    yeni_rev = st.session_state["pg_form_rev"] + 1
                                    st.session_state["pg_form_rev"] = yeni_rev
                                    st.session_state["pg_duzenle_id"] = k_id
                                    st.session_state["pg_liste_acik"] = True
                                    st.session_state[f"pg_ad_{yeni_rev}"] = ad
                                    st.session_state[f"pg_tarih_{yeni_rev}"] = k["tarih_dt"]
                                    st.session_state[f"pg_tur_{yeni_rev}"] = tur if tur in GIDER_TURLERI else "Maaş"
                                    st.session_state[f"pg_odeme_{yeni_rev}"] = odeme if odeme in ODEME_YONTEMLERI else "Nakit"
                                    st.session_state[f"pg_tutar_{yeni_rev}"] = _fmt_num(k["tutar_num"])
                                    st.session_state[f"pg_gorev_{yeni_rev}"] = gorev
                                    st.session_state[f"pg_acik_{yeni_rev}"] = str(k.get("aciklama") or "")
                                    st.rerun()

                            if st.session_state.get("pg_sil_onay_id") == k_id:
                                st.warning(f"**{html.escape(ad)}** kaydını silmek istediğinize emin misiniz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"pg_conf_{k_id}", use_container_width=True):
                                        ok, msg = personel_gider_sil(k_id)
                                        st.session_state["pg_sil_onay_id"] = None
                                        st.session_state["pg_liste_acik"] = True
                                        if st.session_state.get("pg_duzenle_id") == k_id:
                                            _formu_sifirla()
                                        st.session_state["pg_bildirim"] = ("ok" if ok else "err", msg)
                                        st.rerun()
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"pg_canc_{k_id}", use_container_width=True):
                                        st.session_state["pg_sil_onay_id"] = None
                                        st.session_state["pg_liste_acik"] = True
                                        st.rerun()
    else:
        st.info("Seçilen dönemde personel gider kaydı bulunamadı.")


def main():
    st.set_page_config(page_title="Personel Giderleri", layout="centered")
    personel_gider_bileseni()


if __name__ == "__main__":
    main()