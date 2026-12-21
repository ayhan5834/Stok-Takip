import os
import re
import json
import sqlite3
from datetime import date, datetime, timedelta
import streamlit as st
import streamlit.components.v1 as components

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

try:
    from psycopg_pool import ConnectionPool
except ImportError:
    ConnectionPool = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "stok_takip.db")
BIRIM_SECENEKLERI = ["Adet", "m²", "m³", "mtül", "Kg", "Litre", "Paket", "Kutu", "Metre"]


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
    return " ".join(tr_capitalize_word(parca) for parca in temiz.split(" "))


def get_database_url() -> str:
    url = ""
    try:
        url = st.secrets.get("DATABASE_URL", "")
    except Exception:
        url = ""
    if not url:
        url = os.environ.get("DATABASE_URL", "")
    return str(url or "").strip()


def is_postgres() -> bool:
    url = get_database_url()
    return bool(url and (url.startswith("postgres://") or url.startswith("postgresql://")))


def q_sql(sql: str) -> str:
    if is_postgres():
        return sql.replace("?", "%s")
    return sql


@st.cache_resource
def get_pg_pool():
    url = get_database_url()
    if ConnectionPool is not None and url:
        return ConnectionPool(
            url,
            min_size=1,
            max_size=5,
            kwargs={"row_factory": dict_row, "prepare_threshold": None},
        )
    return None


class _DbConnWrapper:
    def __init__(self, conn, pool=None):
        self._conn = conn
        self._pool = pool

    def cursor(self):
        return self._conn.cursor()

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        if self._pool is not None:
            self._pool.putconn(self._conn)
        else:
            self._conn.close()


