import datetime
import html as _html
import json
import re
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape as _sg_escape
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
    return str(metin or "").replace("İ", "i").replace("I", "ı").lower()


def tr_capitalize_word(kelime: str) -> str:
    if not kelime:
        return ""
    kucuk = tr_lower(kelime)
    ilk = kucuk[0]
    ilk_buyuk = "İ" if ilk == "i" else ("I" if ilk == "ı" else ilk.upper())
    return ilk_buyuk + kucuk[1:]


def ilk_harf_buyut(metin: str) -> str:
    temiz = " ".join(str(metin or "").strip().split())
    return tr_capitalize_word(temiz) if temiz else ""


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
    from database.db_baglanti import get_pool
    return get_pool(dsn)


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


def _tablo_var_mi(cur, tablo_adi: str) -> bool:
    cur.execute(
        """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (tablo_adi,),
    )
    return cur.fetchone() is not None


def _kolonlar(cur, tablo_adi: str) -> set[str]:
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (tablo_adi,),
    )
    return {row["column_name"] for row in cur.fetchall()}


def _eksik_sutunlari_tamamla(cur, tablo_adi, gerekli_sutunlar):
    tbl_q = _quote_ident(tablo_adi)
    mevcut = _kolonlar(cur, tablo_adi)
    for sutun_adi, sutun_tipi in gerekli_sutunlar.items():
        if sutun_adi not in mevcut:
            cur.execute(f"ALTER TABLE public.{tbl_q} ADD COLUMN {_quote_ident(sutun_adi)} {sutun_tipi}")


def init_db():
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS public.kasa_hareketleri (
                    id BIGSERIAL PRIMARY KEY,
                    tarih TEXT,
                    islem_turu TEXT,
                    odeme_kanali TEXT DEFAULT 'Nakit Kasa',
                    tutar NUMERIC(14, 2) DEFAULT 0,
                    ilgili_kisi TEXT,
                    aciklama TEXT,
                    belge_no TEXT,
                    referans_no TEXT,
                    olusturma_zamani TEXT
                )
            """)

            _eksik_sutunlari_tamamla(
                cur,
                "kasa_hareketleri",
                {
                    "tarih": "TEXT",
                    "islem_turu": "TEXT",
                    "odeme_kanali": "TEXT DEFAULT 'Nakit Kasa'",
                    "tutar": "NUMERIC(14, 2) DEFAULT 0",
                    "ilgili_kisi": "TEXT",
                    "aciklama": "TEXT",
                    "belge_no": "TEXT",
                    "referans_no": "TEXT",
                    "olusturma_zamani": "TEXT",
                },
            )

            mevcut_sutunlar = _kolonlar(cur, "kasa_hareketleri")
            if "kanal" in mevcut_sutunlar:
                cur.execute("""
                    UPDATE public.kasa_hareketleri
                    SET odeme_kanali = COALESCE(NULLIF(odeme_kanali, ''), NULLIF(kanal, ''), 'Nakit Kasa')
                    WHERE odeme_kanali IS NULL OR odeme_kanali = ''
                """)

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()


