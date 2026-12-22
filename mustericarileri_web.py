import os
import re
import json
import sqlite3
from html import escape as _html_escape
from html import escape as _sg_escape
from datetime import date, datetime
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

CARI_GRUPLARI = ["GENEL", "MÜŞTERİ", "TEDARİKÇİ"]
ILLER = [
    "İl Seçiniz", "İstanbul", "Ankara", "İzmir", "Bursa", "Antalya",
    "Adana", "Konya", "Gaziantep", "Kocaeli", "Mersin", "Diğer",
]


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
    return " ".join(tr_capitalize_word(p) for p in temiz.split(" "))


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

    @property
    def lastrowid(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        return row.get("id") if isinstance(row, dict) else row[0]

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
        kwargs={"row_factory": dict_row, "prepare_threshold": None},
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
        raise RuntimeError("Supabase bağlantı dizesi bulunamadı.")

    pool = get_pg_pool(dsn)
    if pool is not None:
        return _PgConnectionWrapper(pool.getconn(), True, pool=pool)

    if _PSYCOPG_VER == 3:
        return _PgConnectionWrapper(psycopg.connect(dsn, autocommit=False), True)
    if _PSYCOPG2_OK:
        return _PgConnectionWrapper(psycopg2.connect(dsn), False)
    raise RuntimeError("psycopg veya psycopg2 kurulu değil.")


def ensure_columns(cur, table_name: str, expected_cols: dict):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
        raise ValueError(f"Geçersiz tablo adı: {table_name}")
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
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", col_name):
            raise ValueError(f"Geçersiz sütun adı: {col_name}")
        if col_name not in existing:
            cur.execute(f'ALTER TABLE public."{table_name}" ADD COLUMN "{col_name}" {col_def}')


@st.cache_resource
def init_db():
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
        conn.close()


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
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT cari_kodu FROM public.cariler WHERE cari_kodu LIKE 'CRI-%' ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
    finally:
        cur.close()
        conn.close()
    sira = 1
    if row and row.get("cari_kodu"):
        parca = str(row["cari_kodu"]).split("-")
        if len(parca) == 2 and parca[1].isdigit():
            sira = int(parca[1]) + 1
    return f"CRI-{sira:04d}"


@st.cache_data(ttl=300)
def get_cari_ozet_ve_liste():
    conn = get_connection()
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
        conn.close()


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

    conn = get_connection()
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
        conn.close()


def cari_sil(cari_id: int):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT unvan FROM public.cariler WHERE id = ?", (int(cari_id),))
        row = cur.fetchone()
        ad = (row or {}).get("unvan") or "Cari"
        cur.execute("DELETE FROM public.cariler WHERE id = ?", (int(cari_id),))
        conn.commit()
        get_cari_ozet_ve_liste.clear()
        return True, f"{ad} silindi."
    except Exception as exc:
        conn.rollback()
        return False, f"Silme sırasında hata oluştu: {exc}"
    finally:
        cur.close()
        conn.close()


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
            const doc = window.parent.document;
            const list = {veri};
            const sahip = 'cari-eslesik-oneri';
            if (doc.defaultView[sahip]) {{ doc.defaultView[sahip].list = list; return; }}
            const durum = {{ list }};
            doc.defaultView[sahip] = durum;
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
                        const setter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, 'value').set;
                        setter.call(el, x.ad);
                        el.dispatchEvent(new window.parent.Event('input', {{ bubbles: true }}));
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
            const doc = window.parent.document;
            if (doc.defaultView['cari-canli-bicim']) return;
            doc.defaultView['cari-canli-bicim'] = true;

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
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
                if (setter) setter.call(input, yeniDeger);
                else input.value = yeniDeger;
                if (input._valueTracker) input._valueTracker.setValue("");
                input.dispatchEvent(new Event("input", { bubbles: true }));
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
    unvan = _html_escape(baslik_harfleri_buyut(cari.get("unvan") or "-"))
    kod = _html_escape(cari.get("cari_kodu") or "-")
    yetkili = _html_escape(baslik_harfleri_buyut(cari.get("yetkili_kisi") or "-"))
    tel = _html_escape(cari.get("telefon") or "-")
    eposta = _html_escape(cari.get("eposta") or "-")
    vd = _html_escape(cari.get("vergi_dairesi") or "-")
    vn = _html_escape(cari.get("vergi_no") or "-")
    adres = _html_escape(_format_acik_adres(cari))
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
            display: flex !important;
            flex-wrap: nowrap !important;
            align-items: center !important;
            width: 100% !important;
            max-width: 100% !important;
            gap: 0.35rem !important;
        }
        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
            flex: 1 1 0% !important;
            width: 0 !important;
            min-width: 0 !important;
            max-width: 100% !important;
            align-self: flex-start !important;
        }

        /* HERO & HEADER */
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
        .sg-hero-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin-top: 10px; align-items: center; }
        .sg-hero-col {
            text-align: center;
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 10px;
            padding: 8px 4px;
            min-width: 0;
        }
        .sg-hero-lbl { font-size: 10.5px; color: #ccfbf1; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-hero-val { font-size: 13.5px; font-weight: 700; letter-spacing: -0.2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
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

        /* FORM ALANLARI */
        div[data-testid="stTextInput"] label,
        div[data-testid="stSelectbox"] label {
            font-size: 0.74rem !important;
            font-weight: 600 !important;
            color: #334155 !important;
            margin-bottom: 2px !important;
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
        }
        div[data-testid="stTextInput"] input {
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

        /* ARAMA + GORUNUM */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important; width: auto !important; min-width: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-cari_liste_gorunum"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important;
        }

        /* BUTONLAR */
        div.stButton > button[kind="primary"],
        div.stButton > button[data-testid="stBaseButton-primary"] {
            background-color: #164e63 !important; border-color: #164e63 !important; color: #ffffff !important;
            font-weight: 700 !important; opacity: 1 !important; border-radius: 8px !important;
        }
        div.stButton > button[kind="primary"]:hover,
        div.stButton > button[data-testid="stBaseButton-primary"]:hover {
            background-color: #0f766e !important; border-color: #0f766e !important; color: #ffffff !important;
        }
        div.stButton > button[kind="secondary"],
        div.stButton > button[data-testid="stBaseButton-secondary"],
        div.stButton > button:disabled {
            background-color: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important;
            font-weight: 600 !important; opacity: 1 !important; border-radius: 8px !important;
        }
        div.stButton > button[kind="secondary"],
        div.stButton > button[data-testid="stBaseButton-secondary"] {
            height: 30px !important; min-height: 30px !important; padding: 0 6px !important; line-height: 1 !important;
        }
        div.stButton > button:disabled { color: #94a3b8 !important; cursor: not-allowed !important; }

        /* CARI KARTLARI (faturacikisekrani_web_5 ile birebir) */
        [class*="st-key-cari_liste_kart_"] {
            background: linear-gradient(90deg, #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important;
            border: 1px solid #cfe2ee !important;
            border-left: 4px solid #0F8A72 !important;
            border-radius: 9px !important;
            padding: 7px 10px !important;
            min-height: 62px !important;
            margin-bottom: 5px !important;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04) !important;
        }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] { background: transparent !important; border: 0 !important; padding: 0 !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stVerticalBlock"] { gap: 0 !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] { align-items: flex-start !important; gap: 6px !important; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stMarkdownContainer"] p { margin: 0 !important; }
        .gecmis-kart { background: transparent !important; border: 0 !important; padding: 0 !important; margin: 0 !important; }
        .gecmis-kart > div:first-child { font-size: .78rem; height: 19px; line-height: 19px; }
        .gecmis-kart > div:nth-child(2) { margin-top: 6px !important; height: 16px; line-height: 16px; }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:first-child,
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important; width: auto !important; min-width: 0 !important;
        }
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
        [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important;
            margin-left: auto !important; text-align: right !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] {
            height: 19px !important; display: flex !important; justify-content: flex-end !important; align-items: flex-start !important; width: 100% !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] button {
            height: 19px !important; min-height: 19px !important; max-height: 19px !important; padding: 0 !important; margin: 0 0 0 auto !important;
            border: 0 !important; box-shadow: none !important; background: transparent !important; color: #087b74 !important;
            font-size: .78rem !important; font-weight: 800 !important; line-height: 19px !important; white-space: nowrap !important;
            width: auto !important; min-width: 0 !important; max-width: none !important;
        }
        [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] button:hover { color: #0F8A72 !important; background: transparent !important; }
        .gecmis-tarih {
            font-size: .69rem !important; color: #64748b !important; text-align: right !important;
            width: 100% !important; white-space: nowrap !important; height: 16px !important; line-height: 16px !important; margin: 6px 0 0 !important;
        }
        @media screen and (max-width: 480px) {
            [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
            [class*="st-key-cari_liste_kart_"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
                flex: 0 0 112px !important; width: 112px !important; min-width: 112px !important; max-width: 112px !important;
            }
            [class*="st-key-cari_liste_kart_"] [class*="st-key-cari_kart_sec_"] button { font-size: .74rem !important; }
        }

        /* EXPANDER & TEK SATIR BASLIK (faturacikisekrani_web_5 ile birebir) */
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"],
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] details,
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] summary {
            border: none !important; box-shadow: none !important; outline: none !important; background: transparent !important; border-radius: 0 !important;
        }
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] summary {
            padding: 2px 0 !important; min-height: 22px !important; color: #087b74 !important; font-size: .72rem !important; font-weight: 700 !important;
        }
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] details > div { padding: 4px 0 0 !important; }
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] {
            align-items: center !important; flex-wrap: nowrap !important; gap: 3px !important;
        }
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:first-child,
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important; width: auto !important; min-width: 0 !important;
        }
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(2),
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(2) {
            flex: 0 0 130px !important; width: 130px !important; min-width: 0 !important;
        }
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:last-child,
        [class*="st-key-cari_liste_kart_"] [data-testid="stExpander"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child {
            flex: 0 0 28px !important; width: 28px !important; min-width: 28px !important; max-width: 28px !important; padding: 0 !important; margin-left: 0 !important;
        }
        .sg-detay-grup { font-size: 11px !important; font-weight: 800 !important; white-space: nowrap !important; line-height: 25px !important; color: #0f172a !important; }
        [class*="st-key-cari_liste_kart_"] .sg-detay-tarih {
            font-size: 11px !important; white-space: nowrap !important; text-align: right !important; font-weight: 700 !important; line-height: 25px !important; color: #0f172a !important;
        }
        [class*="st-key-cari_detay_buyut_"] { display: flex !important; justify-content: flex-end !important; }
        [class*="st-key-cari_detay_buyut_"] button {
            width: 26px !important; min-width: 26px !important; max-width: 26px !important; height: 25px !important; min-height: 25px !important;
            padding: 0 !important; line-height: 1 !important; font-size: 17px !important; border: 1px solid #cbd5e1 !important;
            border-radius: 7px !important; background: #fff !important; color: #164e63 !important;
        }

        /* DETAY PANELI (faturacikisekrani_web_5 ile birebir) */
        .sg-detay-panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; color: #0f172a; font-size: .72rem; overflow-x: auto; }
        .sg-detay-bilgi { display: flex; justify-content: space-between; gap: 8px; margin-top: 5px; }
        .sg-detay-bilgi:first-child { margin-top: 0; }
        .sg-detay-cizgi { border-top: 1px dashed #cbd5e1; margin: 11px 0; }
        .sg-detay-tablo { width: 100%; border-collapse: collapse; font-size: .70rem; }
        .sg-detay-tablo th { background: #164e63; color: #fff; padding: 9px 6px; text-align: left; }
        .sg-detay-tablo th:first-child { border-radius: 6px 0 0 0; }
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
            "cari_kodu": cari_kodu,
            "unvan": unvan,
            "grup": grup,
            "yetkili_kisi": yetkili_kisi,
            "telefon": _format_telefon(telefon),
            "eposta": eposta,
            "mahalle": mahalle,
            "cadde": cadde,
            "sokak": sokak,
            "kapi_no": kapi_no,
            "ilce": ilce,
            "il": il,
            "vergi_dairesi": vergi_dairesi,
            "vergi_no": vergi_no,
        }

        b1, b2 = st.columns(2, gap="small")
        b3, b4 = st.columns(2, gap="small")
        with b1:
            if st.button("💾 Kaydet", type="primary" if not duzenleme_aktif else "secondary", disabled=duzenleme_aktif, use_container_width=True, key=f"cari_kaydet_{rev}"):
                ok, msg = cari_kaydet_veya_guncelle(paket)
                if ok:
                    formu_temizle()
                    st.session_state["cari_bildirim"] = ("ok", msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b2:
            if st.button("✏️ Düzenle", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"cari_duzenle_{rev}"):
                ok, msg = cari_kaydet_veya_guncelle(paket, duzenlenen_id=secili_id)
                if ok:
                    formu_temizle()
                    st.session_state["cari_bildirim"] = ("ok", msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b3:
            if st.button("🗑️ Sil", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"cari_sil_{rev}"):
                ok, msg = cari_sil(secili_id)
                if ok:
                    formu_temizle()
                    st.session_state["cari_bildirim"] = ("warn", msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b4:
            if st.button("🧹 Temizle", type="secondary", use_container_width=True, key=f"cari_temizle_{rev}"):
                formu_temizle()
                st.rerun()

    if tum_cariler:
        with st.expander(f"📋 Müşteri / Cari Listesi ({cari_adedi} Kayıt)", expanded=False):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama = st.text_input("Arama", placeholder="🔍 Ara...", label_visibility="collapsed", key="cari_liste_arama")
            with col_menu:
                gorunum = st.selectbox("Görünüm", options=["MobilKart", "ÖzelTablo"], label_visibility="collapsed", key="cari_liste_gorunum")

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
                satirlar = "".join(
                    f"<tr><td><b>{_sg_escape(c.get('unvan') or '-')}</b></td>"
                    f"<td>{_sg_escape(c.get('cari_kodu') or '-')}</td>"
                    f"<td>{_sg_escape(_tarih_tr(c.get('guncelleme_tarihi')))}</td>"
                    f"<td style='text-align:right;font-weight:700;'>{format_tr(c.get('bakiye', 0))} ₺</td></tr>"
                    for c in gosterilen
                )
                st.markdown(
                    f'<div class="sg-detay-panel"><table class="sg-detay-tablo"><thead><tr><th>Ünvan</th><th>Kod</th><th>Tarih</th><th style="text-align:right;">Bakiye</th></tr></thead><tbody>{satirlar}</tbody></table></div>',
                    unsafe_allow_html=True,
                )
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
                                    on_click=cariyi_forma_aktar,
                                    args=(c,),
                                    use_container_width=False,
                                )
                                st.markdown(f'<div class="gecmis-tarih">{tarih_b}</div>', unsafe_allow_html=True)

                            with st.expander("Detay & İşlem", expanded=False):
                                b_col, t_col, buyut_col = st.columns([1.0, 1.25, 0.24], gap="small")
                                with b_col:
                                    st.markdown(f'<div class="sg-detay-grup">{_sg_escape(grup_b)}</div>', unsafe_allow_html=True)
                                with t_col:
                                    st.markdown(f'<div class="sg-detay-tarih">Güncel: {_sg_escape(tarih_b)}</div>', unsafe_allow_html=True)
                                with buyut_col:
                                    if st.button("⛶", key=f"cari_detay_buyut_{c_id}", help="Cari detayını büyüt"):
                                        cari_tam_ekran_ac(c)
                                _cari_detay_icerigi_ciz(c)

    cari_oneri_listesini_aktif_et(tum_cariler)
    cari_canli_bicim_aktif_et()


musteri_cari_ekrani_bileseni = musteri_carileri_bileseni


if __name__ == "__main__":
    st.set_page_config(page_title="Müşteri & Cari", layout="wide", initial_sidebar_state="collapsed")
    musteri_carileri_bileseni()