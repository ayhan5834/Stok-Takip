import os
import re
import json
import sqlite3
from contextlib import contextmanager
from html import escape as _html_escape
from html import escape as _sg_escape
from datetime import date, datetime
from typing import Any, Iterator
import streamlit as st
import streamlit.components.v1 as components

try:
    import psycopg
    from psycopg import errors as pg3_errors
    from psycopg.pq import TransactionStatus
    from psycopg.rows import dict_row
    _PSYCOPG_VER = 3
except ImportError:
    psycopg = None
    pg3_errors = None
    TransactionStatus = None
    dict_row = None
    _PSYCOPG_VER = 0

try:
    import psycopg2
    import psycopg2.extras
    from psycopg2 import errors as pg2_errors
    _PSYCOPG2_OK = True
except ImportError:
    psycopg2 = None
    pg2_errors = None
    _PSYCOPG2_OK = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "stok_takip.db")

BIRIM_SECENEKLERI = ["Adet", "m²", "m³", "mtül", "Kg", "Litre", "Paket", "Kutu", "Metre"]
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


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


def baslik_harfleri_buyut(metin: str) -> str:
    temiz = " ".join(str(metin or "").strip().split())
    if not temiz:
        return ""
    kisaltmalar = {
        "a.ş": "A.Ş.", "a.ş.": "A.Ş.", "a.s": "A.Ş.", "a.s.": "A.Ş.",
        "aş": "A.Ş.", "as": "A.Ş.", "ltd": "Ltd.", "ltd.": "Ltd.",
        "şti": "Şti.", "şti.": "Şti.", "sti": "Şti.", "sti.": "Şti.",
        "koop": "Koop.", "koop.": "Koop.", "san": "San.", "san.": "San.",
        "tic": "Tic.", "tic.": "Tic."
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


def _is_postgres():
    return _resolve_dsn().startswith(("postgres://", "postgresql://"))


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


class _SqliteCursorWrapper:
    def __init__(self, cursor):
        self._cur = cursor
        self._returning_id = None

    def execute(self, sql, params=None):
        self._returning_id = None
        sql = sql.replace("public.", "")
        if "RETURNING ID" in sql.upper():
            sql = re.sub(r"\s+RETURNING\s+id\b", "", sql, flags=re.I)
            self._cur.execute(sql, params if params is not None else ())
            self._returning_id = self._cur.lastrowid
        else:
            self._cur.execute(sql, params if params is not None else ())
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def lastrowid(self):
        return self._returning_id if self._returning_id is not None else self._cur.lastrowid

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _SqliteConnectionWrapper:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return _SqliteCursorWrapper(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None:
                self._conn.rollback()
        finally:
            self.close()
        return False

    def __getattr__(self, name):
        return getattr(self._conn, name)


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
    if not _is_postgres():
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        with _SqliteConnectionWrapper(conn) as wrapped:
            yield wrapped
        return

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

    pool = get_pg_pool(dsn)
    if pool is not None:
        with pool.connection() as conn:
            wrapped = _PgConnectionWrapper(conn, True, managed_externally=True)
            try:
                yield wrapped
            finally:
                _rollback_if_intrans(conn, True)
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


def ensure_columns(cur, table_name, expected_cols):
    tbl_q = _quote_ident(table_name)
    if not _is_postgres():
        existing = {r[1] for r in cur.execute(f"PRAGMA table_info({tbl_q})").fetchall()}
        for col_name, col_def in expected_cols.items():
            col_q = _quote_ident(col_name)
            if col_name not in existing:
                cur.execute(f"ALTER TABLE {tbl_q} ADD COLUMN {col_q} {col_def}")
        return

    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = %s
        """,
        (table_name,),
    )
    existing = {row["column_name"] for row in cur.fetchall()}
    for col_name, col_def in expected_cols.items():
        col_q = _quote_ident(col_name)
        if col_name not in existing:
            cur.execute(f"ALTER TABLE public.{tbl_q} ADD COLUMN {col_q} {col_def}")


@st.cache_resource
def init_db():
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            if not _is_postgres():
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS stok_cikis_belgeleri (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        belge_no TEXT UNIQUE NOT NULL,
                        belge_turu TEXT DEFAULT 'Satış Faturası',
                        islem_tarihi TEXT NOT NULL,
                        vade_tarihi TEXT,
                        cari_id INTEGER,
                        cari_unvan TEXT,
                        ara_toplam REAL DEFAULT 0,
                        kdv_orani REAL DEFAULT 0,
                        kdv_tutari REAL DEFAULT 0,
                        genel_toplam REAL DEFAULT 0,
                        durum TEXT DEFAULT 'STOK DÜŞÜLDÜ',
                        olusturma_zamani TEXT
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS stok_cikis_kalemleri (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        belge_id INTEGER NOT NULL,
                        stok_id INTEGER,
                        stok_kodu TEXT,
                        stok_adi TEXT NOT NULL,
                        birim TEXT DEFAULT 'm²',
                        miktar REAL NOT NULL,
                        birim_fiyat REAL NOT NULL,
                        tutar REAL NOT NULL
                    )
                    """
                )
                conn.commit()
                return

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS public.stok_cikis_belgeleri (
                    id BIGSERIAL PRIMARY KEY,
                    belge_no TEXT UNIQUE NOT NULL,
                    belge_turu TEXT NOT NULL DEFAULT 'Satış Faturası',
                    islem_tarihi DATE NOT NULL DEFAULT CURRENT_DATE,
                    vade_tarihi DATE,
                    cari_id BIGINT REFERENCES public.cariler(id) ON DELETE SET NULL,
                    cari_unvan TEXT,
                    ara_toplam NUMERIC(14, 2) DEFAULT 0,
                    kdv_orani NUMERIC(6, 2) DEFAULT 0,
                    kdv_tutari NUMERIC(14, 2) DEFAULT 0,
                    genel_toplam NUMERIC(14, 2) DEFAULT 0,
                    durum TEXT DEFAULT 'STOK DÜŞÜLDÜ',
                    olusturma_zamani TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS public.stok_cikis_kalemleri (
                    id BIGSERIAL PRIMARY KEY,
                    belge_id BIGINT NOT NULL REFERENCES public.stok_cikis_belgeleri(id) ON DELETE CASCADE,
                    stok_id BIGINT REFERENCES public.stok_kartlari(id) ON DELETE SET NULL,
                    stok_kodu TEXT,
                    stok_adi TEXT NOT NULL,
                    birim TEXT DEFAULT 'm²',
                    miktar NUMERIC(14, 3) NOT NULL DEFAULT 0,
                    birim_fiyat NUMERIC(14, 2) NOT NULL DEFAULT 0,
                    tutar NUMERIC(14, 2) NOT NULL DEFAULT 0
                )
                """
            )
            conn.commit()
        except Exception as e:
            conn.rollback()
            st.error(f"Stok Çıkış veritabanı hatası: {e}")
            raise
        finally:
            cur.close()


def format_tr(val):
    try:
        num = float(val or 0.0)
    except (ValueError, TypeError):
        num = 0.0
    formatted = f"{num:,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def metni_sayiya_cevir(deger: str) -> float:
    if not deger or not str(deger).strip():
        return 0.0
    ham = str(deger).strip()
    if "," in ham:
        parcalar = ham.split(",", 1)
        tam_kisim = re.sub(r"[^\d]", "", parcalar[0]) or "0"
        kurus_kisim = re.sub(r"[^\d]", "", parcalar[1])[:2]
        if kurus_kisim:
            return float(f"{tam_kisim}.{kurus_kisim}")
        return float(tam_kisim)
    if "." in ham:
        nokta_parcalar = ham.split(".")
        if len(nokta_parcalar) == 2 and nokta_parcalar[1].isdigit() and len(nokta_parcalar[1]) in (1, 2):
            tam_kisim = nokta_parcalar[0] or "0"
            return float(f"{tam_kisim}.{nokta_parcalar[1]}")
        if all(p.isdigit() for p in nokta_parcalar):
            return float("".join(nokta_parcalar))
    temiz = re.sub(r"[^\d]", "", ham)
    return float(temiz) if temiz else 0.0


def sayiyi_metne_cevir(sayi: float) -> str:
    if sayi is None or float(sayi) == 0.0:
        return "0,00"
    return f"{float(sayi):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def normalize_birim(birim):
    b = str(birim or "").strip()
    if b in BIRIM_SECENEKLERI:
        return b
    b_low = tr_lower(b)
    for sec in BIRIM_SECENEKLERI:
        if tr_lower(sec) == b_low:
            return sec
    return "m²"


def _tarih_tr(iso_str):
    if not iso_str:
        return "-"
    try:
        return datetime.strptime(str(iso_str)[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return str(iso_str)


def canli_para_formati_aktif_et():
    components.html(
        r"""
        <script>
        (function() {
            const parentWin = window.parent;
            const doc = parentWin.document;

            function etiketMetni(input) {
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                return lbl ? lbl.textContent : "";
            }

            function kdvKutusuMu(input) {
                return etiketMetni(input).includes("KDV");
            }

            function nativeInputSet(input, value) {
                const proto = parentWin.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) setter.call(input, value);
                else input.value = value;
                if (input._valueTracker) input._valueTracker.setValue("");
                input.dispatchEvent(new parentWin.Event("input", { bubbles: true }));
            }

            function degeriFormatla(rawVal, blurTamamla = false, sadeceIkiRakam = false) {
                if (sadeceIkiRakam) return String(rawVal || "").replace(/\D/g, "").slice(0, 2);
                let val = String(rawVal || "").replace(/[^0-9.,]/g, "");
                if (!val) return "";
                const virgulIndex = val.lastIndexOf(",");
                if (virgulIndex !== -1) {
                    const tamKisim = val.slice(0, virgulIndex);
                    let kurusRakam = val.slice(virgulIndex + 1).replace(/\D/g, "").slice(0, 2);
                    let safRakam = tamKisim.replace(/\D/g, "");
                    if (safRakam.length > 1 && safRakam.startsWith("0")) safRakam = safRakam.replace(/^0+/, "") || "0";
                    const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                    if (blurTamamla) return (formatliTam || "0") + "," + kurusRakam.padEnd(2, "0");
                    return (safRakam || kurusRakam) ? ((formatliTam || "0") + "," + kurusRakam) : "0,";
                }
                let safRakam = val.replace(/\D/g, "");
                if (!safRakam) return "";
                if (safRakam.length > 1 && safRakam.startsWith("0")) safRakam = safRakam.replace(/^0+/, "") || "0";
                const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                return blurTamamla ? (formatliTam + ",00") : formatliTam;
            }

            function formatlaKutuyu(input, blurTamamla = false, sadeceIkiRakam = false) {
                if (!input) return;
                const eskiDeger = input.value;
                const yeniDeger = degeriFormatla(eskiDeger, blurTamamla, sadeceIkiRakam);
                if (eskiDeger === yeniDeger) return;
                const oncesiNokta = (eskiDeger.slice(0, input.selectionStart || 0).match(/\./g) || []).length;
                nativeInputSet(input, yeniDeger);
                if (doc.activeElement === input && !sadeceIkiRakam) {
                    try {
                        const sonrasiNokta = (yeniDeger.match(/\./g) || []).length;
                        const fark = sonrasiNokta - oncesiNokta;
                        const pos = Math.max(0, Math.min(yeniDeger.length, (input.selectionStart || yeniDeger.length) + fark));
                        input.setSelectionRange(pos, pos);
                    } catch (_) {}
                }
            }

            function formatlaOlay(e) {
                if (!e || e.isTrusted === false) return;
                const inp = e.target;
                const kdvMi = kdvKutusuMu(inp);
                const blurTamamla = !kdvMi && (e.type === "change" || e.type === "blur");
                formatlaKutuyu(inp, blurTamamla, kdvMi);
            }

            function bagla() {
                const kutular = doc.querySelectorAll(
                    'div[data-testid="stTextInput"] input[placeholder="0,00"], div[data-testid="stTextInput"] input[placeholder="00"]'
                );
                kutular.forEach(input => {
                    const kdvMi = kdvKutusuMu(input);
                    input.setAttribute("inputmode", kdvMi ? "numeric" : "decimal");
                    input.style.textOverflow = "clip";
                    if (kdvMi) input.setAttribute("maxlength", "2");
                    else input.removeAttribute("maxlength");
                    if (!input.dataset.formatBagli) {
                        input.dataset.formatBagli = "true";
                        input.addEventListener("input", formatlaOlay);
                        input.addEventListener("change", formatlaOlay);
                        input.addEventListener("blur", formatlaOlay);
                    }
                });
            }

            bagla();
            const observer = new MutationObserver(bagla);
            observer.observe(doc.body, { childList: true, subtree: true });
            setInterval(bagla, 800);
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def cikis_oneri_listesini_aktif_et(cariler, stoklar):
    cari_veri = [
        {"ad": str(c.get("unvan") or ""), "kod": str(c.get("cari_kodu") or "")}
        for c in cariler if c.get("unvan")
    ]
    stok_veri = [
        {"ad": str(s.get("stok_adi") or ""), "kod": str(s.get("stok_kodu") or ""), "birim": normalize_birim(s.get("birim"))}
        for s in stoklar if s.get("stok_adi")
    ]
    veri = json.dumps({"cari": cari_veri, "stok": stok_veri}, ensure_ascii=False).replace("<", "\\u003c")
    html_code = r"""
<script>
(function () {
  const win = window.parent;
  const doc = win.document;
  const veri = __VERI__;
  const sahip = 'cikis-eslesik-oneri-sayisal';
  if (win[sahip] && win[sahip].temizle) win[sahip].temizle();
  const kontrol = new AbortController();
  const durum = {veri, temizle: () => {kontrol.abort(); kapat();}};
  win[sahip] = durum;
  if (!doc.getElementById('cikis-eslesik-oneri-stil')) {
    const stil = doc.createElement('style');
    stil.id = 'cikis-eslesik-oneri-stil';
    stil.textContent = `.cikis-eslesik-oneri-menu {position:fixed;z-index:99998;background:#2c3e50;border:1px solid #4a587f;border-radius:10px;box-shadow:0 12px 28px #0f172a50;max-height:240px;overflow-y:auto;padding:4px 0;box-sizing:border-box}
    .cikis-eslesik-oneri-satir {display:block;width:100%;padding:8px 12px;border:0;border-bottom:1px solid #ffffff18;background:transparent;color:#fff;text-align:left;cursor:pointer;font:12.5px sans-serif}
    .cikis-eslesik-oneri-satir:hover,.cikis-eslesik-oneri-satir:focus {background:#164e63;outline:2px solid #80d0dd}
    .cikis-eslesik-oneri-alt {display:block;color:#cbd5e1;font-size:11px;margin-top:2px}`;
    doc.head.appendChild(stil);
  }
  const wrap = el => el && el.closest?.('div[data-testid="stTextInput"]');
  const etiket = el => wrap(el)?.querySelector('label')?.textContent?.trim() || '';
  const tur = el => {
    const t = etiket(el);
    if (t.includes('Müşteri / Cari')) return 'cari';
    if (t.includes('Ürün Adı')) return 'stok';
    return null;
  };
  function ata(el, value) {
    const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set;
    setter.call(el, value);
    if (el._valueTracker) el._valueTracker.setValue('');
    el.dispatchEvent(new win.Event('input', {bubbles:true}));
    el.dispatchEvent(new win.Event('change', {bubbles:true}));
  }
  function kapat() {doc.getElementById('cikis-eslesik-oneri-aktif')?.remove();}
  function kucuk(v) {return String(v || '').replace(/İ/g,'i').replace(/I/g,'ı').toLocaleLowerCase('tr-TR');}
  const kisaltmalar = {
    'a.ş':'A.Ş.','a.ş.':'A.Ş.','a.s':'A.Ş.','a.s.':'A.Ş.',
    'aş':'A.Ş.','as':'A.Ş.','ltd':'Ltd.','ltd.':'Ltd.',
    'şti':'Şti.','şti.':'Şti.','sti':'Şti.','sti.':'Şti.',
    'koop':'Koop.','koop.':'Koop.','san':'San.','san.':'San.',
    'tic':'Tic.','tic.':'Tic.'
  };
  function kelimeBuyut(parca) {
    const k = kucuk(parca);
    if (!k) return '';
    if (Object.prototype.hasOwnProperty.call(kisaltmalar,k)) return kisaltmalar[k];
    return (k[0] === 'i' ? 'İ' : k[0] === 'ı' ? 'I' : k[0].toLocaleUpperCase('tr-TR')) + k.slice(1);
  }
  function baslik(v) {
    return String(v || '').split(/(\s+)/).map(parca =>
      parca.trim() ? parca.split('-').map(kelimeBuyut).join('-') : parca
    ).join('');
  }
  function birimSeciminiGuncelle(birim) {
    if (!birim) return;
    const secimler = Array.from(doc.querySelectorAll('[data-testid="stSelectbox"]'));
    const alan = secimler.find(x => x.querySelector('label')?.textContent?.includes('Birim'));
    const input = alan?.querySelector('input');
    if (!input || input.value === birim) return;
    input.focus();
    const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set;
    setter.call(input, birim);
    input.dispatchEvent(new win.Event('input', {bubbles:true}));
    const sec = Array.from(doc.querySelectorAll('[role="option"]')).find(x => x.textContent.trim() === birim);
    if (sec) sec.click();
    else input.dispatchEvent(new win.KeyboardEvent('keydown', {key:'Enter',bubbles:true}));
  }
  function oneriGoster(el) {
    kapat();
    const t=tur(el), q=kucuk(el.value).trim();
    if (!t || !q) return;
    const list=(durum.veri[t] || []).filter(x => kucuk(x.ad).includes(q) || kucuk(x.kod).includes(q)).slice(0,8);
    if (!list.length) return;
    const r=el.getBoundingClientRect();
    const menu=doc.createElement('div');menu.id='cikis-eslesik-oneri-aktif';menu.className='cikis-eslesik-oneri-menu';
    const w=Math.min(Math.max(r.width,240),doc.documentElement.clientWidth-16);
    menu.style.width=w+'px'; menu.style.left=Math.max(8,Math.min(r.left,doc.documentElement.clientWidth-w-8))+'px';
    menu.style.top=(r.bottom+4)+'px';
    for (const x of list) {
      const b=doc.createElement('button');b.type='button';b.className='cikis-eslesik-oneri-satir';
      const title=doc.createElement('strong');title.textContent=x.ad;
      const sub=doc.createElement('span');sub.className='cikis-eslesik-oneri-alt';sub.textContent=t==='stok' ? [x.kod,x.birim].filter(Boolean).join(' • ') : (x.kod || 'Cari Kart');
      b.append(title,sub);
      b.addEventListener('pointerdown',e => e.preventDefault());
      b.addEventListener('click',() => {ata(el,baslik(x.ad));if(t==='stok') birimSeciminiGuncelle(x.birim);kapat();});
      menu.appendChild(b);
    }
    doc.body.appendChild(menu);
  }
  doc.addEventListener('focusin', e => {if (tur(e.target)) oneriGoster(e.target);}, {signal:kontrol.signal});
  doc.addEventListener('input', e => {
    const el=e.target;
    if (!tur(el) || !e.isTrusted) return;
    if ((e.inputType || '').startsWith('delete') || e.inputType === 'historyUndo') { kapat(); return; }
    if (!e.isComposing) {
      const once=el.selectionStart;
      const yeni=baslik(el.value);
      if (yeni !== el.value) {
        ata(el,yeni);
        try {el.setSelectionRange(once,once);} catch (_) {}
      }
    }
    oneriGoster(el);
  }, {signal:kontrol.signal});
  doc.addEventListener('focusout',e => {
    if (tur(e.target)) {
      const el = e.target;
      const yeni = baslik(el.value);
      if (yeni && yeni !== el.value) ata(el, yeni);
      setTimeout(() => {if (win[sahip] === durum && !doc.getElementById('cikis-eslesik-oneri-aktif')?.contains(doc.activeElement)) kapat();},150);
    }
  }, {signal:kontrol.signal});
  doc.addEventListener('pointerdown',e => {
    const menu=doc.getElementById('cikis-eslesik-oneri-aktif');
    if (menu && !menu.contains(e.target) && !tur(e.target)) kapat();
  }, {capture:true,signal:kontrol.signal});
  win.addEventListener('scroll',kapat,{capture:true,signal:kontrol.signal});
  if (tur(doc.activeElement)) oneriGoster(doc.activeElement);
})();
</script>
""".replace("__VERI__", veri)
    components.html(html_code, height=0, width=0)


def sonraki_cikis_belge_no(faturasiz=False):
    prefix = "FIS" if faturasiz else "STS"
    yil = date.today().year
    like_pattern = f"{prefix}-{yil}-%"
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                "SELECT belge_no FROM stok_cikis_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1",
                (like_pattern,),
            )
            row = cur.fetchone()
        finally:
            cur.close()
    sira = 1
    if row and row["belge_no"]:
        parts = str(row["belge_no"]).split("-")
        if len(parts) == 3 and parts[2].isdigit():
            sira = int(parts[2]) + 1
    return f"{prefix}-{yil}-{sira:04d}"


@st.cache_data(ttl=300)
def get_cariler():
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                """
                SELECT id, COALESCE(cari_kodu, '') AS cari_kodu, unvan,
                       COALESCE(grup, 'Müşteri') AS grup, COALESCE(bakiye, 0.0) AS bakiye
                FROM cariler
                ORDER BY CASE WHEN COALESCE(grup, '') LIKE '%Müşter%' THEN 0 ELSE 1 END, unvan ASC
                """
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            cur.close()


@st.cache_data(ttl=300)
def get_stoklar():
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                """
                SELECT id, COALESCE(stok_kodu, '') AS stok_kodu, stok_adi,
                       COALESCE(birim, 'm²') AS birim, COALESCE(miktar, 0.0) AS miktar,
                       COALESCE(satis_fiyati, 0.0) AS satis_fiyati
                FROM stok_kartlari
                ORDER BY stok_adi ASC
                """
            )
            return [dict(r) for r in cur.fetchall()]
        finally:
            cur.close()


@st.cache_data(ttl=300)
def get_ozet_ve_gecmis():
    bugun_str = date.today().strftime("%Y-%m-%d")
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                """
                SELECT COALESCE(SUM(genel_toplam), 0) AS bugun_cikis
                FROM public.stok_cikis_belgeleri
                WHERE islem_tarihi = ?
                """,
                (bugun_str,),
            )
            row = cur.fetchone()
            bugun_cikis = float(dict(row or {}).get("bugun_cikis") or 0)

            cur.execute(
                """
                SELECT COUNT(*) AS belge_adedi, COALESCE(SUM(genel_toplam), 0) AS genel_toplam
                FROM public.stok_cikis_belgeleri
                """
            )
            row_all = dict(cur.fetchone() or {})
            belge_adedi = int(row_all.get("belge_adedi") or 0)
            genel_toplam = float(row_all.get("genel_toplam") or 0)

            cur.execute(
                """
                SELECT id, belge_no, belge_turu, islem_tarihi, vade_tarihi,
                       cari_id, cari_unvan, ara_toplam, kdv_orani, kdv_tutari, genel_toplam, durum
                FROM stok_cikis_belgeleri
                ORDER BY id DESC
                """
            )
            belgeler = [dict(r) for r in cur.fetchall()]

            kalem_map = {}
            if belgeler:
                belge_idler = [int(b["id"]) for b in belgeler]
                placeholders = ", ".join("?" for _ in belge_idler)
                cur.execute(
                    f"""
                    SELECT belge_id, stok_adi, miktar, birim, birim_fiyat, tutar
                    FROM stok_cikis_kalemleri
                    WHERE belge_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    tuple(belge_idler),
                )
                for k_row in cur.fetchall():
                    kr = dict(k_row)
                    b_id = int(kr["belge_id"])
                    kalem_map.setdefault(b_id, []).append(kr)

            for b in belgeler:
                b["kalemler"] = kalem_map.get(int(b["id"]), [])

            return bugun_cikis, belge_adedi, genel_toplam, belgeler
        finally:
            cur.close()


def get_cikis_belge_detay(belge_id):
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT * FROM stok_cikis_belgeleri WHERE id = ?", (belge_id,))
            belge_row = cur.fetchone()
            if not belge_row:
                return None, []
            cur.execute(
                """
                SELECT stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                FROM stok_cikis_kalemleri
                WHERE belge_id = ?
                ORDER BY id ASC
                """,
                (belge_id,),
            )
            kalemler = [dict(r) for r in cur.fetchall()]
            return dict(belge_row), kalemler
        finally:
            cur.close()


def _cikis_etkilerini_geri_al(cur, belge_id):
    cur.execute("SELECT cari_id, genel_toplam FROM stok_cikis_belgeleri WHERE id = ?", (belge_id,))
    eski_belge = cur.fetchone()
    if not eski_belge:
        return set(), set()
    stok_idler = set()
    cari_idler = set()
    cur.execute("SELECT stok_id, miktar FROM stok_cikis_kalemleri WHERE belge_id = ?", (belge_id,))
    for k in cur.fetchall():
        if k["stok_id"]:
            stok_idler.add(int(k["stok_id"]))
            cur.execute(
                "UPDATE stok_kartlari SET miktar = COALESCE(miktar, 0.0) + ? WHERE id = ?",
                (float(k["miktar"] or 0.0), k["stok_id"]),
            )
    if eski_belge["cari_id"]:
        cari_idler.add(int(eski_belge["cari_id"]))
        cur.execute(
            "UPDATE cariler SET bakiye = COALESCE(bakiye, 0.0) - ? WHERE id = ?",
            (float(eski_belge["genel_toplam"] or 0.0), eski_belge["cari_id"]),
        )
    return stok_idler, cari_idler


def _cari_kaydi_al_veya_olustur(cur, cari_unvan_temiz):
    if not cari_unvan_temiz or tr_lower(cari_unvan_temiz) == "perakende müşteri":
        return None, "Perakende Müşteri"

    cur.execute("SELECT id, unvan FROM cariler")
    for row in cur.fetchall():
        if tr_lower(row["unvan"]) == tr_lower(cari_unvan_temiz):
            return int(row["id"]), baslik_harfleri_buyut(row["unvan"])

    cur.execute("SELECT COALESCE(MAX(id), 0) + 1 AS sira FROM cariler")
    sira = int(dict(cur.fetchone() or {}).get("sira") or 1)
    while True:
        aday_kod = f"CRI-{sira:04d}"
        cur.execute("SELECT 1 FROM cariler WHERE cari_kodu = ? LIMIT 1", (aday_kod,))
        if not cur.fetchone():
            cari_kodu = aday_kod
            break
        sira += 1

    cur.execute(
        """
        INSERT INTO cariler (cari_kodu, unvan, grup, bakiye)
        VALUES (?, ?, 'Müşteri', 0.0)
        RETURNING id
        """,
        (cari_kodu, cari_unvan_temiz),
    )
    return int(dict(cur.fetchone() or {})["id"]), cari_unvan_temiz


def _stok_satis_kontrol_et(cur, kalem, eski_belge_miktarlari=None):
    stok_adi_temiz = baslik_harfleri_buyut(kalem.get("stok_adi"))
    istenilen_miktar = float(kalem.get("miktar") or 0.0)
    eski_belge_miktarlari = eski_belge_miktarlari or {}

    if not stok_adi_temiz:
        raise ValueError("Lütfen ürün adını girin.")

    secili_stok = None
    if kalem.get("stok_id"):
        cur.execute("SELECT id, stok_kodu, stok_adi, birim, miktar FROM stok_kartlari WHERE id = ?", (int(kalem["stok_id"]),))
        row = cur.fetchone()
        if row:
            secili_stok = dict(row)

    if secili_stok is None:
        cur.execute("SELECT id, stok_kodu, stok_adi, birim, miktar FROM stok_kartlari")
        for row in cur.fetchall():
            if tr_lower(row["stok_adi"]) == tr_lower(stok_adi_temiz):
                secili_stok = dict(row)
                break

    if secili_stok is None:
        raise ValueError(f"'{stok_adi_temiz}' adlı ürün stok kartlarında bulunamadı! Satış yapabilmek için önce stok kartı oluşturmalısınız.")

    stok_id = int(secili_stok["id"])
    gercek_stok_adi = baslik_harfleri_buyut(secili_stok["stok_adi"])
    birim_str = secili_stok.get("birim") or kalem.get("birim") or "m²"
    veritabani_stok = float(secili_stok.get("miktar") or 0.0)
    kullanilabilir_stok = veritabani_stok + float(eski_belge_miktarlari.get(stok_id, 0.0))

    if istenilen_miktar > kullanilabilir_stok:
        raise ValueError(
            f"'{gercek_stok_adi}' için yetersiz stok! "
            f"(Mevcut Stok: {format_tr(kullanilabilir_stok)} {birim_str}, İstenen: {format_tr(istenilen_miktar)} {birim_str})"
        )

    return stok_id, gercek_stok_adi, secili_stok.get("stok_kodu") or ""


def _kalem_ekle_stok_kontrol_et(urun_sorgu, miktar_val, mevcut_kalemler, secili_stok=None):
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            stok_id, gercek_stok_adi, stok_kodu = _stok_satis_kontrol_et(
                cur,
                {
                    "stok_id": secili_stok["id"] if secili_stok else None,
                    "stok_adi": urun_sorgu,
                    "miktar": miktar_val,
                },
            )
            cur.execute("SELECT birim, miktar FROM stok_kartlari WHERE id = ?", (stok_id,))
            s_row = dict(cur.fetchone() or {})
            mevcut_stok = float(s_row.get("miktar") or 0.0)
            birim_str = s_row.get("birim") or "m²"

            onceki_toplam = 0.0
            for k in mevcut_kalemler:
                eslesme = (
                    (k.get("stok_id") is not None and int(k["stok_id"]) == stok_id)
                    or tr_lower(k.get("stok_adi") or "") == tr_lower(gercek_stok_adi)
                )
                if eslesme:
                    onceki_toplam += float(k.get("miktar") or 0.0)

            if onceki_toplam + float(miktar_val) > mevcut_stok:
                raise ValueError(
                    f"'{gercek_stok_adi}' için yetersiz stok! "
                    f"(Mevcut Stok: {format_tr(mevcut_stok)} {birim_str}, "
                    f"Listedeki: {format_tr(onceki_toplam)} {birim_str}, İstenen: {format_tr(miktar_val)} {birim_str})"
                )
            return stok_id, gercek_stok_adi, stok_kodu
        finally:
            cur.close()


def _is_pg_unique_violation(exc: Exception) -> bool:
    unique_types = []
    if pg3_errors is not None:
        unique_types.append(pg3_errors.UniqueViolation)
    if pg2_errors is not None:
        unique_types.append(pg2_errors.UniqueViolation)
    if unique_types and isinstance(exc, tuple(unique_types)):
        return True
    sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    return str(sqlstate or "") == "23505"


def cikis_belgesini_veritabanina_kaydet(
    belge_no,
    faturasiz,
    islem_tarihi,
    vade_tarihi,
    cari_id,
    cari_unvan,
    kalemler,
    kdv_orani,
    duzenlenen_id=None,
):
    cari_unvan_temiz = baslik_harfleri_buyut(cari_unvan) or "Perakende Müşteri"
    hazir_kalemler = [{**k, "stok_adi": baslik_harfleri_buyut(k.get("stok_adi"))} for k in kalemler]
    efektif_kdv = 0.0 if faturasiz else float(kdv_orani or 0.0)
    ara_toplam = sum(float(k["tutar"]) for k in hazir_kalemler)
    kdv_tutari = round(ara_toplam * (efektif_kdv / 100.0), 2)
    genel_toplam = round(ara_toplam + kdv_tutari, 2)
    belge_turu = "Faturasız Satış Fişi" if faturasiz else "Satış Faturası"
    vade_str = vade_tarihi.strftime("%Y-%m-%d") if vade_tarihi else islem_tarihi.strftime("%Y-%m-%d")

    with get_connection() as conn:
        cur = conn.cursor()
        try:
            hedef_cari_id, hedef_cari_unvan = _cari_kaydi_al_veya_olustur(cur, cari_unvan_temiz)
            if hedef_cari_id is None and cari_id:
                cur.execute("SELECT id, unvan FROM cariler WHERE id = ?", (int(cari_id),))
                c_row = cur.fetchone()
                if c_row:
                    hedef_cari_id = int(c_row["id"])
                    hedef_cari_unvan = baslik_harfleri_buyut(c_row["unvan"])

            eski_belge_miktarlari = {}
            if duzenlenen_id is not None:
                cur.execute("SELECT stok_id, miktar FROM stok_cikis_kalemleri WHERE belge_id = ?", (duzenlenen_id,))
                for ek in cur.fetchall():
                    if ek["stok_id"]:
                        sid = int(ek["stok_id"])
                        eski_belge_miktarlari[sid] = eski_belge_miktarlari.get(sid, 0.0) + float(ek["miktar"] or 0.0)

            cozumlenen_kalemler = []
            for k in hazir_kalemler:
                s_id, s_ad, s_kod = _stok_satis_kontrol_et(cur, k, eski_belge_miktarlari)
                cozumlenen_kalemler.append({**k, "stok_id": s_id, "stok_adi": s_ad, "stok_kodu": s_kod})

            if duzenlenen_id is not None:
                _cikis_etkilerini_geri_al(cur, duzenlenen_id)
                cur.execute("DELETE FROM stok_cikis_kalemleri WHERE belge_id = ?", (duzenlenen_id,))
                cur.execute(
                    """
                    UPDATE stok_cikis_belgeleri
                    SET belge_no = ?, belge_turu = ?, islem_tarihi = ?, vade_tarihi = ?,
                        cari_id = ?, cari_unvan = ?, ara_toplam = ?, kdv_orani = ?,
                        kdv_tutari = ?, genel_toplam = ?, durum = 'STOK DÜŞÜLDÜ'
                    WHERE id = ?
                    """,
                    (
                        belge_no, belge_turu, islem_tarihi.strftime("%Y-%m-%d"), vade_str,
                        hedef_cari_id, hedef_cari_unvan, round(ara_toplam, 2), efektif_kdv,
                        kdv_tutari, genel_toplam, duzenlenen_id,
                    ),
                )
                belge_id = duzenlenen_id
                mesaj_ek = "güncellendi"
            else:
                cur.execute(
                    """
                    INSERT INTO stok_cikis_belgeleri (
                        belge_no, belge_turu, islem_tarihi, vade_tarihi,
                        cari_id, cari_unvan, ara_toplam, kdv_orani,
                        kdv_tutari, genel_toplam, durum, olusturma_zamani
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'STOK DÜŞÜLDÜ', ?)
                    RETURNING id
                    """,
                    (
                        belge_no, belge_turu, islem_tarihi.strftime("%Y-%m-%d"), vade_str,
                        hedef_cari_id, hedef_cari_unvan, round(ara_toplam, 2), efektif_kdv,
                        kdv_tutari, genel_toplam, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    ),
                )
                belge_id = int(dict(cur.fetchone() or {})["id"])
                mesaj_ek = "kaydedildi"

            for k in cozumlenen_kalemler:
                cur.execute(
                    """
                    INSERT INTO stok_cikis_kalemleri (
                        belge_id, stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        belge_id, k["stok_id"], k["stok_kodu"], k["stok_adi"],
                        k["birim"], float(k["miktar"]), float(k["birim_fiyat"]), float(k["tutar"]),
                    ),
                )
                if k["stok_id"]:
                    cur.execute(
                        """
                        UPDATE stok_kartlari
                        SET stok_adi = ?, miktar = COALESCE(miktar, 0.0) - ?, satis_fiyati = ?
                        WHERE id = ?
                        """,
                        (k["stok_adi"], float(k["miktar"]), float(k["birim_fiyat"]), k["stok_id"]),
                    )

            if hedef_cari_id:
                cur.execute(
                    "UPDATE cariler SET bakiye = COALESCE(bakiye, 0.0) + ? WHERE id = ?",
                    (genel_toplam, hedef_cari_id),
                )

            conn.commit()
            get_cariler.clear()
            get_stoklar.clear()
            get_ozet_ve_gecmis.clear()
            return True, f"{belge_no} başarıyla {mesaj_ek}; stok ve cari aynı veritabanında güncellendi."
        except ValueError as val_err:
            conn.rollback()
            return False, str(val_err)
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            hata = str(exc)
            if "stok_cikis_belgeleri.belge_no" in hata:
                return False, f"{belge_no} belge numarası zaten kayıtlı. Lütfen yeni numara girin."
            return False, f"Veritabanı kısıt hatası ({belge_no}): {hata}"
        except Exception as exc:
            conn.rollback()
            hata = str(exc)
            if _is_pg_unique_violation(exc) or "unique" in hata.lower() or "duplicate" in hata.lower():
                return False, f"{belge_no} belge numarası zaten kayıtlı. Lütfen yeni numara girin."
            return False, f"Kayıt sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def cikis_belgesini_veritabanindan_sil(belge_id):
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT belge_no FROM stok_cikis_belgeleri WHERE id = ?", (belge_id,))
            row = cur.fetchone()
            belge_no = row["belge_no"] if row else "Belge"
            _cikis_etkilerini_geri_al(cur, belge_id)
            cur.execute("DELETE FROM stok_cikis_kalemleri WHERE belge_id = ?", (belge_id,))
            cur.execute("DELETE FROM stok_cikis_belgeleri WHERE id = ?", (belge_id,))
            conn.commit()
            get_cariler.clear()
            get_stoklar.clear()
            get_ozet_ve_gecmis.clear()
            return True, f"{belge_no} silindi; stok ve cari etkileri geri alındı."
        except Exception as exc:
            conn.rollback()
            return False, f"Silme sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def _belge_detay_icerigi_ciz(belge):
    cari_ad = _html_escape(baslik_harfleri_buyut(belge.get("cari_unvan") or "Perakende Müşteri"))
    belge_tur = _html_escape((belge.get("belge_turu") or "Satış Faturası").upper())
    tarih = _html_escape(_tarih_tr(belge.get("islem_tarihi")))
    no = _html_escape(belge.get("belge_no") or "-")
    durum = _html_escape(belge.get("durum") or "STOK DÜŞÜLDÜ")
    kdv_orani_b = format_tr(belge.get("kdv_orani") or 0.0)
    ara_top_b = format_tr(belge.get("ara_toplam") or 0.0)
    kdv_tut_b = format_tr(belge.get("kdv_tutari") or 0.0)
    genel_top_b = format_tr(belge.get("genel_toplam") or 0.0)

    kalem_satirlari_html = "".join(
        f'<tr><td><b>{_html_escape(baslik_harfleri_buyut(k.get("stok_adi") or "-"))}</b></td>'
        f'<td>{format_tr(k.get("miktar"))} {_html_escape(k.get("birim") or "")} × ₺ {format_tr(k.get("birim_fiyat"))}</td>'
        f'<td>₺ {format_tr(k.get("tutar"))}</td></tr>'
        for k in (belge.get("kalemler") or [])
    ) or '<tr><td colspan="3">Kalem bulunamadı.</td></tr>'

    st.markdown(
        f"""
        <div class="sg-detay-panel">
          <div class="sg-detay-baslik"><span>{belge_tur}</span><span>İşlem: {tarih}</span></div>
          <div class="sg-detay-bilgi"><span>Belge No: <b>{no}</b></span><span style="color:#0f766e"><b>{durum}</b></span></div>
          <div class="sg-detay-bilgi"><span>Cari: <b>{cari_ad}</b></span></div>
          <div class="sg-detay-cizgi"></div>
          <table class="sg-detay-tablo"><thead><tr><th>Ürün / Kalem</th><th>Miktar × Fiyat</th><th>Tutar</th></tr></thead><tbody>{kalem_satirlari_html}</tbody></table>
          <table class="sg-detay-ozet"><tbody>
            <tr><td>Ara Toplam</td><td>₺ {ara_top_b}</td></tr>
            <tr><td>KDV (%{kdv_orani_b})</td><td>₺ {kdv_tut_b}</td></tr>
            <tr><td>Genel Toplam</td><td>₺ {genel_top_b}</td></tr>
          </tbody></table>
        </div>
        """,
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Belge Kalemleri & Detayı")
    def _cikis_belge_tam_ekran_dialog(belge):
        _belge_detay_icerigi_ciz(belge)

    @st.dialog("Uyarı")
    def _cikis_uyari_dialog(tur, mesaj):
        if tur == "ok":
            st.success(mesaj)
        elif tur == "warn":
            st.warning(mesaj)
        elif tur == "info":
            st.info(mesaj)
        else:
            st.error(mesaj)


def cikis_belge_kalem_tam_ekran_ac(belge):
    if hasattr(st, "dialog"):
        _cikis_belge_tam_ekran_dialog(belge)
    else:
        st.session_state["cikis_tam_ekran_belge"] = belge
        st.rerun()


def cikis_uyari_dialog_ac(tur, mesaj):
    if hasattr(st, "dialog"):
        _cikis_uyari_dialog(tur, mesaj)
    else:
        st.session_state["cikis_uyari_ekran"] = (tur, mesaj)
        st.rerun()


def apply_styles():
    st.markdown(
        """
        <style>
        *, *::before, *::after { box-sizing: border-box !important; }
        html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; background-color: #f4f6f8; }
        .main .block-container { padding-bottom: 5.5rem !important; }
        input, select, textarea { font-size: 16px !important; }
        div[data-testid="stVerticalBlock"] > div { gap: 0.42rem; }
        div[data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: nowrap !important; align-items: center !important; width: 100% !important; max-width: 100% !important; gap: 0.35rem !important; }
        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] { flex: 1 1 0% !important; width: 0 !important; min-width: 0 !important; max-width: 100% !important; }
        div[data-testid="stHorizontalBlock"]:has(.kalem-satir) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has(.kalem-satir) > div[data-testid="stColumn"]:last-child { display: flex !important; justify-content: flex-end !important; flex: 0 0 48px !important; width: 48px !important; min-width: 48px !important; max-width: 48px !important; }
        div[data-testid="stHorizontalBlock"]:has(.kalem-satir) > div[data-testid="column"]:last-child button { width: 42px !important; min-width: 42px !important; max-width: 42px !important; height: 30px !important; min-height: 30px !important; padding: 0 !important; }
        div[data-testid="stTextInput"], div[data-testid="stDateInput"], div[data-testid="stSelectbox"], div[data-baseweb="input"], div[data-baseweb="select"] { width: 100% !important; max-width: 100% !important; min-width: 0 !important; }
        div[data-testid="stToggle"] { display: flex !important; justify-content: flex-end !important; align-items: center !important; width: 100% !important; }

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

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cikis_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cikis_liste_gorunum"]) > div[data-testid="stColumn"]:first-child { flex: 1 1 auto !important; width: auto !important; min-width: 0 !important; }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cikis_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cikis_liste_gorunum"]) > div[data-testid="stColumn"]:last-child { flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important; }

        div.stButton > button[kind="primary"], div.stButton > button[data-testid="stBaseButton-primary"] { background-color: #164e63 !important; border-color: #164e63 !important; color: #ffffff !important; font-weight: 700 !important; border-radius: 8px !important; }
        div.stButton > button[kind="secondary"], div.stButton > button[data-testid="stBaseButton-secondary"], div.stButton > button:disabled { background-color: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important; font-weight: 600 !important; border-radius: 8px !important; }
        div.stButton > button[kind="secondary"], div.stButton > button[data-testid="stBaseButton-secondary"] { height: 30px !important; min-height: 30px !important; padding: 0 6px !important; line-height: 1 !important; }
        div.stButton > button:disabled { color: #94a3b8 !important; cursor: not-allowed !important; }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cikis_kaydet_btn_"]) button { height: 36px !important; min-height: 36px !important; padding: 0 4px !important; font-size: 0.72rem !important; white-space: nowrap !important; }

        .kalem-satir { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 5px 8px; font-size: 0.76rem; color: #1e293b; margin-bottom: 3px; }
        [class*="st-key-cikis_coklu_kalem_"] { background: #ffffff !important; border: 1px solid #cbd5e1 !important; border-left: 4px solid #0F8A72 !important; border-radius: 10px !important; padding: 9px 11px !important; margin-bottom: 6px !important; }
        .coklu-kalem-baslik { font-size: 0.86rem; font-weight: 700; color: #0f172a; display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
        .coklu-kalem-rozet { font-size: 0.68rem; font-weight: 600; color: #334155; background: #e2e8f0; border-radius: 6px; padding: 2px 7px; }
        .coklu-kalem-alt { font-size: 0.76rem; color: #475569; margin-top: 2px; margin-bottom: 8px; }
        .coklu-kalem-tutar { font-weight: 700; color: #0f766e; }

        [class*="st-key-cikis_liste_kart_"] { background: linear-gradient(90deg, #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important; border: 1px solid #cfe2ee !important; border-left: 4px solid #0F8A72 !important; border-radius: 9px !important; padding: 7px 10px !important; min-height: 62px !important; margin-bottom: 5px !important; }
        [class*="st-key-cikis_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] { background: transparent !important; border: 0 !important; padding: 0 !important; }
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_kart_guncelle_"] { display: flex !important; justify-content: flex-end !important; width: 100% !important; }
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_kart_guncelle_"] button { height: 19px !important; min-height: 19px !important; max-height: 19px !important; padding: 0 !important; border: 0 !important; background: transparent !important; color: #087b74 !important; font-size: .78rem !important; font-weight: 800 !important; width: auto !important; }
        .gecmis-tarih { font-size: .69rem !important; color: #64748b !important; text-align: right !important; margin: 6px 0 0 !important; }

        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_sil_"],
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_sil_"] > div,
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_sil_"] div.stButton { display: flex !important; justify-content: flex-start !important; align-items: center !important; width: auto !important; margin-left: 0 !important; margin-right: auto !important; padding-left: 0 !important; }
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_sil_"] button { background: transparent !important; border: none !important; box-shadow: none !important; padding: 2px 0 !important; margin-left: 0 !important; margin-right: auto !important; min-height: 22px !important; height: 22px !important; color: #dc2626 !important; font-size: .72rem !important; font-weight: 700 !important; width: auto !important; justify-content: flex-start !important; text-align: left !important; }
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_sil_"] button:hover,
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_sil_"] button:focus { background: transparent !important; border: none !important; color: #b91c1c !important; box-shadow: none !important; }

        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_duzenle_"] { display: flex !important; justify-content: flex-end !important; width: auto !important; margin-left: auto !important; }
        [class*="st-key-cikis_liste_kart_"] [class*="st-key-cikis_liste_duzenle_"] button { background: transparent !important; border: none !important; box-shadow: none !important; padding: 2px 0 !important; min-height: 22px !important; height: 22px !important; color: #087b74 !important; font-size: .72rem !important; font-weight: 700 !important; width: auto !important; }

        .sg-detay-panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; color: #0f172a; font-size: .72rem; overflow-x: auto; }
        .sg-detay-baslik { display:flex; justify-content:space-between; gap:8px; font-weight:800; }
        .sg-detay-bilgi { display:flex; justify-content:space-between; gap:8px; margin-top:5px; }
        .sg-detay-cizgi { border-top:1px dashed #cbd5e1; margin:11px 0; }
        .sg-detay-tablo { width:100%; border-collapse:collapse; font-size:.70rem; }
        .sg-detay-tablo th { background:#164e63; color:#fff; padding:9px 6px; text-align:left; }
        .sg-detay-tablo td { background:#fff; border:1px solid #e2e8f0; padding:9px 6px; }
        .sg-detay-ozet { width:75%; margin:12px 0 0 auto; border-collapse:collapse; font-size:.7rem; }
        .sg-detay-ozet td { border:1px solid #e2e8f0; padding:7px 6px; }
        .sg-detay-ozet td:last-child { text-align:right; font-weight:700; }
        .sg-detay-ozet tr:last-child td { background:#e2e8f0; font-weight:800; }
        details summary { outline: none !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )


@st.dialog("Stok Çıkış İşlem Sonucu")
def cikis_kayit_sonuc_dialog():
    sonuc = st.session_state.get("cikis_kayit_sonucu")
    if not sonuc:
        return
    basarili = bool(sonuc.get("ok"))
    renk = "#0f766e" if basarili else "#b91c1c"
    arka = "#ecfdf5" if basarili else "#fef2f2"
    simge = "✓" if basarili else "!"
    baslik = _html_escape(str(sonuc.get("baslik") or ("Kayıt Başarıyla Tamamlandı" if basarili else "Kayıt Tamamlanamadı")))
    mesaj = _html_escape(str(sonuc.get("mesaj") or ""))
    belge = _html_escape(str(sonuc.get("belge_no") or ""))
    belge_html = (
        f'<div style="margin-top:14px;padding:10px;border-radius:9px;background:#f1f5f9;color:#0f172a;font-size:13px;">Belge No: <b>{belge}</b></div>'
        if basarili and belge else ""
    )
    st.markdown(
        f"""<div style="text-align:center;padding:12px 6px 16px;">
        <div style="display:grid;place-items:center;width:60px;height:60px;margin:0 auto 12px;border-radius:50%;background:{arka};color:{renk};font-size:34px;font-weight:800;">{simge}</div>
        <div style="font-size:19px;font-weight:800;color:{renk};">{baslik}</div>
        <div style="margin-top:10px;font-size:13px;color:#475569;overflow-wrap:anywhere;">{mesaj}</div>
        {belge_html}</div>""",
        unsafe_allow_html=True,
    )
    if st.button("Tamam", type="primary", use_container_width=True, key="cikis_kayit_tamam"):
        st.session_state["cikis_kayit_sonucu"] = None
        if basarili:
            st.session_state["cikis_pending_rev_inc"] = 1
            st.session_state["cikis_pending_secili_id"] = None
            st.session_state["cikis_pending_kalemler"] = []
            st.session_state["cikis_secili_cari_id"] = None
            st.session_state["cikis_secili_stok_id"] = None
            st.session_state["cikis_duzenlenen_kalem_idx"] = None
            st.session_state["cikis_sil_onay_liste_id"] = None
        st.rerun()


def _sayiyi_yaziya_cevir_tr(tutar: float) -> str:
    try:
        tutar = round(float(tutar or 0.0), 2)
    except (ValueError, TypeError):
        return "Sıfır Türk Lirasıdır."

    tam = int(tutar)
    kurus = int(round((tutar - tam) * 100))

    birler = ["", "Bir", "İki", "Üç", "Dört", "Beş", "Altı", "Yedi", "Sekiz", "Dokuz"]
    onlar = ["", "On", "Yirmi", "Otuz", "Kırk", "Elli", "Altmış", "Yetmiş", "Seksen", "Doksan"]
    binler = ["", "Bin", "Milyon", "Milyar", "Trilyon"]

    def _uclu_oku(n):
        y = n // 100
        o = (n % 100) // 10
        b = n % 10
        parca = []
        if y > 0:
            parca.append("Yüz" if y == 1 else f"{birler[y]} Yüz")
        if o > 0:
            parca.append(onlar[o])
        if b > 0:
            parca.append(birler[b])
        return " ".join(parca)

    def _tam_oku(n):
        if n == 0:
            return "Sıfır"
        parcalar = []
        grup_idx = 0
        while n > 0:
            uclu = n % 1000
            if uclu > 0:
                if grup_idx == 1 and uclu == 1:
                    parcalar.append("Bin")
                else:
                    yazi = _uclu_oku(uclu)
                    parcalar.append(f"{yazi} {binler[grup_idx]}".strip())
            n //= 1000
            grup_idx += 1
        return " ".join(reversed(parcalar))

    sonuc = f"{_tam_oku(tam)} Türk Lirası"
    if kurus > 0:
        sonuc += f" {_tam_oku(kurus)} Kuruş"
    return sonuc + "dır."


def _cikis_fatura_onizleme_ac(belge_id: int):
    st.session_state["cikis_onizleme_belge_id"] = int(belge_id)


def _cikis_fatura_onizleme_kapat():
    st.session_state["cikis_onizleme_belge_id"] = None


def _cikis_fatura_tam_ekran_onizleme_goster(belge: dict):
    from html import escape as _esc

    cari_bilgi = {}
    if belge.get("cari_id"):
        with get_connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT unvan, adres, vergi_dairesi, vergi_no, telefon FROM cariler WHERE id = ?",
                    (int(belge["cari_id"]),),
                )
                row = cur.fetchone()
                if row:
                    cari_bilgi = dict(row)
            finally:
                cur.close()

    cari_unvan = _esc(cari_bilgi.get("unvan") or belge.get("cari_unvan") or "-")
    cari_adres = _esc(cari_bilgi.get("adres") or "-")
    vd_vkn = " / ".join(x for x in [cari_bilgi.get("vergi_dairesi"), cari_bilgi.get("vergi_no")] if x) or "-"
    cari_tel = _esc(cari_bilgi.get("telefon") or "-")

    belge_turu_ust = _esc((belge.get("belge_turu") or "SATIŞ FATURASI").upper())
    belge_no_raw = str(belge.get("belge_no") or "-")
    belge_no = _esc(belge_no_raw)
    islem_tarihi = _esc(_tarih_tr(belge.get("islem_tarihi")))
    saat_ham = str(belge.get("olusturma_zamani") or "")
    saat_str = _esc(saat_ham[11:16] if len(saat_ham) >= 16 else "-")

    kdv_orani = float(belge.get("kdv_orani") or 0.0)
    ara_toplam = float(belge.get("ara_toplam") or 0.0)
    kdv_tutari = float(belge.get("kdv_tutari") or 0.0)
    genel_toplam = float(belge.get("genel_toplam") or 0.0)
    yazi_ile = _esc(_sayiyi_yaziya_cevir_tr(genel_toplam))

    satirlar_html = "".join(
        f"<tr>"
        f"<td>{_esc(k.get('stok_adi') or '-')}</td>"
        f"<td style='text-align:center;'>{format_tr(float(k.get('miktar') or 0.0))} {_esc(k.get('birim') or '')}</td>"
        f"<td style='text-align:right;'>{format_tr(float(k.get('birim_fiyat') or 0.0))} TL</td>"
        f"<td style='text-align:center;'>%{format_tr(kdv_orani)}</td>"
        f"<td style='text-align:right;'>{format_tr(round(float(k.get('tutar') or 0.0) * (kdv_orani / 100.0), 2))} TL</td>"
        f"<td style='text-align:right;font-weight:600;'>{format_tr(float(k.get('tutar') or 0.0))} TL</td>"
        f"</tr>"
        for k in (belge.get("kalemler") or [])
    ) or "<tr><td colspan='6' style='text-align:center;'>Kalem bulunamadı.</td></tr>"

    paylas_payload = json.dumps(
        {"title": belge_no_raw, "text": f"{belge_turu_ust} - {format_tr(genel_toplam)} TL"},
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    st.markdown(
        """
        <style>
        @keyframes sgSlideInRight { from { transform: translateX(100%); opacity: 0.4; } to { transform: translateX(0); opacity: 1; } }
        .sg-fatura-overlay { position: fixed !important; inset: 0 !important; left: 0 !important; width: 100vw !important; max-width: 100vw !important; z-index: 99990 !important; background: #f4f6f8 !important; overflow-y: auto !important; padding: 10px 8px 130px 8px !important; animation: sgSlideInRight 0.28s ease-out; }
        .sg-fatura-kagit { max-width: 960px !important; width: 100% !important; margin: 48px auto 30px auto !important; background: #ffffff; border-radius: 12px; padding: 14px 10px !important; box-shadow: 0 6px 24px rgba(15, 23, 42, 0.12); color: #0f172a; }
        .sg-ft-alici-kutu { border: 1.5px solid #334155; border-radius: 10px; overflow: hidden; margin-bottom: 14px; }
        .sg-ft-alici-baslik { background: #f1f5f9; padding: 6px 10px; font-weight: 700; font-size: 12px; border-bottom: 1px solid #cbd5e1; color: #0f172a; }
        .sg-ft-alici-govde { padding: 8px 10px; font-size: 11.5px; line-height: 1.45; }
        .sg-ft-orta { display: flex !important; justify-content: space-between !important; align-items: center !important; gap: 8px !important; margin-bottom: 14px !important; }
        .sg-ft-tur { font-size: 16px !important; font-weight: 800; color: #0f3a47; border-bottom: 3px solid #0f766e; padding-bottom: 3px; white-space: nowrap !important; }
        .sg-ft-bilgi-kutu { border: 1.5px solid #334155; border-left: 4px solid #0f766e; border-radius: 8px; padding: 6px 8px; font-size: 10.5px; line-height: 1.45; background: #ffffff; }
        .sg-ft-bilgi-satir { display: flex !important; justify-content: space-between !important; gap: 8px !important; white-space: nowrap !important; }
        .sg-ft-bilgi-etiket { font-weight: 700; color: #1e293b; }
        .sg-ft-tablo-wrap { width: 100%; overflow-x: auto; margin-bottom: 14px; }
        .sg-ft-tablo { width: 100% !important; border-collapse: collapse; font-size: 9.5px !important; }
        .sg-ft-tablo th { background: #0f4c5c; color: #ffffff; padding: 6px 3px !important; border: 1px solid #0f4c5c; font-weight: 700; text-align: center; }
        .sg-ft-tablo td { padding: 6px 3px !important; border: 1px solid #cbd5e1; color: #0f172a; white-space: nowrap; }
        .sg-ft-ozet-kutu { width: 58% !important; max-width: 310px !important; margin-left: auto; border: 1.2px solid #334155; border-radius: 8px; overflow: hidden; margin-bottom: 10px; }
        .sg-ft-ozet-tablo { width: 100%; border-collapse: collapse; font-size: 9.8px; }
        .sg-ft-ozet-tablo td { padding: 4px 6px; border-bottom: 1px solid #cbd5e1; }
        .sg-ft-ozet-tablo td:first-child { text-align: right; color: #1e293b; }
        .sg-ft-ozet-tablo td:last-child { text-align: right; font-weight: 700; white-space: nowrap; }
        .sg-ft-ozet-tablo tr:last-child td { border-bottom: none; font-size: 11px; font-weight: 800; color: #0f766e; background: #f0fdfa; }
        .sg-ft-alt-bilgi { margin: 10px 0 14px 0 !important; font-size: 11px !important; }
        .sg-ft-aksiyonlar { display: grid !important; grid-template-columns: repeat(3, minmax(0, 1fr)) !important; gap: 6px !important; margin-top: 10px !important; }
        .sg-ft-btn { border: 1.5px solid #0f4c5c; border-radius: 8px; padding: 9px 4px !important; text-align: center; font-size: 11.5px !important; font-weight: 700; cursor: pointer; background: #ffffff; color: #0f172a; }
        .sg-ft-btn-koyu { background: #0f4c5c; color: #ffffff; }
        div[class*="st-key-cikis_onizleme_kapat"] { position: fixed !important; top: 10px !important; right: 10px !important; left: auto !important; width: auto !important; z-index: 2147483647 !important; }
        div[class*="st-key-cikis_onizleme_kapat"] button { min-width: 96px !important; height: 34px !important; min-height: 34px !important; background: #0f4c5c !important; color: #ffffff !important; border-radius: 8px !important; font-size: 12px !important; font-weight: 700 !important; }
        @media print { div[class*="st-key-cikis_onizleme_kapat"], .sg-ft-aksiyonlar { display: none !important; } .sg-fatura-overlay { position: static !important; background: #ffffff !important; padding: 0 !important; } }
        </style>
        """,
        unsafe_allow_html=True,
    )

    with st.container():
        st.button("‹ Geri Dön", key="cikis_onizleme_kapat", on_click=_cikis_fatura_onizleme_kapat)

    st.markdown(
        f'<div class="sg-fatura-overlay"><div class="sg-fatura-kagit">'
        f'<div class="sg-ft-alici-kutu"><div class="sg-ft-alici-baslik">MÜŞTERİ / ALICI</div><div class="sg-ft-alici-govde">'
        f'<div style="font-size:14.5px;font-weight:800;color:#0f172a;margin-bottom:2px;">{cari_unvan}</div>'
        f'<div>Adres: {cari_adres}</div><div>Vergi Dairesi / TCKN-VKN: {_esc(vd_vkn)}</div><div>Tel: {cari_tel}</div>'
        f'</div></div>'
        f'<div class="sg-ft-orta"><div class="sg-ft-tur">{belge_turu_ust}</div><div class="sg-ft-bilgi-kutu">'
        f'<div class="sg-ft-bilgi-satir"><span class="sg-ft-bilgi-etiket">Fatura No:</span><span>{belge_no}</span></div>'
        f'<div class="sg-ft-bilgi-satir"><span class="sg-ft-bilgi-etiket">Düzenleme Tarihi:</span><span>{islem_tarihi}</span></div>'
        f'<div class="sg-ft-bilgi-satir"><span class="sg-ft-bilgi-etiket">Düzenleme Saati:</span><span>{saat_str}</span></div>'
        f'</div></div>'
        f'<div class="sg-ft-tablo-wrap"><table class="sg-ft-tablo"><thead><tr>'
        f'<th>Mal /<br>Hizmet</th><th>Miktar</th><th>Birim<br>Fiyat</th><th>KDV<br>Oranı</th><th>KDV<br>Tutarı</th><th>Mal Hizmet<br>Tutarı</th>'
        f'</tr></thead><tbody>{satirlar_html}</tbody></table></div>'
        f'<div class="sg-ft-ozet-kutu"><table class="sg-ft-ozet-tablo">'
        f'<tr><td>Mal Hizmet Toplam Tutarı</td><td>{format_tr(ara_toplam)} TL</td></tr>'
        f'<tr><td>Toplam İskonto</td><td>0,00 TL</td></tr>'
        f'<tr><td>Hesaplanan KDV (%{format_tr(kdv_orani)})</td><td>{format_tr(kdv_tutari)} TL</td></tr>'
        f'<tr><td>Vergiler Dahil Toplam Tutar</td><td>{format_tr(genel_toplam)} TL</td></tr>'
        f'<tr><td style="color:#0f172a;font-weight:800;">Ödenecek Tutar</td><td>{format_tr(genel_toplam)} TL</td></tr>'
        f'</table></div>'
        f'<div class="sg-ft-alt-bilgi"><b>Yalnız:</b> {yazi_ile}</div>'
        f'<div class="sg-ft-aksiyonlar">'
        f'<div class="sg-ft-btn" onclick="window.print()">🖨️ Yazdır</div>'
        f'<div class="sg-ft-btn sg-ft-btn-koyu" onclick="window.print()">⬇️ PDF İndir</div>'
        f'<div class="sg-ft-btn" onclick=\'if(navigator.share){{navigator.share({paylas_payload});}}else{{alert("Paylaşım bu tarayıcıda desteklenmiyor.");}}\'>🔗 Paylaş</div>'
        f'</div></div></div>',
        unsafe_allow_html=True,
    )


def cikis_urun_birimini_stoktan_getir():
    rev = st.session_state.get("cikis_form_rev", 0)
    ad = str(st.session_state.get(f"cikis_urun_ara_{rev}") or "").strip()
    if not ad:
        return
    for stok in get_stoklar():
        if tr_lower(stok.get("stok_adi") or "") == tr_lower(ad) or (
            stok.get("stok_kodu") and tr_lower(stok["stok_kodu"]) == tr_lower(ad)
        ):
            st.session_state[f"cikis_birim_sec_{rev}"] = normalize_birim(stok.get("birim"))
            return


def fatura_cikis_ekrani_bileseni():
    init_db()
    apply_styles()
    onizleme_id = st.session_state.get("cikis_onizleme_belge_id")
    if onizleme_id is not None:
        belge, kalemler = get_cikis_belge_detay(int(onizleme_id))
        if belge:
            belge["kalemler"] = kalemler
            _cikis_fatura_tam_ekran_onizleme_goster(belge)
            return
        st.session_state["cikis_onizleme_belge_id"] = None

    st.session_state.setdefault("cikis_form_rev", 0)
    st.session_state.setdefault("cikis_kalemler", [])
    st.session_state.setdefault("cikis_faturasiz", False)
    st.session_state.setdefault("cikis_secili_id", None)
    st.session_state.setdefault("cikis_sil_onay_liste_id", None)
    st.session_state.setdefault("cikis_secili_cari_id", None)
    st.session_state.setdefault("cikis_secili_stok_id", None)
    st.session_state.setdefault("cikis_duzenlenen_kalem_idx", None)
    st.session_state.setdefault("cikis_tam_ekran_belge", None)
    st.session_state.setdefault("cikis_uyari_ekran", None)

    if st.session_state.get("cikis_uyari_ekran") and not hasattr(st, "dialog"):
        u_tur, u_mesaj = st.session_state["cikis_uyari_ekran"]
        with st.container(border=True):
            u_sol, u_sag = st.columns([5.2, 1.4], gap="small")
            with u_sol:
                st.markdown("### ⚠️ Uyarı")
            with u_sag:
                if st.button("✖ Kapat", key="cikis_uyari_kapat", use_container_width=True):
                    st.session_state["cikis_uyari_ekran"] = None
                    st.rerun()
            (st.success if u_tur == "ok" else (st.warning if u_tur == "warn" else (st.info if u_tur == "info" else st.error)))(u_mesaj)

    if st.session_state.get("cikis_tam_ekran_belge") and not hasattr(st, "dialog"):
        with st.container(border=True):
            b_sol, b_sag = st.columns([5.2, 1.4], gap="small")
            with b_sol:
                st.markdown("### 🖥️ Belge Kalemleri & Detayı")
            with b_sag:
                if st.button("✖ Kapat", key="cikis_tam_ekran_kapat", use_container_width=True):
                    st.session_state["cikis_tam_ekran_belge"] = None
                    st.rerun()
            _belge_detay_icerigi_ciz(st.session_state["cikis_tam_ekran_belge"])

    if "cikis_pending_kalemler" in st.session_state:
        st.session_state["cikis_kalemler"] = st.session_state.pop("cikis_pending_kalemler")
    if "cikis_pending_secili_id" in st.session_state:
        st.session_state["cikis_secili_id"] = st.session_state.pop("cikis_pending_secili_id")
    if "cikis_pending_rev_inc" in st.session_state:
        st.session_state["cikis_form_rev"] += int(st.session_state.pop("cikis_pending_rev_inc"))

    def formu_temizle():
        yeni_rev = st.session_state["cikis_form_rev"] + 1
        fis_mod = bool(st.session_state.get("cikis_faturasiz", False))
        st.session_state["cikis_form_rev"] = yeni_rev
        st.session_state["cikis_secili_id"] = None
        st.session_state["cikis_sil_onay_liste_id"] = None
        st.session_state["cikis_secili_cari_id"] = None
        st.session_state["cikis_secili_stok_id"] = None
        st.session_state["cikis_kalemler"] = []
        st.session_state["cikis_duzenlenen_kalem_idx"] = None
        st.session_state[f"cikis_belge_no_input_{yeni_rev}"] = sonraki_cikis_belge_no(fis_mod)
        st.session_state[f"cikis_islem_tar_{yeni_rev}"] = date.today()
        st.session_state[f"cikis_cari_ara_{yeni_rev}"] = ""
        st.session_state[f"cikis_urun_ara_{yeni_rev}"] = ""
        st.session_state[f"cikis_miktar_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_birim_sec_{yeni_rev}"] = "m²"
        st.session_state[f"cikis_fiyat_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_kdv_sec_{yeni_rev}"] = ""
        st.session_state[f"cikis_en_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_boy_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_adet_input_{yeni_rev}"] = ""

    def belgeyi_forma_aktar(belge_id):
        belge_row, kalemler = get_cikis_belge_detay(belge_id)
        if not belge_row:
            return
        yeni_rev = st.session_state["cikis_form_rev"] + 1
        fis_mod = str(belge_row.get("belge_turu") or "") == "Faturasız Satış Fişi"
        st.session_state["cikis_form_rev"] = yeni_rev
        st.session_state["cikis_secili_id"] = int(belge_row["id"])
        st.session_state["cikis_sil_onay_liste_id"] = None
        st.session_state["cikis_liste_acik"] = True
        st.session_state["cikis_faturasiz"] = fis_mod
        st.session_state["cikis_duzenlenen_kalem_idx"] = None

        try:
            st.session_state[f"cikis_islem_tar_{yeni_rev}"] = datetime.strptime(
                str(belge_row.get("islem_tarihi") or "")[:10], "%Y-%m-%d"
            ).date()
        except ValueError:
            st.session_state[f"cikis_islem_tar_{yeni_rev}"] = date.today()

        cari_listesi = get_cariler()
        eslesen_cari = next(
            (
                c for c in cari_listesi
                if (belge_row.get("cari_id") and c["id"] == belge_row["cari_id"])
                or (belge_row.get("cari_unvan") and tr_lower(c["unvan"]) == tr_lower(belge_row["cari_unvan"]))
            ),
            None,
        )
        st.session_state["cikis_secili_cari_id"] = int(eslesen_cari["id"]) if eslesen_cari else None
        st.session_state[f"cikis_cari_ara_{yeni_rev}"] = baslik_harfleri_buyut(
            eslesen_cari["unvan"] if eslesen_cari else (belge_row.get("cari_unvan") or "")
        )
        st.session_state["cikis_kalemler"] = [
            {
                "stok_id": k["stok_id"], "stok_kodu": k["stok_kodu"],
                "stok_adi": baslik_harfleri_buyut(k["stok_adi"]), "birim": k["birim"],
                "miktar": float(k["miktar"] or 0.0), "birim_fiyat": float(k["birim_fiyat"] or 0.0),
                "tutar": float(k["tutar"] or 0.0),
            }
            for k in kalemler
        ]
        ilk_kalem = kalemler[0] if kalemler else None
        stoklar = get_stoklar()
        eslesen_stok = next(
            (
                s for s in stoklar
                if ilk_kalem and (
                    (ilk_kalem.get("stok_id") and s["id"] == ilk_kalem["stok_id"])
                    or tr_lower(s["stok_adi"]) == tr_lower(ilk_kalem.get("stok_adi") or "")
                )
            ),
            None,
        )
        st.session_state["cikis_secili_stok_id"] = int(eslesen_stok["id"]) if eslesen_stok else None
        st.session_state[f"cikis_urun_ara_{yeni_rev}"] = baslik_harfleri_buyut(
            eslesen_stok["stok_adi"] if eslesen_stok else (ilk_kalem.get("stok_adi") if ilk_kalem else "")
        )
        st.session_state[f"cikis_belge_no_input_{yeni_rev}"] = str(belge_row.get("belge_no") or "")
        st.session_state[f"cikis_miktar_input_{yeni_rev}"] = sayiyi_metne_cevir(ilk_kalem["miktar"]) if ilk_kalem else ""
        st.session_state[f"cikis_birim_sec_{yeni_rev}"] = normalize_birim(ilk_kalem["birim"]) if ilk_kalem else "m²"
        st.session_state[f"cikis_fiyat_input_{yeni_rev}"] = sayiyi_metne_cevir(ilk_kalem["birim_fiyat"]) if ilk_kalem else ""
        kdv_val = float(belge_row.get("kdv_orani") or 0.0)
        st.session_state[f"cikis_kdv_sec_{yeni_rev}"] = "" if fis_mod else (str(int(kdv_val)) if kdv_val.is_integer() and kdv_val > 0 else (sayiyi_metne_cevir(kdv_val) if kdv_val else ""))
        st.session_state[f"cikis_en_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_boy_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_adet_input_{yeni_rev}"] = ""

    def cikis_kalem_sec(idx):
        rev_now = st.session_state["cikis_form_rev"]
        kalem_list = st.session_state["cikis_kalemler"]
        old = st.session_state.get("cikis_duzenlenen_kalem_idx")
        if old is not None and 0 <= old < len(kalem_list):
            ad = str(st.session_state.get(f"cikis_urun_ara_{rev_now}") or "").strip()
            miktar = metni_sayiya_cevir(st.session_state.get(f"cikis_miktar_input_{rev_now}"))
            fiyat = metni_sayiya_cevir(st.session_state.get(f"cikis_fiyat_input_{rev_now}"))
            if ad and miktar > 0:
                kalem_list[old] = {
                    **kalem_list[old], "stok_adi": baslik_harfleri_buyut(ad),
                    "birim": normalize_birim(st.session_state.get(f"cikis_birim_sec_{rev_now}")),
                    "miktar": miktar, "birim_fiyat": fiyat, "tutar": round(miktar * fiyat, 2),
                    "stok_id": None, "stok_kodu": "",
                }
        if not (0 <= idx < len(kalem_list)):
            return
        k = kalem_list[idx]
        st.session_state["cikis_duzenlenen_kalem_idx"] = idx
        st.session_state[f"cikis_urun_ara_{rev_now}"] = k["stok_adi"]
        st.session_state[f"cikis_birim_sec_{rev_now}"] = normalize_birim(k["birim"])
        st.session_state[f"cikis_miktar_input_{rev_now}"] = sayiyi_metne_cevir(k["miktar"])
        st.session_state[f"cikis_fiyat_input_{rev_now}"] = sayiyi_metne_cevir(k["birim_fiyat"])

    rev = st.session_state["cikis_form_rev"]
    k_belge_no = f"cikis_belge_no_input_{rev}"
    k_islem_tar = f"cikis_islem_tar_{rev}"
    k_cari_ara = f"cikis_cari_ara_{rev}"
    k_urun_ara = f"cikis_urun_ara_{rev}"
    k_miktar = f"cikis_miktar_input_{rev}"
    k_birim = f"cikis_birim_sec_{rev}"
    k_fiyat = f"cikis_fiyat_input_{rev}"
    k_kdv = f"cikis_kdv_sec_{rev}"
    k_en = f"cikis_en_input_{rev}"
    k_boy = f"cikis_boy_input_{rev}"
    k_adet = f"cikis_adet_input_{rev}"

    st.session_state.setdefault(k_belge_no, sonraki_cikis_belge_no(st.session_state["cikis_faturasiz"]))
    st.session_state.setdefault(k_islem_tar, date.today())
    st.session_state.setdefault(k_cari_ara, "")
    st.session_state.setdefault(k_urun_ara, "")
    st.session_state.setdefault(k_miktar, "")
    st.session_state.setdefault(k_birim, "m²")
    st.session_state.setdefault(k_fiyat, "")
    st.session_state.setdefault(k_kdv, "")
    st.session_state.setdefault(k_en, "")
    st.session_state.setdefault(k_boy, "")
    st.session_state.setdefault(k_adet, "")

    if "cikis_pending_miktar" in st.session_state:
        st.session_state[k_miktar] = st.session_state.pop("cikis_pending_miktar")

    if "cikis_bildirim" in st.session_state and st.session_state["cikis_bildirim"]:
        tur, mesaj = st.session_state.pop("cikis_bildirim")
        cikis_uyari_dialog_ac(tur, mesaj)

    bugun_cikis, belge_adedi, genel_toplam, tum_belgeler = get_ozet_ve_gecmis()
    secili_id = st.session_state.get("cikis_secili_id")
    duzenleme_aktif = bool(secili_id)
    kaydet_aktif = bool(st.session_state.get("cikis_kalemler")) and not duzenleme_aktif

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">📤 Stok Çıkış / Satış Faturası & Fiş</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Satış belgesi girişi, stok düşümü ve müşteri hareketleri</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{belge_adedi}<br><span style="font-size:10px; font-weight:400;">Belge</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün Satış</div><div class="sg-hero-val">₺ {format_tr(bugun_cikis)}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Belge Adedi</div><div class="sg-hero-val">{belge_adedi}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Genel Toplam</div><div class="sg-hero-val">₺ {format_tr(genel_toplam)}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar">
<span style="font-weight:700; color:#0f172a;">🧾 Belge Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Belge No</span>
</div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        c_head, c_tog = st.columns([1.45, 1.0], gap="small")
        with c_head:
            st.markdown(f"#### {'✏️ Düzenleme' if duzenleme_aktif else 'Stok Çıkışı'}")
        with c_tog:
            onceki_mod = bool(st.session_state["cikis_faturasiz"])
            yeni_mod = st.toggle("Faturalı Satış" if onceki_mod else "Faturasız Satış", value=onceki_mod, key=f"cikis_faturasiz_toggle_{rev}")
            if yeni_mod != onceki_mod:
                st.session_state["cikis_faturasiz"] = yeni_mod
                if not yeni_mod:
                    st.session_state[k_kdv] = ""
                if not duzenleme_aktif:
                    st.session_state[k_belge_no] = sonraki_cikis_belge_no(not yeni_mod)
                st.rerun()

        faturasiz_aktif = not bool(st.session_state["cikis_faturasiz"])

        c1, c2 = st.columns([1.1, 1.0], gap="small")
        with c1:
            belge_no = st.text_input("Belge / Fiş No", key=k_belge_no)
        with c2:
            islem_tarihi = st.date_input("İşlem Tarihi", format="DD.MM.YYYY", key=k_islem_tar)

        cariler = get_cariler()
        stoklar = get_stoklar()

        col_mus, col_urn = st.columns(2, gap="small")
        with col_mus:
            cari_ara_val = st.text_input("Müşteri / Cari", placeholder="", key=k_cari_ara)
        with col_urn:
            urun_ara_val = st.text_input("Ürün Adı", placeholder="", key=k_urun_ara, on_change=cikis_urun_birimini_stoktan_getir)

        cari_sorgu = baslik_harfleri_buyut(cari_ara_val)
        q_cari = tr_lower(cari_sorgu)
        secili_cari = next(
            (c for c in cariler if tr_lower(c.get("unvan")) == q_cari or (c.get("cari_kodu") and tr_lower(c.get("cari_kodu")) == q_cari)),
            None,
        )
        st.session_state["cikis_secili_cari_id"] = int(secili_cari["id"]) if secili_cari else None

        urun_sorgu = baslik_harfleri_buyut(urun_ara_val)
        q_urun = tr_lower(urun_sorgu)
        secili_stok = next(
            (s for s in stoklar if tr_lower(s.get("stok_adi")) == q_urun or (s.get("stok_kodu") and tr_lower(s.get("stok_kodu")) == q_urun)),
            None,
        )
        st.session_state["cikis_secili_stok_id"] = int(secili_stok["id"]) if secili_stok else None

        with st.expander("📐 Ölçü Gir (Opsiyonel - En × Boy × Adet)", expanded=False):
            m1, m2, m3 = st.columns(3)
            with m1:
                en_str = st.text_input("En (cm)", placeholder="0,00", key=k_en)
            with m2:
                boy_str = st.text_input("Boy (cm)", placeholder="0,00", key=k_boy)
            with m3:
                adet_str = st.text_input("Adet", placeholder="0,00", key=k_adet)
            hesaplanan_m2 = round((metni_sayiya_cevir(en_str) / 100.0) * (metni_sayiya_cevir(boy_str) / 100.0) * metni_sayiya_cevir(adet_str), 2)
            st.caption(f"Hesaplanan Alan: **{sayiyi_metne_cevir(hesaplanan_m2)} m²**")
            if st.button("Hesaplanan m² Değerini Miktara Aktar", use_container_width=True, key=f"cikis_m2_aktar_{rev}"):
                st.session_state["cikis_pending_miktar"] = sayiyi_metne_cevir(hesaplanan_m2)
                st.rerun()

        k1, k2, k3, k4 = st.columns([1.0, 0.95, 1.15, 1.0])
        with k1:
            miktar_str = st.text_input("Miktar", placeholder="0,00", key=k_miktar)
        with k2:
            birim_str = st.selectbox("Birim", BIRIM_SECENEKLERI, key=k_birim)
        with k3:
            fiyat_str = st.text_input("Satış Fiyatı(₺)", placeholder="0,00", key=k_fiyat)
        with k4:
            kdv_str = st.text_input("KDV (%)", placeholder="00", disabled=faturasiz_aktif, key=k_kdv)

        kdv_temiz = re.sub(r"\D", "", str(kdv_str or ""))[:2]
        kdv_orani = 0.0 if faturasiz_aktif else (float(kdv_temiz) if kdv_temiz else 0.0)
        duz_kalem_idx = st.session_state.get("cikis_duzenlenen_kalem_idx")

        if not duzenleme_aktif and st.button("Kalem Ekle", type="primary", use_container_width=True, key=f"cikis_kalem_ekle_btn_{rev}"):
            if not urun_sorgu:
                cikis_uyari_dialog_ac("err", "Lütfen ürün adını girin.")
            else:
                miktar_val = metni_sayiya_cevir(miktar_str)
                fiyat_val = metni_sayiya_cevir(fiyat_str)
                birim_temiz = normalize_birim((secili_stok.get("birim") if secili_stok and secili_stok.get("birim") else None) or birim_str or "m²")
                if miktar_val <= 0:
                    cikis_uyari_dialog_ac("err", "Miktar sıfırdan büyük olmalıdır.")
                else:
                    try:
                        stok_id, gercek_stok_adi, stok_kodu = _kalem_ekle_stok_kontrol_et(
                            urun_sorgu=urun_sorgu, miktar_val=miktar_val,
                            mevcut_kalemler=st.session_state["cikis_kalemler"], secili_stok=secili_stok,
                        )
                    except ValueError as stok_err:
                        cikis_uyari_dialog_ac("warn", str(stok_err))
                    else:
                        st.session_state["cikis_kalemler"].append({
                            "stok_id": stok_id, "stok_kodu": stok_kodu, "stok_adi": gercek_stok_adi,
                            "birim": birim_temiz, "miktar": miktar_val, "birim_fiyat": fiyat_val,
                            "tutar": round(miktar_val * fiyat_val, 2),
                        })
                        yeni_rev = st.session_state["cikis_form_rev"] + 1
                        st.session_state["cikis_form_rev"] = yeni_rev
                        st.session_state["cikis_secili_stok_id"] = None
                        st.session_state[f"cikis_belge_no_input_{yeni_rev}"] = belge_no
                        st.session_state[f"cikis_islem_tar_{yeni_rev}"] = islem_tarihi
                        st.session_state[f"cikis_cari_ara_{yeni_rev}"] = cari_ara_val
                        st.session_state[f"cikis_urun_ara_{yeni_rev}"] = ""
                        st.session_state[f"cikis_miktar_input_{yeni_rev}"] = ""
                        st.session_state[f"cikis_birim_sec_{yeni_rev}"] = birim_temiz
                        st.session_state[f"cikis_fiyat_input_{yeni_rev}"] = ""
                        st.session_state[f"cikis_kdv_sec_{yeni_rev}"] = "" if faturasiz_aktif else kdv_str
                        st.session_state[f"cikis_en_input_{yeni_rev}"] = "0,00"
                        st.session_state[f"cikis_boy_input_{yeni_rev}"] = "0,00"
                        st.session_state[f"cikis_adet_input_{yeni_rev}"] = ""
                        st.rerun()

        kalemler = st.session_state["cikis_kalemler"]
        if len(kalemler) == 1:
            idx, klm = 0, kalemler[0]
            g_miktar = metni_sayiya_cevir(miktar_str) if duzenleme_aktif else float(klm.get("miktar") or 0.0)
            g_fiyat = metni_sayiya_cevir(fiyat_str) if duzenleme_aktif else float(klm.get("birim_fiyat") or 0.0)
            g_tutar = round(g_miktar * g_fiyat, 2)
            rk1, rk2 = st.columns([6.5, 1.0], gap="small")
            with rk1:
                st.markdown(
                    f'<div class="kalem-satir"><b>{idx + 1}. {_html_escape(baslik_harfleri_buyut(urun_sorgu) or klm["stok_adi"])}</b><br/>'
                    f'{format_tr(g_miktar)} {_html_escape(birim_str)} × {format_tr(g_fiyat)} ₺ = <b>{format_tr(g_tutar)} ₺</b></div>',
                    unsafe_allow_html=True,
                )
            with rk2:
                if st.button("🗑️", key=f"cikis_klm_sil_{idx}_{rev}", use_container_width=False, help="Kalemi sil"):
                    st.session_state["cikis_kalemler"].pop(idx)
                    st.session_state["cikis_duzenlenen_kalem_idx"] = None
                    st.rerun()
        elif len(kalemler) > 1:
            aktif_form_idx = duz_kalem_idx if duz_kalem_idx is not None else 0
            for idx, klm in enumerate(kalemler):
                aktif_kalem = duz_kalem_idx == idx
                with st.container(border=True, key=f"cikis_coklu_kalem_{idx}_{rev}"):
                    rozet = '<span class="coklu-kalem-rozet">Düzenleniyor</span>' if aktif_kalem else ""
                    st.markdown(
                        f'<div class="coklu-kalem-baslik">{idx + 1}. {_html_escape(baslik_harfleri_buyut(klm["stok_adi"]))} {rozet}</div>'
                        f'<div class="coklu-kalem-alt">{format_tr(klm["miktar"])} {_html_escape(klm["birim"])} × {format_tr(klm["birim_fiyat"])} ₺ = '
                        f'<span class="coklu-kalem-tutar">{format_tr(klm["tutar"])} ₺</span></div>',
                        unsafe_allow_html=True,
                    )
                    if idx != aktif_form_idx:
                        ba1, ba2, ba3 = st.columns([1.2, 1.0, 1.2], gap="small")
                        with ba1:
                            st.button("Düzenle", key=f"cikis_coklu_duzenle_{idx}_{rev}", use_container_width=True, on_click=cikis_kalem_sec, args=(idx,))
                        with ba2:
                            if st.button("Sil", key=f"cikis_coklu_sil_{idx}_{rev}", use_container_width=True):
                                st.session_state["cikis_kalemler"].pop(idx)
                                if duz_kalem_idx == idx:
                                    st.session_state["cikis_duzenlenen_kalem_idx"] = None
                                elif duz_kalem_idx is not None and idx < duz_kalem_idx:
                                    st.session_state["cikis_duzenlenen_kalem_idx"] = duz_kalem_idx - 1
                                st.rerun()
                        with ba3:
                            if duz_kalem_idx is not None and st.button("İptal", key=f"cikis_coklu_iptal_{idx}_{rev}", use_container_width=True):
                                st.session_state["cikis_duzenlenen_kalem_idx"] = None
                                st.rerun()

        ozet_kalemler = [dict(k) for k in kalemler]
        if duz_kalem_idx is not None and 0 <= duz_kalem_idx < len(ozet_kalemler):
            duz_miktar = metni_sayiya_cevir(miktar_str)
            duz_fiyat = metni_sayiya_cevir(fiyat_str)
            if duz_miktar > 0:
                ozet_kalemler[duz_kalem_idx]["tutar"] = round(duz_miktar * duz_fiyat, 2)
        ara_toplam_goster = sum(float(k.get("tutar") or 0) for k in ozet_kalemler)
        kdv_tutar_goster = round(ara_toplam_goster * kdv_orani / 100.0, 2)
        genel_toplam_goster = round(ara_toplam_goster + kdv_tutar_goster, 2)
        st.markdown(
            f'<div class="genel-toplam-kart"><div class="genel-toplam-sol">'
            f'Ara Toplam: <b>{format_tr(ara_toplam_goster)} ₺</b><br/>'
            f'KDV (%{format_tr(kdv_orani)}): <b>{format_tr(kdv_tutar_goster)} ₺</b></div>'
            f'<div class="genel-toplam-sag">{format_tr(genel_toplam_goster)} ₺</div></div>',
            unsafe_allow_html=True,
        )

        canli_eski_tutar = (
            float(kalemler[duz_kalem_idx].get("tutar") or 0)
            if duz_kalem_idx is not None and 0 <= duz_kalem_idx < len(kalemler)
            else 0.0
        )
        canli_taban = sum(float(k.get("tutar") or 0) for k in kalemler) - canli_eski_tutar
        canli_html = r"""
        <script>
        (() => {
          const win = window.parent, doc = win.document;
          const sahip = '__cikis_canli_toplam__';
          if (win[sahip]?.abort) win[sahip].abort();
          const controller = new AbortController();
          win[sahip] = controller;
          const taban = __TABAN__;
          const trSayi = raw => {
            const s = String(raw || '').trim();
            if (!s) return 0;
            const parts = s.split(',');
            const tam = parts[0].replace(/\D/g,'') || '0';
            const kesir = parts.length > 1 ? '.' + (parts[1].replace(/\D/g,'').slice(0,2) || '0') : '';
            const n = Number(tam + kesir);
            return Number.isFinite(n) ? Math.min(n,1e12) : 0;
          };
          const para = n => n.toLocaleString('tr-TR',{minimumFractionDigits:2,maximumFractionDigits:2});
          const inputBul = parca => Array.from(doc.querySelectorAll('div[data-testid="stTextInput"] input'))
            .find(el => el.closest('[data-testid="stTextInput"]')?.querySelector('label')?.textContent?.includes(parca));
          function guncelle() {
            const kart = doc.querySelector('.genel-toplam-kart');
            if (!kart) return;
            const miktar = inputBul('Miktar'), fiyat = inputBul('Satış Fiyat'), kdv = inputBul('KDV');
            if (!miktar || !fiyat) return;
            const taslakVar = miktar.value.trim() !== '' && fiyat.value.trim() !== '';
            const taslak = taslakVar ? Math.round(trSayi(miktar.value)*trSayi(fiyat.value)*100)/100 : 0;
            const ara = Math.round((taban + taslak)*100)/100;
            const kdvAktif = kdv && !kdv.disabled;
            const oran = kdvAktif ? Math.min(99, Number(String(kdv.value||'').replace(/\D/g,'').slice(0,2)) || 0) : 0;
            const vergi = Math.round(ara*oran)/100;
            const genel = Math.round((ara+vergi)*100)/100;
            const sol = kart.querySelector('.genel-toplam-sol'), sag = kart.querySelector('.genel-toplam-sag');
            if (sol) sol.innerHTML = 'Ara Toplam: <b>'+para(ara)+' ₺</b><br/>KDV (%'+oran+'): <b>'+para(vergi)+' ₺</b>';
            if (sag) sag.textContent = para(genel)+' ₺';
          }
          doc.addEventListener('input', e => {
            if (e.target === inputBul('Miktar') || e.target === inputBul('Satış Fiyat') || e.target === inputBul('KDV')) guncelle();
          }, {signal:controller.signal});
          doc.addEventListener('change', e => {
            if (e.target === inputBul('Miktar') || e.target === inputBul('Satış Fiyat') || e.target === inputBul('KDV')) guncelle();
          }, {signal:controller.signal});
          win.requestAnimationFrame(guncelle);
        })();
        </script>
        """.replace("__TABAN__", repr(canli_taban))
        components.html(canli_html, height=0, width=0)

        btn_kaydet_col, btn_duzenle_col, btn_temizle_col = st.columns(3, gap="small")

        with btn_kaydet_col:
            if st.button("💾 Kaydet", type="primary" if kaydet_aktif else "secondary", disabled=not kaydet_aktif, use_container_width=True, key=f"cikis_kaydet_btn_{rev}"):
                temiz_belge_no = str(belge_no or "").strip() or sonraki_cikis_belge_no(faturasiz_aktif)
                if not kalemler:
                    st.session_state["cikis_kayit_sonucu"] = {"ok": False, "mesaj": "Kaydetmek için en az bir satış kalemi ekleyin."}
                else:
                    ok, msg = cikis_belgesini_veritabanina_kaydet(
                        belge_no=temiz_belge_no, faturasiz=faturasiz_aktif, islem_tarihi=islem_tarihi,
                        vade_tarihi=islem_tarihi, cari_id=secili_cari["id"] if secili_cari else None,
                        cari_unvan=cari_sorgu or "Perakende Müşteri", kalemler=kalemler, kdv_orani=kdv_orani,
                    )
                    st.session_state["cikis_kayit_sonucu"] = {"ok": ok, "mesaj": msg, "belge_no": temiz_belge_no if ok else ""}
                st.rerun()

        with btn_duzenle_col:
            if st.button("✏️ Düzenle", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"cikis_duzenle_btn_{rev}"):
                temiz_belge_no = str(belge_no or "").strip()
                guncel_kalemler = [dict(k) for k in kalemler]
                miktar_val_duz = metni_sayiya_cevir(miktar_str)
                fiyat_val_duz = metni_sayiya_cevir(fiyat_str)
                birim_temiz_duz = normalize_birim(birim_str or (secili_stok.get("birim") if secili_stok else "m²"))

                if duz_kalem_idx is not None and 0 <= duz_kalem_idx < len(guncel_kalemler) and urun_sorgu and miktar_val_duz > 0:
                    guncel_kalemler[duz_kalem_idx] = {
                        "stok_id": secili_stok["id"] if secili_stok else guncel_kalemler[duz_kalem_idx].get("stok_id"),
                        "stok_kodu": secili_stok["stok_kodu"] if secili_stok else guncel_kalemler[duz_kalem_idx].get("stok_kodu", ""),
                        "stok_adi": urun_sorgu, "birim": birim_temiz_duz, "miktar": miktar_val_duz,
                        "birim_fiyat": fiyat_val_duz, "tutar": round(miktar_val_duz * fiyat_val_duz, 2),
                    }
                elif len(guncel_kalemler) == 1 and miktar_val_duz > 0:
                    guncel_kalemler[0] = {
                        "stok_id": secili_stok["id"] if secili_stok else guncel_kalemler[0].get("stok_id"),
                        "stok_kodu": secili_stok["stok_kodu"] if secili_stok else guncel_kalemler[0].get("stok_kodu", ""),
                        "stok_adi": urun_sorgu or guncel_kalemler[0].get("stok_adi", ""),
                        "birim": birim_temiz_duz, "miktar": miktar_val_duz,
                        "birim_fiyat": fiyat_val_duz, "tutar": round(miktar_val_duz * fiyat_val_duz, 2),
                    }

                if not temiz_belge_no:
                    cikis_uyari_dialog_ac("err", "Belge / Fiş numarası boş bırakılamaz.")
                elif not guncel_kalemler:
                    cikis_uyari_dialog_ac("err", "Güncellemek için en az bir satış kalemi ekleyin veya geçerli miktar girin.")
                else:
                    ok, msg = cikis_belgesini_veritabanina_kaydet(
                        belge_no=temiz_belge_no, faturasiz=faturasiz_aktif, islem_tarihi=islem_tarihi,
                        vade_tarihi=islem_tarihi, cari_id=secili_cari["id"] if secili_cari else None,
                        cari_unvan=cari_sorgu or "Perakende Müşteri", kalemler=guncel_kalemler,
                        kdv_orani=kdv_orani, duzenlenen_id=st.session_state["cikis_secili_id"],
                    )
                    st.session_state["cikis_kayit_sonucu"] = {"ok": ok, "mesaj": msg, "baslik": "Belge Güncellendi" if ok else "İşlem Tamamlanamadı"}
                st.rerun()

        with btn_temizle_col:
            if st.button("🧹 Temizle", type="secondary", use_container_width=True, key=f"cikis_temizle_btn_{rev}"):
                formu_temizle()
                st.rerun()

    if tum_belgeler:
        def _cikis_liste_acik_tut():
            st.session_state["cikis_liste_acik"] = True

        with st.expander(f"📋 Stok Çıkış Listesi ({belge_adedi} Kayıt)", expanded=bool(st.session_state.get("cikis_liste_acik", False))):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input("Arama", placeholder="🔍 Ara...", label_visibility="collapsed", key="cikis_liste_arama", on_change=_cikis_liste_acik_tut)
            with col_menu:
                gorunum_secimi = st.selectbox("Görünüm", options=["MobilKart", "ÖzelTablo"], label_visibility="collapsed", key="cikis_liste_gorunum", on_change=_cikis_liste_acik_tut)

            filtre_q = tr_lower(arama_metni.strip())
            gosterilen_belgeler = [
                b for b in tum_belgeler
                if not filtre_q
                or filtre_q in tr_lower(b.get("cari_unvan", ""))
                or filtre_q in tr_lower(b.get("belge_no", ""))
                or filtre_q in tr_lower(b.get("belge_turu", ""))
                or filtre_q in tr_lower(_tarih_tr(b.get("islem_tarihi")))
                or any(filtre_q in tr_lower(k.get("stok_adi", "")) for k in (b.get("kalemler") or []))
            ]

            if not gosterilen_belgeler:
                st.markdown(
                    '<div class="sd-bos-durum" style="background:#f8fafc;border:1px dashed #cbd5e1;border-radius:14px;padding:1.5rem 1rem;text-align:center;color:#475569;margin-top:0.5rem;"><div style="font-size:1.4rem;margin-bottom:0.35rem;">📦</div><div style="font-weight:700;color:#1e293b;font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem;color:#64748b;margin-top:0.2rem;">Arama veya filtre kriterlerine uygun stok kaydı mevcut değil.</div></div>',
                    unsafe_allow_html=True,
                )
            elif gorunum_secimi == "ÖzelTablo":
                ozet_tablo_satirlari = [
                    {
                        "Ünvan": str(b.get("cari_unvan") or "-"),
                        "Belge/Fiş": str(b.get("belge_no") or "-"),
                        "Tarih": _tarih_tr(b.get("islem_tarihi")),
                        "Tür": str(b.get("belge_turu") or "-"),
                        "Ara Toplam": format_tr(b.get("ara_toplam", 0.0)),
                        "KDV": format_tr(b.get("kdv_tutari", 0.0)),
                        "Genel Toplam": format_tr(b.get("genel_toplam", 0.0)),
                        "Durum": str(b.get("durum") or "-"),
                    }
                    for b in gosterilen_belgeler
                ]
                st.dataframe(ozet_tablo_satirlari, use_container_width=True, hide_index=True)
            else:
                liste_yuksekligi = 420 if len(gosterilen_belgeler) > 4 else "content"
                with st.container(height=liste_yuksekligi, border=False):
                    for b in gosterilen_belgeler:
                        b_id = int(b.get("id"))
                        aktif_kart = secili_id is not None and int(secili_id) == b_id
                        cari_ad = baslik_harfleri_buyut(b.get("cari_unvan") or "Perakende Müşteri")
                        belge_no_b = b.get("belge_no") or "-"
                        belge_tur = b.get("belge_turu") or "Satış Faturası"
                        tarih_str = _tarih_tr(b.get("islem_tarihi"))
                        genel_top_b = b.get("genel_toplam", 0)

                        kart_stil = "background:#f0fdfa; border-radius:8px;" if aktif_kart else ""
                        with st.container(border=True, key=f"cikis_liste_kart_{b_id}"):
                            col_kart, col_ok = st.columns([4.8, 1.7], gap="small")
                            with col_kart:
                                st.markdown(
                                    f'<div class="gecmis-kart" style="{kart_stil}">'
                                    f'<div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;"><b>{_sg_escape(str(cari_ad))}</b></div>'
                                    f'<div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">{_sg_escape(str(belge_no_b))} • {_sg_escape(str(belge_tur))}</div>'
                                    f'</div>',
                                    unsafe_allow_html=True,
                                )
                            with col_ok:
                                st.button(
                                    f"{format_tr(genel_top_b)} ₺ ›",
                                    key=f"cikis_kart_guncelle_{b_id}",
                                    on_click=_cikis_fatura_onizleme_ac,
                                    args=(b_id,),
                                    help="Fatura önizlemesini tam ekran aç",
                                    use_container_width=False,
                                )
                                st.markdown(f'<div class="gecmis-tarih">{tarih_str}</div>', unsafe_allow_html=True)
                            col_sil, col_duz = st.columns([1, 1], gap="small")
                            with col_sil:
                                if st.button("🗑 Sil", key=f"cikis_liste_sil_{b_id}", help="Bu kaydı sil", use_container_width=False):
                                    st.session_state["cikis_liste_acik"] = True
                                    st.session_state["cikis_sil_onay_liste_id"] = b_id
                                    st.rerun()
                            with col_duz:
                                st.button("›  Düzenle", key=f"cikis_liste_duzenle_{b_id}", help="Bu kaydı düzenle", use_container_width=False, on_click=belgeyi_forma_aktar, args=(b_id,))

                            if st.session_state.get("cikis_sil_onay_liste_id") == b_id:
                                st.warning(f"**{belge_no_b}** belgesini silmek istediğinize emin misiniz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"conf_liste_cikis_{b_id}", use_container_width=True):
                                        st.session_state["cikis_liste_acik"] = True
                                        st.session_state["cikis_sil_onay_liste_id"] = None
                                        ok, msg = cikis_belgesini_veritabanindan_sil(b_id)
                                        if ok:
                                            if st.session_state.get("cikis_secili_id") == b_id:
                                                st.session_state["cikis_pending_rev_inc"] = 1
                                                st.session_state["cikis_pending_secili_id"] = None
                                                st.session_state["cikis_pending_kalemler"] = []
                                                st.session_state["cikis_secili_cari_id"] = None
                                                st.session_state["cikis_secili_stok_id"] = None
                                                st.session_state["cikis_duzenlenen_kalem_idx"] = None
                                            st.toast(msg, icon="🗑️")
                                            st.rerun()
                                        else:
                                            st.error(msg)
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"canc_liste_cikis_{b_id}", use_container_width=True):
                                        st.session_state["cikis_liste_acik"] = True
                                        st.session_state["cikis_sil_onay_liste_id"] = None
                                        st.rerun()

    if st.session_state.get("cikis_kayit_sonucu") is not None:
        cikis_kayit_sonuc_dialog()
    canli_para_formati_aktif_et()
    cikis_oneri_listesini_aktif_et(cariler, stoklar)


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Çıkış / Satış", layout="wide", initial_sidebar_state="collapsed")
    fatura_cikis_ekrani_bileseni()