def get_connection():
    if is_postgres():
        if psycopg is None:
            raise RuntimeError("psycopg paketi yüklü değil. requirements.txt içine psycopg[binary] ekleyin.")
        pool = get_pg_pool()
        if pool is not None:
            return _DbConnWrapper(pool.getconn(), pool=pool)
        return psycopg.connect(get_database_url(), row_factory=dict_row, prepare_threshold=None)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_columns(cur, table_name, expected_cols):
    if is_postgres():
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            """,
            (table_name,),
        )
        existing = {row["column_name"] for row in cur.fetchall()}
    else:
        cur.execute(f"PRAGMA table_info({table_name})")
        existing = {row[1] for row in cur.fetchall()}

    for col_name, col_def in expected_cols.items():
        if col_name not in existing:
            cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


@st.cache_resource
def init_db():
    conn = get_connection()
    cur = conn.cursor()

    if is_postgres():
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS cariler (
                id SERIAL PRIMARY KEY,
                cari_kodu TEXT UNIQUE,
                unvan TEXT NOT NULL,
                grup TEXT DEFAULT 'Müşteri',
                vergi_dairesi TEXT,
                vergi_no TEXT,
                telefon TEXT,
                il TEXT,
                ilce TEXT,
                adres TEXT,
                bakiye DOUBLE PRECISION DEFAULT 0.0
            )
            """
        )
        ensure_columns(
            cur,
            "cariler",
            {
                "cari_kodu": "TEXT",
                "grup": "TEXT DEFAULT 'Müşteri'",
                "vergi_dairesi": "TEXT",
                "vergi_no": "TEXT",
                "telefon": "TEXT",
                "il": "TEXT",
                "ilce": "TEXT",
                "adres": "TEXT",
                "bakiye": "DOUBLE PRECISION DEFAULT 0.0",
            },
        )

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS stok_kartlari (
                id SERIAL PRIMARY KEY,
                stok_kodu TEXT UNIQUE,
                stok_adi TEXT NOT NULL,
                birim TEXT DEFAULT 'm²',
                stok_turu TEXT DEFAULT 'Plaka',
                miktar DOUBLE PRECISION DEFAULT 0.0,
                alis_fiyati DOUBLE PRECISION DEFAULT 0.0,
                satis_fiyati DOUBLE PRECISION DEFAULT 0.0
            )
            """
        )
        ensure_columns(
            cur,
            "stok_kartlari",
            {
                "stok_kodu": "TEXT",
                "birim": "TEXT DEFAULT 'm²'",
                "stok_turu": "TEXT DEFAULT 'Plaka'",
                "miktar": "DOUBLE PRECISION DEFAULT 0.0",
                "alis_fiyati": "DOUBLE PRECISION DEFAULT 0.0",
                "satis_fiyati": "DOUBLE PRECISION DEFAULT 0.0",
            },
        )

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS stok_cikis_belgeleri (
                id SERIAL PRIMARY KEY,
                belge_no TEXT UNIQUE NOT NULL,
                belge_turu TEXT DEFAULT 'Satış Faturası',
                islem_tarihi TEXT NOT NULL,
                vade_tarihi TEXT,
                cari_id INTEGER,
                cari_unvan TEXT,
                ara_toplam DOUBLE PRECISION DEFAULT 0.0,
                kdv_orani DOUBLE PRECISION DEFAULT 0.0,
                kdv_tutari DOUBLE PRECISION DEFAULT 0.0,
                genel_toplam DOUBLE PRECISION DEFAULT 0.0,
                durum TEXT DEFAULT 'STOK DÜŞÜLDÜ',
                olusturma_zamani TEXT
            )
            """
        )
        ensure_columns(
            cur,
            "stok_cikis_belgeleri",
            {
                "belge_turu": "TEXT DEFAULT 'Satış Faturası'",
                "vade_tarihi": "TEXT",
                "cari_id": "INTEGER",
                "cari_unvan": "TEXT",
                "ara_toplam": "DOUBLE PRECISION DEFAULT 0.0",
                "kdv_orani": "DOUBLE PRECISION DEFAULT 0.0",
                "kdv_tutari": "DOUBLE PRECISION DEFAULT 0.0",
                "genel_toplam": "DOUBLE PRECISION DEFAULT 0.0",
                "durum": "TEXT DEFAULT 'STOK DÜŞÜLDÜ'",
                "olusturma_zamani": "TEXT",
            },
        )

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS stok_cikis_kalemleri (
                id SERIAL PRIMARY KEY,
                belge_id INTEGER NOT NULL,
                stok_id INTEGER,
                stok_kodu TEXT,
                stok_adi TEXT NOT NULL,
                birim TEXT DEFAULT 'm²',
                miktar DOUBLE PRECISION NOT NULL,
                birim_fiyat DOUBLE PRECISION NOT NULL,
                tutar DOUBLE PRECISION NOT NULL
            )
            """
        )
        ensure_columns(
            cur,
            "stok_cikis_kalemleri",
            {
                "stok_id": "INTEGER",
                "stok_kodu": "TEXT",
                "birim": "TEXT DEFAULT 'm²'",
                "miktar": "DOUBLE PRECISION DEFAULT 0.0",
                "birim_fiyat": "DOUBLE PRECISION DEFAULT 0.0",
                "tutar": "DOUBLE PRECISION DEFAULT 0.0",
            },
        )
    else:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS cariler (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cari_kodu TEXT UNIQUE,
                unvan TEXT NOT NULL,
                grup TEXT DEFAULT 'Müşteri',
                vergi_dairesi TEXT,
                vergi_no TEXT,
                telefon TEXT,
                il TEXT,
                ilce TEXT,
                adres TEXT,
                bakiye REAL DEFAULT 0.0
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS stok_kartlari (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                stok_kodu TEXT UNIQUE,
                stok_adi TEXT NOT NULL,
                birim TEXT DEFAULT 'm²',
                stok_turu TEXT DEFAULT 'Plaka',
                miktar REAL DEFAULT 0.0,
                alis_fiyati REAL DEFAULT 0.0,
                satis_fiyati REAL DEFAULT 0.0
            )
            """
        )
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
                ara_toplam REAL DEFAULT 0.0,
                kdv_orani REAL DEFAULT 0.0,
                kdv_tutari REAL DEFAULT 0.0,
                genel_toplam REAL DEFAULT 0.0,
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
    conn.close()
    return True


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
            const doc = window.parent.document;
            const olcuEtiketleri = ["En (cm)", "Boy (cm)", "Adet"];

            function olcuKutusuMu(input) {
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                if (!lbl) return false;
                return olcuEtiketleri.some(h => lbl.textContent.includes(h));
            }

            function kdvKutusuMu(input) {
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                if (!lbl) return false;
                return lbl.textContent.includes("KDV");
            }

            function nativeInputSet(input, value) {
                const proto = window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) {
                    setter.call(input, value);
                } else {
                    input.value = value;
                }
                if (input._valueTracker) {
                    input._valueTracker.setValue("");
                }
                input.dispatchEvent(new Event("input", { bubbles: true }));
            }

            function degeriFormatla(rawVal, blurTamamla = false, sadeceIkiRakam = false) {
                if (sadeceIkiRakam) {
                    return String(rawVal || "").replace(/\D/g, "").slice(0, 2);
                }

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
                        const tamNet = formatliTam || "0";
                        const kurusNet = kurusRakam.padEnd(2, "0");
                        return tamNet + "," + kurusNet;
                    }
                    return (safRakam || kurusRakam) ? (formatliTam + "," + kurusRakam) : "";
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

            function formatlaKutuyu(input, blurTamamla = false, sadeceIkiRakam = false) {
                if (!input) return;
                const eskiDeger = input.value;
                const yeniDeger = degeriFormatla(eskiDeger, blurTamamla, sadeceIkiRakam);

                if (eskiDeger !== yeniDeger) {
                    const eskiUzunluk = eskiDeger.length;
                    const imlec = typeof input.selectionStart === "number" ? input.selectionStart : yeniDeger.length;
                    nativeInputSet(input, yeniDeger);
                    try {
                        if (typeof input.setSelectionRange === "function") {
                            const yeniPos = Math.max(0, Math.min(imlec + (yeniDeger.length - eskiUzunluk), yeniDeger.length));
                            input.setSelectionRange(yeniPos, yeniPos);
                        }
                    } catch (_) {}
                }
            }

            function formatlaOlay(e) {
                if (!e || e.isTrusted === false) return;
                const inp = e.target;
                const kdvMi = kdvKutusuMu(inp);
                const olcu = olcuKutusuMu(inp);
                const blurTamamla = !kdvMi && olcu && (e.type === "change" || e.type === "blur");
                formatlaKutuyu(inp, blurTamamla, kdvMi);
            }

            function bagla() {
                const kutular = doc.querySelectorAll('div[data-testid="stTextInput"] input[placeholder="0,00"]');
                kutular.forEach(input => {
                    const kdvMi = kdvKutusuMu(input);
                    input.setAttribute("inputmode", kdvMi ? "numeric" : "decimal");
                    input.style.textOverflow = "clip";
                    if (kdvMi) {
                        input.setAttribute("maxlength", "2");
                    } else {
                        input.removeAttribute("maxlength");
                    }
                    if (!input.dataset.formatBagli) {
                        input.dataset.formatBagli = "true";
                        input.addEventListener("input", formatlaOlay);
                        input.addEventListener("change", formatlaOlay);
                        input.addEventListener("blur", formatlaOlay);
                    }
                    if (input.value && doc.activeElement !== input) {
                        formatlaKutuyu(input, !kdvMi && olcuKutusuMu(input), kdvMi);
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


def tiklaninca_buyuyen_kutulari_aktif_et():
    components.html(
        r"""
        <script>
        (function() {
            const doc = window.parent.document;
            const hedefler = ["En (cm)", "Boy (cm)", "Adet", "Miktar", "SatÄ±Å FiyatÄ±(âº)", "SatÄ±Å FiyatÄ±", "KDV"];

            if (!doc.getElementById("genis-kutu-stil")) {
                const style = doc.createElement("style");
                style.id = "genis-kutu-stil";
                style.textContent = `
                    .genis-kutu-aktif {
                        position: fixed !important;
                        left: 50% !important;
                        top: 32% !important;
                        transform: translate(-50%, -50%) !important;
                        width: min(92vw, 560px) !important;
                        z-index: 99999 !important;
                        background: #ffffff !important;
                        padding: 18px 20px !important;
                        border-radius: 16px !important;
                        border: 2px solid #164e63 !important;
                        box-shadow: 0 20px 50px rgba(15, 23, 42, 0.35) !important;
                    }
                    .genis-kutu-aktif label {
                        font-size: 16px !important;
                        font-weight: 700 !important;
                        color: #164e63 !important;
                        margin-bottom: 8px !important;
                    }
                    .genis-kutu-aktif input {
                        height: 58px !important;
                        font-size: 24px !important;
                        font-weight: 700 !important;
                        padding: 10px 14px !important;
                    }
                `;
                doc.head.appendChild(style);
            }

            function tumGenisKutulariKapat(haricWrap = null) {
                doc.querySelectorAll(".genis-kutu-aktif").forEach(el => {
                    if (el !== haricWrap) {
                        el.classList.remove("genis-kutu-aktif");
                        const icInp = el.querySelector("input");
                        if (icInp) {
                            icInp.dataset.ilkYazimBekliyor = "false";
                            icInp.dataset.kutuAcilisZamani = "0";
                        }
                    }
                });
            }

            function kutuyuKapatVeOdaktanCik(wrap, inp) {
                if (wrap) wrap.classList.remove("genis-kutu-aktif");
                if (inp) {
                    inp.dataset.ilkYazimBekliyor = "false";
                    inp.dataset.kutuAcilisZamani = "0";
                    try {
                        inp.dispatchEvent(new Event("change", { bubbles: true }));
                    } catch (_) {}
                    if (doc.activeElement === inp) {
                        try { inp.blur(); } catch (_) {}
                    }
                }
            }

            function reactDegerTemizle(inp) {
                const proto = window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) {
                    setter.call(inp, "");
                } else {
                    inp.value = "";
                }
                if (inp._valueTracker) {
                    inp._valueTracker.setValue("");
                }
                inp.dispatchEvent(new Event("input", { bubbles: true }));
            }

            function imleciBasaAl(inp) {
                setTimeout(() => {
                    try {
                        if (doc.activeElement === inp && typeof inp.setSelectionRange === "function") {
                            inp.setSelectionRange(0, 0);
                        }
                    } catch (_) {}
                }, 0);
            }

            function doluDegerVarMi(inp) {
                const v = String(inp.value || "").trim();
                return v !== "" && v !== "0" && v !== "0,00";
            }

            function baglaGenisKutular() {
                doc.querySelectorAll('div[data-testid="stTextInput"]').forEach(wrap => {
                    const lbl = wrap.querySelector("label");
                    const inp = wrap.querySelector('input[placeholder="0,00"]');
                    if (!lbl || !inp) return;
                    const eslesiyor = hedefler.some(h => lbl.textContent.includes(h));
                    if (!eslesiyor) return;

                    inp.setAttribute("autocomplete", "off");
                    inp.setAttribute("enterkeyhint", "done");

                    if (inp.dataset.genisKutuBagli) return;
                    inp.dataset.genisKutuBagli = "true";

                    inp.addEventListener("focus", function() {
                        tumGenisKutulariKapat(wrap);
                        wrap.classList.add("genis-kutu-aktif");
                        inp.dataset.kutuAcilisZamani = String(Date.now());
                        if (doluDegerVarMi(inp)) {
                            inp.dataset.ilkYazimBekliyor = "true";
                            imleciBasaAl(inp);
                        } else {
                            inp.dataset.ilkYazimBekliyor = "false";
                        }
                    });

                    inp.addEventListener("click", function() {
                        if (!wrap.classList.contains("genis-kutu-aktif")) {
                            tumGenisKutulariKapat(wrap);
                            wrap.classList.add("genis-kutu-aktif");
                        }
                        if (inp.dataset.ilkYazimBekliyor === "true" && doluDegerVarMi(inp)) {
                            imleciBasaAl(inp);
                        }
                    });

                    inp.addEventListener("keydown", function(e) {
                        if (e.key === "Enter" || e.key === "Escape" || e.keyCode === 13) {
                            kutuyuKapatVeOdaktanCik(wrap, inp);
                            return;
                        }
                        if (inp.dataset.ilkYazimBekliyor === "true" && /^[0-9]$/.test(e.key)) {
                            inp.dataset.ilkYazimBekliyor = "false";
                            if (doluDegerVarMi(inp)) {
                                reactDegerTemizle(inp);
                            }
                        } else if (![",", ".", "Shift", "Control", "Alt", "Meta", "ArrowLeft", "ArrowRight", "Tab"].includes(e.key)) {
                            inp.dataset.ilkYazimBekliyor = "false";
                        }
                    });

                    inp.addEventListener("beforeinput", function(e) {
                        if (inp.dataset.ilkYazimBekliyor === "true" && e.data && /^[0-9]+$/.test(e.data)) {
                            inp.dataset.ilkYazimBekliyor = "false";
                            if (doluDegerVarMi(inp)) {
                                reactDegerTemizle(inp);
                            }
                        }
                    });

                    inp.addEventListener("blur", function() {
                        const acilisZamani = Number(inp.dataset.kutuAcilisZamani || "0");
                        if (Date.now() - acilisZamani < 350) {
                            return;
                        }
                        setTimeout(() => {
                            if (doc.activeElement !== inp && !wrap.contains(doc.activeElement)) {
                                wrap.classList.remove("genis-kutu-aktif");
                                inp.dataset.ilkYazimBekliyor = "false";
                            }
                        }, 180);
                    });
                });
            }

            if (!doc.body.dataset.genisKutuGlobalBagli) {
                doc.body.dataset.genisKutuGlobalBagli = "true";

                doc.addEventListener("pointerdown", function(e) {
                    const aktifWrap = doc.querySelector(".genis-kutu-aktif");
                    if (!aktifWrap) return;
                    if (aktifWrap.contains(e.target)) return;
                    if (e.target && e.target.closest && e.target.closest("iframe")) return;
                    tumGenisKutulariKapat(null);
                }, true);
            }

            baglaGenisKutular();
            const obs = new MutationObserver(baglaGenisKutular);
            obs.observe(doc.body, { childList: true, subtree: true });
        })();
        </script>
        """,
        height=0,
        width=0,
    )
def acilir_oneri_listesini_aktif_et(cari_onerileri, stok_onerileri):
    cari_list_js = json.dumps(
        cari_onerileri if isinstance(cari_onerileri, list) else [],
        ensure_ascii=False,
    )
    stok_list_js = json.dumps(
        stok_onerileri if isinstance(stok_onerileri, list) else [],
        ensure_ascii=False,
    )

    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const cariList = {cari_list_js};
            const stokList = {stok_list_js};

            if (!doc.getElementById("acilir-oneri-stil")) {{
                const style = doc.createElement("style");
                style.id = "acilir-oneri-stil";
                style.textContent = `
                    .acilir-oneri-menu {{
                        position: fixed !important;
                        z-index: 99998 !important;
                        background: #2c3e50 !important;
                        border: 1px solid #4a587f !important;
                        border-radius: 10px !important;
                        box-shadow: 0 12px 28px rgba(15, 23, 42, 0.35) !important;
                        max-height: 240px !important;
                        overflow-y: auto !important;
                        padding: 4px 0 !important;
                    }}
                    .acilir-oneri-oge {{
                        padding: 8px 12px !important;
                        cursor: pointer !important;
                        color: #f8fafc !important;
                        border-bottom: 1px solid rgba(255, 255, 255, 0.08) !important;
                        font-size: 12.5px !important;
                        line-height: 1.35 !important;
                    }}
                    .acilir-oneri-oge:last-child {{
                        border-bottom: none !important;
                    }}
                    .acilir-oneri-oge:hover {{
                        background: #164e63 !important;
                    }}
                    .acilir-oneri-baslik {{
                        font-weight: 700 !important;
                        color: #ffffff !important;
                        display: block !important;
                    }}
                    .acilir-oneri-alt {{
                        font-size: 11px !important;
                        color: #cbd5e1 !important;
                        display: block !important;
                        margin-top: 2px !important;
                    }}
                `;
                doc.head.appendChild(style);
            }}

            function trKucuk(str) {{
                return String(str || "").replace(/Ä°/g, "i").replace(/I/g, "Ä±").toLowerCase();
            }}

            function menuKapat() {{
                const eski = doc.getElementById("aktif-acilir-oneri-menu");
                if (eski) eski.remove();
            }}

            function trBaslik(str) {{
                return String(str || "")
                    .split(/(\s+)/)
                    .map(parca => {{
                        if (/^\s+$/.test(parca) || !parca) return parca;
                        const low = parca
                            .replace(/Ä°/g, "i")
                            .replace(/I/g, "Ä±")
                            .toLocaleLowerCase("tr-TR");
                        const ilk = low.charAt(0);
                        const ilkBuyuk = ilk === "i" ? "Ä°" : (ilk === "Ä±" ? "I" : ilk.toLocaleUpperCase("tr-TR"));
                        return ilkBuyuk + low.slice(1);
                    }})
                    .join("");
            }}

            function nativeDegerAta(input, deger) {{
                const proto = window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) {{
                    setter.call(input, deger);
                }} else {{
                    input.value = deger;
                }}
                if (input._valueTracker) {{
                    input._valueTracker.setValue("");
                }}
                input.dispatchEvent(new Event("input", {{ bubbles: true }}));
                input.dispatchEvent(new Event("change", {{ bubbles: true }}));
            }}

            function birimSeciminiGuncelle(birimAdi) {{
                if (!birimAdi) return;
                doc.querySelectorAll('div[data-baseweb="select"]').forEach(sel => {{
                    const wrap = sel.closest('div[data-testid="stSelectbox"]');
                    const lbl = wrap ? wrap.querySelector("label") : null;
                    if (!lbl || !lbl.textContent.includes("Birim")) return;
                    const gosterge = sel.querySelector("span");
                    if (gosterge && gosterge.textContent.trim() !== birimAdi) {{
                        sel.dispatchEvent(new MouseEvent("mousedown", {{ bubbles: true }}));
                        setTimeout(() => {{
                            doc.querySelectorAll('li[role="option"]').forEach(opt => {{
                                if (opt.textContent.trim() === birimAdi) {{
                                    opt.click();
                                }}
                            }});
                        }}, 60);
                    }}
                }});
            }}

            function eslesenleriBul(tur, sorgu) {{
                const q = trKucuk(sorgu).trim();
                const kaynak = tur === "cari" ? cariList : stokList;
                if (!q) return [];
                if (tur === "arama") {{
                    const cariEsles = cariList
                        .filter(item =>
                            trKucuk(item.unvan).includes(q) ||
                            trKucuk(item.kod).includes(q) ||
                            trKucuk(item.alt).includes(q)
                        )
                        .map(item => ({{
                            secimMetni: item.unvan,
                            baslik: item.unvan,
                            alt: item.alt || item.kod || "Cari Kart",
                            birim: null
                        }}));
                    const stokEsles = stokList
                        .filter(item =>
                            trKucuk(item.ad).includes(q) ||
                            trKucuk(item.kod).includes(q) ||
                            trKucuk(item.birim).includes(q)
                        )
                        .map(item => ({{
                            secimMetni: item.ad,
                            baslik: item.ad,
                            alt: item.kod ? (item.kod + " â¢ " + item.birim) : item.birim,
                            birim: null
                        }}));
                    return cariEsles.concat(stokEsles).slice(0, 8);
                }}
                if (tur === "cari") {{
                    return kaynak.filter(item =>
                        trKucuk(item.unvan).includes(q) ||
                        trKucuk(item.kod).includes(q) ||
                        trKucuk(item.alt).includes(q)
                    ).slice(0, 8);
                }}
                return kaynak.filter(item =>
                    trKucuk(item.ad).includes(q) ||
                    trKucuk(item.kod).includes(q) ||
                    trKucuk(item.birim).includes(q)
                ).slice(0, 8);
            }}

            function menuyuGoster(input, tur) {{
                menuKapat();
                const kayitlar = eslesenleriBul(tur, input.value);
                if (!kayitlar.length) return;

                const rect = input.getBoundingClientRect();
                if (!rect.width) return;

                const menu = doc.createElement("div");
                menu.id = "aktif-acilir-oneri-menu";
                menu.className = "acilir-oneri-menu";
                menu.style.left = Math.max(8, rect.left) + "px";
                menu.style.top = (rect.bottom + 4) + "px";
                menu.style.width = Math.max(rect.width, 240) + "px";

                kayitlar.forEach(item => {{
                    const satir = doc.createElement("div");
                    satir.className = "acilir-oneri-oge";

                    const baslik = doc.createElement("span");
                    baslik.className = "acilir-oneri-baslik";
                    baslik.textContent = tur === "arama" ? item.baslik : (tur === "cari" ? item.unvan : item.ad);

                    const alt = doc.createElement("span");
                    alt.className = "acilir-oneri-alt";
                    alt.textContent = tur === "arama"
                        ? item.alt
                        : (tur === "cari"
                            ? (item.alt || item.kod || "Cari Kart")
                            : (item.kod ? (item.kod + " â¢ " + item.birim) : item.birim));

                    satir.appendChild(baslik);
                    satir.appendChild(alt);

                    satir.addEventListener("pointerdown", function(e) {{
                        e.preventDefault();
                        e.stopPropagation();
                        if (tur === "arama") {{
                            nativeDegerAta(input, item.secimMetni);
                        }} else if (tur === "cari") {{
                            nativeDegerAta(input, item.unvan);
                        }} else {{
                            nativeDegerAta(input, item.ad);
                            birimSeciminiGuncelle(item.birim);
                        }}
                        menuKapat();
                    }});

                    menu.appendChild(satir);
                }});

                doc.body.appendChild(menu);
            }}

            function kutuTurunuBul(input) {{
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                if (lbl) {{
                    if (lbl.textContent.includes("MÃ¼Återi / Cari")) return "cari";
                    if (lbl.textContent.includes("ÃrÃ¼n AdÄ±")) return "stok";
                }}
                const keyWrap = input.closest('[class*="st-key-cikis_arama_"]');
                const ph = input.getAttribute("placeholder") || "";
                if (keyWrap || ph.includes("Ara")) return "arama";
                return null;
            }}

            function bagla() {{
                doc.querySelectorAll('div[data-testid="stTextInput"] input').forEach(inp => {{
                    const tur = kutuTurunuBul(inp);
                    if (!tur || inp.dataset.acilirOneriBagli === "true") return;
                    inp.dataset.acilirOneriBagli = "true";

                    inp.addEventListener("input", () => {{
                        const bas = inp.selectionStart ?? inp.value.length;
                        const son = inp.selectionEnd ?? inp.value.length;
                        const yeni = trBaslik(inp.value);
                        if (yeni !== inp.value) {{
                            const proto = window.HTMLInputElement.prototype;
                            const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                            if (setter) setter.call(inp, yeni);
                            else inp.value = yeni;
                            if (inp._valueTracker) inp._valueTracker.setValue("");
                            inp.dispatchEvent(new Event("input", {{ bubbles: true }}));
                            try {{ inp.setSelectionRange(bas, son); }} catch (_) {{}}
                        }}
                        menuyuGoster(inp, tur);
                    }});
                    inp.addEventListener("focus", () => {{ menuyuGoster(inp, tur); }});
                    inp.addEventListener("click", () => {{ menuyuGoster(inp, tur); }});
                }});
            }}

            if (!doc.body.dataset.acilirOneriGlobalBagli) {{
                doc.body.dataset.acilirOneriGlobalBagli = "true";
                doc.addEventListener("pointerdown", function(e) {{
                    const menu = doc.getElementById("aktif-acilir-oneri-menu");
                    if (!menu) return;
                    if (menu.contains(e.target)) return;
                    if (e.target && e.target.tagName === "INPUT") return;
                    menuKapat();
                }}, true);
                window.parent.addEventListener("scroll", menuKapat, true);
            }}

            bagla();
            const obs = new MutationObserver(bagla);
            obs.observe(doc.body, {{ childList: true, subtree: true }});
        }})();
        </script>
        """,
        height=0,
        width=0,
    )
@st.cache_data(ttl=300)
def sonraki_cikis_belge_no(faturasiz=False):
    prefix = "FIS" if faturasiz else "STS"
    yil = date.today().year
    like_pattern = f"{prefix}-{yil}-%"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        q_sql("SELECT belge_no FROM stok_cikis_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1"),
        (like_pattern,),
    )
    row = cur.fetchone()
    conn.close()
    sira = 1
    if row and row["belge_no"]:
        parts = str(row["belge_no"]).split("-")
        if len(parts) == 3 and parts[2].isdigit():
            sira = int(parts[2]) + 1
    return f"{prefix}-{yil}-{sira:04d}"


@st.cache_data(ttl=300)
def get_cariler():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, COALESCE(cari_kodu, '') AS cari_kodu, unvan,
               COALESCE(grup, 'Müşteri') AS grup, COALESCE(bakiye, 0.0) AS bakiye
        FROM cariler
        ORDER BY CASE WHEN COALESCE(grup, '') LIKE '%Müşter%' THEN 0 ELSE 1 END, unvan ASC
        """
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


