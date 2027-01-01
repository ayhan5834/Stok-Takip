import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime
from html import escape as _sg_escape
from typing import Any, Iterator

import streamlit as st
import streamlit.components.v1 as components

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
if ROOT_DIR and ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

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

CARI_GRUPLARI = ["GENEL", "MÜŞTERİ", "TEDARİKÇİ"]
ILLER = [
    "İl Seçiniz", "İstanbul", "Ankara", "İzmir", "Bursa", "Antalya",
    "Adana", "Konya", "Gaziantep", "Kocaeli", "Mersin", "Diğer",
]
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Geçersiz SQL tanımlayıcısı: {name!r}")
    return f'"{name}"'


def tr_lower(metin: str) -> str:
    return str(metin or "").replace("İ", "i").replace("I", "ı").lower()


def tr_capitalize_word(kelime: str) -> str:
    if not kelime:
        return ""
    kucuk = tr_lower(kelime)
    ilk = kucuk[0]
    ilk_buyuk = "İ" if ilk == "i" else ("I" if ilk == "ı" else ilk.upper())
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
        "tic": "Tic.", "tic.": "Tic.",
    }

    def duzenle(k):
        return kisaltmalar.get(tr_lower(k), tr_capitalize_word(k))

    return " ".join(
        "-".join(duzenle(k) for k in parca.split("-"))
        for parca in temiz.split(" ")
    )


def _resolve_dsn() -> str:
    try:
        from database.db_baglanti import get_database_url
        url = str(get_database_url() or "").strip()
        if url:
            return url
    except ImportError:
        pass

    env_url = str(os.environ.get("DATABASE_URL", "") or "").strip()
    if env_url:
        return env_url

    try:
        secret_url = str(st.secrets.get("DATABASE_URL", "") or "").strip()
        if secret_url:
            return secret_url
    except Exception:
        pass

    raise RuntimeError(
        "Ortak veritabanı modülü bulunamadı ve DATABASE_URL tanımlı değil. "
        "database/db_baglanti.py dosyasını ve proje kök dizinini kontrol edin."
    )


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
        return None


@contextmanager
def get_connection() -> Iterator[Any]:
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
        raise RuntimeError("Supabase bağlantı dizesi bulunamadı.")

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
        with _PgConnectionWrapper(psycopg.connect(dsn, autocommit=False), True) as wrapped:
            yield wrapped
        return
    if _PSYCOPG2_OK:
        with _PgConnectionWrapper(psycopg2.connect(dsn), False) as wrapped:
            yield wrapped
        return
    raise RuntimeError("psycopg veya psycopg2 kurulu değil.")


def ensure_columns(cur, table_name: str, expected_cols: dict):
    tbl_q = _quote_ident(table_name)
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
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
            ensure_columns(
                cur,
                "cariler",
                {
                    "ticari_unvan": "TEXT",
                    "grup": "TEXT DEFAULT 'Müşteri'",
                    "grubu": "TEXT DEFAULT 'GENEL'",
                    "yetkili_kisi": "TEXT",
                    "vergi_dairesi": "TEXT",
                    "vergi_no": "TEXT",
                    "telefon": "TEXT",
                    "eposta": "TEXT",
                    "il": "TEXT",
                    "ilce": "TEXT",
                    "mahalle": "TEXT",
                    "cadde": "TEXT",
                    "sokak": "TEXT",
                    "kapi_no": "TEXT",
                    "adres": "TEXT",
                    "bakiye": "NUMERIC(14, 2) DEFAULT 0",
                    "guncelleme_tarihi": "DATE DEFAULT CURRENT_DATE",
                },
            )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            st.error(f"Cari veritabanı hatası: {exc}")
            raise
        finally:
            cur.close()


