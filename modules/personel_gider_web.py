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
import streamlit.components.v1 as components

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


def _tr_lower(metin: str) -> str:
    return (
        str(metin or "")
        .replace("İ", "i")
        .replace("I", "ı")
        .lower()
    )


def _tr_capitalize_word(kelime: str) -> str:
    if not kelime:
        return ""
    kucuk = _tr_lower(kelime)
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
        "aş": "A.Ş.", "as": "A.Ş.",
        "ltd": "Ltd.", "ltd.": "Ltd.",
        "şti": "Şti.", "şti.": "Şti.", "sti": "Şti.", "sti.": "Şti.",
        "koop": "Koop.", "koop.": "Koop.",
        "san": "San.", "san.": "San.", "tic": "Tic.", "tic.": "Tic.",
    }

    def _kelime_duzenle(kelime: str) -> str:
        return kisaltmalar.get(_tr_lower(kelime), _tr_capitalize_word(kelime))

    return " ".join(
        "-".join(_kelime_duzenle(k) for k in parca.split("-"))
        for parca in temiz.split(" ")
    )


def _para_alani_temizle(state_key: str) -> None:
    ham = str(st.session_state.get(state_key) or "").strip()
    temiz = re.sub(r"[^0-9.,]", "", ham)
    if not temiz:
        st.session_state[state_key] = ""
        return
    if "," in temiz:
        tam, ondalik = temiz.rsplit(",", 1)
        rakam = tam.replace(".", "") or "0"
        kurus = (ondalik + "00")[:2]
    else:
        rakam = temiz.replace(".", "") or "0"
        kurus = "00"
    tam_sayi = int(rakam)
    st.session_state[state_key] = f"{tam_sayi:,}".replace(",", ".") + "," + kurus


def _telefon_bicimlendir(ham: str) -> str:
    rakam = re.sub(r"\D", "", str(ham or ""))
    if not rakam:
        return ""
    if rakam.startswith("90") and len(rakam) > 10:
        rakam = rakam[2:]
    if rakam.startswith("5"):
        rakam = "0" + rakam
    rakam = rakam[:11]
    if len(rakam) <= 1:
        return rakam
    sonuc = rakam[0] + " (" + rakam[1:4]
    if len(rakam) > 3:
        sonuc += ")"
    if len(rakam) > 4:
        sonuc += " " + rakam[4:7]
    if len(rakam) > 7:
        sonuc += " " + rakam[7:9]
    if len(rakam) > 9:
        sonuc += " " + rakam[9:11]
    return sonuc


def _telefon_alani_duzenle(state_key: str) -> None:
    st.session_state[state_key] = _telefon_bicimlendir(st.session_state.get(state_key, ""))


def _metin_alani_duzenle(state_key: str) -> None:
    st.session_state[state_key] = baslik_harfleri_buyut(
        st.session_state.get(state_key, "")
    )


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
                    if getattr(conn, "autocommit", False) is False:
                        try:
                            info = getattr(conn, "info", None)
                            status = getattr(info, "transaction_status", None)
                            if status is not None and str(status).endswith("INTRANS"):
                                conn.rollback()
                        except Exception:
                            pass
            return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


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


def personel_canli_format_aktif_et():
    components.html(
        r"""
        <script>
        (function() {
            const win = window.parent || window;
            const doc = win.document;

            function etiketMetni(input) {
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                return (lbl?.textContent || lbl?.innerText || "").trim().toLowerCase();
            }

            function paraKutusuMu(input) {
                if (!input || input.tagName !== "INPUT") return false;
                const t = etiketMetni(input);
                return (
                    t.includes("tutar") ||
                    t.includes("maaş") ||
                    t.includes("maas") ||
                    input.placeholder === "0,00"
                );
            }

            function telefonKutusuMu(input) {
                return input && input.tagName === "INPUT" && etiketMetni(input) === "telefon";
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
                    const kurusRakam = val.slice(virgulIndex + 1).replace(/\D/g, "").slice(0, 2);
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
                if (!input || input.dataset.pgFormatYaziyor === "1") return;
                const eskiDeger = input.value;
                const yeniDeger = degeriFormatla(eskiDeger, blurTamamla);
                if (eskiDeger === yeniDeger) return;

                input.dataset.pgFormatYaziyor = "1";
                const eskiUzunluk = eskiDeger.length;
                const imlec = typeof input.selectionStart === "number" ? input.selectionStart : yeniDeger.length;
                nativeInputSet(input, yeniDeger);
                try {
                    if (typeof input.setSelectionRange === "function") {
                        const yeniPos = Math.max(0, Math.min(imlec + (yeniDeger.length - eskiUzunluk), yeniDeger.length));
                        input.setSelectionRange(yeniPos, yeniPos);
                    }
                } catch (_) {}
                win.setTimeout(() => { delete input.dataset.pgFormatYaziyor; }, 0);
            }

            function kutulariHazirla() {
                doc.querySelectorAll('div[data-testid="stTextInput"] input').forEach(inp => {
                    if (telefonKutusuMu(inp)) {
                        inp.setAttribute("inputmode", "tel");
                        inp.setAttribute("maxlength", "17");
                    } else if (paraKutusuMu(inp)) {
                        inp.setAttribute("inputmode", "decimal");
                        inp.style.textOverflow = "clip";
                    }
                });
            }

            if (win.__pgParaTemizle) {
                try { win.__pgParaTemizle(); } catch (_) {}
            }

            const ac = new AbortController();
            const opts = { capture: true, signal: ac.signal };

            doc.addEventListener("beforeinput", function(e) {
                const inp = e.target;
                if (!paraKutusuMu(inp)) return;
                if (e.inputType && e.inputType.startsWith("delete")) return;
                if (e.data && /[^0-9.,]/.test(e.data)) e.preventDefault();
            }, opts);

            doc.addEventListener("input", function(e) {
                if (!e || e.isTrusted === false) return;
                const inp = e.target;
                if (!paraKutusuMu(inp)) return;
                formatlaKutuyu(inp, false);
            }, opts);

            doc.addEventListener("change", function(e) {
                const inp = e.target;
                if (!paraKutusuMu(inp)) return;
                formatlaKutuyu(inp, false);
            }, opts);

            doc.addEventListener("blur", function(e) {
                const inp = e.target;
                if (!paraKutusuMu(inp)) return;
                formatlaKutuyu(inp, true);
            }, opts);

            const observer = new win.MutationObserver(() => kutulariHazirla());
            if (doc.body) {
                observer.observe(doc.body, { childList: true, subtree: true });
            }

            win.__pgParaTemizle = function() {
                ac.abort();
                observer.disconnect();
            };

            kutulariHazirla();
            win.requestAnimationFrame(kutulariHazirla);
        })();
        </script>
        """,
        height=0,
        width=0,
    )