@st.cache_data(ttl=300)
def get_stoklar():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, COALESCE(stok_kodu, '') AS stok_kodu, stok_adi,
               COALESCE(birim, 'm²') AS birim, COALESCE(miktar, 0.0) AS miktar,
               COALESCE(satis_fiyati, 0.0) AS satis_fiyati
        FROM stok_kartlari
        ORDER BY stok_adi ASC
        """
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


@st.cache_data(ttl=300)
def get_ozet_ve_gecmis():
    bugun_str = date.today().strftime("%Y-%m-%d")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        q_sql("SELECT COALESCE(SUM(genel_toplam), 0.0) AS bugun_top FROM stok_cikis_belgeleri WHERE islem_tarihi = ?"),
        (bugun_str,),
    )
    row_bugun = cur.fetchone()
    bugun_cikis = float((row_bugun["bugun_top"] if isinstance(row_bugun, dict) else row_bugun[0]) or 0.0)

    cur.execute("SELECT COUNT(*) AS adet, COALESCE(SUM(genel_toplam), 0.0) AS genel_top FROM stok_cikis_belgeleri")
    row_all = cur.fetchone()
    if isinstance(row_all, dict):
        belge_adedi = int(row_all["adet"] or 0)
        genel_toplam = float(row_all["genel_top"] or 0.0)
    else:
        belge_adedi = int(row_all[0] or 0)
        genel_toplam = float(row_all[1] or 0.0)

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
        cur.execute(
            """
            SELECT belge_id, stok_adi, miktar, birim, birim_fiyat, tutar
            FROM stok_cikis_kalemleri
            ORDER BY id ASC
            """
        )
        for k_row in cur.fetchall():
            b_id = int(k_row["belge_id"])
            kalem_map.setdefault(b_id, []).append(dict(k_row))

    for b in belgeler:
        b["kalemler"] = kalem_map.get(int(b["id"]), [])

    conn.close()
    return bugun_cikis, belge_adedi, genel_toplam, belgeler


@st.cache_data(ttl=300)
def get_cikis_belge_detay(belge_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(q_sql("SELECT * FROM stok_cikis_belgeleri WHERE id = ?"), (belge_id,))
    belge_row = cur.fetchone()
    if not belge_row:
        conn.close()
        return None, []
    cur.execute(
        q_sql(
            """
            SELECT stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
            FROM stok_cikis_kalemleri
            WHERE belge_id = ?
            ORDER BY id ASC
            """
        ),
        (belge_id,),
    )
    kalemler = [dict(r) for r in cur.fetchall()]
    conn.close()
    return dict(belge_row), kalemler


def _cikis_etkilerini_geri_al(cur, belge_id):
    cur.execute(q_sql("SELECT cari_id, genel_toplam FROM stok_cikis_belgeleri WHERE id = ?"), (belge_id,))
    eski_belge = cur.fetchone()
    if not eski_belge:
        return
    cur.execute(q_sql("SELECT stok_id, miktar FROM stok_cikis_kalemleri WHERE belge_id = ?"), (belge_id,))
    eski_kalemler = cur.fetchall()
    for k in eski_kalemler:
        if k["stok_id"]:
            cur.execute(
                q_sql(
                    """
                    UPDATE stok_kartlari
                    SET miktar = COALESCE(miktar, 0.0) + ?
                    WHERE id = ?
                    """
                ),
                (float(k["miktar"] or 0.0), k["stok_id"]),
            )
    if eski_belge["cari_id"]:
        cur.execute(
            q_sql("UPDATE cariler SET bakiye = COALESCE(bakiye, 0.0) - ? WHERE id = ?"),
            (float(eski_belge["genel_toplam"] or 0.0), eski_belge["cari_id"]),
        )
def _belge_detay_icerigi_ciz(belge):
    cari_ad = baslik_harfleri_buyut(belge.get("cari_unvan") or "Perakende Müşteri")
    belge_tur = belge.get("belge_turu") or "Satış Faturası"
    kdv_orani_b = float(belge.get("kdv_orani") or 0.0)
    ara_top_b = float(belge.get("ara_toplam") or 0.0)
    kdv_tut_b = float(belge.get("kdv_tutari") or 0.0)
    genel_top_b = float(belge.get("genel_toplam") or 0.0)

    kalem_satirlari_html = "".join(
        f"""<tr>