def format_tr(val) -> str:
    try:
        num = float(val or 0.0)
    except (ValueError, TypeError):
        num = 0.0
    return f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih_tr(val) -> str:
    if not val:
        return "-"
    try:
        if isinstance(val, (date, datetime)):
            return val.strftime("%d.%m.%Y")
        return datetime.strptime(str(val)[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return str(val)


def _normalize_text(val) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() == "none" else s


def _sanitize_vergi_no(val) -> str:
    return re.sub(r"\D", "", _normalize_text(val))[:11]


def _format_telefon(val) -> str:
    rakamlar = re.sub(r"\D", "", _normalize_text(val))
    if not rakamlar:
        return ""
    rakamlar = (rakamlar if rakamlar.startswith("0") else "0" + rakamlar)[:11]
    if len(rakamlar) <= 1:
        return "0 ("
    if len(rakamlar) <= 4:
        return f"0 ({rakamlar[1:]}"
    if len(rakamlar) <= 7:
        return f"0 ({rakamlar[1:4]}) {rakamlar[4:]}"
    if len(rakamlar) <= 9:
        return f"0 ({rakamlar[1:4]}) {rakamlar[4:7]} {rakamlar[7:]}"
    return f"0 ({rakamlar[1:4]}) {rakamlar[4:7]} {rakamlar[7:9]} {rakamlar[9:11]}"


def _validate_cari_fields(ticari_unvan, eposta, ilce, vergi_dairesi):
    if not _normalize_text(ticari_unvan):
        return False, "Lütfen Ticari Ünvan alanını doldurun."
    eposta_temiz = _normalize_text(eposta)
    if eposta_temiz and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", eposta_temiz):
        return False, "Lütfen geçerli bir e-posta adresi girin."
    ilce_temiz = _normalize_text(ilce)
    if ilce_temiz and re.search(r"[0-9\u0660-\u0669\u06F0-\u06F9]", ilce_temiz):
        return False, "İlçe alanına rakam girilemez."
    vd_temiz = _normalize_text(vergi_dairesi)
    if vd_temiz and re.search(r"[0-9\u0660-\u0669\u06F0-\u06F9]", vd_temiz):
        return False, "Vergi Dairesi alanına rakam girilemez."
    return True, ""


def _format_acik_adres(row: dict) -> str:
    parcalar = []
    for etiket, alan in (
        ("Mah.", "mahalle"),
        ("Cad.", "cadde"),
        ("Sok.", "sokak"),
        ("No:", "kapi_no"),
    ):
        deger = baslik_harfleri_buyut(_normalize_text(row.get(alan)))
        if deger:
            parcalar.append(f"{etiket} {deger}" if etiket == "No:" else f"{deger} {etiket}")
    il_ilce = "/".join(
        p for p in (
            baslik_harfleri_buyut(_normalize_text(row.get("ilce"))),
            baslik_harfleri_buyut(_normalize_text(row.get("il"))),
        ) if p
    )
    if il_ilce:
        parcalar.append(il_ilce)
    return " ".join(parcalar) if parcalar else (_normalize_text(row.get("adres")) or "-")


def sonraki_cari_kodu() -> str:
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT cari_kodu FROM public.cariler WHERE cari_kodu LIKE 'CRI-%' ORDER BY id DESC LIMIT 1")
            row = cur.fetchone()
        finally:
            cur.close()
    sira = 1
    if row:
        row_d = dict(row)
        if row_d.get("cari_kodu"):
            parca = str(row_d["cari_kodu"]).split("-")
            if len(parca) == 2 and parca[1].isdigit():
                sira = int(parca[1]) + 1
    return f"CRI-{sira:04d}"


@st.cache_data(ttl=120)
def get_cari_ozet_ve_liste():
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS cari_adedi,
                    COALESCE(SUM(CASE WHEN COALESCE(bakiye, 0) > 0 THEN bakiye ELSE 0 END), 0) AS alacak_toplam,
                    COALESCE(SUM(CASE WHEN COALESCE(bakiye, 0) < 0 THEN ABS(bakiye) ELSE 0 END), 0) AS borc_toplam,
                    COALESCE(SUM(COALESCE(bakiye, 0)), 0) AS net_bakiye
                FROM public.cariler
                """
            )
            ozet = dict(cur.fetchone() or {})
            cur.execute("SELECT * FROM public.cariler ORDER BY id DESC")
            cariler = [dict(r) for r in cur.fetchall()]
            for c in cariler:
                unvan = (
                    _normalize_text(c.get("ticari_unvan"))
                    or _normalize_text(c.get("unvan"))
                    or _normalize_text(c.get("cari_adi"))
                )
                c["unvan"] = baslik_harfleri_buyut(unvan)
                c["grup_etkin"] = (
                    _normalize_text(c.get("grubu"))
                    or _normalize_text(c.get("grup"))
                    or "GENEL"
                ).upper()
            return (
                int(ozet.get("cari_adedi") or 0),
                float(ozet.get("alacak_toplam") or 0.0),
                float(ozet.get("borc_toplam") or 0.0),
                float(ozet.get("net_bakiye") or 0.0),
                cariler,
            )
        finally:
            cur.close()


def cari_kaydet_veya_guncelle(veri: dict, duzenlenen_id=None):
    valid, err = _validate_cari_fields(
        veri.get("unvan"),
        veri.get("eposta"),
        veri.get("ilce"),
        veri.get("vergi_dairesi"),
    )
    if not valid:
        return False, err

    unvan = baslik_harfleri_buyut(veri.get("unvan"))
    cari_kodu = _normalize_text(veri.get("cari_kodu")) or sonraki_cari_kodu()
    grup = (veri.get("grup") or "GENEL").upper()
    telefon = _format_telefon(veri.get("telefon"))
    eposta = _normalize_text(veri.get("eposta"))
    yetkili = baslik_harfleri_buyut(veri.get("yetkili_kisi"))
    vd = baslik_harfleri_buyut(veri.get("vergi_dairesi"))
    vn = _sanitize_vergi_no(veri.get("vergi_no"))
    il = baslik_harfleri_buyut(veri.get("il"))
    ilce = baslik_harfleri_buyut(veri.get("ilce"))
    mahalle = baslik_harfleri_buyut(veri.get("mahalle"))
    cadde = baslik_harfleri_buyut(veri.get("cadde"))
    sokak = baslik_harfleri_buyut(veri.get("sokak"))
    kapi_no = _normalize_text(veri.get("kapi_no"))
    adres = _format_acik_adres(
        {
            "mahalle": mahalle,
            "cadde": cadde,
            "sokak": sokak,
            "kapi_no": kapi_no,
            "ilce": ilce,
            "il": il,
        }
    )

    with get_connection() as conn:
        cur = conn.cursor()
        try:
            if duzenlenen_id is not None:
                cur.execute(
                    """
                    UPDATE public.cariler
                    SET cari_kodu = ?, unvan = ?, ticari_unvan = ?, grup = ?, grubu = ?,
                        yetkili_kisi = ?, telefon = ?, eposta = ?, vergi_dairesi = ?, vergi_no = ?,
                        il = ?, ilce = ?, mahalle = ?, cadde = ?, sokak = ?, kapi_no = ?,
                        adres = ?, guncelleme_tarihi = CURRENT_DATE
                    WHERE id = ?
                    """,
                    (
                        cari_kodu, unvan, unvan, grup.title(), grup,
                        yetkili, telefon, eposta, vd, vn,
                        il, ilce, mahalle, cadde, sokak, kapi_no,
                        adres, int(duzenlenen_id),
                    ),
                )
                msg = f"{unvan} ({cari_kodu}) güncellendi."
            else:
                cur.execute(
                    """
                    INSERT INTO public.cariler (
                        cari_kodu, unvan, ticari_unvan, grup, grubu,
                        yetkili_kisi, telefon, eposta, vergi_dairesi, vergi_no,
                        il, ilce, mahalle, cadde, sokak, kapi_no, adres, bakiye, guncelleme_tarihi
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_DATE)
                    """,
                    (
                        cari_kodu, unvan, unvan, grup.title(), grup,
                        yetkili, telefon, eposta, vd, vn,
                        il, ilce, mahalle, cadde, sokak, kapi_no, adres,
                    ),
                )
                msg = f"{unvan} ({cari_kodu}) kaydedildi."
            conn.commit()
            get_cari_ozet_ve_liste.clear()
            return True, msg
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            return False, f"Veritabanı kısıt hatası ({cari_kodu}): {exc}"
        except Exception as exc:
            conn.rollback()
            hata = str(exc).lower()
            if "unique" in hata or "duplicate" in hata:
                return False, f"{cari_kodu} cari kodu zaten kayıtlı."
            return False, f"Kayıt sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def cari_sil(cari_id: int):
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT unvan FROM public.cariler WHERE id = ?", (int(cari_id),))
            row = cur.fetchone()
            ad = (dict(row) if row else {}).get("unvan") or "Cari"
            cur.execute("DELETE FROM public.cariler WHERE id = ?", (int(cari_id),))
            conn.commit()
            get_cari_ozet_ve_liste.clear()
            return True, f"{ad} silindi."
        except Exception as exc:
            conn.rollback()
            return False, f"Silme sırasında hata oluştu: {exc}"
        finally:
            cur.close()


def cari_oneri_listesini_aktif_et(cariler):
    veri = json.dumps(
        [
            {"ad": str(c.get("unvan") or ""), "kod": str(c.get("cari_kodu") or "")}
            for c in cariler if c.get("unvan")
        ],
        ensure_ascii=False,
    ).replace("<", "\\u003c")
    components.html(
        f"""
        <script>
        (function() {{
            const win = window.parent;
            const doc = win.document;
            const list = {veri};
            const sahip = 'cari-eslesik-oneri';
            if (win[sahip]) {{ win[sahip].list = list; return; }}
            const durum = {{ list }};
            win[sahip] = durum;
            function kapat() {{ doc.getElementById('cari-oneri-menu')?.remove(); }}
            function kucuk(s) {{ return String(s || '').replace(/İ/g,'i').replace(/I/g,'ı').toLocaleLowerCase('tr-TR'); }}
            doc.addEventListener('pointerdown', e => {{
                const m = doc.getElementById('cari-oneri-menu');
                if (m && !m.contains(e.target)) kapat();
            }}, true);
            doc.addEventListener('input', e => {{
                const el = e.target;
                if (!el || el.getAttribute('placeholder') !== '🔍 Ara...') return;
                kapat();
                const q = kucuk(el.value).trim();
                if (!q) return;
                const eslesen = durum.list.filter(x => kucuk(x.ad).includes(q) || kucuk(x.kod).includes(q)).slice(0, 6);
                if (!eslesen.length) return;
                const r = el.getBoundingClientRect();
                const menu = doc.createElement('div');
                menu.id = 'cari-oneri-menu';
                menu.style.cssText = `position:fixed;z-index:99998;left:${{r.left}}px;top:${{r.bottom+4}}px;width:${{Math.max(r.width,220)}}px;background:#2c3e50;color:#fff;border-radius:8px;overflow:hidden;box-shadow:0 10px 24px rgba(15,23,42,.3)`;
                eslesen.forEach(x => {{
                    const b = doc.createElement('button');
                    b.type = 'button';
                    b.style.cssText = 'display:block;width:100%;padding:7px 10px;border:0;border-bottom:1px solid rgba(255,255,255,.1);background:transparent;color:#fff;text-align:left;font-size:12px;cursor:pointer';
                    b.textContent = `${{x.ad}} (${{x.kod}})`;
                    b.addEventListener('pointerdown', ev => ev.preventDefault());
                    b.addEventListener('click', () => {{
                        const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set;
                        setter.call(el, x.ad);
                        el.dispatchEvent(new win.Event('input', {{ bubbles: true }}));
                        kapat();
                    }});
                    menu.appendChild(b);
                }});
                doc.body.appendChild(menu);
            }});
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def cari_canli_bicim_aktif_et():
    components.html(
        r"""
        <script>
        (function () {
            const win = window.parent;
            const doc = win.document;
            if (win['cari-canli-bicim']) return;
            win['cari-canli-bicim'] = true;

            const baslikAlanlari = [
                "Ticari Ünvan *",
                "Yetkili Kişi",
                "Mahalle",
                "Cadde",
                "Sokak",
                "İlçe",
                "Vergi Dairesi",
            ];

            function etiketAl(input) {
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                return lbl ? lbl.textContent.trim() : "";
            }

            function baslikBuyutTr(val) {
                const temiz = String(val || "").replace(/\s+/g, " ");
                if (!temiz) return "";
                return temiz.split(" ").map(kelime => {
                    if (!kelime) return "";
                    const kucuk = kelime.replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase();
                    const ilk = kucuk[0];
                    const ilkBuyuk = ilk === "i" ? "İ" : (ilk === "ı" ? "I" : ilk.toUpperCase());
                    return ilkBuyuk + kucuk.slice(1);
                }).join(" ");
            }

            function telefonFormatla(val) {
                let rakam = String(val || "").replace(/\D/g, "");
                if (!rakam) return "";
                if (!rakam.startsWith("0")) rakam = "0" + rakam;
                rakam = rakam.slice(0, 11);
                if (rakam.length <= 1) return "0 (";
                if (rakam.length <= 4) return `0 (${rakam.slice(1)}`;
                if (rakam.length <= 7) return `0 (${rakam.slice(1, 4)}) ${rakam.slice(4)}`;
                if (rakam.length <= 9) return `0 (${rakam.slice(1, 4)}) ${rakam.slice(4, 7)} ${rakam.slice(7)}`;
                return `0 (${rakam.slice(1, 4)}) ${rakam.slice(4, 7)} ${rakam.slice(7, 9)} ${rakam.slice(9, 11)}`;
            }

            function nativeSet(input, yeniDeger) {
                const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, "value")?.set;
                if (setter) setter.call(input, yeniDeger);
                else input.value = yeniDeger;
                if (input._valueTracker) input._valueTracker.setValue("");
                input.dispatchEvent(new win.Event("input", { bubbles: true }));
            }

            function isle(e) {
                if (!e || e.isTrusted === false) return;
                const input = e.target;
                if (!input || input.tagName !== "INPUT") return;
                const etiket = etiketAl(input);
                if (!etiket) return;

                if (etiket === "Telefon") {
                    input.setAttribute("inputmode", "tel");
                    const fmt = telefonFormatla(input.value);
                    if (fmt !== input.value) nativeSet(input, fmt);
                    return;
                }

                if (baslikAlanlari.some(h => etiket.includes(h))) {
                    const fmt = e.type === "blur"
                        ? baslikBuyutTr(input.value).trim()
                        : baslikBuyutTr(input.value);
                    if (fmt !== input.value) nativeSet(input, fmt);
                }
            }

            doc.addEventListener("input", isle, true);
            doc.addEventListener("blur", isle, true);
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def _cari_detay_icerigi_ciz(cari: dict):
    unvan = _sg_escape(baslik_harfleri_buyut(cari.get("unvan") or "-"))
    kod = _sg_escape(cari.get("cari_kodu") or "-")
    yetkili = _sg_escape(baslik_harfleri_buyut(cari.get("yetkili_kisi") or "-"))
    tel = _sg_escape(cari.get("telefon") or "-")
    eposta = _sg_escape(cari.get("eposta") or "-")
    vd = _sg_escape(cari.get("vergi_dairesi") or "-")
    vn = _sg_escape(cari.get("vergi_no") or "-")
    adres = _sg_escape(_format_acik_adres(cari))
    bakiye = float(cari.get("bakiye") or 0.0)
    durum = "Alacak" if bakiye > 0 else ("Borç" if bakiye < 0 else "Dengede")

    st.markdown(
        f"""
        <div class="sg-detay-panel">
          <div class="sg-detay-bilgi"><span>Kod: <b>{kod}</b></span><span>Ünvan: <b>{unvan}</b></span></div>
          <div class="sg-detay-bilgi"><span>Yetkili: <b>{yetkili}</b></span><span>Tel: <b>{tel}</b></span></div>
          <div class="sg-detay-cizgi"></div>
          <table class="sg-detay-tablo">
            <thead><tr><th>Alan</th><th>Bilgi</th></tr></thead>
            <tbody>
              <tr><td><b>E-Posta</b></td><td>{eposta}</td></tr>
              <tr><td><b>Vergi Dairesi / No</b></td><td>{vd} / {vn}</td></tr>
              <tr><td><b>Adres</b></td><td>{adres}</td></tr>
            </tbody>
          </table>
          <table class="sg-detay-ozet"><tbody>
            <tr><td>Bakiye ({durum})</td><td>₺ {format_tr(abs(bakiye))}</td></tr>
          </tbody></table>
        </div>
        """,
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Cari Kart Detayı")
    def _cari_tam_ekran_dialog(cari: dict):
        _cari_detay_icerigi_ciz(cari)


def cari_tam_ekran_ac(cari: dict):
    if hasattr(st, "dialog"):
        _cari_tam_ekran_dialog(cari)
    else:
        st.session_state["cari_tam_ekran"] = cari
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
        div[data-testid="stHorizontalBlock"] {
            display: flex !important; flex-wrap: nowrap !important; align-items: center !important;
            width: 100% !important; max-width: 100% !important; gap: 0.35rem !important;
        }
        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            flex: 1 1 0% !important; width: 0 !important; min-width: 0 !important; max-width: 100% !important;
            align-self: flex-start !important;
        }

        .sg-hero-box {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%);
            border-radius: 16px; padding: 14px 12px; color: #ffffff; margin-bottom: 10px;
            box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16); width: 100%; min-width: 0;
        }
        .sg-hero-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin-top: 10px; align-items: center; }
        .sg-hero-col {
            text-align: center; background: rgba(255, 255, 255, 0.12); border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 10px; padding: 8px 4px; min-width: 0;
        }
        .sg-hero-lbl { font-size: 10.5px; color: #ccfbf1; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-hero-val { font-size: 13.5px; font-weight: 700; letter-spacing: -0.2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-header-bar {
            background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 10px 14px;
            margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
        }

        div[data-testid="stTextInput"] label, div[data-testid="stSelectbox"] label {
            font-size: 0.74rem !important; font-weight: 600 !important; color: #334155 !important;
            margin-bottom: 2px !important; white-space: nowrap !important; overflow: hidden !important; text-overflow: ellipsis !important;
        }
        div[data-testid="stTextInput"] input {
            padding: 0.38rem 0.48rem !important; border-radius: 8px !important;
            border: 1px solid #cbd5e1 !important; background-color: #ffffff !important; min-width: 0 !important;
        }
        div[data-baseweb="select"] > div { padding-left: 0.35rem !important; padding-right: 0.35rem !important; min-height: 36px !important; border-radius: 8px !important; }

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important; width: auto !important; min-width: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important;
        }

        div.stButton > button[kind="primary"], div.stButton > button[data-testid="stBaseButton-primary"] {
            background-color: #164e63 !important; border-color: #164e63 !important; color: #ffffff !important; font-weight: 700 !important; border-radius: 8px !important;
        }
        div.stButton > button[kind="primary"]:hover, div.stButton > button[data-testid="stBaseButton-primary"]:hover {
            background-color: #0f766e !important; border-color: #0f766e !important; color: #ffffff !important;
        }
        div.stButton > button[kind="secondary"], div.stButton > button[data-testid="stBaseButton-secondary"], div.stButton > button:disabled {
            background-color: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important; font-weight: 600 !important; border-radius: 8px !important;
        }
        div.stButton > button:disabled { color: #94a3b8 !important; cursor: not-allowed !important; }

        /* Form alt işlem butonları: normal boyut ve tek satır */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_kaydet_"]) {
            gap: 6px !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_kaydet_"]) button {
            height: 38px !important; min-height: 38px !important; padding: 0 10px !important;
            font-size: 13px !important; white-space: nowrap !important;
        }

        /* Müşteri listesi kartları: alış modülü ile bire bir aynı */
        [class*="st-key-cari_liste_kart_"] {
            background: linear-gradient(90deg, #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important;
            border: 1px solid #cfe2ee !important; border-left: 4px solid #0F8A72 !important;
            border-radius: 9px !important; padding: 7px 10px !important; min-height: 62px !important;
            margin-bottom: 5px !important; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04) !important;
        }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] { background: transparent !important; border: 0 !important; padding: 0 !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stVerticalBlock"] { gap: 0 !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] { align-items: flex-start !important; gap: 6px !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] { align-self: flex-start !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stMarkdownContainer"] p { margin: 0 !important; }
        .gecmis-kart { background: transparent !important; border: 0 !important; padding: 0 !important; margin: 0 !important; }
        .gecmis-kart > div:first-child { font-size: .78rem; height: 19px; line-height: 19px; }
        .gecmis-kart > div:nth-child(2) { margin-top: 6px !important; height: 16px; line-height: 16px; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:first-child,
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:first-child { flex: 1 1 auto !important; width: auto !important; min-width: 0 !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important; margin-left: auto !important; text-align: right !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] {
            height: 19px !important; display: flex !important; justify-content: flex-end !important; align-items: flex-start !important; width: 100% !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] button {
            height: 19px !important; min-height: 19px !important; max-height: 19px !important; padding: 0 !important; border: 0 !important;
            box-shadow: none !important; background: transparent !important; color: #087b74 !important; font-size: .78rem !important;
            font-weight: 800 !important; line-height: 19px !important; white-space: nowrap !important; width: auto !important; margin: 0 0 0 auto !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] button:hover {
            color: #0F8A72 !important; background: transparent !important;
        }
        .gecmis-tarih {
            font-size: .69rem !important; color: #64748b !important; text-align: right !important;
            width: 100% !important; white-space: nowrap !important; height: 16px !important; line-height: 16px !important; margin: 6px 0 0 !important;
        }

        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_sil_"]) {
            margin-top: 3px !important; align-items: center !important;
        }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_sil_"]) > div[data-testid="column"]:first-child,
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_sil_"]) > div[data-testid="stColumn"]:first-child {
            flex: 0 0 auto !important; width: auto !important; min-width: 0 !important; margin-left: 0 !important; margin-right: auto !important; text-align: left !important;
        }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_sil_"]) > div[data-testid="column"]:last-child,
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_sil_"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 auto !important; width: auto !important; margin-left: auto !important; text-align: right !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_liste_sil_"] {
            display: flex !important; justify-content: flex-start !important; align-items: center !important; width: auto !important; margin-left: 0 !important; margin-right: auto !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_liste_sil_"] > div,
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_liste_sil_"] button {
            background: transparent !important; border: none !important; box-shadow: none !important; border-radius: 0 !important;
            padding: 2px 0 !important; margin: 3px auto 0 0 !important; min-height: 22px !important; height: 22px !important; width: auto !important;
            color: #dc2626 !important; font-size: .72rem !important; font-weight: 700 !important; line-height: 18px !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_liste_sil_"] button:hover {
            background: transparent !important; border: none !important; color: #b91c1c !important; box-shadow: none !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_liste_duzenle_"] {
            display: flex !important; justify-content: flex-end !important; width: auto !important; margin-left: auto !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_liste_duzenle_"] button {
            background: transparent !important; border: none !important; box-shadow: none !important; border-radius: 0 !important;
            padding: 2px 0 !important; margin: 3px 0 0 auto !important; min-height: 22px !important; height: 22px !important; width: auto !important;
            color: #087b74 !important; font-size: .72rem !important; font-weight: 700 !important; line-height: 18px !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_liste_duzenle_"] button:hover {
            background: transparent !important; border: none !important; color: #087b74 !important; box-shadow: none !important;
        }

        @media screen and (max-width: 480px) {
            [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
            [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
                flex: 0 0 112px !important; width: 112px !important; min-width: 112px !important; max-width: 112px !important;
            }
            [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] button { font-size: .74rem !important; }
        }

        .sg-detay-panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; color: #0f172a; font-size: .72rem; overflow-x: auto; }
        .sg-detay-bilgi { display: flex; justify-content: space-between; gap: 8px; margin-top: 5px; }
        .sg-detay-bilgi:first-child { margin-top: 0; }
        .sg-detay-cizgi { border-top: 1px dashed #cbd5e1; margin: 11px 0; }
        .sg-detay-tablo { width: 100%; border-collapse: collapse; font-size: .70rem; }
        .sg-detay-tablo th { background: #164e63; color: #fff; padding: 9px 6px; text-align: left; }
        .sg-detay-tablo td { background: #fff; border: 1px solid #e2e8f0; padding: 9px 6px; }
        .sg-detay-ozet { width: 75%; margin: 12px 0 0 auto; border-collapse: collapse; font-size: .7rem; }
        .sg-detay-ozet td { border: 1px solid #e2e8f0; padding: 7px 6px; }
        .sg-detay-ozet td:last-child { text-align: right; font-weight: 700; }
        .sg-detay-ozet tr:last-child td { background: #e2e8f0; font-weight: 800; }
        details summary { outline: none !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def musteri_carileri_bileseni():
    init_db()
    apply_styles()

    st.session_state.setdefault("cari_form_rev", 0)
    st.session_state.setdefault("cari_secili_id", None)
    st.session_state.setdefault("cari_sil_onay_liste_id", None)
    st.session_state.setdefault("cari_liste_acik", False)
    st.session_state.setdefault("cari_tam_ekran", None)

    if st.session_state.get("cari_tam_ekran") and not hasattr(st, "dialog"):
        with st.container(border=True):
            c_sol, c_sag = st.columns([5.2, 1.4], gap="small")
            with c_sol:
                st.markdown("### 🖥️ Cari Kart Detayı")
            with c_sag:
                if st.button("✖ Kapat", key="cari_tam_ekran_kapat", use_container_width=True):
                    st.session_state["cari_tam_ekran"] = None
                    st.rerun()
            _cari_detay_icerigi_ciz(st.session_state["cari_tam_ekran"])

    def formu_temizle():
        yeni_rev = st.session_state["cari_form_rev"] + 1
        st.session_state["cari_form_rev"] = yeni_rev
        st.session_state["cari_secili_id"] = None
        st.session_state["cari_sil_onay_liste_id"] = None
        st.session_state[f"cari_kod_{yeni_rev}"] = sonraki_cari_kodu()
        st.session_state[f"cari_grup_{yeni_rev}"] = "GENEL"
        for k in (
            "cari_unvan_", "cari_yetkili_", "cari_tel_", "cari_eposta_",
            "cari_vd_", "cari_vn_", "cari_mah_", "cari_cad_", "cari_sok_",
            "cari_no_", "cari_ilce_",
        ):
            st.session_state[f"{k}{yeni_rev}"] = ""
        st.session_state[f"cari_il_{yeni_rev}"] = "İl Seçiniz"

    def cariyi_forma_aktar(cari: dict):
        yeni_rev = st.session_state["cari_form_rev"] + 1
        st.session_state["cari_form_rev"] = yeni_rev
        st.session_state["cari_secili_id"] = int(cari["id"])
        st.session_state["cari_sil_onay_liste_id"] = None
        st.session_state["cari_liste_acik"] = True
        st.session_state[f"cari_kod_{yeni_rev}"] = _normalize_text(cari.get("cari_kodu")) or sonraki_cari_kodu()
        grup = cari.get("grup_etkin") if cari.get("grup_etkin") in CARI_GRUPLARI else "GENEL"
        st.session_state[f"cari_grup_{yeni_rev}"] = grup
        st.session_state[f"cari_unvan_{yeni_rev}"] = _normalize_text(cari.get("unvan"))
        st.session_state[f"cari_yetkili_{yeni_rev}"] = _normalize_text(cari.get("yetkili_kisi"))
        st.session_state[f"cari_tel_{yeni_rev}"] = _format_telefon(cari.get("telefon"))
        st.session_state[f"cari_eposta_{yeni_rev}"] = _normalize_text(cari.get("eposta"))
        st.session_state[f"cari_vd_{yeni_rev}"] = _normalize_text(cari.get("vergi_dairesi"))
        st.session_state[f"cari_vn_{yeni_rev}"] = _sanitize_vergi_no(cari.get("vergi_no"))
        st.session_state[f"cari_mah_{yeni_rev}"] = _normalize_text(cari.get("mahalle"))
        st.session_state[f"cari_cad_{yeni_rev}"] = _normalize_text(cari.get("cadde"))
        st.session_state[f"cari_sok_{yeni_rev}"] = _normalize_text(cari.get("sokak"))
        st.session_state[f"cari_no_{yeni_rev}"] = _normalize_text(cari.get("kapi_no"))
        st.session_state[f"cari_ilce_{yeni_rev}"] = _normalize_text(cari.get("ilce"))
        il_val = baslik_harfleri_buyut(_normalize_text(cari.get("il")))
        st.session_state[f"cari_il_{yeni_rev}"] = il_val if il_val in ILLER else "İl Seçiniz"

    rev = st.session_state["cari_form_rev"]
    st.session_state.setdefault(f"cari_kod_{rev}", sonraki_cari_kodu())
    st.session_state.setdefault(f"cari_grup_{rev}", "GENEL")
    st.session_state.setdefault(f"cari_il_{rev}", "İl Seçiniz")
    for k in (
        "cari_unvan_", "cari_yetkili_", "cari_tel_", "cari_eposta_",
        "cari_vd_", "cari_vn_", "cari_mah_", "cari_cad_", "cari_sok_",
        "cari_no_", "cari_ilce_",
    ):
        st.session_state.setdefault(f"{k}{rev}", "")

    if st.session_state.get("cari_bildirim"):
        tur, mesaj = st.session_state.pop("cari_bildirim")
        (st.success if tur == "ok" else (st.warning if tur == "warn" else st.error))(mesaj)

    cari_adedi, alacak_toplam, borc_toplam, net_bakiye, tum_cariler = get_cari_ozet_ve_liste()
    secili_id = st.session_state.get("cari_secili_id")
    duzenleme_aktif = bool(secili_id)

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">👥 Müşteri & Cari Kartları</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Cari hesap açılışı, bakiye takibi ve iletişim bilgileri</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{cari_adedi}<br><span style="font-size:10px; font-weight:400;">Cari</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Toplam Alacak</div><div class="sg-hero-val">₺ {format_tr(alacak_toplam)}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Toplam Borç</div><div class="sg-hero-val">₺ {format_tr(borc_toplam)}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Net Bakiye</div><div class="sg-hero-val">₺ {format_tr(net_bakiye)}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar">
<span style="font-weight:700; color:#0f172a;">📇 Cari Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Cari Kodu</span>
</div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        st.markdown(f"#### {'✏️ Cari Düzenle' if duzenleme_aktif else 'Yeni Cari Kartı'}")
        c1, c2 = st.columns([1.0, 1.2], gap="small")
        with c1:
            cari_kodu = st.text_input("Cari Kodu", key=f"cari_kod_{rev}")
        with c2:
            grup = st.selectbox("Grubu", CARI_GRUPLARI, key=f"cari_grup_{rev}")

        u1, u2 = st.columns([1.2, 1.0], gap="small")
        with u1:
            unvan = st.text_input("Ticari Ünvan *", key=f"cari_unvan_{rev}")
        with u2:
            yetkili_kisi = st.text_input("Yetkili Kişi", key=f"cari_yetkili_{rev}")

        t1, t2 = st.columns(2, gap="small")
        with t1:
            telefon = st.text_input("Telefon", max_chars=17, key=f"cari_tel_{rev}")
        with t2:
            eposta = st.text_input("E-Posta", key=f"cari_eposta_{rev}")

        with st.expander("⚙️ Adres & Vergi Bilgileri (Opsiyonel)", expanded=duzenleme_aktif):
            s1, s2 = st.columns(2, gap="small")
            with s1:
                mahalle = st.text_input("Mahalle", key=f"cari_mah_{rev}")
            with s2:
                cadde = st.text_input("Cadde", key=f"cari_cad_{rev}")
            s3, s4 = st.columns([1.3, 0.7], gap="small")
            with s3:
                sokak = st.text_input("Sokak", key=f"cari_sok_{rev}")
            with s4:
                kapi_no = st.text_input("No", key=f"cari_no_{rev}")
            s5, s6 = st.columns(2, gap="small")
            with s5:
                ilce = st.text_input("İlçe", key=f"cari_ilce_{rev}")
            with s6:
                il_secim = st.selectbox("İl", ILLER, key=f"cari_il_{rev}")
                il = "" if il_secim == "İl Seçiniz" else il_secim
            s7, s8 = st.columns(2, gap="small")
            with s7:
                vergi_dairesi = st.text_input("Vergi Dairesi", key=f"cari_vd_{rev}")
            with s8:
                vergi_no = st.text_input("Vergi No", max_chars=11, key=f"cari_vn_{rev}")

        paket = {
            "cari_kodu": cari_kodu, "unvan": unvan, "grup": grup, "yetkili_kisi": yetkili_kisi,
            "telefon": _format_telefon(telefon), "eposta": eposta, "mahalle": mahalle,
            "cadde": cadde, "sokak": sokak, "kapi_no": kapi_no, "ilce": ilce, "il": il,
            "vergi_dairesi": vergi_dairesi, "vergi_no": vergi_no,
        }

        b1, b2, b3 = st.columns(3, gap="small")
        with b1:
            if st.button("Kaydet", type="primary" if not duzenleme_aktif else "secondary", disabled=duzenleme_aktif, use_container_width=True, key=f"cari_kaydet_{rev}"):
                ok, msg = cari_kaydet_veya_guncelle(paket)
                if ok:
                    formu_temizle()
                    st.session_state["cari_bildirim"] = ("ok", msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b2:
            if st.button("Düzenle", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"cari_duzenle_{rev}"):
                ok, msg = cari_kaydet_veya_guncelle(paket, duzenlenen_id=secili_id)
                if ok:
                    formu_temizle()
                    st.session_state["cari_bildirim"] = ("ok", msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b3:
            if st.button("Temizle", type="secondary", use_container_width=True, key=f"cari_temizle_{rev}"):
                formu_temizle()
                st.rerun()

    if tum_cariler:
        def _cari_liste_acik_tut():
            st.session_state["cari_liste_acik"] = True

        with st.expander(
            f"📋 Müşteri / Cari Listesi ({cari_adedi} Kayıt)",
            expanded=bool(st.session_state.get("cari_liste_acik", False)),
        ):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="cari_liste_arama",
                    on_change=_cari_liste_acik_tut,
                )
            with col_menu:
                gorunum = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="cari_liste_gorunum",
                    on_change=_cari_liste_acik_tut,
                )

            q = tr_lower(arama.strip())
            gosterilen = [
                c for c in tum_cariler
                if not q
                or q in tr_lower(c.get("unvan", ""))
                or q in tr_lower(c.get("cari_kodu", ""))
                or q in tr_lower(c.get("grup_etkin", ""))
                or q in tr_lower(c.get("telefon", ""))
            ]

            if not gosterilen:
                st.info("Arama kriterine uygun cari bulunamadı.")
            elif gorunum == "ÖzelTablo":
                tablo_satirlari = [
                    {
                        "Ünvan": c.get("unvan") or "-",
                        "Kod": c.get("cari_kodu") or "-",
                        "Grup": c.get("grup_etkin") or "GENEL",
                        "Tarih": _tarih_tr(c.get("guncelleme_tarihi")),
                        "Bakiye": f"{format_tr(abs(float(c.get('bakiye') or 0)))} ₺ {'A' if float(c.get('bakiye') or 0) > 0 else ('B' if float(c.get('bakiye') or 0) < 0 else '')}".strip(),
                    }
                    for c in gosterilen
                ]
                st.dataframe(tablo_satirlari, width="stretch", hide_index=True, key="cari_ozet_tablo_df")
            else:
                yukseklik = 420 if len(gosterilen) > 4 else "content"
                with st.container(height=yukseklik, border=False):
                    for c in gosterilen:
                        c_id = int(c["id"])
                        aktif = secili_id is not None and int(secili_id) == c_id
                        unvan_b = c.get("unvan") or "-"
                        kod_b = c.get("cari_kodu") or "-"
                        grup_b = c.get("grup_etkin") or "GENEL"
                        tarih_b = _tarih_tr(c.get("guncelleme_tarihi"))
                        bakiye_b = float(c.get("bakiye") or 0.0)
                        bakiye_etiket = f"{format_tr(abs(bakiye_b))} ₺ {'A' if bakiye_b > 0 else ('B' if bakiye_b < 0 else '')}".strip() + " ›"

                        with st.container(border=True, key=f"cari_liste_kart_{c_id}"):
                            col_k, col_s = st.columns([4.8, 1.7], gap="small")
                            with col_k:
                                st.markdown(
                                    f"""<div class="gecmis-kart" style="{'background:#f0fdfa; border-radius:8px;' if aktif else ''}">
                                        <div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;"><b>{_sg_escape(unvan_b)}</b></div>
                                        <div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">{_sg_escape(kod_b)} • {_sg_escape(grup_b)}</div>
                                    </div>""",
                                    unsafe_allow_html=True,
                                )
                            with col_s:
                                st.button(
                                    bakiye_etiket,
                                    key=f"cari_kart_sec_{c_id}",
                                    on_click=cari_tam_ekran_ac,
                                    args=(c,),
                                    help="Cari detayını aç",
                                    width="content",
                                )
                                st.markdown(f'<div class="gecmis-tarih">{tarih_b}</div>', unsafe_allow_html=True)

                            eylem_sol, eylem_sag = st.columns([1, 1], gap="small")
                            with eylem_sol:
                                if st.button(
                                    "🗑 Sil",
                                    key=f"cari_liste_sil_{c_id}",
                                    help="Bu kaydı sil",
                                    width="content",
                                ):
                                    st.session_state["cari_liste_acik"] = True
                                    st.session_state["cari_sil_onay_liste_id"] = c_id
                                    st.rerun()
                            with eylem_sag:
                                st.button(
                                    "›  Düzenle",
                                    key=f"cari_liste_duzenle_{c_id}",
                                    help="Bu kaydı düzenle",
                                    width="content",
                                    on_click=cariyi_forma_aktar,
                                    args=(c,),
                                )

                            if st.session_state.get("cari_sil_onay_liste_id") == c_id:
                                st.warning(f"**{_sg_escape(unvan_b)}** carisini silmek istediğinize emin misiniz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"conf_liste_cari_{c_id}", use_container_width=True):
                                        st.session_state["cari_liste_acik"] = True
                                        st.session_state["cari_sil_onay_liste_id"] = None
                                        ok, msg = cari_sil(c_id)
                                        if ok:
                                            if st.session_state.get("cari_secili_id") == c_id:
                                                formu_temizle()
                                            st.toast(msg, icon="🗑️")
                                            st.rerun()
                                        else:
                                            st.error(msg)
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"canc_liste_cari_{c_id}", use_container_width=True):
                                        st.session_state["cari_liste_acik"] = True
                                        st.session_state["cari_sil_onay_liste_id"] = None
                                        st.rerun()

    cari_oneri_listesini_aktif_et(tum_cariler)
    cari_canli_bicim_aktif_et()


musteri_cari_ekrani_bileseni = musteri_carileri_bileseni


if __name__ == "__main__":
    st.set_page_config(page_title="Müşteri & Cari", layout="wide", initial_sidebar_state="collapsed")
    musteri_carileri_bileseni()