def _decimal_cevir(val, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None or val == "" or isinstance(val, bool):
        return default
    if isinstance(val, Decimal):
        return val if val.is_finite() else default
    if isinstance(val, (int, float)):
        d = Decimal(str(val))
        return d if d.is_finite() else default

    temiz = str(val).strip().replace("₺", "").replace("TL", "").replace(" ", "")
    if not temiz:
        return default
    if "," in temiz and "." in temiz:
        if temiz.rfind(",") > temiz.rfind("."):
            temiz = temiz.replace(".", "").replace(",", ".")
        else:
            temiz = temiz.replace(",", "")
    elif "," in temiz:
        temiz = temiz.replace(",", ".")
    elif "." in temiz:
        parcalar = temiz.split(".")
        if len(parcalar) > 2 or (len(parcalar) == 2 and len(parcalar[1]) == 3):
            temiz = temiz.replace(".", "")
    try:
        d = Decimal(temiz)
        return d if d.is_finite() else default
    except InvalidOperation:
        return Decimal("-1.00")


def _para_yuvarla(val: Decimal) -> Decimal:
    return val.quantize(PARA_KURU, rounding=ROUND_HALF_UP)


def _parse_tutar(deger_str) -> float:
    d = _decimal_cevir(deger_str, Decimal("0.00"))
    if d < 0:
        return -1.0
    return float(_para_yuvarla(d))


def format_tr(tutar):
    d = _decimal_cevir(tutar, Decimal("0.00"))
    if d == Decimal("-1.00") and str(tutar).strip() not in ("-1", "-1,00", "-1.00"):
        d = Decimal("0.00")
    neg = d < 0
    mutlak = abs(_para_yuvarla(d))
    s = f"{mutlak:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if neg else ''}{s}"


def _fmt_tl(tutar):
    return f"₺ {format_tr(tutar)}"


def _kanal_normalize(kanal_raw):
    k = tr_lower(kanal_raw)
    if "banka" in k or "havale" in k or "eft" in k:
        return "Banka / Havale"
    if "pos" in k or "kredi" in k or "kart" in k:
        return "POS / Kredi Kartı"
    if "çek" in k or "cek" in k or "senet" in k:
        return "Çek / Senet"
    return "Nakit Kasa"


def _islem_yonu_normalize(tur_raw):
    t = tr_lower(tur_raw)
    if "çıkış" in t or "cikis" in t or "ödeme" in t or "odeme" in t or "gider" in t:
        return "Çıkış"
    return "Giriş"


def _tarih_normalize_iso(tarih_raw):
    s = str(tarih_raw or "").strip()
    if not s:
        return ""
    if "." in s and len(s) == 10:
        parcalar = s.split(".")
        if len(parcalar) == 3 and len(parcalar[2]) == 4:
            return f"{parcalar[2]}-{parcalar[1].zfill(2)}-{parcalar[0].zfill(2)}"
    return s[:10]


def _tarih_gosterim(tarih_raw):
    s = str(tarih_raw or "").strip()
    if not s:
        return "-"
    if "-" in s and len(s) >= 10:
        p = s[:10].split("-")
        if len(p) == 3 and len(p[0]) == 4:
            return f"{p[2]}.{p[1]}.{p[0]}"
    return s


def _tarih_date(tarih_raw):
    iso = _tarih_normalize_iso(tarih_raw)
    try:
        return datetime.date.fromisoformat(iso)
    except Exception:
        return datetime.date.today()


def _sonraki_belge_no(cur) -> str:
    yil = datetime.date.today().year
    prefix = f"KSA-{yil}-"
    cols = _kolonlar(cur, "kasa_hareketleri")
    sec = [_quote_ident(c) for c in ("belge_no", "referans_no") if c in cols]
    if not sec:
        return f"{prefix}0001"
    cur.execute(f"SELECT {', '.join(sec)} FROM public.kasa_hareketleri")
    max_num = 0
    for r in cur.fetchall():
        row = dict(r)
        for aday in (row.get("belge_no"), row.get("referans_no")):
            mno = str(aday or "").strip()
            if mno.startswith(prefix):
                son_ek = mno[len(prefix):]
                if son_ek.isdigit():
                    max_num = max(max_num, int(son_ek))
    return f"{prefix}{max_num + 1:04d}"


def sonraki_belge_no() -> str:
    init_db()
    with get_connection() as conn:
        cur = conn.cursor()
        try:
            return _sonraki_belge_no(cur)
        finally:
            cur.close()


def _cari_bakiye_etkile(cur, ilgili_kisi: str, degisim: Decimal) -> None:
    """Eşleşen tek bir cari kaydı varsa muhasebe mantığıyla bakiyesini günceller."""
    unvan = (ilgili_kisi or "").strip()
    if not unvan or tr_lower(unvan) in ("genel kasa işlemi", "ön ödeme", "-"):
        return
    if not _tablo_var_mi(cur, "cariler"):
        return
    cols = _kolonlar(cur, "cariler")
    if "bakiye" not in cols:
        return
    sartlar, params = [], []
    for aday in ("ticari_unvan", "unvan", "cari_adi"):
        if aday in cols:
            sartlar.append(f"LOWER(TRIM(COALESCE({_quote_ident(aday)}, ''))) = LOWER(TRIM(?))")
            params.append(unvan)
    if not sartlar:
        return
    cur.execute(f"SELECT id FROM public.cariler WHERE {' OR '.join(sartlar)}", tuple(params))
    rows = cur.fetchall()
    if len(rows) != 1:
        return
    if "guncelleme_tarihi" in cols:
        cur.execute(
            "UPDATE public.cariler SET bakiye = ROUND(COALESCE(bakiye, 0)::numeric + ?::numeric, 2), guncelleme_tarihi = CURRENT_DATE WHERE id = ?",
            (float(_para_yuvarla(degisim)), rows[0]["id"]),
        )
    else:
        cur.execute(
            "UPDATE public.cariler SET bakiye = ROUND(COALESCE(bakiye, 0)::numeric + ?::numeric, 2) WHERE id = ?",
            (float(_para_yuvarla(degisim)), rows[0]["id"]),
        )


def _kasa_hareketlerini_getir():
    hareketler = []
    mevcut_belgeler = set()

    with get_connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT * FROM public.kasa_hareketleri ORDER BY id DESC")
            for r in cur.fetchall():
                row = dict(r)
                belge_no = str(row.get("referans_no") or row.get("belge_no") or "").strip()
                yon = _islem_yonu_normalize(row.get("islem_turu"))
                tutar_d = _para_yuvarla(abs(_decimal_cevir(row.get("tutar"), Decimal("0.00"))))
                if belge_no:
                    mevcut_belgeler.add(f"{yon.upper()}::{belge_no.upper()}")
                hareketler.append({
                    "kaynak": "kasa",
                    "id": row.get("id"),
                    "tarih_iso": _tarih_normalize_iso(row.get("tarih")),
                    "tarih_goster": _tarih_gosterim(row.get("tarih")),
                    "yon": yon,
                    "kanal": _kanal_normalize(row.get("kanal") or row.get("odeme_kanali") or row.get("odeme_yontemi")),
                    "tutar": tutar_d,
                    "ilgili": baslik_harfleri_buyut(row.get("ilgili_kisi") or row.get("cari_unvan") or "-"),
                    "aciklama": ilk_harf_buyut(row.get("aciklama") or ""),
                    "belge_no": belge_no,
                })

            for tablo, varsayilan_yon, varsayilan_bno, varsayilan_acik in (
                ("tahsilatlar", "Giriş", "THS", "Tahsilat"),
                ("odemeler", "Çıkış", "ODM", "Ödeme"),
            ):
                if _tablo_var_mi(cur, tablo):
                    tbl_q = _quote_ident(tablo)
                    cur.execute(f"SELECT * FROM public.{tbl_q} ORDER BY id DESC")
                    for r in cur.fetchall():
                        row = dict(r)
                        bno = str(row.get("makbuz_no") or row.get("belge_no") or f"{varsayilan_bno}-{row.get('id')}").strip()
                        anahtar = f"{varsayilan_yon.upper()}::{bno.upper()}"
                        if anahtar in mevcut_belgeler:
                            continue
                        mevcut_belgeler.add(anahtar)
                        tutar_d = _para_yuvarla(abs(_decimal_cevir(row.get("tutar"), Decimal("0.00"))))
                        hareketler.append({
                            "kaynak": tablo,
                            "id": row.get("id"),
                            "tarih_iso": _tarih_normalize_iso(row.get("tarih")),
                            "tarih_goster": _tarih_gosterim(row.get("tarih")),
                            "yon": varsayilan_yon,
                            "kanal": _kanal_normalize(row.get("odeme_yontemi") or row.get("kanal")),
                            "tutar": tutar_d,
                            "ilgili": baslik_harfleri_buyut(row.get("cari_unvan") or row.get("unvan") or "-"),
                            "aciklama": ilk_harf_buyut(row.get("aciklama") or varsayilan_acik),
                            "belge_no": bno,
                        })
        finally:
            cur.close()

    hareketler.sort(key=lambda x: (x["tarih_iso"], x["id"] or 0), reverse=True)
    return hareketler


def _kisi_onerileri_topla(hareketler: list[dict]) -> list[dict]:
    oneriler, gorulen = [], set()
    for h in hareketler:
        unvan = baslik_harfleri_buyut(h.get("ilgili") or "")
        if not unvan or unvan == "-":
            continue
        key = tr_lower(unvan)
        if key in gorulen:
            continue
        gorulen.add(key)
        oneriler.append({"unvan": unvan, "kod": "", "grup": h.get("kanal") or "Kasa", "bakiye_txt": ""})
    return oneriler


def canli_para_formati_aktif_et() -> None:
    components.html(
        r"""
        <script>
        (function () {
            const doc = window.parent.document;
            const win = window.parent;
            if (win.__ksaParaFormatHandler) doc.removeEventListener("input", win.__ksaParaFormatHandler, true);
            if (win.__ksaParaFocusHandler) doc.removeEventListener("focusin", win.__ksaParaFocusHandler, true);
            if (win.__ksaParaBlurHandler) doc.removeEventListener("focusout", win.__ksaParaBlurHandler, true);

            function tutarAlaniMi(input) {
                return input && input.tagName === "INPUT" &&
                    input.getAttribute("placeholder") === "0,00" &&
                    !!input.closest('[class*="st-key-ksa_tutar_"], [class*="st-key-ths_tutar_"]');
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
                if (wrap) wrap.classList.toggle("ths-tutar-aktif", !!aktif);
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
            win.__ksaParaFormatHandler = formatla;
            doc.addEventListener("input", formatla, true);
            win.__ksaParaFocusHandler = e => { if (tutarAlaniMi(e.target)) { e.target.setAttribute("inputmode", "decimal"); durumGuncelle(e.target); } };
            doc.addEventListener("focusin", win.__ksaParaFocusHandler, true);
            win.__ksaParaBlurHandler = e => { if (tutarAlaniMi(e.target)) setTimeout(() => durumGuncelle(e.target), 0); };
            doc.addEventListener("focusout", win.__ksaParaBlurHandler, true);
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def acilir_oneri_listesini_aktif_et(cari_onerileri: list[dict]) -> None:
    cari_js = json.dumps(cari_onerileri if isinstance(cari_onerileri, list) else [], ensure_ascii=False).replace("<", "\\u003c")
    components.html(
        f"""
        <script>
        (function () {{
            const win = window.parent;
            const doc = win.document;
            const cariList = {cari_js};
            const sahip = "ksa-eslesik-oneri-cari";
            if (win[sahip] && win[sahip].temizle) win[sahip].temizle();
            const kontrol = new win.AbortController();
            const durum = {{ cariList, temizle: () => {{ kontrol.abort(); kapat(); }} }};
            win[sahip] = durum;

            if (!doc.getElementById("ksa-acilir-oneri-stil")) {{
                const style = doc.createElement("style");
                style.id = "ksa-acilir-oneri-stil";
                style.textContent = `
                    .acilir-oneri-menu {{ position:fixed!important; z-index:99998!important; background:#2c3e50!important; border:1px solid #4a587f!important; border-radius:10px!important; box-shadow:0 12px 28px rgba(15,23,42,.35)!important; max-height:240px!important; overflow-y:auto!important; padding:4px 0!important; box-sizing:border-box!important; }}
                    .acilir-oneri-oge {{ display:block!important; width:100%!important; border:0!important; padding:8px 12px!important; cursor:pointer!important; color:#f8fafc!important; background:transparent!important; text-align:left!important; border-bottom:1px solid rgba(255,255,255,.08)!important; font-size:12.5px!important; }}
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
                return lbl.includes("Müşteri / Ünvan") || lbl.includes("İlgili Firma / Kişi");
            }};
            const aciklamaInputMu = el => {{
                if (!el || el.tagName !== "INPUT") return false;
                const lbl = wrap(el)?.querySelector("label")?.textContent || "";
                return lbl.includes("Açıklama");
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
            function kapat() {{ doc.getElementById("ksa-aktif-acilir-oneri-menu")?.remove(); }}
            function goster(el) {{
                kapat();
                if (!cariInputMu(el)) return;
                const q = kucuk(el.value).trim();
                if (!q) return;
                const eslesen = durum.cariList.filter(x => kucuk(x.unvan).includes(q)).slice(0, 8);
                if (!eslesen.length) return;
                const r = el.getBoundingClientRect();
                if (!r.width) return;
                const menu = doc.createElement("div");
                menu.id = "ksa-aktif-acilir-oneri-menu";
                menu.className = "acilir-oneri-menu";
                const w = Math.min(Math.max(r.width, 240), doc.documentElement.clientWidth - 16);
                menu.style.width = w + "px";
                menu.style.left = Math.max(8, Math.min(r.left, doc.documentElement.clientWidth - w - 8)) + "px";
                menu.style.top = (r.bottom + 4) + "px";
                for (const item of eslesen) {{
                    const btn = doc.createElement("button");
                    btn.type = "button";
                    btn.className = "acilir-oneri-oge";
                    btn.textContent = item.unvan;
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
                if (aciklamaInputMu(el)) {{
                    if ((e.inputType || "").startsWith("delete") || e.inputType === "historyUndo" || e.isComposing) return;
                    const once = el.selectionStart;
                    const yeni = ilkHarf(el.value);
                    if (yeni !== el.value) {{ ata(el, yeni); try {{ el.setSelectionRange(once, once); }} catch (_) {{}} }}
                    return;
                }}
                if (!cariInputMu(el)) return;
                if ((e.inputType || "").startsWith("delete") || e.inputType === "historyUndo") {{ kapat(); return; }}
                if (!e.isComposing) {{
                    const once = el.selectionStart;
                    const yeni = baslik(el.value);
                    if (yeni !== el.value) {{ ata(el, yeni); try {{ el.setSelectionRange(once, once); }} catch (_) {{}} }}
                }}
                goster(el);
            }}, {{ signal: kontrol.signal }});
            doc.addEventListener("focusout", e => {{
                if (cariInputMu(e.target)) {{
                    const el = e.target;
                    const yeni = baslik(el.value);
                    if (yeni && yeni !== el.value) ata(el, yeni);
                    setTimeout(() => {{ if (win[sahip] === durum && !doc.getElementById("ksa-aktif-acilir-oneri-menu")?.contains(doc.activeElement)) kapat(); }}, 150);
                }} else if (aciklamaInputMu(e.target)) {{
                    const el = e.target;
                    const yeni = ilkHarf(el.value);
                    if (yeni && yeni !== el.value) ata(el, yeni);
                }}
            }}, {{ signal: kontrol.signal }});
            doc.addEventListener("pointerdown", e => {{
                const menu = doc.getElementById("ksa-aktif-acilir-oneri-menu");
                if (menu && !menu.contains(e.target) && !cariInputMu(e.target)) kapat();
            }}, {{ capture: true, signal: kontrol.signal }});
            win.addEventListener("scroll", kapat, {{ capture: true, signal: kontrol.signal }});
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _tutar_yaziyla_tr(val) -> str:
    d = _para_yuvarla(abs(_decimal_cevir(val, Decimal("0.00"))))
    tam = int(d)
    kurus = int((d - Decimal(tam)) * 100)
    birler = ("", "Bir", "İki", "Üç", "Dört", "Beş", "Altı", "Yedi", "Sekiz", "Dokuz")
    onlar = ("", "On", "Yirmi", "Otuz", "Kırk", "Elli", "Altmış", "Yetmiş", "Seksen", "Doksan")
    binlik = ("", "Bin", "Milyon", "Milyar")

    def uc_basamak(n: int) -> str:
        y, o, b = n // 100, (n % 100) // 10, n % 10
        p = []
        if y == 1:
            p.append("Yüz")
        elif y > 1:
            p.append(f"{birler[y]} Yüz")
        if o:
            p.append(onlar[o])
        if b:
            p.append(birler[b])
        return " ".join(p)

    if tam == 0:
        tam_yazi = "Sıfır"
    else:
        gruplar, idx, kalan = [], 0, tam
        while kalan > 0:
            g = kalan % 1000
            if g:
                ek = f" {binlik[idx]}" if idx > 0 else ""
                gruplar.append("Bin" if (idx == 1 and g == 1) else f"{uc_basamak(g)}{ek}")
            kalan //= 1000
            idx += 1
        tam_yazi = " ".join(reversed(gruplar))

    if kurus > 0:
        return f"Yalnız: {tam_yazi} Türk Lirası {kurus:02d} Kuruştur."
    return f"Yalnız: {tam_yazi} Türk Lirasıdır."


def _css_yukle():
    st.markdown(
        """
        <style>
        *, *::before, *::after { box-sizing: border-box !important; }
        html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; background-color: #f4f6f8; }
        .main .block-container { padding-bottom: 5.5rem !important; }

        .sg-hero-box {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%);
            border-radius: 16px; padding: 14px 12px; color: #ffffff; margin-bottom: 10px;
            box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16);
        }
        .sg-hero-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin-top: 10px; }
        .sg-hero-col {
            text-align: center; background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 10px; padding: 8px 4px; min-width: 0;
        }
        .sg-hero-lbl { font-size: 10.5px; color: #ccfbf1; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-hero-val { font-size: 13.5px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

        .sg-header-bar {
            background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px;
            padding: 10px 14px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center;
        }

        .kanal-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; margin-bottom: 12px; }
        .kanal-kart { background: #ffffff; border-radius: 12px; padding: 11px 12px 11px 14px; box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05); border: 1px solid #e2e8f0; }
        .kanal-nakit { border-left: 5px solid #16a34a; }
        .kanal-banka { border-left: 5px solid #2563eb; }
        .kanal-pos   { border-left: 5px solid #7c3aed; }
        .kanal-cek   { border-left: 5px solid #ea580c; }
        .kanal-baslik { font-size: 0.76rem; font-weight: 600; color: #475569; margin-bottom: 3px; }
        .kanal-tutar { font-size: 1.0rem; font-weight: 800; color: #0f172a; }

        .genel-toplam-kart {
            background: #ecfdf5; border: 1.5px solid #0f766e; border-radius: 11px;
            padding: 9px 12px; display: flex; justify-content: space-between; align-items: center; margin: 8px 0 10px 0; gap: 8px;
        }
        .genel-toplam-sol { font-size: 0.74rem; color: #334155; line-height: 1.4; }
        .genel-toplam-sag { font-size: 1.15rem; font-weight: 800; color: #0f766e; white-space: nowrap; }

        .ths-tutar-aktif input { font-size: 1.05rem !important; font-weight: 700 !important; background-color: #f0fdfa !important; border-color: #0f766e !important; }

        div[data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: nowrap !important; align-items: center !important; gap: 0.35rem !important; }
        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] { flex: 1 1 0% !important; min-width: 0 !important; }

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-ksa_kaydet_"]) button {
            height: 36px !important; min-height: 36px !important; width: 100% !important; padding: 0 3px !important; font-size: 0.72rem !important; white-space: nowrap !important;
        }
        div.stButton > button[kind="primary"] { background-color: #164e63 !important; border-color: #164e63 !important; color: #ffffff !important; font-weight: 700 !important; border-radius: 8px !important; }
        div.stButton > button[kind="secondary"] { background-color: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important; font-weight: 600 !important; border-radius: 8px !important; }

        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_sil_"] button,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_sil_"] button:hover,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_sil_"] button:focus,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_sil_"] button:active {
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            border-color: transparent !important;
            box-shadow: none !important;
            border-radius: 0 !important;
            padding: 2px 0 !important;
            margin: 3px 0 0 !important;
            min-height: 22px !important;
            height: 22px !important;
            width: auto !important;
            color: #dc2626 !important;
            font-size: .72rem !important;
            font-weight: 700 !important;
            line-height: 18px !important;
            justify-content: flex-start !important;
        }

        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_duzenle_"] {
            display: flex !important;
            justify-content: flex-end !important;
            width: 100% !important;
            margin-left: auto !important;
        }
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_duzenle_"] button,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_duzenle_"] button:hover,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_duzenle_"] button:focus,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_liste_duzenle_"] button:active {
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            border-color: transparent !important;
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

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-ths_liste_gorunum"]) > div:first-child { flex: 1 1 auto !important; width: auto !important; }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-ths_liste_gorunum"]) > div:last-child { flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important; }

        [class*="st-key-ths_liste_kart_"] {
            background: linear-gradient(90deg, #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important;
            border: 1px solid #cfe2ee !important; border-left: 4px solid #0F8A72 !important;
            border-radius: 9px !important; padding: 7px 10px !important; min-height: 62px !important; margin-bottom: 5px !important;
        }
        [class*="st-key-ths_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] { background: transparent !important; border: 0 !important; padding: 0 !important; }
        [class*="st-key-ths_liste_kart_"] div[data-testid="stHorizontalBlock"] { align-items: flex-start !important; gap: 6px !important; }
        [class*="st-key-ths_liste_kart_"] div[data-testid="stVerticalBlock"] { gap: 0 !important; }
        [class*="st-key-ths_liste_kart_"] div[data-testid="stMarkdownContainer"] p { margin: 0 !important; }
        .gecmis-kart > div:first-child { font-size: .78rem; height: 19px; line-height: 19px; }
        .gecmis-kart > div:nth-child(2) { margin-top: 6px !important; height: 16px; line-height: 16px; }

        /* Sağ sütun dikey hizalama ve üst tutar butonu (sağa yaslı) */
        [class*="st-key-ths_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div:last-child > div[data-testid="stVerticalBlock"] {
            align-items: flex-end !important;
        }
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] {
            height: 19px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
            width: 100% !important;
            margin-left: auto !important;
        }
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] > div,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] button {
            height: 19px !important;
            min-height: 19px !important;
            max-height: 19px !important;
            padding: 0 !important;
            margin: 0 0 0 auto !important;
            border: 0 !important;
            box-shadow: none !important;
            background: transparent !important;
            background-color: transparent !important;
            font-size: .78rem !important;
            font-weight: 800 !important;
            line-height: 19px !important;
            white-space: nowrap !important;
            width: auto !important;
            min-width: 0 !important;
            justify-content: flex-end !important;
            text-align: right !important;
        }
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] button,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] button:hover,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] button:focus,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] button:active,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] button *,
        [class*="st-key-ths_liste_kart_"] [class*="st-key-ths_kart_sec_"] button:hover * {
            background: transparent !important;
            background-color: transparent !important;
        }

        /* İşlem yönüne göre tutar rengi: Giriş #087b74, Çıkış #dc2626 */
        [class*="st-key-ths_liste_kart_"]:has(.yon-giris) [class*="st-key-ths_kart_sec_"] button,
        [class*="st-key-ths_liste_kart_"]:has(.yon-giris) [class*="st-key-ths_kart_sec_"] button *,
        [class*="st-key-ths_liste_kart_"]:has(.yon-giris) [class*="st-key-ths_kart_sec_"] button:hover,
        [class*="st-key-ths_liste_kart_"]:has(.yon-giris) [class*="st-key-ths_kart_sec_"] button:hover * {
            color: #087b74 !important;
        }
        [class*="st-key-ths_liste_kart_"]:has(.yon-cikis) [class*="st-key-ths_kart_sec_"] button,
        [class*="st-key-ths_liste_kart_"]:has(.yon-cikis) [class*="st-key-ths_kart_sec_"] button *,
        [class*="st-key-ths_liste_kart_"]:has(.yon-cikis) [class*="st-key-ths_kart_sec_"] button:hover,
        [class*="st-key-ths_liste_kart_"]:has(.yon-cikis) [class*="st-key-ths_kart_sec_"] button:hover * {
            color: #dc2626 !important;
        }

        .gecmis-tarih { font-size: .69rem !important; color: #64748b !important; text-align: right !important; width: 100% !important; height: 16px !important; line-height: 16px !important; margin: 6px 0 0 !important; }
        [class*="st-key-ths_liste_kart_"] div[data-testid="stHorizontalBlock"] > div:first-child { flex: 1 1 auto !important; width: auto !important; }
        [class*="st-key-ths_liste_kart_"] div[data-testid="stHorizontalBlock"] > div:last-child { flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important; margin-left: auto !important; text-align: right !important; }
        .sg-detay-panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; color: #0f172a; font-size: .72rem; overflow-x: auto; }
        .sg-detay-tablo { width: 100%; border-collapse: collapse; font-size: .70rem; }
        .sg-detay-tablo th { background: #164e63; color: #fff; padding: 9px 6px; text-align: left; }
        .sg-detay-tablo td { background: #fff; border: 1px solid #e2e8f0; padding: 9px 6px; }
        </style>
        """,
        unsafe_allow_html=True,
    )

def _kasa_detay_tam_ekran_goster(item: dict) -> None:
    unvan = _html.escape(baslik_harfleri_buyut(item.get("ilgili") or "-"))
    belge = _html.escape(str(item.get("belge_no") or "-"))
    tarih = _html.escape(str(item.get("tarih_goster") or "-"))
    saat = datetime.datetime.now().strftime("%H:%M")
    yon = str(item.get("yon") or "Giriş")
    kanal = _html.escape(str(item.get("kanal") or "-"))
    acik = _html.escape(ilk_harf_buyut(item.get("aciklama") or f"Kasa Hareketi ({belge})"))
    isaret = "+" if yon == "Giriş" else "-"
    tutar_str = _html.escape(f"{isaret}{format_tr(item.get('tutar') or 0.0)} TL")
    yazi_tutar = _html.escape(_tutar_yaziyla_tr(item.get("tutar") or 0.0))
    belge_adi = "KASA TAHSİLAT MAKBUZU" if yon == "Giriş" else "KASA ÖDEME MAKBUZU"

    st.markdown(
        """
        <style>
        .ths-makbuz-overlay { position: fixed !important; inset: 0 !important; width: 100vw !important; height: 100vh !important; z-index: 99990 !important; background: #f4f6f8 !important; overflow-y: auto !important; padding: 14px 10px 80px 10px !important; }
        .ths-makbuz-kagit { max-width: 820px !important; width: 100% !important; margin: 44px auto 24px auto !important; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 20px; color: #0f172a; font-size: 12.5px; }
        .tm-makbuz-ust { display:flex; justify-content:space-between; gap:16px; padding-bottom:14px; border-bottom:1.5px solid #cbd5e1; }
        .tm-firma-ad { display:flex; align-items:center; gap:8px; font-size:17px; font-weight:800; color:#0f172a; }
        .tm-logo-rozet { color:#0f766e; font-size:20px; }
        .tm-firma-alt { margin-top:6px; font-size:11px; color:#475569; line-height:1.45; }
        .tm-belge-blok { text-align:right; min-width:180px; }
        .tm-belge-baslik { display:inline-block; border:1.5px solid #0f172a; padding:5px 10px; font-weight:800; font-size:12.5px; }
        .tm-belge-meta { margin-top:8px; font-size:11.5px; line-height:1.5; }
        .tm-hitap { margin:16px 0 12px; font-size:12.5px; }
        .tm-tablo { width:100%; border-collapse:collapse; font-size:12px; }
        .tm-tablo th, .tm-tablo td { border:1px solid #94a3b8; padding:8px 10px; }
        .tm-tablo th { background:#f1f5f9; text-align:left; font-weight:700; }
        .tm-bos-satir td { height:34px; }
        .tm-alt-ozet { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; margin-top:12px; }
        .tm-yalniz { font-size:12px; font-weight:600; padding-top:6px; }
        .tm-toplam-kutu { border:1.5px solid #0f172a; padding:8px 12px; display:flex; gap:14px; background:#f8fafc; white-space:nowrap; }
        .tm-dipnot { margin-top:24px; padding-top:10px; border-top:1px dashed #cbd5e1; text-align:center; font-size:11px; color:#64748b; }
        div[class*="st-key-kasa_makbuz_kapat"] { position: fixed !important; top: 10px !important; right: 10px !important; z-index: 2147483647 !important; }
        div[class*="st-key-kasa_makbuz_kapat"] button { min-width: 104px !important; height: 34px !important; background: #0f4c5c !important; color: #ffffff !important; border-radius: 8px !important; font-size: 12px !important; font-weight: 700 !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if st.button("‹ Geri Dön", key="kasa_makbuz_kapat"):
        st.session_state["kasa_makbuz_acik"] = False
        st.session_state["kasa_makbuz_kayit"] = None
        st.rerun()

    st.markdown(
        f"""
        <div class="ths-makbuz-overlay">
          <div class="ths-makbuz-kagit">
            <div class="tm-makbuz-ust">
              <div class="tm-firma-blok">
                <div class="tm-firma-ad"><span class="tm-logo-rozet">❖</span><span>{_html.escape(FIRMA_UNVANI)}</span></div>
                <div class="tm-firma-alt">{_html.escape(FIRMA_ALT_UNVAN)}<br/>{_html.escape(FIRMA_ADRES)}<br/>{_html.escape(FIRMA_ILETISIM)}</div>
              </div>
              <div class="tm-belge-blok">
                <div class="tm-belge-baslik">{_html.escape(belge_adi)}</div>
                <div class="tm-belge-meta"><div><b>Belge No:</b> {belge}</div><div><b>Tarih:</b> {tarih}</div><div><b>Saat:</b> {saat}</div></div>
              </div>
            </div>
            <div class="tm-hitap">Sayın <b>{unvan}</b> ile ilgili kasa hareketi aşağıda detaylandırılmıştır.</div>
            <table class="tm-tablo">
              <thead><tr><th>Belge No</th><th>Tarih</th><th>İlgili Firma</th><th>Tutar</th><th>İşlem Türü</th></tr></thead>
              <tbody>
                <tr><td>{belge}</td><td>{tarih}</td><td>{unvan}</td><td style="text-align:right;font-weight:700;">{tutar_str}</td><td>{_html.escape(yon)} • {kanal}</td></tr>
                <tr class="tm-bos-satir"><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td></tr>
              </tbody>
            </table>
            <div class="tm-alt-ozet">
              <div class="tm-yalniz">{yazi_tutar} • {acik}</div>
              <div class="tm-toplam-kutu"><span>TOPLAM HAREKET:</span><b>{tutar_str}</b></div>
            </div>
            <div class="tm-dipnot">Muhasebe Yazılımı • Kasa hareket detayı.</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _form_rev_hazirla(rev: int):
    keys = (
        f"ksa_belge_{rev}", f"ksa_tarih_{rev}", f"ksa_kisi_{rev}",
        f"ksa_kanal_{rev}", f"ksa_yon_{rev}", f"ksa_tutar_{rev}", f"ksa_aciklama_{rev}",
    )
    st.session_state.setdefault(keys[0], sonraki_belge_no())
    st.session_state.setdefault(keys[1], datetime.date.today())
    st.session_state.setdefault(keys[2], "")
    st.session_state.setdefault(keys[3], "Nakit Kasa")
    st.session_state.setdefault(keys[4], "Giriş")
    st.session_state.setdefault(keys[5], "")
    st.session_state.setdefault(keys[6], "")
    return keys


def kasa_durumu_bileseni(manuel_giris_aktif: bool = True, liste_ekrani_aktif: bool = True):
    init_db()
    _css_yukle()

    st.session_state.setdefault("ksa_form_rev", 0)
    st.session_state.setdefault("ksa_secili_id", None)
    st.session_state.setdefault("ksa_liste_sil_id", None)
    st.session_state.setdefault("kasa_makbuz_acik", False)
    st.session_state.setdefault("kasa_makbuz_kayit", None)

    hareketler = _kasa_hareketlerini_getir()
    if st.session_state.get("kasa_makbuz_acik") and isinstance(st.session_state.get("kasa_makbuz_kayit"), dict):
        _kasa_detay_tam_ekran_goster(st.session_state["kasa_makbuz_kayit"])
        return

    bugun_iso = datetime.date.today().isoformat()
    kanal_bakiyeleri = {
        "Nakit Kasa": Decimal("0.00"),
        "Banka / Havale": Decimal("0.00"),
        "POS / Kredi Kartı": Decimal("0.00"),
        "Çek / Senet": Decimal("0.00"),
    }
    bugun_giris = Decimal("0.00")
    bugun_cikis = Decimal("0.00")

    for h in hareketler:
        tutar = _para_yuvarla(abs(_decimal_cevir(h["tutar"], Decimal("0.00"))))
        kanal = h["kanal"]
        if h["yon"] == "Giriş":
            kanal_bakiyeleri[kanal] = kanal_bakiyeleri.get(kanal, Decimal("0.00")) + tutar
            if h["tarih_iso"] == bugun_iso:
                bugun_giris += tutar
        else:
            kanal_bakiyeleri[kanal] = kanal_bakiyeleri.get(kanal, Decimal("0.00")) - tutar
            if h["tarih_iso"] == bugun_iso:
                bugun_cikis += tutar

    toplam_kasa = sum(kanal_bakiyeleri.values(), Decimal("0.00"))

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div><div style="font-size:16px; font-weight:700;">🏦 Kasa Durumu</div><div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Kasa bakiyeleri, kanal dağılımı ve hareket girişi</div></div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">{len(hareketler)}<br><span style="font-size:10px; font-weight:400;">Hareket</span></div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Toplam Kasa</div><div class="sg-hero-val">{_fmt_tl(toplam_kasa)}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün Giriş</div><div class="sg-hero-val">{_fmt_tl(bugun_giris)}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün Çıkış</div><div class="sg-hero-val">{_fmt_tl(bugun_cikis)}</div></div>
</div></div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        f"""<div class="kanal-grid">
<div class="kanal-kart kanal-nakit"><div class="kanal-baslik">Nakit Kasa</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["Nakit Kasa"])}</div></div>
<div class="kanal-kart kanal-banka"><div class="kanal-baslik">Banka / Havale</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["Banka / Havale"])}</div></div>
<div class="kanal-kart kanal-pos"><div class="kanal-baslik">POS / Kredi Kartı</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["POS / Kredi Kartı"])}</div></div>
<div class="kanal-kart kanal-cek"><div class="kanal-baslik">Çek / Senet</div><div class="kanal-tutar">{_fmt_tl(kanal_bakiyeleri["Çek / Senet"])}</div></div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar"><span style="font-weight:700; color:#0f172a;">🧾 Kasa Hareket Bilgileri</span><span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Belge No</span></div>""",
        unsafe_allow_html=True,
    )

    def _formu_sifirla(secili_kayit=None):
        yeni_rev = int(st.session_state["ksa_form_rev"]) + 1
        st.session_state["ksa_form_rev"] = yeni_rev
        st.session_state["ksa_liste_sil_id"] = None
        if secili_kayit:
            st.session_state["ksa_secili_id"] = int(secili_kayit["id"])
            st.session_state[f"ksa_belge_{yeni_rev}"] = secili_kayit.get("belge_no") or sonraki_belge_no()
            st.session_state[f"ksa_tarih_{yeni_rev}"] = _tarih_date(secili_kayit.get("tarih_iso"))
            st.session_state[f"ksa_kisi_{yeni_rev}"] = baslik_harfleri_buyut(secili_kayit.get("ilgili") or "")
            st.session_state[f"ksa_kanal_{yeni_rev}"] = _kanal_normalize(secili_kayit.get("kanal"))
            st.session_state[f"ksa_yon_{yeni_rev}"] = _islem_yonu_normalize(secili_kayit.get("yon"))
            st.session_state[f"ksa_tutar_{yeni_rev}"] = format_tr(secili_kayit.get("tutar") or Decimal("0.00"))
            st.session_state[f"ksa_aciklama_{yeni_rev}"] = ilk_harf_buyut(secili_kayit.get("aciklama") or "")
        else:
            st.session_state["ksa_secili_id"] = None
            st.session_state[f"ksa_belge_{yeni_rev}"] = sonraki_belge_no()
            st.session_state[f"ksa_tarih_{yeni_rev}"] = datetime.date.today()
            st.session_state[f"ksa_kisi_{yeni_rev}"] = ""
            st.session_state[f"ksa_kanal_{yeni_rev}"] = "Nakit Kasa"
            st.session_state[f"ksa_yon_{yeni_rev}"] = "Giriş"
            st.session_state[f"ksa_tutar_{yeni_rev}"] = ""
            st.session_state[f"ksa_aciklama_{yeni_rev}"] = ""

    def _kasa_forma_aktar(item_dict):
        _formu_sifirla(item_dict)

    rev = int(st.session_state["ksa_form_rev"])
    k_belge, k_tarih, k_kisi, k_kanal, k_yon, k_tutar, k_aciklama = _form_rev_hazirla(rev)
    secili_id = st.session_state.get("ksa_secili_id")
    duzenleme_aktif = bool(secili_id)

    if st.session_state.get("kasa_manuel_goster", manuel_giris_aktif):
        with st.container(border=True):
            st.markdown("#### ✏️ Düzenleme" if duzenleme_aktif else "Kasa Hareket Girişi")
            c1, c2 = st.columns(2, gap="small")
            with c1:
                belge_no = st.text_input("Belge No", key=k_belge)
            with c2:
                tarih_sec = st.date_input("Tarih", format="DD.MM.YYYY", key=k_tarih)

            ilgili_kisi = st.text_input("İlgili Firma / Kişi", placeholder="", key=k_kisi)

            c3, c4 = st.columns(2, gap="small")
            with c3:
                odeme_kanali = st.selectbox("Kasa / Ödeme Kanalı", ["Nakit Kasa", "Banka / Havale", "POS / Kredi Kartı", "Çek / Senet"], key=k_kanal)
            with c4:
                islem_turu = st.selectbox("İşlem Türü", ["Giriş", "Çıkış"], key=k_yon)

            c5, c6 = st.columns(2, gap="small")
            with c5:
                tutar_str = st.text_input("Tutar (₺)", placeholder="0,00", key=k_tutar)
            with c6:
                aciklama = st.text_input("Açıklama (Opsiyonel)", placeholder="", key=k_aciklama)

            tutar_dec = _decimal_cevir(tutar_str, Decimal("0.00"))
            goster_tutar = max(Decimal("0.00"), _para_yuvarla(tutar_dec))

            st.markdown(
                f"""<div class="genel-toplam-kart">
<div class="genel-toplam-sol">Belge: <b>{_sg_escape(belge_no)}</b><br/>Kanal: <b>{_sg_escape(odeme_kanali)} • {_sg_escape(islem_turu)}</b></div>
<div class="genel-toplam-sag">{format_tr(goster_tutar)} ₺</div>
</div>""",
                unsafe_allow_html=True,
            )

            b_kaydet, b_duzenle, b_temizle = st.columns(3, gap="small")
            with b_kaydet:
                if st.button("💾 Kaydet", type="primary" if not duzenleme_aktif else "secondary", disabled=duzenleme_aktif, use_container_width=True, key=f"ksa_kaydet_{rev}"):
                    if tutar_dec <= 0:
                        st.warning("Lütfen geçerli bir tutar girin.")
                    else:
                        tutar_net = _para_yuvarla(tutar_dec)
                        kisi_temiz = baslik_harfleri_buyut(ilgili_kisi) or "Genel Kasa İşlemi"
                        acik_temiz = ilk_harf_buyut(aciklama) or f"Manuel {islem_turu}"
                        belge_temiz = (belge_no or "").strip() or sonraki_belge_no()
                        with get_connection() as conn:
                            cur = conn.cursor()
                            try:
                                cur.execute(
                                    "INSERT INTO public.kasa_hareketleri (tarih, islem_turu, odeme_kanali, tutar, ilgili_kisi, aciklama, belge_no, referans_no, olusturma_zamani) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    (
                                        tarih_sec.isoformat(), islem_turu, odeme_kanali, float(tutar_net),
                                        kisi_temiz, acik_temiz, belge_temiz, belge_temiz,
                                        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                    ),
                                )
                                etki = -tutar_net if islem_turu == "Giriş" else tutar_net
                                _cari_bakiye_etkile(cur, kisi_temiz, etki)
                                conn.commit()
                            except Exception:
                                conn.rollback()
                                raise
                            finally:
                                cur.close()
                        _formu_sifirla(None)
                        st.success("Kasa hareketi kaydedildi.")
                        st.rerun()

            with b_duzenle:
                if st.button("✏️ Düzenle", type="primary" if duzenleme_aktif else "secondary", disabled=not duzenleme_aktif, use_container_width=True, key=f"ksa_duzenle_{rev}"):
                    if tutar_dec <= 0:
                        st.warning("Lütfen geçerli bir tutar girin.")
                    else:
                        tutar_net = _para_yuvarla(tutar_dec)
                        kisi_temiz = baslik_harfleri_buyut(ilgili_kisi) or "Genel Kasa İşlemi"
                        acik_temiz = ilk_harf_buyut(aciklama) or f"Manuel {islem_turu}"
                        belge_temiz = (belge_no or "").strip() or sonraki_belge_no()
                        with get_connection() as conn:
                            cur = conn.cursor()
                            try:
                                cur.execute("SELECT islem_turu, tutar, ilgili_kisi FROM public.kasa_hareketleri WHERE id = ?", (int(secili_id),))
                                eski = cur.fetchone()
                                if eski:
                                    eski_d = dict(eski)
                                    eski_yon = _islem_yonu_normalize(eski_d.get("islem_turu"))
                                    eski_tutar = _para_yuvarla(abs(_decimal_cevir(eski_d.get("tutar"), Decimal("0.00"))))
                                    eski_etki = -eski_tutar if eski_yon == "Giriş" else eski_tutar
                                    _cari_bakiye_etkile(cur, eski_d.get("ilgili_kisi") or "", -eski_etki)

                                cur.execute(
                                    "UPDATE public.kasa_hareketleri SET tarih=?, islem_turu=?, odeme_kanali=?, tutar=?, ilgili_kisi=?, aciklama=?, belge_no=?, referans_no=? WHERE id=?",
                                    (
                                        tarih_sec.isoformat(), islem_turu, odeme_kanali, float(tutar_net),
                                        kisi_temiz, acik_temiz, belge_temiz, belge_temiz, int(secili_id),
                                    ),
                                )
                                yeni_etki = -tutar_net if islem_turu == "Giriş" else tutar_net
                                _cari_bakiye_etkile(cur, kisi_temiz, yeni_etki)
                                conn.commit()
                            except Exception:
                                conn.rollback()
                                raise
                            finally:
                                cur.close()
                        _formu_sifirla(None)
                        st.success("Kasa hareketi güncellendi.")
                        st.rerun()

            with b_temizle:
                if st.button("🧹 Temizle", type="secondary", use_container_width=True, key=f"ksa_temizle_{rev}"):
                    _formu_sifirla(None)
                    st.rerun()

    def _kasa_liste_acik_tut():
        st.session_state["kasa_liste_acik"] = True

    def _kasa_detay_ac(item_dict):
        st.session_state["kasa_makbuz_kayit"] = dict(item_dict)
        st.session_state["kasa_makbuz_acik"] = True

    if st.session_state.get("kasa_liste_goster", liste_ekrani_aktif) and hareketler:
        with st.expander(f"📋 Son Kasa Hareketleri ({len(hareketler)} Kayıt)", expanded=bool(st.session_state.get("kasa_liste_acik", False))):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama = st.text_input("Arama", placeholder="🔍 Ara...", label_visibility="collapsed", key="kasa_arama_input", on_change=_kasa_liste_acik_tut)
            with col_menu:
                gorunum_secimi = st.selectbox("Görünüm", options=["MobilKart", "ÖzelTablo"], label_visibility="collapsed", key="ths_liste_gorunum", on_change=_kasa_liste_acik_tut)

            q = tr_lower((arama or "").strip())
            filtrelenmis = [h for h in hareketler if not q or q in tr_lower(f"{h['belge_no']} {h['tarih_goster']} {h['ilgili']} {h['tutar']} {h['yon']} {h['aciklama']} {h['kanal']}")]

            if not filtrelenmis:
                st.info("Arama kriterlerine uygun kasa kaydı mevcut değil.")
            elif gorunum_secimi == "ÖzelTablo":
                satirlar_html = "".join(
                    f"<tr><td><b>{_sg_escape(item['ilgili'])}</b></td><td>{_sg_escape(item['belge_no'] or '-')}</td><td>{_sg_escape(item['tarih_goster'])}</td><td style='text-align:right;font-weight:700;'>{'+' if item['yon'] == 'Giriş' else '-'}{format_tr(item['tutar'])} ₺</td></tr>"
                    for item in filtrelenmis
                )
                st.markdown(f'<div class="sg-detay-panel"><table class="sg-detay-tablo"><thead><tr><th>Cari / Kişi</th><th>Belge No</th><th>Tarih</th><th style="text-align:right;">Tutar</th></tr></thead><tbody>{satirlar_html}</tbody></table></div>', unsafe_allow_html=True)
            else:
                with st.container(height=420 if len(filtrelenmis) > 4 else "content", border=False):
                    for idx, item in enumerate(filtrelenmis):
                        k_id = item.get("id") if item.get("id") is not None else idx
                        kart_key_id = f"{item['kaynak']}_{k_id}_{idx}"
                        aktif_kart = secili_id is not None and item["kaynak"] == "kasa" and int(secili_id) == int(k_id)
                        isaret = "+" if item["yon"] == "Giriş" else "-"
                        with st.container(border=True, key=f"ths_liste_kart_{kart_key_id}"):
                            col_kart, col_ok = st.columns([4.8, 1.7], gap="small")
                            with col_kart:
                                st.markdown(
                                    f"""<div class="gecmis-kart" style="{'background:#f0fdfa; border-radius:8px;' if aktif_kart else ''}">
<div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;"><b>{_sg_escape(item['ilgili'])}</b></div>
<div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">{_sg_escape(item['belge_no'] or '-')} • {_sg_escape(item['kanal'])}</div>
</div>""",
                                    unsafe_allow_html=True,
                                )
                            with col_ok:
                                yon_sinif = "yon-giris" if item["yon"] == "Giriş" else "yon-cikis"
                                st.markdown(f'<span class="{yon_sinif}" style="display:none;"></span>', unsafe_allow_html=True)
                                st.button(f"{isaret}{format_tr(item['tutar'])} ₺ ›", key=f"ths_kart_sec_{kart_key_id}", on_click=_kasa_detay_ac, args=(item,), use_container_width=False)
                                st.markdown(f'<div class="gecmis-tarih">{_sg_escape(item["tarih_goster"])} • {_sg_escape(item["yon"].upper())}</div>', unsafe_allow_html=True)
                               
                            if item["kaynak"] == "kasa" and item["id"] is not None:
                                eylem_sol, eylem_sag = st.columns([1, 1], gap="small")
                                with eylem_sol:
                                    if st.button(
                                        "🗑 Sil",
                                        key=f"ths_liste_sil_{kart_key_id}",
                                        help="Bu kaydı sil",
                                        use_container_width=False,
                                    ):
                                        st.session_state["kasa_liste_acik"] = True
                                        st.session_state["ksa_liste_sil_id"] = int(item["id"])
                                        st.rerun()
                                with eylem_sag:
                                    st.button(
                                        "›  Düzenle",
                                        key=f"ths_liste_duzenle_{kart_key_id}",
                                        help="Bu kaydı düzenle",
                                        use_container_width=False,
                                        on_click=_kasa_forma_aktar,
                                        args=(item,),
                                    )

                                if st.session_state.get("ksa_liste_sil_id") == int(item["id"]):
                                    st.warning(f"**{_sg_escape(item['belge_no'] or item['ilgili'])}** kaydını silmek istediğinize emin misiniz?")
                                    o1, o2 = st.columns(2, gap="small")
                                    with o1:
                                        if st.button("✅ Onayla", type="primary", key=f"conf_ksa_liste_{kart_key_id}", use_container_width=True):
                                            sil_id = int(item["id"])
                                            with get_connection() as conn:
                                                cur = conn.cursor()
                                                try:
                                                    cur.execute("SELECT islem_turu, tutar, ilgili_kisi FROM public.kasa_hareketleri WHERE id = ?", (sil_id,))
                                                    eski = cur.fetchone()
                                                    if eski:
                                                        eski_d = dict(eski)
                                                        eski_yon = _islem_yonu_normalize(eski_d.get("islem_turu"))
                                                        eski_tutar = _para_yuvarla(abs(_decimal_cevir(eski_d.get("tutar"), Decimal("0.00"))))
                                                        eski_etki = -eski_tutar if eski_yon == "Giriş" else eski_tutar
                                                        _cari_bakiye_etkile(cur, eski_d.get("ilgili_kisi") or "", -eski_etki)
                                                    cur.execute("DELETE FROM public.kasa_hareketleri WHERE id = ?", (sil_id,))
                                                    conn.commit()
                                                except Exception:
                                                    conn.rollback()
                                                    raise
                                                finally:
                                                    cur.close()
                                            st.session_state["ksa_liste_sil_id"] = None
                                            st.session_state["kasa_liste_acik"] = True
                                            if st.session_state.get("ksa_secili_id") == sil_id:
                                                _formu_sifirla(None)
                                            st.rerun()
                                    with o2:
                                        if st.button("✖ Vazgeç", type="secondary", key=f"canc_ksa_liste_{kart_key_id}", use_container_width=True):
                                            st.session_state["ksa_liste_sil_id"] = None
                                            st.session_state["kasa_liste_acik"] = True
                                            st.rerun()

    canli_para_formati_aktif_et()
    acilir_oneri_listesini_aktif_et(_kisi_onerileri_topla(hareketler))


def main():
    st.set_page_config(page_title="Kasa Durumu", page_icon="🏦", layout="wide", initial_sidebar_state="collapsed")
    kasa_durumu_bileseni()


if __name__ == "__main__":
    main()