<td style="padding:8px 10px; border-bottom:1px solid #f1f5f9; font-weight:600; color:#0f172a;">{baslik_harfleri_buyut(k['stok_adi'])}</td>
<td style="padding:8px 10px; border-bottom:1px solid #f1f5f9; text-align:right; color:#334155; white-space:nowrap;">{format_tr(k['miktar'])} {k['birim']} × ₺ {format_tr(k['birim_fiyat'])}</td>
<td style="padding:8px 10px; border-bottom:1px solid #f1f5f9; text-align:right; font-weight:700; color:#0f172a; white-space:nowrap;">₺ {format_tr(k['tutar'])}</td>
</tr>"""
        for k in (belge.get("kalemler") or [])
    ) or """<tr>
<td colspan="3" style="padding:10px; text-align:center; color:#64748b;">Kalem kaydı bulunmuyor</td>
</tr>"""

    st.markdown(
        f"""<div style="display:flex; justify-content:space-between; border-bottom:1px dashed #cbd5e1; padding-bottom:8px; margin-bottom:10px; gap:8px; flex-wrap:wrap; font-size:13px;">
<div>
<div style="font-weight:700; color:#0f172a; font-size:14px;">{belge_tur.upper()}</div>
<div>Belge No: <strong>{belge['belge_no']}</strong></div>
<div>Cari: <strong>{cari_ad}</strong></div>
</div>