@st.cache_resource
def init_personel_gider_db():
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            if _postgres_mu():
                _exec(
                    cur,
                    """
                    CREATE TABLE IF NOT EXISTS public.personeller (
                        id BIGSERIAL PRIMARY KEY,
                        ad_soyad TEXT NOT NULL UNIQUE,
                        gorev TEXT DEFAULT '',
                        telefon TEXT DEFAULT '',
                        ise_giris_tarihi DATE NOT NULL DEFAULT CURRENT_DATE,
                        aylik_maas NUMERIC(14, 2) NOT NULL DEFAULT 0,
                        aktif BOOLEAN NOT NULL DEFAULT TRUE,
                        notlar TEXT DEFAULT '',
                        olusturma_zamani TIMESTAMPTZ DEFAULT NOW()
                    )
                    """,
                )
                _exec(
                    cur,
                    """
                    CREATE TABLE IF NOT EXISTS public.personel_giderleri (
                        id BIGSERIAL PRIMARY KEY,
                        personel_id BIGINT REFERENCES public.personeller(id) ON DELETE SET NULL,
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
                _exec(
                    cur,
                    "ALTER TABLE public.personel_giderleri "
                    "ADD COLUMN IF NOT EXISTS personel_id BIGINT",
                )
            else:
                _exec(
                    cur,
                    """
                    CREATE TABLE IF NOT EXISTS personeller (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ad_soyad TEXT NOT NULL UNIQUE,
                        gorev TEXT DEFAULT '',
                        telefon TEXT DEFAULT '',
                        ise_giris_tarihi TEXT NOT NULL,
                        aylik_maas REAL NOT NULL DEFAULT 0,
                        aktif INTEGER NOT NULL DEFAULT 1,
                        notlar TEXT DEFAULT '',
                        olusturma_zamani TEXT DEFAULT CURRENT_TIMESTAMP
                    )
                    """,
                )
                _exec(
                    cur,
                    """
                    CREATE TABLE IF NOT EXISTS personel_giderleri (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        personel_id INTEGER,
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

@st.cache_data(ttl=60)
def _personelleri_yukle():
    init_personel_gider_db()
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            tbl = "public.personeller" if _postgres_mu() else "personeller"
            if not _table_exists(cur, "personeller"):
                return []
            _exec(cur, f"SELECT * FROM {tbl} ORDER BY aktif DESC, ad_soyad ASC")
            rows = cur.fetchall()
            personeller = []
            for r in rows:
                d = dict(r)
                d["ad_soyad"] = baslik_harfleri_buyut(d.get("ad_soyad") or "-")
                d["gorev"] = baslik_harfleri_buyut(d.get("gorev") or "")
                d["notlar"] = baslik_harfleri_buyut(d.get("notlar") or "")
                d["ise_giris_dt"] = _parse_date(d.get("ise_giris_tarihi"))
                d["maas_num"] = _safe_float(d.get("aylik_maas"))
                d["aktif_bool"] = bool(d.get("aktif", True))
                personeller.append(d)
            return personeller
        finally:
            cur.close()


def personel_kaydet(veri: dict, personel_id=None):
    ad_soyad = baslik_harfleri_buyut(veri.get("ad_soyad") or "")
    if not ad_soyad:
        return False, "Lütfen personel adı soyadı girin."

    maas_ham = str(veri.get("aylik_maas") or "")
    if re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]", maas_ham):
        return False, "Aylık maaş alanına yalnızca sayı girin."

    maas = _safe_float(maas_ham)
    if maas < 0:
        return False, "Aylık maaş negatif olamaz."

    giris_dt = _parse_date(veri.get("ise_giris_tarihi"))
    gorev = baslik_harfleri_buyut(veri.get("gorev") or "")
    telefon = _telefon_bicimlendir(veri.get("telefon") or "")
    notlar = baslik_harfleri_buyut(veri.get("notlar") or "")
    aktif = bool(veri.get("aktif", True))

    init_personel_gider_db()
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            tbl = "public.personeller" if _postgres_mu() else "personeller"
            giris_param = giris_dt if _postgres_mu() else giris_dt.isoformat()
            aktif_param = aktif if _postgres_mu() else (1 if aktif else 0)

            if personel_id is not None:
                _exec(
                    cur,
                    f"""
                    UPDATE {tbl}
                    SET ad_soyad = ?, gorev = ?, telefon = ?,
                        ise_giris_tarihi = ?, aylik_maas = ?, aktif = ?, notlar = ?
                    WHERE id = ?
                    """,
                    (
                        ad_soyad, gorev, telefon, giris_param,
                        maas, aktif_param, notlar, int(personel_id),
                    ),
                )
                msg = f"{ad_soyad} kartı güncellendi."
            else:
                _exec(
                    cur,
                    f"""
                    INSERT INTO {tbl} (
                        ad_soyad, gorev, telefon, ise_giris_tarihi,
                        aylik_maas, aktif, notlar
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ad_soyad, gorev, telefon, giris_param,
                        maas, aktif_param, notlar,
                    ),
                )
                msg = f"{ad_soyad} personel kartı kaydedildi."
            conn.commit()
            _personelleri_yukle.clear()
            _giderleri_yukle.clear()
            return True, msg
        except Exception as exc:
            conn.rollback()
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                return False, f"{ad_soyad} zaten kayıtlı."
            return False, f"Personel kaydında hata oluştu: {exc}"
        finally:
            cur.close()


def personel_sil(personel_id: int):
    init_personel_gider_db()
    with _get_conn() as conn:
        cur = conn.cursor()
        try:
            tbl = "public.personeller" if _postgres_mu() else "personeller"
            _exec(cur, f"DELETE FROM {tbl} WHERE id = ?", (int(personel_id),))
            conn.commit()
            _personelleri_yukle.clear()
            return True, "Personel kartı silindi."
        except Exception as exc:
            conn.rollback()
            return False, f"Silme sırasında hata oluştu: {exc}"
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
                ad = baslik_harfleri_buyut(d.get("ad") or "")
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
                d["personel_adi"] = baslik_harfleri_buyut(d.get("personel_adi") or "-")
                d["gorev"] = baslik_harfleri_buyut(d.get("gorev") or "")
                d["aciklama"] = baslik_harfleri_buyut(d.get("aciklama") or "")
                d["tarih_dt"] = _parse_date(d.get("tarih"))
                d["tutar_num"] = _safe_float(d.get("tutar"))
                kayitlar.append(d)
            oneriler = _personel_isim_onerileri(cur)
            return kayitlar, oneriler
        finally:
            cur.close()


def personel_gider_kaydet(veri: dict, kayit_id=None):
    personel_adi = baslik_harfleri_buyut(veri.get("personel_adi") or "")
    if not personel_adi:
        return False, "Lütfen personel adı girin."

    tutar_ham = str(veri.get("tutar") or "")
    if re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]", tutar_ham):
        return False, "Tutar alanına yalnızca sayı girin."

    tutar = _safe_float(tutar_ham)
    if tutar <= 0:
        return False, "Tutar 0'dan büyük olmalıdır."

    tarih_dt = _parse_date(veri.get("tarih"))
    donem = tarih_dt.strftime("%Y-%m")
    personel_id = veri.get("personel_id")
    gorev = baslik_harfleri_buyut(veri.get("gorev") or "")
    gider_turu = str(veri.get("gider_turu") or "Maaş").strip()
    odeme_yontemi = str(veri.get("odeme_yontemi") or "Nakit").strip()
    aciklama = baslik_harfleri_buyut(veri.get("aciklama") or "")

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
                    SET personel_id = ?, tarih = ?, donem = ?, personel_adi = ?, gorev = ?,
                        gider_turu = ?, odeme_yontemi = ?, tutar = ?, aciklama = ?
                    WHERE id = ?
                    """,
                    (
                        personel_id, tarih_param, donem, personel_adi, gorev,
                        gider_turu, odeme_yontemi, tutar, aciklama, int(kayit_id),
                    ),
                )
                msg = f"{personel_adi} gider kaydı güncellendi."
            else:
                _exec(
                    cur,
                    f"""
                    INSERT INTO {tbl} (
                        personel_id, tarih, donem, personel_adi, gorev,
                        gider_turu, odeme_yontemi, tutar, aciklama
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        personel_id, tarih_param, donem, personel_adi, gorev,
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
    ad = esc(baslik_harfleri_buyut(k.get("personel_adi") or "-"))
    tur = esc(k.get("gider_turu") or "Maaş")
    odeme = esc(k.get("odeme_yontemi") or "Nakit")
    gorev = esc(baslik_harfleri_buyut(k.get("gorev") or "-"))
    acik = esc(baslik_harfleri_buyut(k.get("aciklama") or "-"))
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


def _personel_detay_html(p: dict) -> str:
    esc = lambda v: html.escape(str(v if v is not None else ""))
    ad = esc(baslik_harfleri_buyut(p.get("ad_soyad") or "-"))
    durum = "Aktif" if p.get("aktif_bool") else "Pasif"
    giris = esc(p["ise_giris_dt"].strftime("%d.%m.%Y"))
    gorev = esc(baslik_harfleri_buyut(p.get("gorev") or "-"))
    tel = esc(p.get("telefon") or "-")
    notlar = esc(baslik_harfleri_buyut(p.get("notlar") or "-"))
    maas = _fmt_tl(p.get("maas_num"))
    return f"""
    <div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:12px;color:#0f172a;font-size:.82rem;">
      <div style="display:flex;justify-content:space-between;font-weight:800;">
        <span>{ad}</span><span>{durum}</span>
      </div>
      <div style="display:flex;justify-content:space-between;margin-top:6px;color:#475569;">
        <span>İşe Giriş: <b>{giris}</b></span><span>Görev: <b>{gorev}</b></span>
      </div>
      <div style="margin-top:4px;color:#475569;">Telefon: <b>{tel}</b></div>
      <div style="margin-top:6px;color:#334155;">Not: {notlar}</div>
      <div style="border-top:1px dashed #cbd5e1;margin:10px 0;"></div>
      <div style="display:flex;justify-content:space-between;font-weight:800;color:#0f766e;font-size:.95rem;">
        <span>Aylık Maaş</span><span>{maas}</span>
      </div>
    </div>
    """


if hasattr(st, "dialog"):
    @st.dialog("Personel Gider Detayı")
    def _pg_detay_dialog(k: dict):
        st.markdown(_kayit_detay_html(k), unsafe_allow_html=True)

    @st.dialog("Personel Kart Detayı")
    def _pk_detay_dialog(p: dict):
        st.markdown(_personel_detay_html(p), unsafe_allow_html=True)


def _apply_styles():
    st.markdown(
        """
        <style>
        [class*="st-key-pk_ad_"] input,
        [class*="st-key-pk_gorev_"] input,
        [class*="st-key-pk_not_"] input,
        [class*="st-key-pg_ad_"] input,
        [class*="st-key-pg_gorev_"] input,
        [class*="st-key-pg_acik_"] input {
            text-transform: capitalize;
        }
        [class*="st-key-pk_aktif_"] { display: flex !important; justify-content: flex-end !important; }
        [class*="st-key-pk_aktif_"] label { margin-left: auto !important; }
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

        .pk-ozet-bar {
            background: #f0fdfa;
            border: 1px solid #99f6e4;
            border-radius: 10px;
            padding: 8px 10px;
            margin-bottom: 8px;
            font-size: 0.78rem;
            color: #115e59;
            display: flex;
            justify-content: space-between;
            gap: 8px;
            flex-wrap: wrap;
        }

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="stColumn"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_gorunum"]) > div[data-testid="column"]:first-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_gorunum"]) > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_gorunum"]) > div[data-testid="stColumn"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_gorunum"]) > div[data-testid="column"]:last-child,
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_gorunum"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
        }

        [class*="st-key-pg_liste_kart_"],
        [class*="st-key-pk_liste_kart_"] {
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
        [class*="st-key-pg_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"],
        [class*="st-key-pk_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"],
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"] {
            align-items: flex-start !important;
            gap: 6px !important;
            flex-wrap: nowrap !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stVerticalBlock"],
        [class*="st-key-pk_liste_kart_"] div[data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stMarkdownContainer"] p,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stMarkdownContainer"] p {
            margin: 0 !important;
        }
        .pg-gecmis-kart {
            background: transparent !important;
            border: 0 !important;
            padding: 0 !important;
            margin: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_kart_tutar_"],
        [class*="st-key-pk_liste_kart_"] [class*="st-key-pk_kart_maas_"] {
            height: 19px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: flex-start !important;
            width: 100% !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_kart_tutar_"] button,
        [class*="st-key-pk_liste_kart_"] [class*="st-key-pk_kart_maas_"] button {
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
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:first-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:first-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="column"]:last-child,
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
            flex: 0 0 118px !important;
            width: 118px !important;
            min-width: 118px !important;
            max-width: 118px !important;
            margin-left: auto !important;
            text-align: right !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]),
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_sil_"]) {
            margin-top: 3px !important;
            align-items: center !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="column"]:first-child,
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="stColumn"]:first-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_sil_"]) > div[data-testid="column"]:first-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_sil_"]) > div[data-testid="stColumn"]:first-child {
            flex: 0 0 auto !important;
            width: auto !important;
            margin-right: auto !important;
        }
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="column"]:last-child,
        [class*="st-key-pg_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pg_liste_sil_"]) > div[data-testid="stColumn"]:last-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_sil_"]) > div[data-testid="column"]:last-child,
        [class*="st-key-pk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk_liste_sil_"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 auto !important;
            width: auto !important;
            margin-left: auto !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_liste_sil_"] button,
        [class*="st-key-pk_liste_kart_"] [class*="st-key-pk_liste_sil_"] button {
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
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_liste_duzenle_"],
        [class*="st-key-pk_liste_kart_"] [class*="st-key-pk_liste_duzenle_"] {
            display: flex !important;
            justify-content: flex-end !important;
            width: 100% !important;
            margin-left: auto !important;
        }
        [class*="st-key-pg_liste_kart_"] [class*="st-key-pg_liste_duzenle_"] button,
        [class*="st-key-pk_liste_kart_"] [class*="st-key-pk_liste_duzenle_"] button {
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


def _personel_kayit_sekmesi(personeller: list[dict], bugun: date):
    st.session_state.setdefault("pk_form_rev", 0)
    st.session_state.setdefault("pk_duzenle_id", None)
    st.session_state.setdefault("pk_sil_onay_id", None)
    st.session_state.setdefault("pk_liste_acik", False)

    rev = st.session_state["pk_form_rev"]
    duzenle_id = st.session_state.get("pk_duzenle_id")
    st.session_state.setdefault(f"pk_giris_{rev}", bugun)

    def _pk_sifirla():
        yeni_rev = st.session_state["pk_form_rev"] + 1
        st.session_state["pk_form_rev"] = yeni_rev
        st.session_state["pk_duzenle_id"] = None
        st.session_state["pk_sil_onay_id"] = None
        st.session_state[f"pk_giris_{yeni_rev}"] = bugun
        st.session_state[f"pk_aktif_{yeni_rev}"] = True

    with st.container(border=True):
        baslik_sol, baslik_sag = st.columns([3.4, 1], gap="small", vertical_alignment="center")
        with baslik_sol:
            st.markdown("#### 🪪 Personel Kartı" if not duzenle_id else "#### ✏️ Personel Düzenle")
        with baslik_sag:
            aktif_key = f"pk_aktif_{rev}"
            st.session_state.setdefault(aktif_key, True)
            aktif = st.checkbox("Aktif", key=aktif_key)

        p1, p2 = st.columns([1.4, 1.0], gap="small")
        with p1:
            ad_soyad = st.text_input("Personel Adı Soyadı *", key=f"pk_ad_{rev}", on_change=_metin_alani_duzenle, args=(f"pk_ad_{rev}",))
        with p2:
            giris_tarihi = st.date_input("İşe Giriş Tarihi", key=f"pk_giris_{rev}", format="DD.MM.YYYY")

        p3, p4 = st.columns([1.0, 1.0], gap="small")
        with p3:
            gorev = st.text_input("Görev / Unvan", key=f"pk_gorev_{rev}", on_change=_metin_alani_duzenle, args=(f"pk_gorev_{rev}",))
        with p4:
            telefon = st.text_input("Telefon", key=f"pk_tel_{rev}", placeholder="0 (5xx) xxx xx xx", on_change=_telefon_alani_duzenle, args=(f"pk_tel_{rev}",))

        p5, p6 = st.columns([1.0, 1.4], gap="small")
        with p5:
            maas_key = f"pk_maas_{rev}"
            aylik_maas = st.text_input("Aylık Maaş (₺) *", key=maas_key, placeholder="0,00", on_change=_para_alani_temizle, args=(maas_key,))
        with p6:
            notlar = st.text_input("Açıklama", key=f"pk_not_{rev}", on_change=_metin_alani_duzenle, args=(f"pk_not_{rev}",))

        b1, b2 = st.columns([2, 1], gap="small")
        with b1:
            etiket = "Personeli Güncelle" if duzenle_id else "Personel Kaydet"
            if st.button(etiket, type="primary", use_container_width=True, key=f"pk_kaydet_{rev}"):
                _para_alani_temizle(maas_key)
                ok, msg = personel_kaydet(
                    {
                        "ad_soyad": ad_soyad,
                        "ise_giris_tarihi": giris_tarihi,
                        "gorev": gorev,
                        "telefon": telefon,
                        "aylik_maas": st.session_state.get(maas_key, aylik_maas),
                        "notlar": notlar,
                        "aktif": aktif,
                    },
                    personel_id=duzenle_id,
                )
                if ok:
                    _pk_sifirla()
                    st.session_state["pg_bildirim"] = ("ok", msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b2:
            if st.button("Temizle", type="secondary", use_container_width=True, key=f"pk_temizle_{rev}"):
                _pk_sifirla()
                st.rerun()

    if personeller:
        aktif_sayi = sum(1 for p in personeller if p["aktif_bool"])
        maas_yuk = sum(p["maas_num"] for p in personeller if p["aktif_bool"])
        st.markdown(
            f"""
            <div class="pk-ozet-bar">
                <span><b>Kayıtlı Personel:</b> {len(personeller)} ({aktif_sayi} Aktif)</span>
                <span><b>Aylık Maaş Yükü:</b> {_fmt_tl(maas_yuk)}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        def _pk_liste_acik_tut():
            st.session_state["pk_liste_acik"] = True

        with st.expander(
            f"📋 Personel Kart Listesi ({len(personeller)} Kayıt)",
            expanded=bool(st.session_state.get("pk_liste_acik", False)),
        ):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="pk_liste_arama",
                    on_change=_pk_liste_acik_tut,
                )
            with col_menu:
                gorunum_secimi = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="pk_liste_gorunum",
                    on_change=_pk_liste_acik_tut,
                )

            filtre_q = _tr_lower(arama_metni.strip())
            if filtre_q:
                gosterilen = [
                    p for p in personeller
                    if filtre_q in _tr_lower(p.get("ad_soyad") or "")
                    or filtre_q in _tr_lower(p.get("gorev") or "")
                    or filtre_q in _tr_lower(p.get("telefon") or "")
                    or filtre_q in _tr_lower(p.get("notlar") or "")
                    or filtre_q in p["ise_giris_dt"].strftime("%d.%m.%Y").casefold()
                ]
            else:
                gosterilen = personeller

            if not gosterilen:
                st.markdown(
                    """<div style="background:#f8fafc;border:1px dashed #cbd5e1;border-radius:14px;padding:1.5rem 1rem;text-align:center;color:#475569;margin-top:0.5rem;"><div style="font-size:1.4rem;margin-bottom:0.35rem;">🪪</div><div style="font-weight:700;color:#1e293b;font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem;color:#64748b;margin-top:0.2rem;">Arama kriterlerine uygun personel kartı mevcut değil.</div></div>""",
                    unsafe_allow_html=True,
                )
            elif gorunum_secimi == "ÖzelTablo":
                tablo_satirlari = [
                    {
                        "Ad Soyad": baslik_harfleri_buyut(p.get("ad_soyad") or "-"),
                        "İşe Giriş": p["ise_giris_dt"].strftime("%d.%m.%Y"),
                        "Görev": baslik_harfleri_buyut(p.get("gorev") or "-"),
                        "Telefon": str(p.get("telefon") or "-"),
                        "Aylık Maaş": _fmt_num(p["maas_num"]),
                        "Durum": "Aktif" if p["aktif_bool"] else "Pasif",
                        "Not": baslik_harfleri_buyut(p.get("notlar") or "-"),
                    }
                    for p in gosterilen
                ]
                st.dataframe(
                    tablo_satirlari,
                    width="stretch",
                    hide_index=True,
                    key="pk_ozet_tablo_df",
                )
            else:
                liste_yuksekligi = 420 if len(gosterilen) > 4 else "content"
                with st.container(height=liste_yuksekligi, border=False):
                    for p in gosterilen:
                        p_id = int(p["id"])
                        aktif_kart = duzenle_id is not None and int(duzenle_id) == p_id
                        ad = baslik_harfleri_buyut(p.get("ad_soyad") or "-")
                        gorev_str = baslik_harfleri_buyut(p.get("gorev") or "")
                        tel_str = str(p.get("telefon") or "")
                        durum_str = "Aktif" if p["aktif_bool"] else "Pasif"
                        giris_str = p["ise_giris_dt"].strftime("%d.%m.%Y")
                        alt_satir = f"{durum_str}" + (f" • {gorev_str}" if gorev_str else "") + (f" • {tel_str}" if tel_str else "")

                        with st.container(border=True, key=f"pk_liste_kart_{p_id}"):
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
                                    f"{_fmt_num(p['maas_num'])} ₺ ›",
                                    key=f"pk_kart_maas_{p_id}",
                                    help="Personel detayını aç",
                                    width="content",
                                ):
                                    st.session_state["pk_liste_acik"] = True
                                    st.session_state["pg_aktif_sekme"] = "kart"
                                    if hasattr(st, "dialog"):
                                        _pk_detay_dialog(p)
                                st.markdown(
                                    f'<div class="pg-gecmis-tarih">{giris_str}</div>',
                                    unsafe_allow_html=True,
                                )

                            eylem_sol, eylem_sag = st.columns([1, 1], gap="small")
                            with eylem_sol:
                                if st.button(
                                    "🗑 Sil",
                                    key=f"pk_liste_sil_{p_id}",
                                    help="Bu kaydı sil",
                                    width="content",
                                ):
                                    st.session_state["pk_liste_acik"] = True
                                    st.session_state["pg_aktif_sekme"] = "kart"
                                    st.session_state["pk_sil_onay_id"] = p_id
                                    st.rerun()
                            with eylem_sag:
                                if st.button(
                                    "›  Düzenle",
                                    key=f"pk_liste_duzenle_{p_id}",
                                    help="Bu kaydı düzenle",
                                    width="content",
                                ):
                                    yeni_rev = st.session_state["pk_form_rev"] + 1
                                    st.session_state["pk_form_rev"] = yeni_rev
                                    st.session_state["pk_duzenle_id"] = p_id
                                    st.session_state["pk_liste_acik"] = True
                                    st.session_state["pg_aktif_sekme"] = "kart"
                                    st.session_state[f"pk_ad_{yeni_rev}"] = ad
                                    st.session_state[f"pk_giris_{yeni_rev}"] = p["ise_giris_dt"]
                                    st.session_state[f"pk_gorev_{yeni_rev}"] = gorev_str
                                    st.session_state[f"pk_tel_{yeni_rev}"] = _telefon_bicimlendir(tel_str)
                                    st.session_state[f"pk_maas_{yeni_rev}"] = _fmt_num(p["maas_num"])
                                    st.session_state[f"pk_not_{yeni_rev}"] = baslik_harfleri_buyut(p.get("notlar") or "")
                                    st.session_state[f"pk_aktif_{yeni_rev}"] = p["aktif_bool"]
                                    st.rerun()

                            if st.session_state.get("pk_sil_onay_id") == p_id:
                                st.warning(f"**{html.escape(ad)}** kartını silmek istiyor musunuz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"pk_conf_{p_id}", use_container_width=True):
                                        ok, msg = personel_sil(p_id)
                                        st.session_state["pk_sil_onay_id"] = None
                                        st.session_state["pk_liste_acik"] = True
                                        st.session_state["pg_aktif_sekme"] = "kart"
                                        if st.session_state.get("pk_duzenle_id") == p_id:
                                            _pk_sifirla()
                                        st.session_state["pg_bildirim"] = ("ok" if ok else "err", msg)
                                        st.rerun()
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"pk_canc_{p_id}", use_container_width=True):
                                        st.session_state["pk_sil_onay_id"] = None
                                        st.session_state["pk_liste_acik"] = True
                                        st.session_state["pg_aktif_sekme"] = "kart"
                                        st.rerun()
    else:
        st.info("Henüz kayıtlı personel kartı yok. Yukarıdan işe giriş tarihi ve maaş ekleyebilirsiniz.")


def personel_gider_bileseni():
    _apply_styles()

    st.session_state.setdefault("pg_form_rev", 0)
    st.session_state.setdefault("pg_duzenle_id", None)
    st.session_state.setdefault("pg_sil_onay_id", None)
    st.session_state.setdefault("pg_liste_acik", False)
    st.session_state.setdefault("pg_aktif_sekme", "gider")

    bugun = date.today()
    donem = bugun.strftime("%Y-%m")

    if st.session_state.get("pg_bildirim"):
        tur, msg = st.session_state.pop("pg_bildirim")
        (st.success if tur == "ok" else st.error)(msg)

    try:
        kayitlar, oneriler = _giderleri_yukle(donem)
        personeller = _personelleri_yukle()
    except Exception as exc:
        st.error(f"Personel verileri okunamadı: {exc}")
        return

    toplam_gider = sum(x["tutar_num"] for x in kayitlar)
    maas_toplam = sum(x["tutar_num"] for x in kayitlar if x.get("gider_turu") == "Maaş")
    avans_toplam = sum(x["tutar_num"] for x in kayitlar if x.get("gider_turu") == "Avans")

    st.markdown(
        f"""
        <div class="pg-hero">
            <div style="display:flex; justify-content:space-between; align-items:center;">
                <div>
                    <div style="font-size:1rem; font-weight:800;">Gider Özeti</div>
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

    col_t1, col_t2 = st.columns(2, gap="small")
    with col_t1:
        if st.button(
            "💸 Personel Gideri",
            use_container_width=True,
            type="primary" if st.session_state["pg_aktif_sekme"] == "gider" else "secondary",
            key="pg_sekme_btn_gider",
        ):
            st.session_state["pg_aktif_sekme"] = "gider"
            st.rerun()
    with col_t2:
        if st.button(
            "🪪 Personel Kayıt",
            use_container_width=True,
            type="primary" if st.session_state["pg_aktif_sekme"] == "kart" else "secondary",
            key="pg_sekme_btn_kart",
        ):
            st.session_state["pg_aktif_sekme"] = "kart"
            st.rerun()

    if st.session_state["pg_aktif_sekme"] == "kart":
        _personel_kayit_sekmesi(personeller, bugun)
    else:
        rev = st.session_state["pg_form_rev"]
        duzenle_id = st.session_state.get("pg_duzenle_id")
        st.session_state.setdefault(f"pg_tarih_{rev}", bugun)

        def _formu_sifirla():
            yeni_rev = st.session_state["pg_form_rev"] + 1
            st.session_state["pg_form_rev"] = yeni_rev
            st.session_state["pg_duzenle_id"] = None
            st.session_state["pg_sil_onay_id"] = None
            st.session_state[f"pg_tarih_{yeni_rev}"] = bugun

        aktif_personeller = [p for p in personeller if p["aktif_bool"]]
        secili_personel = None

        with st.container(border=True):
            if duzenle_id:
                st.markdown("#### ✏️ Gider Düzenle")

            if aktif_personeller:
                secenek_adlar = ["— Manuel Giriş —"] + [baslik_harfleri_buyut(p["ad_soyad"]) for p in aktif_personeller]
                secili_ad = st.selectbox(
                    "Kayıtlı Personel Seç (İsteğe Bağlı)",
                    options=secenek_adlar,
                    key=f"pg_sec_personel_{rev}",
                )
                if secili_ad != "— Manuel Giriş —":
                    secili_personel = next(
                        (p for p in aktif_personeller if baslik_harfleri_buyut(p["ad_soyad"]) == secili_ad),
                        None,
                    )
                    if secili_personel and not st.session_state.get(f"pg_ad_{rev}"):
                        st.session_state[f"pg_ad_{rev}"] = baslik_harfleri_buyut(secili_personel["ad_soyad"])
                        if secili_personel.get("gorev") and not st.session_state.get(f"pg_gorev_{rev}"):
                            st.session_state[f"pg_gorev_{rev}"] = baslik_harfleri_buyut(secili_personel["gorev"])
                        if secili_personel["maas_num"] > 0 and not st.session_state.get(f"pg_tutar_{rev}"):
                            st.session_state[f"pg_tutar_{rev}"] = _fmt_num(secili_personel["maas_num"])
                    if secili_personel:
                        st.caption(
                            f"İşe Giriş: {secili_personel['ise_giris_dt'].strftime('%d.%m.%Y')} · "
                            f"Tanımlı Aylık Maaş: {_fmt_tl(secili_personel['maas_num'])}"
                        )

            f1, f2 = st.columns([1.3, 1.0], gap="small", vertical_alignment="top")
            with f1:
                personel_adi = st.text_input(
                    "Personel Adı Soyadı *",
                    key=f"pg_ad_{rev}",
                    placeholder="",
                    on_change=_metin_alani_duzenle, args=(f"pg_ad_{rev}",),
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
                tutar_key = f"pg_tutar_{rev}"
                tutar_str = st.text_input(
                    "Tutar (₺) *",
                    key=tutar_key,
                    placeholder="0,00",
                    on_change=_para_alani_temizle,
                    args=(tutar_key,),
                )

            f6, f7 = st.columns([1.0, 1.4], gap="small")
            with f6:
                gorev = st.text_input("Görev / Unvan", key=f"pg_gorev_{rev}", placeholder="", on_change=_metin_alani_duzenle, args=(f"pg_gorev_{rev}",))
            with f7:
                aciklama = st.text_input("Açıklama", key=f"pg_acik_{rev}", placeholder="", on_change=_metin_alani_duzenle, args=(f"pg_acik_{rev}",))

            if oneriler:
                st.caption("Kayıtlı Personeller: " + ", ".join(baslik_harfleri_buyut(x) for x in oneriler[:8]))

            b1, b2 = st.columns([2, 1], gap="small")
            with b1:
                etiket_btn = "Güncelle" if duzenle_id else "Gider Kaydet"
                if st.button(etiket_btn, type="primary", use_container_width=True, key=f"pg_kaydet_{rev}"):
                    _para_alani_temizle(tutar_key)
                    ok, msg = personel_gider_kaydet(
                        {
                            "personel_id": secili_personel["id"] if secili_personel else None,
                            "tarih": tarih_val,
                            "personel_adi": personel_adi,
                            "gorev": gorev,
                            "gider_turu": gider_turu,
                            "odeme_yontemi": odeme_yontemi,
                            "tutar": st.session_state.get(tutar_key, tutar_str),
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

                filtre_q = _tr_lower(arama_metni.strip())
                if filtre_q:
                    gosterilen = [
                        k for k in kayitlar
                        if filtre_q in _tr_lower(k.get("personel_adi") or "")
                        or filtre_q in _tr_lower(k.get("gider_turu") or "")
                        or filtre_q in _tr_lower(k.get("odeme_yontemi") or "")
                        or filtre_q in _tr_lower(k.get("gorev") or "")
                        or filtre_q in _tr_lower(k.get("aciklama") or "")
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
                            "Personel": baslik_harfleri_buyut(k.get("personel_adi") or "-"),
                            "Tarih": k["tarih_dt"].strftime("%d.%m.%Y"),
                            "Tür": str(k.get("gider_turu") or "-"),
                            "Ödeme": str(k.get("odeme_yontemi") or "-"),
                            "Görev": baslik_harfleri_buyut(k.get("gorev") or "-"),
                            "Tutar": _fmt_num(k["tutar_num"]),
                            "Açıklama": baslik_harfleri_buyut(k.get("aciklama") or "-"),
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
                            ad = baslik_harfleri_buyut(k.get("personel_adi") or "-")
                            tur = str(k.get("gider_turu") or "Maaş")
                            odeme = str(k.get("odeme_yontemi") or "Nakit")
                            gorev = baslik_harfleri_buyut(k.get("gorev") or "")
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
                                        st.session_state[f"pg_acik_{yeni_rev}"] = baslik_harfleri_buyut(k.get("aciklama") or "")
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

    personel_canli_format_aktif_et()


def main():
    st.set_page_config(page_title="Personel Giderleri", layout="centered")
    personel_gider_bileseni()


if __name__ == "__main__":
    main()