<div style="text-align:right;">
<div>İşlem: <strong>{_tarih_tr(belge.get('islem_tarihi'))}</strong></div>
<div>Vade: <strong>{_tarih_tr(belge.get('vade_tarihi'))}</strong></div>
<div style="color:#0f766e; font-weight:700;">{belge.get('durum') or 'STOK DÜŞÜLDÜ'}</div>
</div>
</div>
<div style="overflow-x:auto; background:#ffffff; border:1px solid #e2e8f0; border-radius:8px;">
<table style="width:100%; border-collapse:collapse; font-size:13px;">
<thead>
<tr style="background:#164e63; color:#ffffff;">
<th style="padding:8px 10px; text-align:left;">Ürün / Kalem</th>
<th style="padding:8px 10px; text-align:right;">Miktar × Fiyat</th>
<th style="padding:8px 10px; text-align:right;">Tutar</th>
</tr>
</thead>
<tbody>
{kalem_satirlari_html}
</tbody>
</table>
</div>
<div style="margin-top:10px; display:flex; justify-content:flex-end;">
<table style="width:260px; max-width:100%; border-collapse:collapse; font-size:13px;">
<tr>
<td style="padding:4px 6px; text-align:left; color:#334155;">Ara Toplam</td>
<td style="padding:4px 6px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(ara_top_b)}</td>
</tr>
<tr>
<td style="padding:4px 6px; text-align:left; color:#334155;">KDV (%{format_tr(kdv_orani_b)})</td>
<td style="padding:4px 6px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(kdv_tut_b)}</td>
</tr>
<tr style="background:#e2e8f0;">
<td style="padding:6px 6px; text-align:left; font-weight:700; color:#0f172a;">Genel Toplam</td>
<td style="padding:6px 6px; text-align:right; font-weight:700; color:#0f172a; white-space:nowrap;">₺ {format_tr(genel_top_b)}</td>
</tr>
</table>
</div>""",
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Belge Kalemleri & Detayı")
    def _cikis_belge_tam_ekran_dialog(belge):
        _belge_detay_icerigi_ciz(belge)


def cikis_belge_kalem_tam_ekran_ac(belge):
    if hasattr(st, "dialog"):
        _cikis_belge_tam_ekran_dialog(belge)
    else:
        st.session_state["cikis_tam_ekran_belge"] = belge
        st.rerun()
def fatura_cikis_ekrani_bileseni():
    init_db()
    apply_styles()

    if "cikis_form_rev" not in st.session_state:
        st.session_state["cikis_form_rev"] = 0
    if "cikis_kalemler" not in st.session_state:
        st.session_state["cikis_kalemler"] = []
    if "cikis_faturasiz" not in st.session_state:
        st.session_state["cikis_faturasiz"] = False
    if "cikis_secili_id" not in st.session_state:
        st.session_state["cikis_secili_id"] = None
    if "cikis_secili_cari_id" not in st.session_state:
        st.session_state["cikis_secili_cari_id"] = None
    if "cikis_secili_stok_id" not in st.session_state:
        st.session_state["cikis_secili_stok_id"] = None
    if "cikis_duzenlenen_kalem_idx" not in st.session_state:
        st.session_state["cikis_duzenlenen_kalem_idx"] = None
    if "cikis_tam_ekran_belge" not in st.session_state:
        st.session_state["cikis_tam_ekran_belge"] = None
    if "cikis_liste_filtre" not in st.session_state:
        st.session_state["cikis_liste_filtre"] = ""
    if "cikis_arama_temizle_bekliyor" not in st.session_state:
        st.session_state["cikis_arama_temizle_bekliyor"] = False
    if "cikis_tur_filtre_kalici" not in st.session_state:
        st.session_state["cikis_tur_filtre_kalici"] = "TÃ¼m TÃ¼rler"
    if "cikis_gorunum_kalici" not in st.session_state:
        st.session_state["cikis_gorunum_kalici"] = "Mobil Kartlar"

    if st.session_state.get("cikis_tam_ekran_belge") and not hasattr(st, "dialog"):
        with st.container(border=True):
            b_sol, b_sag = st.columns([5.2, 1.4], gap="small")
            with b_sol:
                st.markdown("### ð¥ï¸ Belge Kalemleri & DetayÄ±")
            with b_sag:
                if st.button("â Kapat", key="cikis_tam_ekran_kapat", use_container_width=True):
                    st.session_state["cikis_tam_ekran_belge"] = None
                    st.rerun()
            _belge_detay_icerigi_ciz(st.session_state["cikis_tam_ekran_belge"])

    if "cikis_pending_kalemler" in st.session_state:
        st.session_state["cikis_kalemler"] = st.session_state.pop("cikis_pending_kalemler")
    if "cikis_pending_faturasiz" in st.session_state:
        st.session_state["cikis_faturasiz"] = st.session_state.pop("cikis_pending_faturasiz")
    if "cikis_pending_secili_id" in st.session_state:
        st.session_state["cikis_secili_id"] = st.session_state.pop("cikis_pending_secili_id")
    if "cikis_pending_rev_inc" in st.session_state:
        st.session_state["cikis_form_rev"] += int(st.session_state.pop("cikis_pending_rev_inc"))

    def formu_temizle():
        yeni_rev = st.session_state["cikis_form_rev"] + 1
        fis_mod = bool(st.session_state.get("cikis_faturasiz", False))
        st.session_state["cikis_form_rev"] = yeni_rev
        st.session_state["cikis_secili_id"] = None
        st.session_state["cikis_secili_cari_id"] = None
        st.session_state["cikis_secili_stok_id"] = None
        st.session_state["cikis_kalemler"] = []
        st.session_state["cikis_duzenlenen_kalem_idx"] = None
        st.session_state[f"cikis_belge_no_input_{yeni_rev}"] = sonraki_cikis_belge_no(fis_mod)
        st.session_state[f"cikis_islem_tar_{yeni_rev}"] = date.today()
        st.session_state[f"cikis_vade_tar_{yeni_rev}"] = date.today() + timedelta(days=15)
        st.session_state[f"cikis_cari_ara_{yeni_rev}"] = ""
        st.session_state[f"cikis_urun_ara_{yeni_rev}"] = ""
        st.session_state[f"cikis_miktar_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_birim_sec_{yeni_rev}"] = "mÂ²"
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
        fis_mod = str(belge_row.get("belge_turu") or "") == "FaturasÄ±z SatÄ±Å FiÅi"
        st.session_state["cikis_form_rev"] = yeni_rev
        st.session_state["cikis_secili_id"] = int(belge_row["id"])
        st.session_state["cikis_faturasiz"] = fis_mod
        st.session_state["cikis_duzenlenen_kalem_idx"] = None

        if belge_row.get("islem_tarihi"):
            try:
                st.session_state[f"cikis_islem_tar_{yeni_rev}"] = datetime.strptime(
                    str(belge_row["islem_tarihi"])[:10], "%Y-%m-%d"
                ).date()
            except ValueError:
                st.session_state[f"cikis_islem_tar_{yeni_rev}"] = date.today()
        else:
            st.session_state[f"cikis_islem_tar_{yeni_rev}"] = date.today()

        if belge_row.get("vade_tarihi"):
            try:
                st.session_state[f"cikis_vade_tar_{yeni_rev}"] = datetime.strptime(
                    str(belge_row["vade_tarihi"])[:10], "%Y-%m-%d"
                ).date()
            except ValueError:
                st.session_state[f"cikis_vade_tar_{yeni_rev}"] = date.today() + timedelta(days=15)
        else:
            st.session_state[f"cikis_vade_tar_{yeni_rev}"] = date.today() + timedelta(days=15)

        cari_listesi = get_cariler()
        eslesen_cari = None
        for cari in cari_listesi:
            if belge_row.get("cari_id") and cari["id"] == belge_row["cari_id"]:
                eslesen_cari = cari
                break
            if belge_row.get("cari_unvan") and tr_lower(cari["unvan"]) == tr_lower(belge_row["cari_unvan"]):
                eslesen_cari = cari
                break

        st.session_state["cikis_secili_cari_id"] = int(eslesen_cari["id"]) if eslesen_cari else None
        st.session_state[f"cikis_cari_ara_{yeni_rev}"] = baslik_harfleri_buyut(
            eslesen_cari["unvan"] if eslesen_cari else (belge_row.get("cari_unvan") or "")
        )

        st.session_state["cikis_kalemler"] = [
            {
                "stok_id": k["stok_id"],
                "stok_kodu": k["stok_kodu"],
                "stok_adi": baslik_harfleri_buyut(k["stok_adi"]),
                "birim": k["birim"],
                "miktar": float(k["miktar"] or 0.0),
                "birim_fiyat": float(k["birim_fiyat"] or 0.0),
                "tutar": float(k["tutar"] or 0.0),
            }
            for k in kalemler
        ]

        stok_listesi = get_stoklar()
        ilk_kalem = kalemler[0] if kalemler else None
        eslesen_stok = None
        if ilk_kalem:
            for s in stok_listesi:
                if ilk_kalem.get("stok_id") and s["id"] == ilk_kalem["stok_id"]:
                    eslesen_stok = s
                    break
                if tr_lower(s["stok_adi"]) == tr_lower(ilk_kalem.get("stok_adi") or ""):
                    eslesen_stok = s
                    break

        st.session_state["cikis_secili_stok_id"] = int(eslesen_stok["id"]) if eslesen_stok else None
        st.session_state[f"cikis_urun_ara_{yeni_rev}"] = baslik_harfleri_buyut(
            eslesen_stok["stok_adi"] if eslesen_stok else (ilk_kalem.get("stok_adi") if ilk_kalem else "")
        )

        ilk_miktar = sayiyi_metne_cevir(ilk_kalem["miktar"]) if ilk_kalem else ""
        ilk_birim = normalize_birim(ilk_kalem["birim"]) if ilk_kalem else "mÂ²"
        ilk_fiyat = sayiyi_metne_cevir(ilk_kalem["birim_fiyat"]) if ilk_kalem else ""

        st.session_state[f"cikis_belge_no_input_{yeni_rev}"] = str(belge_row.get("belge_no") or "")
        st.session_state[f"cikis_miktar_input_{yeni_rev}"] = ilk_miktar
        st.session_state[f"cikis_birim_sec_{yeni_rev}"] = ilk_birim
        st.session_state[f"cikis_fiyat_input_{yeni_rev}"] = ilk_fiyat
        kdv_val = float(belge_row.get("kdv_orani") or 0.0)
        st.session_state[f"cikis_kdv_sec_{yeni_rev}"] = (
            str(int(kdv_val))
            if kdv_val.is_integer() and kdv_val > 0
            else (sayiyi_metne_cevir(kdv_val) if kdv_val else "")
        )
        st.session_state[f"cikis_en_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_boy_input_{yeni_rev}"] = ""
        st.session_state[f"cikis_adet_input_{yeni_rev}"] = ""
rev = st.session_state["cikis_form_rev"]
    k_belge_no = f"cikis_belge_no_input_{rev}"
    k_islem_tar = f"cikis_islem_tar_{rev}"
    k_vade_tar = f"cikis_vade_tar_{rev}"
    k_cari_ara = f"cikis_cari_ara_{rev}"
    k_urun_ara = f"cikis_urun_ara_{rev}"
    k_miktar = f"cikis_miktar_input_{rev}"
    k_birim = f"cikis_birim_sec_{rev}"
    k_fiyat = f"cikis_fiyat_input_{rev}"
    k_kdv = f"cikis_kdv_sec_{rev}"
    k_en = f"cikis_en_input_{rev}"
    k_boy = f"cikis_boy_input_{rev}"
    k_adet = f"cikis_adet_input_{rev}"

    if k_belge_no not in st.session_state:
        st.session_state[k_belge_no] = sonraki_cikis_belge_no(st.session_state["cikis_faturasiz"])
    if k_islem_tar not in st.session_state:
        st.session_state[k_islem_tar] = date.today()
    if k_vade_tar not in st.session_state:
        st.session_state[k_vade_tar] = date.today() + timedelta(days=15)
    if k_cari_ara not in st.session_state:
        st.session_state[k_cari_ara] = ""
    if k_urun_ara not in st.session_state:
        st.session_state[k_urun_ara] = ""
    if k_miktar not in st.session_state:
        st.session_state[k_miktar] = ""
    if k_birim not in st.session_state:
        st.session_state[k_birim] = "mÂ²"
    if k_fiyat not in st.session_state:
        st.session_state[k_fiyat] = ""
    if k_kdv not in st.session_state:
        st.session_state[k_kdv] = ""
    if k_en not in st.session_state:
        st.session_state[k_en] = ""
    if k_boy not in st.session_state:
        st.session_state[k_boy] = ""
    if k_adet not in st.session_state:
        st.session_state[k_adet] = ""

    if "cikis_pending_belge_no" in st.session_state:
        st.session_state[k_belge_no] = st.session_state.pop("cikis_pending_belge_no")
    if "cikis_pending_miktar" in st.session_state:
        st.session_state[k_miktar] = st.session_state.pop("cikis_pending_miktar")
    if "cikis_pending_birim" in st.session_state:
        st.session_state[k_birim] = normalize_birim(st.session_state.pop("cikis_pending_birim"))
    if "cikis_pending_fiyat" in st.session_state:
        st.session_state[k_fiyat] = st.session_state.pop("cikis_pending_fiyat")

    if "cikis_bildirim" in st.session_state and st.session_state["cikis_bildirim"]:
        tur, mesaj = st.session_state.pop("cikis_bildirim")
        if tur == "ok":
            st.success(mesaj)
        elif tur == "warn":
            st.warning(mesaj)
        else:
            st.error(mesaj)

    bugun_cikis, belge_adedi, genel_toplam, tum_belgeler = get_ozet_ve_gecmis()
    duzenleme_aktif = bool(st.session_state.get("cikis_secili_id"))
    kaydet_primary = not duzenleme_aktif
    duzenle_primary = duzenleme_aktif
    sil_primary = duzenleme_aktif
    duzenle_pasif = not duzenleme_aktif

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">ð¤ Stok ÃÄ±kÄ±Å / SatÄ±Å FaturasÄ± & FiÅ</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">SatÄ±Å belgesi giriÅi, stok dÃ¼ÅÃ¼mÃ¼ ve mÃ¼Återi hareketleri</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{belge_adedi}<br><span style="font-size:10px; font-weight:400;">Belge</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">BugÃ¼n SatÄ±Å</div><div class="sg-hero-val">âº {format_tr(bugun_cikis)}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Belge Adedi</div><div class="sg-hero-val">{belge_adedi}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Genel Toplam</div><div class="sg-hero-val">âº {format_tr(genel_toplam)}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar">
<span style="font-weight:700; color:#0f172a;">ð§¾ Belge Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">â¨ Otomatik Belge No</span>
</div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        c_head, c_tog = st.columns([1.45, 1.0], gap="small")
        with c_head:
            baslik_metni = "âï¸ DÃ¼zenleme" if duzenleme_aktif else "Stok ÃÄ±kÄ±ÅÄ±"
            st.markdown(f"#### {baslik_metni}")
        with c_tog:
            onceki_mod = bool(st.session_state["cikis_faturasiz"])
            yeni_mod = st.toggle("FaturasÄ±z SatÄ±Å", value=onceki_mod, key=f"cikis_faturasiz_toggle_{rev}")
            if yeni_mod != onceki_mod:
                st.session_state["cikis_faturasiz"] = yeni_mod
                if not duzenleme_aktif:
                    st.session_state[k_belge_no] = sonraki_cikis_belge_no(yeni_mod)
                st.rerun()

        c1, c2, c3 = st.columns([1.1, 1.0, 1.0], gap="small")
        with c1:
            belge_no = st.text_input("Belge / FiÅ No", key=k_belge_no)
        with c2:
            islem_tarihi = st.date_input(
                "Ä°Ålem Tarihi",
                format="DD.MM.YYYY",
                key=k_islem_tar,
            )
        with c3:
            vade_tarihi = st.date_input(
                "Vade Tarihi",
                format="DD.MM.YYYY",
                key=k_vade_tar,
            )

        cariler = get_cariler()
        stoklar = get_stoklar()

        col_mus, col_urn = st.columns(2, gap="small")
        with col_mus:
            cari_ara_val = st.text_input(
                "MÃ¼Återi / Cari",
                placeholder="",
                key=k_cari_ara,
            )
        with col_urn:
            urun_ara_val = st.text_input(
                "ÃrÃ¼n AdÄ±",
                placeholder="",
                key=k_urun_ara,
            )

        cari_sorgu = baslik_harfleri_buyut(cari_ara_val)
        q_cari = tr_lower(cari_sorgu)
        secili_cari = None
        if cari_sorgu:
            for c_item in cariler:
                if tr_lower(c_item.get("unvan")) == q_cari or (
                    c_item.get("cari_kodu") and tr_lower(c_item.get("cari_kodu")) == q_cari
                ):
                    secili_cari = c_item
                    break
        st.session_state["cikis_secili_cari_id"] = int(secili_cari["id"]) if secili_cari else None

        urun_sorgu = baslik_harfleri_buyut(urun_ara_val)
        q_urun = tr_lower(urun_sorgu)
        secili_stok = None
        if urun_sorgu:
            for s_item in stoklar:
                if tr_lower(s_item.get("stok_adi")) == q_urun or (
                    s_item.get("stok_kodu") and tr_lower(s_item.get("stok_kodu")) == q_urun
                ):
                    secili_stok = s_item
                    break

        secili_stok_id = int(secili_stok["id"]) if secili_stok else None
        st.session_state["cikis_secili_stok_id"] = secili_stok_id

        with st.expander("ð ÃlÃ§Ã¼ Gir (Opsiyonel - En Ã Boy Ã Adet)", expanded=False):
            m1, m2, m3 = st.columns(3)
            with m1:
                en_str = st.text_input("En (cm)", placeholder="0,00", key=k_en)
            with m2:
                boy_str = st.text_input("Boy (cm)", placeholder="0,00", key=k_boy)
            with m3:
                adet_str = st.text_input("Adet", placeholder="0,00", key=k_adet)
            en_val = metni_sayiya_cevir(en_str)
            boy_val = metni_sayiya_cevir(boy_str)
            adet_val = metni_sayiya_cevir(adet_str)
            hesaplanan_m2 = round((en_val / 100.0) * (boy_val / 100.0) * adet_val, 2)
            st.caption(f"Hesaplanan Alan: **{sayiyi_metne_cevir(hesaplanan_m2)} mÂ²**")
            if st.button("Hesaplanan mÂ² DeÄerini Miktara Aktar", use_container_width=True, key=f"cikis_m2_aktar_{rev}"):
                st.session_state["cikis_pending_miktar"] = sayiyi_metne_cevir(hesaplanan_m2)
                st.rerun()

        k1, k2, k3, k4 = st.columns([1.0, 0.95, 1.15, 1.0])
        with k1:
            miktar_str = st.text_input("Miktar", placeholder="0,00", key=k_miktar)
        with k2:
            birim_str = st.selectbox("Birim", BIRIM_SECENEKLERI, key=k_birim)
        with k3:
            fiyat_str = st.text_input("SatÄ±Å FiyatÄ±(âº)", placeholder="0,00", key=k_fiyat)
        with k4:
            kdv_str = st.text_input("KDV (%)", placeholder="0,00", key=k_kdv)
with st.expander(f"📋 Stok Çıkış Listesi ({len(tum_belgeler)} Kayıt)", expanded=False):
        if not tum_belgeler:
            st.info("Henüz kayıtlı satış faturası veya fişi bulunmuyor. Yukarıdaki formdan ilk belgenizi ekleyebilirsiniz.")
        else:
            arama_key = f"cikis_arama_{rev}"
            if st.session_state.get("cikis_arama_temizle_bekliyor"):
                st.session_state[arama_key] = ""
                st.session_state["cikis_arama_temizle_bekliyor"] = False

            def _arama_bitti_uygula():
                girilen = str(st.session_state.get(arama_key) or "").strip()
                st.session_state["cikis_liste_filtre"] = girilen
                st.session_state["cikis_arama_temizle_bekliyor"] = True

            st.text_input(
                "Ara",
                placeholder="🔍 Ara...",
                label_visibility="collapsed",
                key=arama_key,
                on_change=_arama_bitti_uygula,
            )

            aktif_filtre = str(st.session_state.get("cikis_liste_filtre") or "").strip()
            if aktif_filtre:
                f_col1, f_col2 = st.columns([4.2, 1.3], gap="small")
                with f_col1:
                    st.caption(f"Filtre: **{aktif_filtre}**")
                with f_col2:
                    if st.button("Temizle", key=f"cikis_filtre_temizle_{rev}", use_container_width=True):
                        st.session_state["cikis_liste_filtre"] = ""
                        st.session_state["cikis_arama_temizle_bekliyor"] = True
                        st.rerun()

            filtre_col1, filtre_col2 = st.columns(2, gap="small")
            with filtre_col1:
                tur_secenekleri = ["Tüm Türler", "Satış Faturası", "Faturasız Satış Fişi"]
                secilen_tur = st.selectbox(
                    "Belge Türü",
                    tur_secenekleri,
                    index=tur_secenekleri.index(st.session_state["cikis_tur_filtre_kalici"])
                    if st.session_state["cikis_tur_filtre_kalici"] in tur_secenekleri
                    else 0,
                    key=f"cikis_tur_filtre_{rev}",
                )
                st.session_state["cikis_tur_filtre_kalici"] = secilen_tur
            with filtre_col2:
                gorunum_secenekleri = ["Mobil Kartlar", "Özet Tablo"]
                gorunum_turu = st.selectbox(
                    "Görünüm Türü",
                    gorunum_secenekleri,
                    index=gorunum_secenekleri.index(st.session_state["cikis_gorunum_kalici"])
                    if st.session_state["cikis_gorunum_kalici"] in gorunum_secenekleri
                    else 0,
                    key=f"cikis_gorunum_{rev}",
                )
                st.session_state["cikis_gorunum_kalici"] = gorunum_turu

            filtrelenen = tum_belgeler
            if secilen_tur != "Tüm Türler":
                filtrelenen = [b for b in filtrelenen if (b.get("belge_turu") or "Satış Faturası") == secilen_tur]
            if aktif_filtre:
                q = tr_lower(aktif_filtre)
                filtrelenen = [
                    b
                    for b in filtrelenen
                    if q in tr_lower(b.get("belge_no"))
                    or q in tr_lower(b.get("cari_unvan"))
                    or q in tr_lower(b.get("islem_tarihi"))
                    or any(q in tr_lower(k.get("stok_adi")) for k in (b.get("kalemler") or []))
                ]

            st.caption(f"Gösterilen kayıt: {len(filtrelenen)} (Toplam: {len(tum_belgeler)})")

            if not filtrelenen:
                st.info("Gösterilecek stok çıkış belgesi bulunamadı.")
            elif gorunum_turu == "Mobil Kartlar":
                kart_alani = st.container(height=620, border=False)
                with kart_alani:
                    for b in filtrelenen:
                        b_id = int(b["id"])
                        cari_ad = baslik_harfleri_buyut(b.get("cari_unvan") or "Perakende Müşteri")
                        belge_tur = b.get("belge_turu") or "Satış Faturası"
                        kdv_orani_b = float(b.get("kdv_orani") or 0.0)
                        ara_top_b = float(b.get("ara_toplam") or 0.0)
                        kdv_tut_b = float(b.get("kdv_tutari") or 0.0)
                        genel_top_b = float(b.get("genel_toplam") or 0.0)

                        kalem_satirlari_html = "".join(
                            f"""<tr>
<td style="padding:8px 10px; border-bottom:1px solid #f1f5f9; font-weight:600; color:#0f172a;">{baslik_harfleri_buyut(k['stok_adi'])}</td>
<td style="padding:8px 10px; border-bottom:1px solid #f1f5f9; text-align:right; color:#334155; white-space:nowrap;">{format_tr(k['miktar'])} {k['birim']} × ₺ {format_tr(k['birim_fiyat'])}</td>
<td style="padding:8px 10px; border-bottom:1px solid #f1f5f9; text-align:right; font-weight:700; color:#0f172a; white-space:nowrap;">₺ {format_tr(k['tutar'])}</td>
</tr>"""
                            for k in (b.get("kalemler") or [])
                        ) or """<tr>
<td colspan="3" style="padding:10px; text-align:center; color:#64748b;">Kalem kaydı bulunmuyor</td>
</tr>"""

                        with st.container(border=True):
                            kart_ust_sol, kart_ust_sag = st.columns([4.2, 2.4], gap="small")
                            with kart_ust_sol:
                                st.markdown(
                                    f"""<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
<span style="font-weight:700; font-size:15px; color:#0f172a;">{b['belge_no']}</span>
<span class="kat-rozet">{belge_tur}</span>
</div>
<div style="font-size:12px; color:#64748b; margin-top:2px;">{cari_ad} • {_tarih_tr(b['islem_tarihi'])}</div>""",
                                    unsafe_allow_html=True,
                                )
                            with kart_ust_sag:
                                b_duz, b_tam = st.columns(2, gap="small")
                                with b_duz:
                                    st.button(
                                        "✏️",
                                        key=f"kart_duzenle_{b_id}_{rev}",
                                        on_click=belgeyi_forma_aktar,
                                        args=(b_id,),
                                        help="Belgeyi düzenlemek için forma aktar",
                                    )
                                with b_tam:
                                    if st.button(
                                        "⛶",
                                        key=f"kart_tam_ekran_{b_id}_{rev}",
                                        help="Belge kalemlerini tam ekran aç",
                                    ):
                                        cikis_belge_kalem_tam_ekran_ac(b)st.markdown(
                                f"""<div style="display:flex; justify-content:space-between; align-items:center; font-size:12.5px; margin-top:4px;">
<span>Kalem Sayısı: <strong>{len(b.get('kalemler') or [])}</strong></span>
<span>💰 Genel Toplam: <strong style="color:#0f766e;">₺ {format_tr(genel_top_b)}</strong></span>
</div>
<details style="border-top:1px solid #e2e8f0; padding-top:8px; margin-top:4px;">
<summary style="list-style:none; cursor:pointer; font-size:12px; font-weight:700; color:#0f766e;">
&gt; Detay &amp; İşlem
</summary>
<div style="margin-top:8px; background:#ffffff; border:1px solid #e2e8f0; border-radius:10px; padding:12px; font-size:12.5px; color:#0f172a;">
<div style="display:flex; justify-content:space-between; border-bottom:1px dashed #cbd5e1; padding-bottom:8px; margin-bottom:10px; gap:8px; flex-wrap:wrap;">
<div>
<div style="font-weight:700; color:#0f172a; font-size:13.5px;">{belge_tur.upper()}</div>
<div style="color:#0f172a; margin-top:2px;">Belge No: <strong>{b['belge_no']}</strong></div>
<div style="color:#0f172a;">Cari: <strong>{cari_ad}</strong></div>
</div>
<div style="text-align:right;">
<div style="color:#0f172a;">İşlem: <strong>{_tarih_tr(b.get('islem_tarihi'))}</strong></div>
<div style="color:#0f172a;">Vade: <strong>{_tarih_tr(b.get('vade_tarihi'))}</strong></div>
</div>
</div>
<div style="overflow-x:auto; background:#ffffff; border:1px solid #e2e8f0; border-radius:8px;">
<table style="width:100%; border-collapse:collapse; font-size:12px;">
<thead>
<tr style="background:#164e63; color:#ffffff;">
<th style="padding:8px 10px; text-align:left; color:#ffffff;">Ürün / Kalem</th>
<th style="padding:8px 10px; text-align:right; color:#ffffff;">Miktar × Fiyat</th>
<th style="padding:8px 10px; text-align:right; color:#ffffff;">Tutar</th>
</tr>
</thead>
<tbody>
{kalem_satirlari_html}
</tbody>
</table>
</div>
<div style="margin-top:10px; display:flex; justify-content:flex-end;">
<table style="width:250px; max-width:100%; border-collapse:collapse; font-size:12.5px;">
<tr>
<td style="padding:4px 6px; text-align:left; color:#334155;">Ara Toplam</td>
<td style="padding:4px 6px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(ara_top_b)}</td>
</tr>
<tr>
<td style="padding:4px 6px; text-align:left; color:#334155;">KDV (%{format_tr(kdv_orani_b)})</td>
<td style="padding:4px 6px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(kdv_tut_b)}</td>
</tr>
<tr style="background:#e2e8f0;">
<td style="padding:6px 6px; text-align:left; font-weight:700; color:#0f172a;">Genel Toplam</td>
<td style="padding:6px 6px; text-align:right; font-weight:700; color:#0f172a; white-space:nowrap;">₺ {format_tr(genel_top_b)}</td>
</tr>
</table>
</div>
</div>
</details>""",
                                unsafe_allow_html=True,
                            )
            else:
                satirlar_html = []
                for b in filtrelenen:
                    cari_ad = baslik_harfleri_buyut(b.get("cari_unvan") or "Perakende Müşteri")
                    kalem_ozet = "<br>".join(
                        f"{baslik_harfleri_buyut(k['stok_adi'])} ({format_tr(k['miktar'])} {k['birim']} × ₺ {format_tr(k['birim_fiyat'])})"
                        for k in (b.get("kalemler") or [])
                    ) or "-"
                    satirlar_html.append(
                        f"<tr>"
                        f"<td><strong>{b['belge_no']}</strong><br><span style=\"font-size:11px;color:#475569;\">{b.get('belge_turu') or 'Satış Faturası'}</span></td>"
                        f"<td>{_tarih_tr(b.get('islem_tarihi'))}<br><span style=\"font-size:11px;color:#475569;\">Vade: {_tarih_tr(b.get('vade_tarihi'))}</span></td>"
                        f"<td>{cari_ad}</td>"
                        f"<td style=\"white-space:normal;min-width:160px;\">{kalem_ozet}</td>"
                        f"<td class=\"num-col\">₺ {format_tr(b.get('ara_toplam', 0.0))}</td>"
                        f"<td class=\"num-col\">%{format_tr(b.get('kdv_orani', 0.0))}<br><span style=\"font-size:11px;color:#475569;\">₺ {format_tr(b.get('kdv_tutari', 0.0))}</span></td>"
                        f"<td style=\"color:#0f766e;font-weight:700;\">{b.get('durum') or 'STOK DÜŞÜLDÜ'}</td>"
                        f"<td class=\"num-col\"><strong>₺ {format_tr(b.get('genel_toplam', 0.0))}</strong></td>"
                        f"</tr>"
                    )

                liste_ara_top = sum(float(b.get("ara_toplam") or 0.0) for b in filtrelenen)
                liste_kdv_top = sum(float(b.get("kdv_tutari") or 0.0) for b in filtrelenen)
                liste_genel_top = sum(float(b.get("genel_toplam") or 0.0) for b in filtrelenen)

                tablo_html = (
                    f"""<div class="ozet-tablo-wrap">
<table class="ozet-tablo">
<thead>
<tr>
<th>Belge No / Tür</th>
<th>Tarih / Vade</th>
<th>Müşteri / Cari</th>
<th>Kalemler</th>
<th class="num-col">Ara Toplam</th>
<th class="num-col">KDV</th>
<th>Durum</th>
<th class="num-col">Genel Toplam</th>
</tr>
</thead>
<tbody>
{"".join(satirlar_html)}
</tbody>
</table>
</div>
<div class="ozet-liste-ozet-kutu">
<table style="width:280px; max-width:100%; border-collapse:collapse; font-size:13px;">
<tr>
<td style="padding:4px 6px; text-align:left; color:#334155;">Ara Toplam</td>
<td style="padding:4px 6px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(liste_ara_top)}</td>
</tr>
<tr>
<td style="padding:4px 6px; text-align:left; color:#334155;">KDV Toplamı</td>
<td style="padding:4px 6px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(liste_kdv_top)}</td>
</tr>
<tr style="background:#e2e8f0;">
<td style="padding:6px 6px; text-align:left; font-weight:700; color:#0f172a;">Genel Toplam</td>
<td style="padding:6px 6px; text-align:right; font-weight:700; color:#0f172a; white-space:nowrap;">₺ {format_tr(liste_genel_top)}</td>
</tr>
</table>
</div>"""
                )

                if len(filtrelenen) > 5:
                    tablo_alani = st.container(height=420, border=False)
                    with tablo_alani:
                        st.markdown(tablo_html, unsafe_allow_html=True)
                else:
                    st.markdown(tablo_html, unsafe_allow_html=True)

                secenekler = {
                    f"{b['belge_no']} - {baslik_harfleri_buyut(b.get('cari_unvan') or 'Perakende Müşteri')}": int(b["id"])
                    for b in filtrelenen
                }
                secilen_etiket = st.selectbox(
                    "Düzenlemek için belge seçin",
                    ["— Belge Seçin —"] + list(secenekler.keys()),
                    key=f"cikis_tablo_sec_{rev}",
                )
                if secilen_etiket != "— Belge Seçin —":
                    st.button(
                        "📌 Seçili Kaydı Forma Aktar",
                        type="secondary",
                        on_click=belgeyi_forma_aktar,
                        args=(secenekler[secilen_etiket],),
                        use_container_width=True,
                        key=f"cikis_tablo_aktar_{rev}",
                    )

    cari_onerileri_veri = [
        {
            "unvan": baslik_harfleri_buyut(c.get("unvan")),
            "kod": str(c.get("cari_kodu") or ""),
            "alt": f"{c.get('cari_kodu') or ''} • {c.get('grup') or 'Müşteri'}".strip(" •"),
        }
        for c in cariler
    ]
    stok_onerileri_veri = [
        {
            "ad": baslik_harfleri_buyut(s.get("stok_adi")),
            "kod": str(s.get("stok_kodu") or ""),
            "birim": normalize_birim(s.get("birim")),
        }
        for s in stoklar
    ]

    canli_para_formati_aktif_et()
    tiklaninca_buyuyen_kutulari_aktif_et()
    acilir_oneri_listesini_aktif_et(cari_onerileri_veri, stok_onerileri_veri)


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Çıkış / Satış", layout="wide", initial_sidebar_state="collapsed")
    fatura_cikis_ekrani_bileseni()

