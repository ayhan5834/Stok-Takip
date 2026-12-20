import os
import re
import json
import base64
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


def _resolve_dsn() -> str:
    for key in ("DATABASE_URL", "SUPABASE_DB_URL", "POSTGRES_URL"):
        val = os.environ.get(key)
        if val and str(val).strip():
            return str(val).strip()
    try:
        secrets = st.secrets
        for section in ("postgres", "supabase", "database", "connections"):
            sec = secrets.get(section)
            if isinstance(sec, dict):
                for key in ("url", "database_url", "dsn"):
                    if sec.get(key):
                        return str(sec[key]).strip()
        for key in ("DATABASE_URL", "SUPABASE_DB_URL", "database_url"):
            if secrets.get(key):
                return str(secrets[key]).strip()
    except Exception:
        pass
    return ""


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

    @property
    def lastrowid(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        if isinstance(row, dict):
            return row.get("id")
        return row[0]

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _PgConnectionWrapper:
    def __init__(self, conn, is_v3: bool):
        self._conn = conn
        self._is_v3 = is_v3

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
        self._conn.close()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def get_connection():
    if _external_get_db_connection is not None:
        conn = _external_get_db_connection()
        if isinstance(conn, _PgConnectionWrapper):
            return conn
        if _PSYCOPG_VER == 3 and hasattr(conn, "info"):
            return _PgConnectionWrapper(conn, True)
        if _PSYCOPG2_OK and hasattr(conn, "dsn"):
            return _PgConnectionWrapper(conn, False)
        return conn

    dsn = _resolve_dsn()
    if not dsn:
        raise RuntimeError("Supabase bağlantı dizesi (DATABASE_URL) bulunamadı.")

    if _PSYCOPG_VER == 3:
        conn = psycopg.connect(dsn, autocommit=False)
        return _PgConnectionWrapper(conn, True)
    if _PSYCOPG2_OK:
        conn = psycopg2.connect(dsn)
        return _PgConnectionWrapper(conn, False)
    raise RuntimeError("psycopg veya psycopg2 kurulu değil.")


def init_db():
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.cariler (
                id BIGSERIAL PRIMARY KEY,
                cari_kodu TEXT UNIQUE,
                cari_adi TEXT,
                unvan TEXT,
                ticari_unvan TEXT,
                grup TEXT NOT NULL DEFAULT 'GENEL',
                grubu TEXT NOT NULL DEFAULT 'GENEL',
                vergi_dairesi TEXT,
                vergi_no TEXT,
                telefon TEXT,
                il TEXT,
                ilce TEXT,
                adres TEXT,
                bakiye NUMERIC(14, 2) NOT NULL DEFAULT 0,
                guncelleme_tarihi TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.stok_kartlari (
                id BIGSERIAL PRIMARY KEY,
                stok_kodu TEXT UNIQUE,
                stok_adi TEXT NOT NULL,
                birim TEXT NOT NULL DEFAULT 'm²',
                kategori TEXT NOT NULL DEFAULT 'Genel',
                stok_turu TEXT NOT NULL DEFAULT 'Plaka',
                miktar NUMERIC(14, 3) NOT NULL DEFAULT 0,
                alis_fiyati NUMERIC(14, 2) NOT NULL DEFAULT 0,
                satis_fiyati NUMERIC(14, 2) NOT NULL DEFAULT 0,
                guncelleme_tarihi TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.stok_giris_belgeleri (
                id BIGSERIAL PRIMARY KEY,
                belge_no TEXT UNIQUE NOT NULL,
                belge_turu TEXT NOT NULL DEFAULT 'Alış Faturası',
                tarih DATE NOT NULL DEFAULT CURRENT_DATE,
                islem_tarihi DATE NOT NULL DEFAULT CURRENT_DATE,
                vade_tarihi DATE,
                cari_id BIGINT REFERENCES public.cariler(id) ON DELETE SET NULL,
                cari_adi TEXT,
                cari_unvan TEXT,
                kdv_haric_tutar NUMERIC(14, 2) NOT NULL DEFAULT 0,
                ara_toplam NUMERIC(14, 2) NOT NULL DEFAULT 0,
                kdv_orani NUMERIC(6, 2) NOT NULL DEFAULT 0,
                kdv_tutari NUMERIC(14, 2) NOT NULL DEFAULT 0,
                genel_toplam NUMERIC(14, 2) NOT NULL DEFAULT 0,
                durum TEXT NOT NULL DEFAULT 'STOK İŞLENDİ',
                olusturma_zamani TEXT,
                olusturma_tarihi TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS public.stok_giris_kalemleri (
                id BIGSERIAL PRIMARY KEY,
                belge_id BIGINT NOT NULL REFERENCES public.stok_giris_belgeleri(id) ON DELETE CASCADE,
                stok_id BIGINT REFERENCES public.stok_kartlari(id) ON DELETE SET NULL,
                stok_kodu TEXT,
                stok_adi TEXT NOT NULL,
                birim TEXT NOT NULL DEFAULT 'm²',
                miktar NUMERIC(14, 3) NOT NULL DEFAULT 0,
                birim_fiyat NUMERIC(14, 2) NOT NULL DEFAULT 0,
                alis_fiyati NUMERIC(14, 2) NOT NULL DEFAULT 0,
                tutar NUMERIC(14, 2) NOT NULL DEFAULT 0,
                satir_toplam NUMERIC(14, 2) NOT NULL DEFAULT 0
            )
            """
        )
        conn.commit()
    except Exception:
        conn.rollback()
    finally:
        conn.close()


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


def kamera_ve_karekod_okuyucu_bileseni(cari_onerileri=None, stok_onerileri=None):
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
        (() => {{
            const doc = window.parent.document;
            const win = doc.defaultView || window.parent;
            const targetWin = window.parent || win;
            const dbCariler = {cari_list_js};
            const dbStoklar = {stok_list_js};

            if (!win || !doc.body) return;

            let gizliDosya = null;
            let gizliCanvas = null;
            let analizDevamEdiyor = false;
            let uygulamaKilidi = false;

            if (!targetWin.__qrSonAyiklananVeri) {{
                targetWin.__qrSonAyiklananVeri = null;
            }}

            function normalize(str) {{
                return String(str || "")
                    .replace(/İ/g, "i")
                    .replace(/I/g, "ı")
                    .toLocaleLowerCase("tr-TR")
                    .replace(/\\s+/g, " ")
                    .trim();
            }}

            function sadeHarf(str) {{
                return normalize(str)
                    .replace(/ı/g, "i")
                    .replace(/ğ/g, "g")
                    .replace(/ü/g, "u")
                    .replace(/ş/g, "s")
                    .replace(/ö/g, "o")
                    .replace(/ç/g, "c")
                    .replace(/[^a-z0-9 ]+/g, " ")
                    .replace(/\\s+/g, " ")
                    .trim();
            }}

            function rozetiAnindaGizle() {{
                const pWin = window.parent || window;
                if (pWin.__qrRozetTimer) {{
                    pWin.clearTimeout(pWin.__qrRozetTimer);
                    pWin.__qrRozetTimer = null;
                }}
                if (targetWin.__qrRozetTimer) {{
                    targetWin.clearTimeout(targetWin.__qrRozetTimer);
                    targetWin.__qrRozetTimer = null;
                }}
                pWin.__qrRozetBitis = 0;
                pWin.document.querySelectorAll("#qr-anlik-bildirim").forEach(el => {{
                    el.remove();
                }});
            }}

            function durumBildir(mesaj, renk = "#0f766e", sureMs = 4000) {{
                const pWin = window.parent || window;
                const pDoc = pWin.document;

                rozetiAnindaGizle();

                const rozet = pDoc.createElement("div");
                rozet.id = "qr-anlik-bildirim";
                rozet.title = "Kapatmak için tıklayın";
                rozet.style.position = "fixed";
                rozet.style.top = "12px";
                rozet.style.left = "50%";
                rozet.style.transform = "translateX(-50%)";
                rozet.style.zIndex = "9999999";
                rozet.style.padding = "10px 16px";
                rozet.style.borderRadius = "10px";
                rozet.style.color = "white";
                rozet.style.fontSize = "13px";
                rozet.style.fontWeight = "700";
                rozet.style.boxShadow = "0 5px 20px rgba(0,0,0,.25)";
                rozet.style.maxWidth = "92vw";
                rozet.style.textAlign = "center";
                rozet.style.cursor = "pointer";
                rozet.style.background = renk;
                rozet.style.display = "block";
                rozet.textContent = mesaj;

                rozet.addEventListener("click", rozetiAnindaGizle);
                pDoc.body.appendChild(rozet);

                pWin.__qrRozetBitis = Date.now() + sureMs;
                pWin.__qrRozetTimer = pWin.setTimeout(() => {{
                    rozetiAnindaGizle();
                }}, sureMs);

                if (!pWin.__qrRozetVisBagli) {{
                    pWin.__qrRozetVisBagli = true;
                    pDoc.addEventListener("visibilitychange", () => {{
                        if (pWin.__qrRozetBitis && Date.now() >= pWin.__qrRozetBitis) {{
                            rozetiAnindaGizle();
                        }}
                    }});
                }}
            }}

            function trBaslik(str) {{
                return String(str || "")
                    .trim()
                    .split(/\\s+/)
                    .filter(Boolean)
                    .map(kelime => {{
                        const low = kelime
                            .replace(/İ/g, "i")
                            .replace(/I/g, "ı")
                            .toLocaleLowerCase("tr-TR");
                        const ilk = low.charAt(0);
                        const ilkBuyuk = ilk === "i"
                            ? "İ"
                            : (ilk === "ı" ? "I" : ilk.toLocaleUpperCase("tr-TR"));
                        return ilkBuyuk + low.slice(1);
                    }})
                    .join(" ");
            }}

            function benzerlikSkoru(a, b) {{
                const x = sadeHarf(a);
                const y = sadeHarf(b);
                if (!x || !y) return 0;
                if (x === y) return 100;
                if (x.includes(y) || y.includes(x)) return 85;

                const wx = x.split(" ").filter(t => t.length >= 2);
                const wy = y.split(" ").filter(t => t.length >= 2);
                if (!wx.length || !wy.length) return 0;

                let eslesen = 0;
                wx.forEach(tx => {{
                    if (wy.some(ty => ty === tx || (tx.length >= 4 && ty.startsWith(tx.slice(0, 4))) || (ty.length >= 4 && tx.startsWith(ty.slice(0, 4))))) {{
                        eslesen += 1;
                    }}
                }});
                return Math.round((eslesen / Math.max(wx.length, wy.length)) * 80);
            }}

            function dbCariEsles(adayMetin) {{
                if (!adayMetin || !dbCariler.length) return "";
                let enIyi = {{ unvan: "", skor: 0 }};
                dbCariler.forEach(c => {{
                    const skor = benzerlikSkoru(adayMetin, c.unvan || "");
                    if (skor > enIyi.skor) {{
                        enIyi = {{ unvan: c.unvan, skor }};
                    }}
                }});
                return enIyi.skor >= 50 ? enIyi.unvan : "";
            }}

            function dbStokEsles(adayMetin) {{
                if (!adayMetin || !dbStoklar.length) return null;
                let enIyi = {{ item: null, skor: 0 }};
                dbStoklar.forEach(s => {{
                    const skor = benzerlikSkoru(adayMetin, s.ad || "");
                    if (skor > enIyi.skor) {{
                        enIyi = {{ item: s, skor }};
                    }}
                }});
                return enIyi.skor >= 55 ? enIyi.item : null;
            }}

            function etiketliKutuBul(etiketParca) {{
                let hedef = null;
                const aranan = normalize(etiketParca);

                doc.querySelectorAll('div[data-testid="stTextInput"], div[data-testid="stNumberInput"]').forEach(wrap => {{
                    if (hedef) return;
                    const lbl = wrap.querySelector("label");
                    const inp = wrap.querySelector("input");
                    if (lbl && inp && normalize(lbl.textContent).includes(aranan)) {{
                        hedef = inp;
                    }}
                }});

                if (!hedef) {{
                    doc.querySelectorAll("label").forEach(lbl => {{
                        if (hedef) return;
                        if (normalize(lbl.textContent).includes(aranan)) {{
                            const root = lbl.closest('div[data-testid]') || lbl.parentElement;
                            const inp = root ? root.querySelector("input") : null;
                            if (inp) hedef = inp;
                        }}
                    }});
                }}
                return hedef;
            }}

            function nativeDegerYaz(input, deger) {{
                if (!input || deger === undefined || deger === null) return false;
                const metin = String(deger).trim();
                if (!metin || input.disabled) return false;

                input.dataset.ilkYazimBekliyor = "false";
                input.dataset.kutuAcilisZamani = "0";

                const inputWindow = input.ownerDocument.defaultView || win;
                const proto = inputWindow.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;

                const uygula = () => {{
                    const onceki = input.value;
                    if (setter) {{
                        setter.call(input, metin);
                    }} else {{
                        input.value = metin;
                    }}
                    if (input._valueTracker) {{
                        input._valueTracker.setValue(onceki);
                    }}
                    input.dispatchEvent(new inputWindow.Event("input", {{ bubbles: true }}));
                    input.dispatchEvent(new inputWindow.Event("change", {{ bubbles: true }}));

                    win.setTimeout(() => {{
                        try {{ input.blur(); }} catch (_) {{}}
                    }}, 120);
                }};

                try {{ input.focus(); }} catch (_) {{}}
                uygula();

                win.setTimeout(() => {{
                    if (input.value !== metin && !input.value.includes(metin.split(",")[0])) {{
                        uygula();
                    }}
                    try {{
                        input.dispatchEvent(new inputWindow.FocusEvent("blur", {{ bubbles: true }}));
                        input.blur();
                    }} catch (_) {{}}
                }}, 220);

                return true;
            }}

            function birimNormalizeEt(birim) {{
                const low = normalize(birim)
                    .replace(/[:.,;()]+$/g, "")
                    .replace(/ı/g, "i")
                    .replace(/ü/g, "u")
                    .replace(/²/g, "2")
                    .replace(/³/g, "3");

                if (/^(mtul|mdul|mt|md)$/.test(low)) return "mtül";
                if (low === "m2" || low === "m²" || low.includes("metrekare") || low.includes("metrek") || low.includes("etrekare")) return "m²";
                if (low === "m3" || low === "m³" || low.includes("metrekup") || low.includes("metreküp")) return "m³";
                if (low.includes("adet")) return "Adet";
                if (low === "kg" || low.includes("kilogram")) return "Kg";
                if (low.includes("litre") || low === "lt") return "Litre";
                if (low.includes("paket")) return "Paket";
                if (low.includes("kutu")) return "Kutu";
                if (low.includes("metre")) return "Metre";
                return "";
            }}

            function birimSeciminiGuncelle(birimAdi) {{
                if (!birimAdi) return false;
                let hedefSel = null;

                doc.querySelectorAll('div[data-baseweb="select"]').forEach(sel => {{
                    if (hedefSel) return;
                    const wrap = sel.closest('div[data-testid="stSelectbox"]');
                    const lbl = wrap ? wrap.querySelector("label") : null;
                    if (lbl && normalize(lbl.textContent).includes("birim")) {{
                        hedefSel = sel;
                    }}
                }});

                if (!hedefSel) return false;
                if (normalize(hedefSel.textContent).includes(normalize(birimAdi))) return true;

                const tiklanabilir = hedefSel.querySelector('[role="combobox"], div') || hedefSel;
                ["pointerdown", "mousedown", "click"].forEach(ev => {{
                    tiklanabilir.dispatchEvent(new win.MouseEvent(ev, {{ bubbles: true, cancelable: true }}));
                }});

                [120, 280, 500].forEach(gecikme => {{
                    setTimeout(() => {{
                        if (normalize(hedefSel.textContent).includes(normalize(birimAdi))) return;
                        const secenekler = doc.querySelectorAll('[role="option"], li[role="option"], [data-baseweb="menu"] li');
                        secenekler.forEach(opt => {{
                            const optText = normalize(opt.textContent);
                            if (optText === normalize(birimAdi) || optText.startsWith(normalize(birimAdi))) {{
                                ["pointerdown", "mousedown", "click"].forEach(ev => {{
                                    opt.dispatchEvent(new win.MouseEvent(ev, {{ bubbles: true, cancelable: true }}));
                                }});
                                opt.click();
                            }}
                        }});
                    }}, gecikme);
                }});
                return true;
            }}

            function ocrVerisiniPythonaGonder(veri) {{
                try {{
                    const paket = {{
                        tarih: veri.tarih || "",
                        belgeNo: veri.belgeNo || "",
                        cari: veri.cari || "",
                        urun: veri.urun || "",
                        miktar: veri.miktar || "",
                        birim: veri.birim || "",
                        fiyat: veri.fiyat || "",
                        kdv: veri.kdv || "",
                        ts: Date.now()
                    }};
                    const jsonStr = JSON.stringify(paket);
                    const bytes = new TextEncoder().encode(jsonStr);
                    let bin = "";
                    bytes.forEach(b => {{ bin += String.fromCharCode(b); }});
                    const b64 = win.btoa(bin).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");

                    const url = new win.URL(win.location.href);
                    url.searchParams.set("ocr", b64);
                    win.history.replaceState({{}}, "", url.toString());
                    win.dispatchEvent(new win.PopStateEvent("popstate"));
                }} catch (err) {{
                    console.warn("OCR Python köprüsü hatası:", err);
                }}
            }}

            function ayiklananVeriyiKutuLaraUygula(veri, gosterBildirim = false) {{
                if (!veri || uygulamaKilidi) return false;
                uygulamaKilidi = true;

                let yazildi = false;
                const ozet = [];

                try {{
                    const harita = [
                        ["İşlem Tarihi", veri.tarih, "Tarih"],
                        ["Fiş / Fatura No", veri.belgeNo, "No"],
                        ["Tedarikçi / Cari", veri.cari, "Cari"],
                        ["Ürün Adı", veri.urun, "Ürün"],
                        ["Miktar", veri.miktar, "Miktar"],
                        ["Alış Fiyat", veri.fiyat, "Fiyat"],
                        ["KDV", veri.kdv, "KDV"],
                    ];

                    harita.forEach(([etiket, deger, kisaAd]) => {{
                        if (!deger) return;
                        const inp = etiketliKutuBul(etiket);
                        if (!inp) {{
                            if (gosterBildirim) ozet.push(kisaAd + ":KUTU_YOK");
                            return;
                        }}
                        const sifirlandi =
                            !inp.value ||
                            inp.value.trim() === "" ||
                            inp.value.trim() === "0,00" ||
                            inp.value.trim() === "0";
                        if (sifirlandi || inp.value.trim() !== String(deger).trim()) {{
                            if (nativeDegerYaz(inp, deger)) {{
                                yazildi = true;
                                ozet.push(kisaAd + ":" + deger);
                            }}
                        }}
                    }});

                    if (veri.birim) {{
                        if (birimSeciminiGuncelle(veri.birim)) {{
                            yazildi = true;
                            ozet.push("Birim:" + veri.birim);
                        }}
                    }}

                    if (gosterBildirim && ozet.length) {{
                        console.log("Aktarım özeti:", ozet);
                        durumBildir("Aktarıldı -> " + ozet.join(" | "), "#0f766e", 4000);
                    }}

                    if (gosterBildirim && yazildi) {{
                        ocrVerisiniPythonaGonder(veri);
                    }}
                }} finally {{
                    setTimeout(() => {{
                        uygulamaKilidi = false;
                    }}, 80);
                }}

                return yazildi;
            }}

            function kutuphaneYukle(url, globalAd) {{
                return new Promise(resolve => {{
                    const bulGlobal = () => win[globalAd] || window[globalAd] || null;
                    const mevcut = bulGlobal();
                    if (mevcut) {{
                        resolve(mevcut);
                        return;
                    }}

                    const id = "qr-lib-" + globalAd;
                    let script = doc.getElementById(id);
                    if (!script) {{
                        script = doc.createElement("script");
                        script.id = id;
                        script.src = url;
                        script.async = true;
                        doc.head.appendChild(script);
                    }}

                    let tamamlandi = false;
                    const bitir = () => {{
                        if (tamamlandi) return;
                        tamamlandi = true;
                        resolve(bulGlobal());
                    }};

                    script.addEventListener("load", bitir, {{ once: true }});
                    script.addEventListener("error", bitir, {{ once: true }});
                    setTimeout(bitir, 25000);
                }});
            }}

            function ocrYukle() {{
                return kutuphaneYukle(
                    "https://cdn.jsdelivr.net/npm/tesseract.js@4.1.1/dist/tesseract.min.js",
                    "Tesseract"
                );
            }}

            function sayiTemizleVeYuvarla(hamSayi) {{
                let v = String(hamSayi || "").replace(/\\s*TL$/i, "").trim();
                if (!v) return "";
                if (/^\\d{{1,3}}(?:\\.\\d{{3}})+\\.\\d{{3,4}}$/.test(v)) {{
                    const son = v.lastIndexOf(".");
                    v = v.slice(0, son) + "," + v.slice(son + 1);
                }}
                if (!/^\\d[\\d.,]*$/.test(v)) return "";
                const sonVirgul = v.lastIndexOf(",");
                let tam = "", kurus = "";
                if (sonVirgul >= 0) {{
                    tam = v.slice(0, sonVirgul).replace(/\\D/g, "");
                    kurus = v.slice(sonVirgul + 1).replace(/\\D/g, "");
                }} else if (/^\\d+\\.\\d{{1,2}}$/.test(v)) {{
                    const parcalar = v.split(".");
                    tam = parcalar[0];
                    kurus = parcalar[1];
                }} else {{
                    tam = v.replace(/\\D/g, "");
                }}
                if (!tam) return "";
                const yuz = Number(tam) + (kurus ? Number("0." + kurus) : 0);
                if (!Number.isFinite(yuz)) return "";
                const yuvarlanmis = Math.round((yuz + Number.EPSILON) * 100) / 100;
                return yuvarlanmis.toLocaleString("tr-TR", {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
            }}

            function resimMetnindenAlanlariAyikla(hamMetin, firmaOcrMetni = "") {{
                const metin = String(hamMetin || "").trim();
                if (!metin) return false;

                const veri = {{
                    tarih: "",
                    belgeNo: "",
                    cari: "",
                    urun: "",
                    miktar: "",
                    birim: "",
                    fiyat: "",
                    kdv: "",
                }};

                const satirlar = metin
                    .split(/\\r?\\n/)
                    .map(s => s.replace(/\\s+/g, " ").trim())
                    .filter(Boolean);

                const etiketliTarih = metin.match(
                    /(?:Fatura\\s*Tarihi|Düzenleme\\s*Tarihi|Duzenleme\\s*Tarihi|Belge\\s*Tarihi|Tarih)\\s*[:\\-]?\\s*(\\d{{2}}[./-]\\d{{2}}[./-]\\d{{4}}|\\d{{4}}[./-]\\d{{2}}[./-]\\d{{2}})/i
                );
                const hamTarih = etiketliTarih
                    ? etiketliTarih[1]
                    : (metin.match(/\\b(\\d{{2}}[./-]\\d{{2}}[./-]\\d{{4}})\\b/) || [])[1] || "";

                if (hamTarih) {{
                    const temizAyirac = hamTarih.replace(/[/-]/g, ".");
                    const parcalar = temizAyirac.split(".");
                    if (parcalar.length === 3) {{
                        if (parcalar[0].length === 4) {{
                            veri.tarih = `${{parcalar[2].padStart(2, "0")}}.${{parcalar[1].padStart(2, "0")}}.${{parcalar[0]}}`;
                        }} else {{
                            veri.tarih = `${{parcalar[0].padStart(2, "0")}}.${{parcalar[1].padStart(2, "0")}}.${{parcalar[2]}}`;
                        }}
                    }}
                }}

                const noMatch =
                    metin.match(/\\b([A-Z]{{2,5}}\\d{{10,22}})\\b/) ||
                    metin.match(/(?:Fatura\\s*Numaras[ıi]|Fatura\\s*No|Belge\\s*No|Fiş\\s*No|Fis\\s*No)\\s*[:\\-]?\\s*([A-Z0-9\\-_]{{6,30}})/i);
                if (noMatch) {{
                    veri.belgeNo = noMatch[1].toUpperCase();
                }}

                const firmaSatirlari = String(firmaOcrMetni || "").trim()
                    ? String(firmaOcrMetni).split(/\\r?\\n/)
                        .map(s => s.replace(/\\s+/g, " ").trim()).filter(Boolean)
                    : satirlar;
                const sayinIdx = firmaSatirlari.findIndex(s => /^say[ıi]n\\b/i.test(s));
                const ustBolge = sayinIdx > 0 ? firmaSatirlari.slice(0, sayinIdx) : firmaSatirlari.slice(0, 28);

                const sirketKelimesi = /(?:^|\\s)(?:ticaret|inşaat|insaat|sanayi|limited|ltd\\.?|anonim|şirketi|sirketi|şti\\.?|sti\\.?|a\\.?ş\\.?)\\b/i;
                const unvanSonu = /(?:şirketi|sirketi|şti\\.?|sti\\.?|a\\.?ş\\.?)\\s*$/i;
                const engelliAlan = /(?:@|www\\.|https?:|e[- ]?arşiv|e[- ]?arsiv|e[- ]?fatura|fatura\\s*(?:no|numara|tarih)|irsaliye|say[ıi]n|telefon|e[- ]?posta|vergi|sicil|\\b(?:tel|fax|gsm)\\b|\\b(?:mahallesi|mahalle|mah\\.|sokak|sok\\.|cadde|cad\\.|adres|türkiye)\\b)/i;

                function firmaAnahtarMetni(s) {{
                    return String(s || "").replace(/İ/g, "i").replace(/I/g, "i").replace(/ı/g, "i");
                }}

                function unvanSatiriUygunMu(s) {{
                    const t = String(s || "").trim();
                    if (t.length < 3 || engelliAlan.test(firmaAnahtarMetni(t))) return false;
                    if (/\\d{{2}}[./-]\\d{{2}}[./-]\\d{{4}}/.test(t)) return false;
                    if (/^\\s*[\\d() +./-]+\\s*$/.test(t)) return false;
                    if (!/[A-Za-zÇĞİÖŞÜçğıöşü]{{3}}/.test(t)) return false;
                    return true;
                }}

                const firmaAdaylari = [];
                for (let i = 0; i < ustBolge.length; i++) {{
                    const satir = ustBolge[i];
                    if (!unvanSatiriUygunMu(satir) || !sirketKelimesi.test(firmaAnahtarMetni(satir))) continue;

                    const parcalar = [satir];
                    if (i > 0 && unvanSatiriUygunMu(ustBolge[i - 1]) &&
                        !sirketKelimesi.test(firmaAnahtarMetni(ustBolge[i - 1])) &&
                        !/\\b(?:istanbul|ankara|izmir|kartal|maltepe)\\b/i.test(ustBolge[i - 1])) {{
                        parcalar.unshift(ustBolge[i - 1]);
                    }}
                    if (!unvanSonu.test(firmaAnahtarMetni(satir))) {{
                        for (let j = i + 1; j < Math.min(i + 4, ustBolge.length); j++) {{
                            const devam = ustBolge[j];
                            if (!unvanSatiriUygunMu(devam)) break;
                            if (!sirketKelimesi.test(firmaAnahtarMetni(devam)) && !/^(?:ve|dış|dis|iç|ic)\\b/i.test(devam)) break;
                            parcalar.push(devam);
                            if (unvanSonu.test(firmaAnahtarMetni(devam))) break;
                        }}
                    }}
                    let aday = parcalar.join(" ").replace(/\\s+/g, " ").trim();
                    const dbTam = dbCariEsles(aday);
                    const dbSadece = dbCariEsles(satir);
                    if (dbSadece && !dbTam) aday = satir;
                    const puan = (unvanSonu.test(firmaAnahtarMetni(aday)) ? 5 : 0) +
                        (/(?:limited|ltd|anonim|ticaret)/i.test(firmaAnahtarMetni(aday)) ? 3 : 0) +
                        (Math.min(aday.split(/\\s+/).length, 9) / 10);
                    firmaAdaylari.push({{ aday, puan, indeks: i }});
                }}

                firmaAdaylari.sort((a, b) => b.puan - a.puan || a.indeks - b.indeks);
                let firmaMetni = firmaAdaylari.length ? firmaAdaylari[0].aday : "";

                if (!firmaMetni && dbCariler.length) {{
                    for (const satir of ustBolge) {{
                        if (!unvanSatiriUygunMu(satir)) continue;
                        const eslesme = dbCariEsles(satir);
                        if (eslesme) {{
                            firmaMetni = eslesme;
                            break;
                        }}
                    }}
                }}
                if (firmaMetni) {{
                    firmaMetni = firmaMetni
                        .replace(/\\be[-\\s]*ar(?:şiv|siv|sıv)?\\b/gi, " ")
                        .replace(/\\bt[ıi]caret\\b/gi, "Ticaret")
                        .replace(/\\bl[ıi]m[ıi]ted\\b/gi, "Limited")
                        .replace(/s[ıi]{{1,2}}rk[eıi]t[ıi]/gi, "Şirketi")
                        .replace(/\\bş[ıi]rk[eıi]t[ıi]\\b/gi, "Şirketi")
                        .replace(/\\s+/g, " ").trim();
                    const dbFirma = dbCariEsles(firmaMetni);
                    veri.cari = (dbFirma || trBaslik(firmaMetni)).trim();
                }}
                const kalemIdx = satirlar.findIndex(s =>
                    !/hizmet\\s*\\/\\s*[üu]r[üu]n/i.test(s) &&
                    /\\d+[.,]\\d+\\s*(?:metrekare|metreküp|metrekup|metrek|etrekare|mtül|mtul|m²|m2|m³|m3|adet|kg|litre|lt|paket|kutu|metre)/i.test(s)
                );

                if (kalemIdx !== -1) {{
                    const kSatir = satirlar[kalemIdx];
                    const sonrakiSatir = satirlar[kalemIdx + 1] || "";
                    const tamKalem = (kSatir + " " + sonrakiSatir).trim();

                    const mbMatch = tamKalem.match(/(\\d+(?:[.,]\\d+)?)\\s*(metrekare|metreküp|metrekup|metrek|etrekare|mtül|mtul|m²|m2|m³|m3|adet|kg|litre|lt|paket|kutu|metre)[:.,;)]*/i);
                    if (mbMatch) {{
                        veri.miktar = sayiTemizleVeYuvarla(mbMatch[1]);

                        const normBirim = birimNormalizeEt(mbMatch[2]);
                        if (normBirim) {{
                            veri.birim = normBirim;
                        }}

                        const birimSonrasi = tamKalem.slice(mbMatch.index + mbMatch[0].length);
                        const fiyatMatch = birimSonrasi.match(/^\\s*(\\d{{1,3}}(?:\\.\\d{{3}})*(?:,\\d+)?|\\d+(?:[.,]\\d+)?)\\s*(?:TL)?/i);
                        if (fiyatMatch) {{
                            const tutar = sayiTemizleVeYuvarla(fiyatMatch[1]);
                            const sayisal = Number(tutar.replace(/\\./g, "").replace(",", "."));
                            if (tutar && Number.isFinite(sayisal) && sayisal < 100000) {{
                                veri.fiyat = tutar;
                            }}
                        }}
                    }}

                    const kdvMatch = tamKalem.match(/%\\s*(\\d{{1,2}})(?:[.,]\\d{{1,2}})?/);
                    if (kdvMatch) {{
                        veri.kdv = kdvMatch[1];
                    }}

                    let urunAdi = kSatir.replace(/^\\d+\\s+/, "");
                    const kesIdx = urunAdi.search(/\\d+(?:[.,]\\d+)?\\s*(?:metrekare|metreküp|metrekup|metrek|etrekare|mtül|mtul|m²|m2|m³|m3|adet|kg|litre|lt|paket|kutu|metre)/i);
                    if (kesIdx > 0) {{
                        urunAdi = urunAdi.slice(0, kesIdx).trim();
                    }}
                    if (!urunAdi && sonrakiSatir && !/^\\d+[.,]\\d+/.test(sonrakiSatir) && !/tl\\b/i.test(sonrakiSatir)) {{
                        urunAdi = sonrakiSatir.trim();
                    }}

                    if (urunAdi) {{
                        const dbStok = dbStokEsles(urunAdi);
                        veri.urun = dbStok ? dbStok.ad : urunAdi.toUpperCase();
                    }}
                }}

                targetWin.__qrSonAyiklananVeri = veri;
                return ayiklananVeriyiKutuLaraUygula(veri, true);
            }}

            function canvasHazirla(kaynak, maxBoyut, kontrast, kirpOran = 0) {{
                if (!gizliCanvas) return null;
                const w = kaynak.naturalWidth || kaynak.width || 0;
                const h = kaynak.naturalHeight || kaynak.height || 0;
                if (!w || !h) return null;

                const sx = kirpOran > 0 ? Math.round(w * kirpOran) : 0;
                const sy = kirpOran > 0 ? Math.round(h * kirpOran) : 0;
                const sw = Math.max(1, w - sx * 2);
                const sh = Math.max(1, h - sy * 2);
                const oran = Math.min(1, maxBoyut / Math.max(sw, sh));

                gizliCanvas.width = Math.round(sw * oran);
                gizliCanvas.height = Math.round(sh * oran);

                const ctx = gizliCanvas.getContext("2d", {{ willReadFrequently: true }});
                ctx.fillStyle = "#ffffff";
                ctx.fillRect(0, 0, gizliCanvas.width, gizliCanvas.height);
                ctx.filter = kontrast ? "grayscale(100%) contrast(165%) brightness(105%)" : "none";
                ctx.drawImage(kaynak, sx, sy, sw, sh, 0, 0, gizliCanvas.width, gizliCanvas.height);
                ctx.filter = "none";
                return gizliCanvas;
            }}

            async function canvasDanOcrIleOku(kaynak) {{
                try {{
                    durumBildir("Fatura resmi okunuyor...", "#164e63", 25000);
                    const cnv = canvasHazirla(kaynak, 2200, true, 0);
                    if (!cnv) return false;

                    const Tesseract = await ocrYukle();
                    if (!Tesseract) {{
                        durumBildir("OCR kütüphanesi yüklenemedi. İnternet bağlantısını kontrol edin.", "#b45309", 4000);
                        return false;
                    }}

                    const sonuc = await Tesseract.recognize(cnv, "tur+eng", {{
                        langPath: "https://tessdata.projectnaptha.com/4.0.0",
                        logger: bilgi => {{
                            if (bilgi.status === "recognizing text" && bilgi.progress !== undefined) {{
                                const yuzde = Math.round(bilgi.progress * 100);
                                durumBildir("Resim okunuyor: %" + yuzde, "#164e63", 25000);
                            }}
                        }}
                    }});

                    const metin = sonuc && sonuc.data ? sonuc.data.text : "";
                    console.log("OCR sonucu:", metin);
                    let firmaOcrMetni = "";
                    try {{
                        const w = kaynak.naturalWidth || kaynak.width;
                        const h = kaynak.naturalHeight || kaynak.height;
                        const cw = Math.round(w * 0.52);
                        const ch = Math.round(h * 0.48);
                        const oran = Math.min(3, 2400 / Math.max(cw, ch));
                        const firmaCanvas = doc.createElement("canvas");
                        firmaCanvas.width = Math.max(1, Math.round(cw * oran));
                        firmaCanvas.height = Math.max(1, Math.round(ch * oran));
                        const ctx = firmaCanvas.getContext("2d");
                        ctx.fillStyle = "white";
                        ctx.fillRect(0, 0, firmaCanvas.width, firmaCanvas.height);
                        ctx.drawImage(kaynak, 0, 0, cw, ch, 0, 0, firmaCanvas.width, firmaCanvas.height);
                        const firmaSonuc = await Tesseract.recognize(firmaCanvas, "tur+eng", {{
                            langPath: "https://tessdata.projectnaptha.com/4.0.0"
                        }});
                        firmaOcrMetni = firmaSonuc.data ? firmaSonuc.data.text : "";
                        console.log("Firma OCR sonucu:", firmaOcrMetni);
                    }} catch (firmaHata) {{ console.warn("Firma OCR:", firmaHata); }}
                    return resimMetnindenAlanlariAyikla(metin, firmaOcrMetni);
                }} catch (hata) {{
                    console.error("OCR hatası:", hata);
                    return false;
                }}
            }}

            async function cekilenResmiAnalizEt(img) {{
                if (!img) return false;
                return await canvasDanOcrIleOku(img);
            }}

            function gizliAraclariHazirla() {{
                gizliDosya = doc.getElementById("qr-gizli-fotograf-input");
                if (!gizliDosya) {{
                    gizliDosya = doc.createElement("input");
                    gizliDosya.id = "qr-gizli-fotograf-input";
                    gizliDosya.type = "file";
                    gizliDosya.accept = "image/*";
                    gizliDosya.style.cssText = `
                        position:fixed;
                        width:1px;
                        height:1px;
                        opacity:0;
                        pointer-events:none;
                        left:-10000px;
                    `;
                    doc.body.appendChild(gizliDosya);
                }}
                gizliDosya.setAttribute("capture", "environment");

                gizliCanvas = doc.getElementById("qr-gizli-canvas");
                if (!gizliCanvas) {{
                    gizliCanvas = doc.createElement("canvas");
                    gizliCanvas.id = "qr-gizli-canvas";
                    gizliCanvas.style.display = "none";
                    doc.body.appendChild(gizliCanvas);
                }}

                if (gizliDosya.dataset.qrChangeBagli !== "1") {{
                    gizliDosya.dataset.qrChangeBagli = "1";

                    gizliDosya.addEventListener("change", async e => {{
                        const dosya = e.target.files && e.target.files[0];
                        if (!dosya || analizDevamEdiyor) return;

                        if (!dosya.type.startsWith("image/")) {{
                            durumBildir("Lütfen bir resim seçin.", "#b45309", 4000);
                            gizliDosya.value = "";
                            return;
                        }}

                        analizDevamEdiyor = true;
                        durumBildir("Resim analiz ediliyor: " + (dosya.name || "Adsız"), "#164e63", 25000);

                        const url = win.URL.createObjectURL(dosya);
                        const img = new win.Image();

                        img.onload = async () => {{
                            try {{
                                const ok = await cekilenResmiAnalizEt(img);
                                if (!ok) {{
                                    durumBildir("Bilgi okunamadı. Daha net ve yakın çekim deneyin.", "#b45309", 4000);
                                }}
                            }} catch (hata) {{
                                console.error(hata);
                                durumBildir("Analiz sırasında hata oluştu.", "#b45309", 4000);
                            }} finally {{
                                win.URL.revokeObjectURL(url);
                                gizliDosya.value = "";
                                analizDevamEdiyor = false;
                            }}
                        }};

                        img.onerror = () => {{
                            win.URL.revokeObjectURL(url);
                            gizliDosya.value = "";
                            analizDevamEdiyor = false;
                            durumBildir("Fotoğraf açılamadı.", "#b45309", 4000);
                        }};

                        img.src = url;
                    }});
                }}
            }}

            function dogrudanResimSecmeyiAc() {{
                if (analizDevamEdiyor) {{
                    durumBildir("Önceki fotoğraf analiz ediliyor.", "#b45309", 4000);
                    return;
                }}
                gizliAraclariHazirla();
                if (!gizliDosya) {{
                    durumBildir("Dosya seçici oluşturulamadı.", "#b45309", 4000);
                    return;
                }}
                gizliDosya.click();
            }}

            function kameraButonlariniBagla() {{
                const butonlar = Array.from(doc.querySelectorAll("button")).filter(btn => {{
                    const keyWrap = btn.closest('[class*="giris_kamera_btn_"]');
                    const helpText = btn.getAttribute("title") || btn.getAttribute("aria-label") || "";
                    return Boolean(keyWrap) || (btn.textContent || "").trim() === "📷" || helpText.includes("QR / belge");
                }});

                butonlar.forEach(btn => {{
                    if (btn.dataset.dogrudanKameraBagli === "true") return;
                    btn.dataset.dogrudanKameraBagli = "true";

                    btn.addEventListener("click", e => {{
                        e.preventDefault();
                        e.stopPropagation();
                        e.stopImmediatePropagation();
                        dogrudanResimSecmeyiAc();
                    }}, true);
                }});
            }}

            gizliAraclariHazirla();
            kameraButonlariniBagla();

            if (targetWin.__qrKameraObserver) {{
                targetWin.__qrKameraObserver.disconnect();
            }}

            targetWin.__qrKameraObserver = new win.MutationObserver(() => {{
                kameraButonlariniBagla();
            }});

            targetWin.__qrKameraObserver.observe(doc.body, {{
                childList: true,
                subtree: true
            }});
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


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
            const hedefler = ["En (cm)", "Boy (cm)", "Adet", "Miktar", "Alış Fiyat(₺)", "KDV"];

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
                return String(str || "").replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase();
            }}

            function menuKapat() {{
                const eski = doc.getElementById("aktif-acilir-oneri-menu");
                if (eski) eski.remove();
            }}

            function trBaslik(str) {{
                return String(str || "")
                    .split(/(\\s+)/)
                    .map(parca => {{
                        if (/^\\s+$/.test(parca) || !parca) return parca;
                        const low = parca
                            .replace(/İ/g, "i")
                            .replace(/I/g, "ı")
                            .toLocaleLowerCase("tr-TR");
                        const ilk = low.charAt(0);
                        const ilkBuyuk = ilk === "i" ? "İ" : (ilk === "ı" ? "I" : ilk.toLocaleUpperCase("tr-TR"));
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
                            alt: item.kod ? (item.kod + " • " + item.birim) : item.birim,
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
                            : (item.kod ? (item.kod + " • " + item.birim) : item.birim));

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
                    if (lbl.textContent.includes("Tedarikçi / Cari")) return "cari";
                    if (lbl.textContent.includes("Ürün Adı")) return "stok";
                }}
                const keyWrap = input.closest('[class*="st-key-giris_arama_"]');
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


def sonraki_belge_no(irsaliyeli=False):
    prefix = "IRS" if irsaliyeli else "ALS"
    yil = date.today().year
    like_pattern = f"{prefix}-{yil}-%"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT belge_no FROM public.stok_giris_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1",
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


def get_cariler():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, COALESCE(cari_kodu, '') AS cari_kodu,
               COALESCE(NULLIF(BTRIM(unvan), ''), NULLIF(BTRIM(ticari_unvan), ''), NULLIF(BTRIM(cari_adi), ''), '') AS unvan,
               COALESCE(grup, grubu, 'Tedarikçi') AS grup,
               COALESCE(bakiye, 0) AS bakiye
        FROM public.cariler
        ORDER BY CASE WHEN COALESCE(grup, grubu, '') LIKE '%Tedarik%' THEN 0 ELSE 1 END, unvan ASC
        """
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def get_stoklar():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, COALESCE(stok_kodu, '') AS stok_kodu, stok_adi,
               COALESCE(birim, 'm²') AS birim, COALESCE(miktar, 0) AS miktar,
               COALESCE(alis_fiyati, 0) AS alis_fiyati
        FROM public.stok_kartlari
        ORDER BY stok_adi ASC
        """
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def get_ozet_ve_gecmis():
    bugun_str = date.today().strftime("%Y-%m-%d")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT COALESCE(SUM(genel_toplam), 0) AS top FROM public.stok_giris_belgeleri WHERE COALESCE(islem_tarihi, tarih)::text = ?",
        (bugun_str,),
    )
    r_bugun = cur.fetchone()
    bugun_giris = float((r_bugun["top"] if isinstance(r_bugun, dict) else r_bugun[0]) or 0.0)

    cur.execute("SELECT COUNT(*) AS cnt, COALESCE(SUM(genel_toplam), 0) AS top FROM public.stok_giris_belgeleri")
    row_all = cur.fetchone()
    belge_adedi = int((row_all["cnt"] if isinstance(row_all, dict) else row_all[0]) or 0)
    genel_toplam = float((row_all["top"] if isinstance(row_all, dict) else row_all[1]) or 0.0)

    cur.execute(
        """
        SELECT id, belge_no, COALESCE(belge_turu, 'Alış Faturası') AS belge_turu,
               COALESCE(islem_tarihi, tarih) AS islem_tarihi, vade_tarihi,
               cari_id, COALESCE(cari_unvan, cari_adi, 'Genel Tedarikçi') AS cari_unvan,
               COALESCE(ara_toplam, kdv_haric_tutar, 0) AS ara_toplam,
               COALESCE(kdv_orani, 0) AS kdv_orani,
               COALESCE(kdv_tutari, 0) AS kdv_tutari,
               COALESCE(genel_toplam, 0) AS genel_toplam,
               COALESCE(durum, 'STOK İŞLENDİ') AS durum
        FROM public.stok_giris_belgeleri
        ORDER BY id DESC
        """
    )
    belgeler = [dict(r) for r in cur.fetchall()]

    kalem_map = {}
    if belgeler:
        cur.execute(
            """
            SELECT belge_id, stok_adi, COALESCE(miktar, 0) AS miktar,
                   COALESCE(birim, 'm²') AS birim,
                   COALESCE(birim_fiyat, alis_fiyati, 0) AS birim_fiyat,
                   COALESCE(tutar, satir_toplam, 0) AS tutar
            FROM public.stok_giris_kalemleri
            ORDER BY id ASC
            """
        )
        for k_row in cur.fetchall():
            b_id = int(k_row["belge_id"])
            kalem_map.setdefault(b_id, []).append(dict(k_row))

    for b in belgeler:
        b["kalemler"] = kalem_map.get(int(b["id"]), [])

    conn.close()
    return bugun_giris, belge_adedi, genel_toplam, belgeler


def get_belge_detay(belge_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM public.stok_giris_belgeleri WHERE id = ?", (belge_id,))
    belge_row = cur.fetchone()
    if not belge_row:
        conn.close()
        return None, []
    cur.execute(
        """
        SELECT stok_id, stok_kodu, stok_adi, COALESCE(birim, 'm²') AS birim,
               COALESCE(miktar, 0) AS miktar,
               COALESCE(birim_fiyat, alis_fiyati, 0) AS birim_fiyat,
               COALESCE(tutar, satir_toplam, 0) AS tutar
        FROM public.stok_giris_kalemleri
        WHERE belge_id = ?
        ORDER BY id ASC
        """,
        (belge_id,),
    )
    kalemler = [dict(r) for r in cur.fetchall()]
    conn.close()
    belge_dict = dict(belge_row)
    if not belge_dict.get("islem_tarihi") and belge_dict.get("tarih"):
        belge_dict["islem_tarihi"] = belge_dict["tarih"]
    if not belge_dict.get("cari_unvan") and belge_dict.get("cari_adi"):
        belge_dict["cari_unvan"] = belge_dict["cari_adi"]
    return belge_dict, kalemler


def _belge_etkilerini_geri_al(cur, belge_id):
    cur.execute("SELECT cari_id, genel_toplam FROM public.stok_giris_belgeleri WHERE id = ?", (belge_id,))
    eski_belge = cur.fetchone()
    if not eski_belge:
        return
    cur.execute("SELECT stok_id, miktar FROM public.stok_giris_kalemleri WHERE belge_id = ?", (belge_id,))
    eski_kalemler = cur.fetchall()
    for k in eski_kalemler:
        if k["stok_id"]:
            cur.execute(
                """
                UPDATE public.stok_kartlari
                SET miktar = COALESCE(miktar, 0) - ?,
                    guncelleme_tarihi = NOW()
                WHERE id = ?
                """,
                (float(k["miktar"] or 0.0), k["stok_id"]),
            )
    if eski_belge["cari_id"]:
        cur.execute(
            "UPDATE public.cariler SET bakiye = COALESCE(bakiye, 0) + ?, guncelleme_tarihi = NOW() WHERE id = ?",
            (float(eski_belge["genel_toplam"] or 0.0), eski_belge["cari_id"]),
        )


def _cari_kaydi_al_veya_olustur(cur, cari_unvan_temiz):
    if not cari_unvan_temiz or tr_lower(cari_unvan_temiz) == "genel tedarikçi":
        return None, "Genel Tedarikçi"

    cur.execute("SELECT id, COALESCE(unvan, ticari_unvan, cari_adi, '') AS unvan FROM public.cariler")
    for row in cur.fetchall():
        if tr_lower(row["unvan"]) == tr_lower(cari_unvan_temiz):
            return int(row["id"]), baslik_harfleri_buyut(row["unvan"])

    cur.execute(
        """
        INSERT INTO public.cariler (cari_adi, unvan, ticari_unvan, grup, grubu, bakiye)
        VALUES (?, ?, ?, 'Tedarikçi', 'Tedarikçi', 0)
        RETURNING id
        """,
        (cari_unvan_temiz, cari_unvan_temiz, cari_unvan_temiz),
    )
    new_id = cur.lastrowid
    return int(new_id), cari_unvan_temiz


def _stok_kaydi_al_veya_olustur(cur, kalem):
    stok_adi_temiz = baslik_harfleri_buyut(kalem.get("stok_adi"))
    birim_temiz = normalize_birim(kalem.get("birim"))
    fiyat_val = float(kalem.get("birim_fiyat") or 0.0)

    if kalem.get("stok_id"):
        cur.execute("SELECT id, stok_adi FROM public.stok_kartlari WHERE id = ?", (int(kalem["stok_id"]),))
        row = cur.fetchone()
        if row:
            return int(row["id"]), stok_adi_temiz

    if stok_adi_temiz:
        cur.execute("SELECT id, stok_adi FROM public.stok_kartlari")
        for row in cur.fetchall():
            if tr_lower(row["stok_adi"]) == tr_lower(stok_adi_temiz):
                return int(row["id"]), baslik_harfleri_buyut(row["stok_adi"])

        stok_kodu = str(kalem.get("stok_kodu") or "").strip()
        if not stok_kodu:
            cur.execute("SELECT COALESCE(MAX(id), 0) + 1 AS sira FROM public.stok_kartlari")
            r_sira = cur.fetchone()
            sira = int((r_sira["sira"] if isinstance(r_sira, dict) else r_sira[0]) or 1)
            while True:
                aday_kod = f"STK-{sira:04d}"
                cur.execute("SELECT 1 FROM public.stok_kartlari WHERE stok_kodu = ? LIMIT 1", (aday_kod,))
                if not cur.fetchone():
                    stok_kodu = aday_kod
                    break
                sira += 1

        cur.execute(
            """
            INSERT INTO public.stok_kartlari (stok_kodu, stok_adi, birim, kategori, stok_turu, miktar, alis_fiyati, satis_fiyati)
            VALUES (?, ?, ?, 'Genel', 'Plaka', 0, ?, 0)
            RETURNING id
            """,
            (stok_kodu, stok_adi_temiz, birim_temiz, fiyat_val),
        )
        new_id = cur.lastrowid
        return int(new_id), stok_adi_temiz

    return None, stok_adi_temiz


def belgeyi_veritabanina_kaydet(
    belge_no,
    irsaliyeli,
    islem_tarihi,
    vade_tarihi,
    cari_id,
    cari_unvan,
    kalemler,
    kdv_orani,
    duzenlenen_id=None,
):
    cari_unvan_temiz = baslik_harfleri_buyut(cari_unvan) or "Genel Tedarikçi"
    hazir_kalemler = [
        {
            **k,
            "stok_adi": baslik_harfleri_buyut(k.get("stok_adi")),
        }
        for k in kalemler
    ]
    ara_toplam = sum(float(k["tutar"]) for k in hazir_kalemler)
    kdv_tutari = round(ara_toplam * (kdv_orani / 100.0), 2)
    genel_toplam = round(ara_toplam + kdv_tutari, 2)
    belge_turu = "İrsaliye" if irsaliyeli else "Alış Faturası"
    vade_str = vade_tarihi.strftime("%Y-%m-%d") if vade_tarihi else islem_tarihi.strftime("%Y-%m-%d")
    tarih_str = islem_tarihi.strftime("%Y-%m-%d")

    conn = get_connection()
    cur = conn.cursor()
    try:
        hedef_cari_id, hedef_cari_unvan = _cari_kaydi_al_veya_olustur(cur, cari_unvan_temiz)
        if hedef_cari_id is None and cari_id:
            cur.execute("SELECT id, COALESCE(unvan, ticari_unvan, cari_adi, '') AS unvan FROM public.cariler WHERE id = ?", (int(cari_id),))
            c_row = cur.fetchone()
            if c_row:
                hedef_cari_id = int(c_row["id"])
                hedef_cari_unvan = baslik_harfleri_buyut(c_row["unvan"])

        cozumlenen_kalemler = []
        for k in hazir_kalemler:
            s_id, s_ad = _stok_kaydi_al_veya_olustur(cur, k)
            cozumlenen_kalemler.append({**k, "stok_id": s_id, "stok_adi": s_ad})

        if duzenlenen_id is not None:
            _belge_etkilerini_geri_al(cur, duzenlenen_id)
            cur.execute("DELETE FROM public.stok_giris_kalemleri WHERE belge_id = ?", (duzenlenen_id,))
            cur.execute(
                """
                UPDATE public.stok_giris_belgeleri
                SET belge_no = ?, belge_turu = ?, tarih = ?, islem_tarihi = ?, vade_tarihi = ?,
                    cari_id = ?, cari_adi = ?, cari_unvan = ?,
                    kdv_haric_tutar = ?, ara_toplam = ?, kdv_orani = ?,
                    kdv_tutari = ?, genel_toplam = ?, durum = 'STOK İŞLENDİ'
                WHERE id = ?
                """,
                (
                    belge_no,
                    belge_turu,
                    tarih_str,
                    tarih_str,
                    vade_str,
                    hedef_cari_id,
                    hedef_cari_unvan,
                    hedef_cari_unvan,
                    round(ara_toplam, 2),
                    round(ara_toplam, 2),
                    kdv_orani,
                    kdv_tutari,
                    genel_toplam,
                    duzenlenen_id,
                ),
            )
            belge_id = duzenlenen_id
            mesaj_ek = "güncellendi"
        else:
            cur.execute(
                """
                INSERT INTO public.stok_giris_belgeleri (
                    belge_no, belge_turu, tarih, islem_tarihi, vade_tarihi,
                    cari_id, cari_adi, cari_unvan,
                    kdv_haric_tutar, ara_toplam, kdv_orani,
                    kdv_tutari, genel_toplam, durum, olusturma_zamani
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'STOK İŞLENDİ', ?)
                RETURNING id
                """,
                (
                    belge_no,
                    belge_turu,
                    tarih_str,
                    tarih_str,
                    vade_str,
                    hedef_cari_id,
                    hedef_cari_unvan,
                    hedef_cari_unvan,
                    round(ara_toplam, 2),
                    round(ara_toplam, 2),
                    kdv_orani,
                    kdv_tutari,
                    genel_toplam,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            belge_id = cur.lastrowid
            mesaj_ek = "kaydedildi"

        for k in cozumlenen_kalemler:
            cur.execute(
                """
                INSERT INTO public.stok_giris_kalemleri (
                    belge_id, stok_id, stok_kodu, stok_adi, birim, miktar,
                    birim_fiyat, alis_fiyati, tutar, satir_toplam
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    belge_id,
                    k["stok_id"],
                    k["stok_kodu"],
                    k["stok_adi"],
                    k["birim"],
                    float(k["miktar"]),
                    float(k["birim_fiyat"]),
                    float(k["birim_fiyat"]),
                    float(k["tutar"]),
                    float(k["tutar"]),
                ),
            )
            if k["stok_id"]:
                cur.execute(
                    """
                    UPDATE public.stok_kartlari
                    SET stok_adi = ?,
                        miktar = COALESCE(miktar, 0) + ?,
                        alis_fiyati = ?,
                        guncelleme_tarihi = NOW()
                    WHERE id = ?
                    """,
                    (k["stok_adi"], float(k["miktar"]), float(k["birim_fiyat"]), k["stok_id"]),
                )

        if hedef_cari_id:
            cur.execute(
                "UPDATE public.cariler SET bakiye = COALESCE(bakiye, 0) - ?, guncelleme_tarihi = NOW() WHERE id = ?",
                (genel_toplam, hedef_cari_id),
            )

        conn.commit()
        return True, f"{belge_no} başarıyla {mesaj_ek} ve stoklara işlendi."
    except Exception as exc:
        conn.rollback()
        hata = str(exc)
        if "unique" in hata.lower() or "duplicate" in hata.lower():
            return False, f"{belge_no} belge numarası zaten kayıtlı. Lütfen yeni numara girin."
        return False, f"Kayıt sırasında hata oluştu: {exc}"
    finally:
        conn.close()


def belgeyi_veritabanindan_sil(belge_id):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT belge_no FROM public.stok_giris_belgeleri WHERE id = ?", (belge_id,))
        row = cur.fetchone()
        belge_no = row["belge_no"] if row else "Belge"
        _belge_etkilerini_geri_al(cur, belge_id)
        cur.execute("DELETE FROM public.stok_giris_kalemleri WHERE belge_id = ?", (belge_id,))
        cur.execute("DELETE FROM public.stok_giris_belgeleri WHERE id = ?", (belge_id,))
        conn.commit()
        return True, f"{belge_no} silindi ve stok/cari etkileri geri alındı."
    except Exception as exc:
        conn.rollback()
        return False, f"Silme sırasında hata oluştu: {exc}"
    finally:
        conn.close()


def _belge_detay_icerigi_ciz(belge):
    cari_ad = baslik_harfleri_buyut(belge.get("cari_unvan") or "Genel Tedarikçi")
    belge_tur = belge.get("belge_turu") or "Alış Faturası"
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
<div style="color:#0f766e; font-weight:700;">{belge.get('durum') or 'STOK İŞLENDİ'}</div>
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
    def _belge_tam_ekran_dialog(belge):
        _belge_detay_icerigi_ciz(belge)


def belge_kalem_tam_ekran_ac(belge):
    if hasattr(st, "dialog"):
        _belge_tam_ekran_dialog(belge)
    else:
        st.session_state["giris_tam_ekran_belge"] = belge
        st.rerun()


def apply_styles():
    st.markdown(
        """
        <style>
        * {
            box-sizing: border-box !important;
        }
        html, body, .stApp {
            overflow-x: hidden !important;
            max-width: 100vw !important;
            background-color: #f4f6f8;
        }
        .main .block-container {
            max-width: 100% !important;
            padding-top: 0.75rem !important;
            padding-bottom: 2rem !important;
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
        }
        .sg-hero-box {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%);
            border-radius: 16px;
            padding: 15px 12px;
            color: #ffffff;
            margin-bottom: 12px;
            box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16);
            width: 100%;
            min-width: 0;
        }
        .sg-hero-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            align-items: center;
            gap: 6px;
            width: 100%;
            margin-top: 10px;
        }
        .sg-hero-col {
            text-align: center;
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 10px;
            padding: 8px 4px;
            min-width: 0;
        }
        .sg-hero-lbl {
            font-size: 10.5px;
            color: #ccfbf1;
            margin-bottom: 2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .sg-hero-val {
            font-size: 14px;
            font-weight: 700;
            letter-spacing: -0.2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .sg-header-bar {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 11px 14px;
            margin-bottom: 10px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
        }
        .sg-total-strip {
            background: #e9f2f4;
            border: 1px solid #c5dce0;
            border-radius: 10px;
            padding: 9px 10px;
            font-size: 12px;
            font-weight: 600;
            color: #0b4f5c;
            text-align: center;
            margin: 10px 0 12px 0;
            line-height: 1.45;
            word-break: break-word;
        }
        div.stButton > button[kind="primary"],
        div.stButton > button[data-testid="stBaseButton-primary"] {
            background-color: #164e63 !important;
            border-color: #164e63 !important;
            color: #ffffff !important;
            font-weight: 700 !important;
            opacity: 1 !important;
        }
        div.stButton > button[kind="primary"]:hover,
        div.stButton > button[data-testid="stBaseButton-primary"]:hover {
            background-color: #0f766e !important;
            border-color: #0f766e !important;
            color: #ffffff !important;
        }
        div.stButton > button[kind="secondary"],
        div.stButton > button[data-testid="stBaseButton-secondary"],
        div.stButton > button:disabled {
            background-color: #ffffff !important;
            border-color: #cbd5e1 !important;
            color: #0f172a !important;
            font-weight: 600 !important;
            opacity: 1 !important;
        }
        div.stButton > button:disabled {
            color: #94a3b8 !important;
            cursor: not-allowed !important;
        }
        .ozet-tablo-wrap {
            width: 100%;
            overflow-x: auto;
            border-radius: 10px;
            border: 1px solid #e2e8f0;
            background: #ffffff;
            margin-top: 8px;
            box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08);
            -webkit-overflow-scrolling: touch;
        }
        .ozet-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 13px;
            background: #ffffff;
        }
        .ozet-tablo thead tr {
            background-color: #164e63;
            color: #ffffff;
            text-align: left;
        }
        .ozet-tablo th,
        .ozet-tablo td {
            padding: 8px 10px;
            border-bottom: 1px solid #f1f5f9;
            white-space: nowrap;
            color: #0f172a;
        }
        .ozet-tablo th {
            color: #ffffff;
            font-weight: 700;
        }
        .ozet-tablo tbody tr {
            background-color: #ffffff;
        }
        .ozet-tablo tbody tr:nth-child(even) {
            background-color: #f8fafc;
        }
        .ozet-tablo tbody tr:hover {
            background-color: #f0fdfa;
        }
        .ozet-tablo tbody tr:last-child td {
            border-bottom: none;
        }
        .ozet-liste-ozet-kutu {
            margin-top: 10px;
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 10px 12px;
            display: flex;
            justify-content: flex-end;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
        }
        .num-col {
            text-align: right !important;
            font-variant-numeric: tabular-nums;
        }
        .kat-rozet {
            background: #e0f2fe;
            color: #0369a1;
            font-size: 11px;
            font-weight: 700;
            padding: 3px 10px;
            border-radius: 99px;
            white-space: nowrap;
        }
        div[class*="st-key-kart_duzenle_"],
        div[class*="st-key-kart_tam_ekran_"],
        div[class*="st-key-giris_kamera_btn_"] {
            display: flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
            margin-top: 0 !important;
            padding-right: 0px !important;
            max-width: 100% !important;
        }
        div[class*="st-key-kart_duzenle_"] button,
        div[class*="st-key-kart_tam_ekran_"] button,
        div[class*="st-key-giris_kamera_btn_"] button {
            background-color: #f8fafc !important;
            border: 1px solid #cbd5e1 !important;
            border-radius: 10px !important;
            padding: 6px 6px !important;
            min-height: 36px !important;
            height: 36px !important;
            font-size: 14px !important;
            line-height: 1 !important;
            width: 34px !important;
            min-width: 34px !important;
            max-width: 34px !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
        }
        div[class*="st-key-kart_duzenle_"] button:hover,
        div[class*="st-key-kart_tam_ekran_"] button:hover,
        div[class*="st-key-giris_kamera_btn_"] button:hover {
            background-color: #e0f2fe !important;
            border-color: #0284c7 !important;
        }
        div[class*="st-key-giris_klm_duz_"] {
            display: flex !important;
            justify-content: flex-end !important;
            align-items: flex-start !important;
            margin-top: 0 !important;
            padding-right: 0px !important;
            max-width: 100% !important;
        }
        div[class*="st-key-giris_klm_duz_"] button {
            background-color: #f8fafc !important;
            border: 1px solid #cbd5e1 !important;
            border-radius: 10px !important;
            padding: 6px 6px !important;
            min-height: 36px !important;
            height: 36px !important;
            max-height: 36px !important;
            font-size: 14px !important;
            line-height: 1 !important;
            width: 34px !important;
            min-width: 34px !important;
            max-width: 34px !important;
            flex: 0 0 34px !important;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
        }
        div[class*="st-key-giris_klm_duz_"] button:hover {
            background-color: #e0f2fe !important;
            border-color: #0284c7 !important;
        }
        .sg-item-row {
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 8px 10px;
            margin-bottom: 6px;
            font-size: 12px;
            color: #1e293b;
            min-width: 0;
            word-break: break-word;
        }
        div[data-testid="stTextInput"] input,
        div[data-testid="stNumberInput"] input,
        div[data-baseweb="select"] > div,
        div[data-baseweb="select"] span,
        label {
            min-width: 0 !important;
        }
        div[data-baseweb="select"] span {
            overflow: hidden !important;
            text-overflow: ellipsis !important;
        }
        div[class*="st-key-giris_kamera_btn_"] button {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%) !important;
            border: 1px solid #115e59 !important;
            border-radius: 10px !important;
            color: #ffffff !important;
            width: 42px !important;
            min-width: 42px !important;
            max-width: 42px !important;
            height: 42px !important;
            min-height: 42px !important;
            padding: 0 !important;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            cursor: pointer !important;
            box-shadow: 0 3px 8px rgba(15, 118, 110, 0.25) !important;
            transition: all 0.2s ease !important;
            position: relative !important;
        }
        div[class*="st-key-giris_kamera_btn_"] button:hover {
            background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%) !important;
            transform: translateY(-1px) !important;
            box-shadow: 0 5px 12px rgba(15, 118, 110, 0.35) !important;
            border-color: #0d9488 !important;
        }
        div[class*="st-key-giris_kamera_btn_"] button p {
            font-size: 0 !important;
        }
        div[class*="st-key-giris_kamera_btn_"] button::after {
            content: "" !important;
            width: 22px !important;
            height: 22px !important;
            background-image: url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke="%23ffffff" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M6.827 6.175A2.31 2.31 0 0 1 5.186 7.23c-.38.054-.757.112-1.134.175C2.999 7.58 2.25 8.507 2.25 9.574V18a2.25 2.25 0 0 0 2.25 2.25h15A2.25 2.25 0 0 0 21.75 18V9.574c0-1.067-.75-1.994-1.802-2.169a47.865 47.865 0 0 0-1.134-.175 2.31 2.31 0 0 1-1.64-1.055l-.822-1.316a2.192 2.192 0 0 0-1.736-1.039 48.774 48.774 0 0 0-5.232 0 2.192 2.192 0 0 0-1.736 1.039l-.821 1.316Z"/><path stroke-linecap="round" stroke-linejoin="round" d="M16.5 12.75a4.5 4.5 0 1 1-9 0 4.5 4.5 0 0 1 9 0ZM12 12v.008H12V12Z"/><path stroke-linecap="round" stroke-linejoin="round" d="M3 10.5h2.5M18.5 10.5h2.5M6 14v2M18 14v2"/></svg>') !important;
            background-size: contain !important;
            background-repeat: no-repeat !important;
            background-position: center !important;
            display: block !important;
        }
        @media screen and (max-width: 480px) {
            .main .block-container {
                padding-left: 6px !important;
                padding-right: 6px !important;
                padding-top: 8px !important;
            }
            [data-testid="stHorizontalBlock"] {
                display: flex !important;
                flex-direction: row !important;
                flex-wrap: nowrap !important;
                gap: 4px !important;
                width: 100% !important;
            }
            [data-testid="stHorizontalBlock"] > div {
                flex: 1 1 0 !important;
                min-width: 0 !important;
            }
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-kart_duzenle_"]),
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-kart_tam_ekran_"]),
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-giris_kamera_btn_"]) {
                flex: 0 0 auto !important;
                min-width: 34px !important;
            }
            div[class*="st-key-kart_duzenle_"] button,
            div[class*="st-key-kart_tam_ekran_"] button,
            div[class*="st-key-giris_kamera_btn_"] button {
                width: 32px !important;
                min-width: 32px !important;
                max-width: 32px !important;
                font-size: 12px !important;
                padding: 4px !important;
            }
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-giris_klm_duz_"]) {
                flex: 0 0 auto !important;
                min-width: 34px !important;
            }
            div[class*="st-key-giris_klm_duz_"] button {
                width: 32px !important;
                min-width: 32px !important;
                max-width: 32px !important;
                min-height: 36px !important;
                height: 36px !important;
                max-height: 36px !important;
                font-size: 12px !important;
                padding: 4px !important;
                line-height: 1 !important;
                border-radius: 10px !important;
            }
            .sg-hero-box {
                padding: 11px 8px !important;
                border-radius: 12px !important;
            }
            .sg-hero-lbl {
                font-size: 9px !important;
            }
            .sg-hero-val {
                font-size: 11.5px !important;
            }
            .sg-header-bar {
                padding: 8px 10px !important;
                font-size: 11px !important;
            }
            .sg-total-strip {
                font-size: 11px !important;
                padding: 8px 7px !important;
            }
            .kat-rozet {
                font-size: 9px !important;
                padding: 2px 6px !important;
            }
            .ozet-tablo {
                min-width: 680px !important;
                font-size: 10px !important;
            }
            .ozet-tablo th,
            .ozet-tablo td {
                padding: 5px 6px !important;
            }
            div[data-testid="stTextInput"] input,
            div[data-testid="stNumberInput"] input,
            div[data-baseweb="select"] > div {
                font-size: 12px !important;
            }
            div.stButton > button:not([data-testid="stBaseButton-secondary"] [class*="kart_duzenle"]):not([data-testid="stBaseButton-secondary"] [class*="kart_tam_ekran"]):not([data-testid="stBaseButton-secondary"] [class*="giris_kamera_btn"]) {
                width: 100% !important;
                min-width: 0 !important;
                font-size: 10px !important;
                padding: 6px 2px !important;
                white-space: nowrap !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def fatura_giris_ekrani_bileseni():
    init_db()
    apply_styles()

    if "giris_form_rev" not in st.session_state:
        st.session_state["giris_form_rev"] = 0
    if "giris_kalemler" not in st.session_state:
        st.session_state["giris_kalemler"] = []
    if "giris_irsaliyeli" not in st.session_state:
        st.session_state["giris_irsaliyeli"] = False
    if "giris_secili_id" not in st.session_state:
        st.session_state["giris_secili_id"] = None
    if "giris_secili_cari_id" not in st.session_state:
        st.session_state["giris_secili_cari_id"] = None
    if "giris_secili_stok_id" not in st.session_state:
        st.session_state["giris_secili_stok_id"] = None
    if "giris_duzenlenen_kalem_idx" not in st.session_state:
        st.session_state["giris_duzenlenen_kalem_idx"] = None
    if "giris_tam_ekran_belge" not in st.session_state:
        st.session_state["giris_tam_ekran_belge"] = None
    if "giris_liste_filtre" not in st.session_state:
        st.session_state["giris_liste_filtre"] = ""
    if "giris_arama_temizle_bekliyor" not in st.session_state:
        st.session_state["giris_arama_temizle_bekliyor"] = False
    if "giris_tur_filtre_kalici" not in st.session_state:
        st.session_state["giris_tur_filtre_kalici"] = "Tüm Türler"
    if "giris_gorunum_kalici" not in st.session_state:
        st.session_state["giris_gorunum_kalici"] = "Mobil Kartlar"

    if st.session_state.get("giris_tam_ekran_belge") and not hasattr(st, "dialog"):
        with st.container(border=True):
            b_sol, b_sag = st.columns([5.2, 1.4], gap="small")
            with b_sol:
                st.markdown("### 🖥️ Belge Kalemleri & Detayı")
            with b_sag:
                if st.button("✖ Kapat", key="giris_tam_ekran_kapat", use_container_width=True):
                    st.session_state["giris_tam_ekran_belge"] = None
                    st.rerun()
            _belge_detay_icerigi_ciz(st.session_state["giris_tam_ekran_belge"])

    if "giris_pending_kalemler" in st.session_state:
        st.session_state["giris_kalemler"] = st.session_state.pop("giris_pending_kalemler")
    if "giris_pending_irsaliyeli" in st.session_state:
        st.session_state["giris_irsaliyeli"] = st.session_state.pop("giris_pending_irsaliyeli")
    if "giris_pending_secili_id" in st.session_state:
        st.session_state["giris_secili_id"] = st.session_state.pop("giris_pending_secili_id")
    if "giris_pending_rev_inc" in st.session_state:
        st.session_state["giris_form_rev"] += int(st.session_state.pop("giris_pending_rev_inc"))
    if "giris_pending_urun_adi" in st.session_state:
        _rev = int(st.session_state.get("giris_form_rev", 0))
        _ocr_urun = str(st.session_state.pop("giris_pending_urun_adi") or "").strip()
        if _ocr_urun:
            st.session_state[f"giris_urun_ara_{_rev}"] = _ocr_urun

    ocr_param = st.query_params.get("ocr")
    if ocr_param:
        try:
            padded = str(ocr_param).replace("-", "+").replace("_", "/")
            padded += "=" * ((4 - len(padded) % 4) % 4)
            ocr_veri = json.loads(base64.b64decode(padded).decode("utf-8"))
            ocr_ts = str(ocr_veri.get("ts") or "")
            if ocr_ts and ocr_ts != st.session_state.get("giris_son_ocr_ts"):
                st.session_state["giris_son_ocr_ts"] = ocr_ts
                _rev = int(st.session_state.get("giris_form_rev", 0))
                if ocr_veri.get("belgeNo"):
                    st.session_state[f"giris_belge_no_input_{_rev}"] = str(ocr_veri["belgeNo"]).strip()
                if ocr_veri.get("cari"):
                    st.session_state[f"giris_cari_ara_{_rev}"] = baslik_harfleri_buyut(ocr_veri["cari"])
                if ocr_veri.get("urun"):
                    st.session_state[f"giris_urun_ara_{_rev}"] = baslik_harfleri_buyut(ocr_veri["urun"])
                if ocr_veri.get("miktar"):
                    st.session_state[f"giris_miktar_input_{_rev}"] = str(ocr_veri["miktar"]).strip()
                if ocr_veri.get("birim"):
                    st.session_state[f"giris_birim_sec_{_rev}"] = normalize_birim(ocr_veri["birim"])
                if ocr_veri.get("fiyat"):
                    st.session_state[f"giris_fiyat_input_{_rev}"] = str(ocr_veri["fiyat"]).strip()
                if ocr_veri.get("kdv"):
                    st.session_state[f"giris_kdv_sec_{_rev}"] = re.sub(r"\D", "", str(ocr_veri["kdv"]))[:2]
                st.query_params.pop("ocr", None)
                st.rerun()
        except Exception:
            st.query_params.pop("ocr", None)

    def formu_temizle():
        yeni_rev = st.session_state["giris_form_rev"] + 1
        irs_mod = bool(st.session_state.get("giris_irsaliyeli", False))
        st.session_state["giris_form_rev"] = yeni_rev
        st.session_state["giris_secili_id"] = None
        st.session_state["giris_secili_cari_id"] = None
        st.session_state["giris_secili_stok_id"] = None
        st.session_state["giris_kalemler"] = []
        st.session_state["giris_duzenlenen_kalem_idx"] = None
        st.session_state[f"giris_belge_no_input_{yeni_rev}"] = sonraki_belge_no(irs_mod)
        st.session_state[f"giris_islem_tar_{yeni_rev}"] = date.today()
        st.session_state[f"giris_cari_ara_{yeni_rev}"] = ""
        st.session_state[f"giris_urun_ara_{yeni_rev}"] = ""
        st.session_state[f"giris_miktar_input_{yeni_rev}"] = ""
        st.session_state[f"giris_birim_sec_{yeni_rev}"] = "m²"
        st.session_state[f"giris_fiyat_input_{yeni_rev}"] = ""
        st.session_state[f"giris_kdv_sec_{yeni_rev}"] = ""
        st.session_state[f"giris_en_input_{yeni_rev}"] = ""
        st.session_state[f"giris_boy_input_{yeni_rev}"] = ""
        st.session_state[f"giris_adet_input_{yeni_rev}"] = ""

    def belgeyi_forma_aktar(belge_id):
        belge_row, kalemler = get_belge_detay(belge_id)
        if not belge_row:
            return
        yeni_rev = st.session_state["giris_form_rev"] + 1
        irs_mod = str(belge_row.get("belge_turu") or "") == "İrsaliye"
        st.session_state["giris_form_rev"] = yeni_rev
        st.session_state["giris_secili_id"] = int(belge_row["id"])
        st.session_state["giris_irsaliyeli"] = irs_mod
        st.session_state["giris_duzenlenen_kalem_idx"] = None

        if belge_row.get("islem_tarihi"):
            try:
                st.session_state[f"giris_islem_tar_{yeni_rev}"] = datetime.strptime(
                    str(belge_row["islem_tarihi"])[:10], "%Y-%m-%d"
                ).date()
            except ValueError:
                st.session_state[f"giris_islem_tar_{yeni_rev}"] = date.today()
        else:
            st.session_state[f"giris_islem_tar_{yeni_rev}"] = date.today()

        cari_listesi = get_cariler()
        eslesen_cari = None
        for cari in cari_listesi:
            if belge_row.get("cari_id") and cari["id"] == belge_row["cari_id"]:
                eslesen_cari = cari
                break
            if belge_row.get("cari_unvan") and tr_lower(cari["unvan"]) == tr_lower(belge_row["cari_unvan"]):
                eslesen_cari = cari
                break

        st.session_state["giris_secili_cari_id"] = int(eslesen_cari["id"]) if eslesen_cari else None
        st.session_state[f"giris_cari_ara_{yeni_rev}"] = baslik_harfleri_buyut(
            eslesen_cari["unvan"] if eslesen_cari else (belge_row.get("cari_unvan") or "")
        )

        st.session_state["giris_kalemler"] = [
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
        ilk_kalem = kalemler[0] if kalemler else None

        stoklar = get_stoklar()
        eslesen_stok = None
        if ilk_kalem:
            for stok in stoklar:
                if ilk_kalem.get("stok_id") and stok["id"] == ilk_kalem["stok_id"]:
                    eslesen_stok = stok
                    break
                if tr_lower(stok["stok_adi"]) == tr_lower(ilk_kalem.get("stok_adi") or ""):
                    eslesen_stok = stok
                    break

        st.session_state["giris_secili_stok_id"] = int(eslesen_stok["id"]) if eslesen_stok else None
        st.session_state[f"giris_urun_ara_{yeni_rev}"] = baslik_harfleri_buyut(
            eslesen_stok["stok_adi"] if eslesen_stok else (ilk_kalem.get("stok_adi") if ilk_kalem else "")
        )

        ilk_birim = normalize_birim(ilk_kalem["birim"]) if ilk_kalem else "m²"
        ilk_miktar = sayiyi_metne_cevir(ilk_kalem["miktar"]) if ilk_kalem else ""
        ilk_fiyat = sayiyi_metne_cevir(ilk_kalem["birim_fiyat"]) if ilk_kalem else ""

        st.session_state[f"giris_belge_no_input_{yeni_rev}"] = str(belge_row.get("belge_no") or "")
        st.session_state[f"giris_miktar_input_{yeni_rev}"] = ilk_miktar
        st.session_state[f"giris_birim_sec_{yeni_rev}"] = ilk_birim
        st.session_state[f"giris_fiyat_input_{yeni_rev}"] = ilk_fiyat
        kdv_val = float(belge_row.get("kdv_orani") or 0.0)
        st.session_state[f"giris_kdv_sec_{yeni_rev}"] = str(int(kdv_val)) if kdv_val.is_integer() and kdv_val > 0 else (sayiyi_metne_cevir(kdv_val) if kdv_val else "")
        st.session_state[f"giris_en_input_{yeni_rev}"] = ""
        st.session_state[f"giris_boy_input_{yeni_rev}"] = ""
        st.session_state[f"giris_adet_input_{yeni_rev}"] = ""

    rev = st.session_state["giris_form_rev"]
    k_belge_no = f"giris_belge_no_input_{rev}"
    k_islem_tar = f"giris_islem_tar_{rev}"
    k_cari_ara = f"giris_cari_ara_{rev}"
    k_urun_ara = f"giris_urun_ara_{rev}"
    k_miktar = f"giris_miktar_input_{rev}"
    k_birim = f"giris_birim_sec_{rev}"
    k_fiyat = f"giris_fiyat_input_{rev}"
    k_kdv = f"giris_kdv_sec_{rev}"
    k_en = f"giris_en_input_{rev}"
    k_boy = f"giris_boy_input_{rev}"
    k_adet = f"giris_adet_input_{rev}"

    if k_belge_no not in st.session_state:
        st.session_state[k_belge_no] = sonraki_belge_no(st.session_state["giris_irsaliyeli"])
    if k_islem_tar not in st.session_state:
        st.session_state[k_islem_tar] = date.today()
    if k_cari_ara not in st.session_state:
        st.session_state[k_cari_ara] = ""
    if k_urun_ara not in st.session_state:
        st.session_state[k_urun_ara] = ""
    if k_miktar not in st.session_state:
        st.session_state[k_miktar] = ""
    if k_birim not in st.session_state:
        st.session_state[k_birim] = "m²"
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

    if "giris_pending_belge_no" in st.session_state:
        st.session_state[k_belge_no] = st.session_state.pop("giris_pending_belge_no")
    if "giris_pending_miktar" in st.session_state:
        st.session_state[k_miktar] = st.session_state.pop("giris_pending_miktar")
    if "giris_pending_birim" in st.session_state:
        st.session_state[k_birim] = normalize_birim(st.session_state.pop("giris_pending_birim"))
    if "giris_pending_fiyat" in st.session_state:
        st.session_state[k_fiyat] = st.session_state.pop("giris_pending_fiyat")

    if "giris_bildirim" in st.session_state and st.session_state["giris_bildirim"]:
        tur, mesaj = st.session_state.pop("giris_bildirim")
        if tur == "ok":
            st.success(mesaj)
        elif tur == "warn":
            st.warning(mesaj)
        else:
            st.error(mesaj)

    bugun_giris, belge_adedi, genel_toplam, tum_belgeler = get_ozet_ve_gecmis()
    duzenleme_aktif = bool(st.session_state.get("giris_secili_id"))
    kaydet_primary = not duzenleme_aktif
    duzenle_primary = duzenleme_aktif
    sil_primary = duzenleme_aktif
    duzenle_pasif = not duzenleme_aktif

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">📥 Stok Giriş / İrsaliye & Alış Faturası</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Belge girişi, stok ekleme ve tedarikçi hareketleri</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{belge_adedi}<br><span style="font-size:10px; font-weight:400;">Belge</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Bugün Giriş</div><div class="sg-hero-val">₺ {format_tr(bugun_giris)}</div></div>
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
        c_head, c_tog, c_cam = st.columns([1.35, 1.0, 0.35], gap="small")
        with c_head:
            baslik_metni = "✏️ Düzenleme" if duzenleme_aktif else "Stok Girişi"
            st.markdown(f"#### {baslik_metni}")
        with c_tog:
            onceki_mod = bool(st.session_state["giris_irsaliyeli"])
            yeni_mod = st.toggle("İrsaliyeli Giriş", value=onceki_mod, key=f"giris_irsaliye_toggle_{rev}")
            if yeni_mod != onceki_mod:
                st.session_state["giris_irsaliyeli"] = yeni_mod
                if not duzenleme_aktif:
                    st.session_state[k_belge_no] = sonraki_belge_no(yeni_mod)
                st.rerun()
        with c_cam:
            st.button(
                "📸",
                key=f"giris_kamera_btn_{rev}",
                use_container_width=True,
                help="Belge / Fatura Fotoğrafı Çek ve Tara (OCR)",
            )

        c1, c2 = st.columns([1.1, 1.1], gap="small")
        with c1:
            belge_no = st.text_input("Fiş / Fatura No", key=k_belge_no)
        with c2:
            islem_tarihi = st.date_input(
                "İşlem Tarihi",
                format="DD.MM.YYYY",
                key=k_islem_tar,
            )

        cariler = get_cariler()
        stoklar = get_stoklar()

        col_ted, col_urn = st.columns(2, gap="small")
        with col_ted:
            cari_ara_val = st.text_input(
                "Tedarikçi / Cari",
                placeholder="",
                key=k_cari_ara,
            )
        with col_urn:
            urun_ara_val = st.text_input(
                "Ürün Adı",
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
        st.session_state["giris_secili_cari_id"] = int(secili_cari["id"]) if secili_cari else None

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
        st.session_state["giris_secili_stok_id"] = secili_stok_id

        with st.expander("📐 Ölçü Gir (Opsiyonel - En × Boy × Adet)", expanded=False):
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
            st.caption(f"Hesaplanan Alan: **{sayiyi_metne_cevir(hesaplanan_m2)} m²**")
            if st.button("Hesaplanan m² Değerini Miktara Aktar", use_container_width=True, key=f"giris_m2_aktar_{rev}"):
                st.session_state["giris_pending_miktar"] = sayiyi_metne_cevir(hesaplanan_m2)
                st.rerun()

        k1, k2, k3, k4 = st.columns([1.0, 0.95, 1.15, 1.0])
        with k1:
            miktar_str = st.text_input("Miktar", placeholder="0,00", key=k_miktar)
        with k2:
            birim_str = st.selectbox("Birim", BIRIM_SECENEKLERI, key=k_birim)
        with k3:
            fiyat_str = st.text_input("Alış Fiyat(₺)", placeholder="0,00", key=k_fiyat)
        with k4:
            kdv_str = st.text_input("KDV (%)", placeholder="0,00", key=k_kdv)

        kdv_temiz = re.sub(r"\D", "", str(kdv_str or ""))[:2]
        kdv_orani = float(kdv_temiz) if kdv_temiz else 0.0
        duz_kalem_idx = st.session_state.get("giris_duzenlenen_kalem_idx")

        if duz_kalem_idx is not None and 0 <= duz_kalem_idx < len(st.session_state["giris_kalemler"]):
            st.info(f"Kalem #{duz_kalem_idx + 1} düzenleniyor. Güncellemek için aşağıdaki butona basın.")
            ke_col1, ke_col2 = st.columns(2, gap="small")
            with ke_col1:
                if st.button("✔ Kalemi Güncelle", type="primary", use_container_width=True, key=f"giris_kalem_guncelle_btn_{rev}"):
                    if not urun_sorgu:
                        st.error("Lütfen ürün adını girin.")
                    else:
                        miktar_val = metni_sayiya_cevir(miktar_str)
                        fiyat_val = metni_sayiya_cevir(fiyat_str)
                        birim_temiz = normalize_birim(birim_str or (secili_stok.get("birim") if secili_stok else "m²"))
                        if miktar_val <= 0:
                            st.error("Miktar sıfırdan büyük olmalıdır.")
                        else:
                            st.session_state["giris_kalemler"][duz_kalem_idx] = {
                                "stok_id": secili_stok["id"] if secili_stok else None,
                                "stok_kodu": secili_stok["stok_kodu"] if secili_stok else "",
                                "stok_adi": urun_sorgu,
                                "birim": birim_temiz,
                                "miktar": miktar_val,
                                "birim_fiyat": fiyat_val,
                                "tutar": round(miktar_val * fiyat_val, 2),
                            }
                            st.session_state["giris_duzenlenen_kalem_idx"] = None
                            st.session_state["giris_pending_miktar"] = ""
                            st.session_state["giris_pending_fiyat"] = ""
                            st.rerun()
            with ke_col2:
                if st.button("İptal", type="secondary", use_container_width=True, key=f"giris_kalem_iptal_btn_{rev}"):
                    st.session_state["giris_duzenlenen_kalem_idx"] = None
                    st.rerun()
        else:
            if st.button(
                "+ Kalem Ekle",
                type="primary",
                disabled=duzenleme_aktif,
                use_container_width=True,
                key=f"giris_kalem_ekle_btn_{rev}",
            ):
                if not urun_sorgu:
                    st.error("Lütfen ürün adını girin.")
                else:
                    miktar_val = metni_sayiya_cevir(miktar_str)
                    fiyat_val = metni_sayiya_cevir(fiyat_str)
                    birim_temiz = normalize_birim(birim_str or (secili_stok.get("birim") if secili_stok else "m²"))
                    if miktar_val <= 0:
                        st.error("Miktar sıfırdan büyük olmalıdır.")
                    else:
                        tutar_val = round(miktar_val * fiyat_val, 2)
                        st.session_state["giris_kalemler"].append(
                            {
                                "stok_id": secili_stok["id"] if secili_stok else None,
                                "stok_kodu": secili_stok["stok_kodu"] if secili_stok else "",
                                "stok_adi": urun_sorgu,
                                "birim": birim_temiz,
                                "miktar": miktar_val,
                                "birim_fiyat": fiyat_val,
                                "tutar": tutar_val,
                            }
                        )
                        st.session_state["giris_pending_miktar"] = ""
                        st.rerun()

        kalemler = st.session_state["giris_kalemler"]
        if kalemler:
            st.markdown("**Belge Kalemleri**")
            for idx, klm in enumerate(kalemler):
                rk1, rk2 = st.columns([7.5, 1.0], gap="small")
                with rk1:
                    st.markdown(
                        f'<div class="sg-item-row"><b>{baslik_harfleri_buyut(klm["stok_adi"])}</b><br>'
                        f'{format_tr(klm["miktar"])} {klm["birim"]} × ₺ {format_tr(klm["birim_fiyat"])} = '
                        f'<b>₺ {format_tr(klm["tutar"])}</b></div>',
                        unsafe_allow_html=True,
                    )
                with rk2:
                    if st.button("✏️", key=f"giris_klm_duz_{idx}_{rev}", use_container_width=False, help="Kalemi düzenle"):
                        yeni_rev = st.session_state["giris_form_rev"] + 1
                        st.session_state["giris_form_rev"] = yeni_rev
                        st.session_state["giris_duzenlenen_kalem_idx"] = idx
                        st.session_state[f"giris_belge_no_input_{yeni_rev}"] = belge_no
                        st.session_state[f"giris_islem_tar_{yeni_rev}"] = islem_tarihi
                        st.session_state[f"giris_cari_ara_{yeni_rev}"] = cari_sorgu
                        st.session_state[f"giris_kdv_sec_{yeni_rev}"] = kdv_temiz
                        st.session_state[f"giris_en_input_{yeni_rev}"] = ""
                        st.session_state[f"giris_boy_input_{yeni_rev}"] = ""
                        st.session_state[f"giris_adet_input_{yeni_rev}"] = ""

                        eslesen_k_stok = None
                        for s_row in stoklar:
                            if klm.get("stok_id") and s_row["id"] == klm["stok_id"]:
                                eslesen_k_stok = s_row
                                break
                            if tr_lower(s_row["stok_adi"]) == tr_lower(klm.get("stok_adi") or ""):
                                eslesen_k_stok = s_row
                                break
                        st.session_state["giris_secili_stok_id"] = int(eslesen_k_stok["id"]) if eslesen_k_stok else None
                        st.session_state[f"giris_urun_ara_{yeni_rev}"] = baslik_harfleri_buyut(
                            eslesen_k_stok["stok_adi"] if eslesen_k_stok else (klm.get("stok_adi") or "")
                        )
                        st.session_state[f"giris_miktar_input_{yeni_rev}"] = sayiyi_metne_cevir(klm["miktar"])
                        st.session_state[f"giris_birim_sec_{yeni_rev}"] = normalize_birim(klm["birim"])
                        st.session_state[f"giris_fiyat_input_{yeni_rev}"] = sayiyi_metne_cevir(klm["birim_fiyat"])
                        st.rerun()

        ara_toplam = sum(float(k["tutar"]) for k in kalemler)
        kdv_tutari = round(ara_toplam * (kdv_orani / 100.0), 2)
        belge_genel_toplam = round(ara_toplam + kdv_tutari, 2)

        st.markdown(
            f'<div class="sg-total-strip">'
            f'Ara Toplam: ₺ {format_tr(ara_toplam)} | KDV (%{format_tr(kdv_orani)}): ₺ {format_tr(kdv_tutari)} | '
            f'Genel Toplam: ₺ {format_tr(belge_genel_toplam)}'
            f'</div>',
            unsafe_allow_html=True,
        )

        satir1_col1, satir1_col2 = st.columns(2, gap="small")
        satir2_col1, satir2_col2 = st.columns(2, gap="small")

        with satir1_col1:
            if st.button(
                "💾 Kaydet",
                type="primary" if kaydet_primary else "secondary",
                disabled=duzenleme_aktif,
                use_container_width=True,
                key=f"giris_kaydet_btn_{rev}",
            ):
                temiz_belge_no = str(belge_no or "").strip() or sonraki_belge_no(
                    st.session_state["giris_irsaliyeli"]
                )
                if not kalemler:
                    st.error("Kaydetmek için en az bir stok kalemi ekleyin.")
                else:
                    cari_adi_kayit = cari_sorgu or "Genel Tedarikçi"
                    ok, msg = belgeyi_veritabanina_kaydet(
                        belge_no=temiz_belge_no,
                        irsaliyeli=st.session_state["giris_irsaliyeli"],
                        islem_tarihi=islem_tarihi,
                        vade_tarihi=islem_tarihi,
                        cari_id=secili_cari["id"] if secili_cari else None,
                        cari_unvan=cari_adi_kayit,
                        kalemler=kalemler,
                        kdv_orani=kdv_orani,
                        duzenlenen_id=None,
                    )
                    if ok:
                        formu_temizle()
                        st.session_state["giris_bildirim"] = ("ok", msg)
                        st.rerun()
                    else:
                        st.error(msg)

        with satir1_col2:
            if st.button(
                "✏️ Düzenle",
                type="primary" if duzenle_primary else "secondary",
                disabled=duzenle_pasif,
                use_container_width=True,
                key=f"giris_duzenle_btn_{rev}",
            ):
                temiz_belge_no = str(belge_no or "").strip()
                guncel_kalemler = [dict(k) for k in kalemler]

                miktar_val_duz = metni_sayiya_cevir(miktar_str)
                fiyat_val_duz = metni_sayiya_cevir(fiyat_str)
                birim_temiz_duz = normalize_birim(
                    birim_str or (secili_stok.get("birim") if secili_stok else "m²")
                )

                if duz_kalem_idx is not None and 0 <= duz_kalem_idx < len(guncel_kalemler):
                    if urun_sorgu and miktar_val_duz > 0:
                        guncel_kalemler[duz_kalem_idx] = {
                            "stok_id": secili_stok["id"] if secili_stok else guncel_kalemler[duz_kalem_idx].get("stok_id"),
                            "stok_kodu": secili_stok["stok_kodu"] if secili_stok else guncel_kalemler[duz_kalem_idx].get("stok_kodu", ""),
                            "stok_adi": urun_sorgu,
                            "birim": birim_temiz_duz,
                            "miktar": miktar_val_duz,
                            "birim_fiyat": fiyat_val_duz,
                            "tutar": round(miktar_val_duz * fiyat_val_duz, 2),
                        }
                elif guncel_kalemler and miktar_val_duz > 0:
                    guncel_kalemler[0] = {
                        "stok_id": secili_stok["id"] if secili_stok else guncel_kalemler[0].get("stok_id"),
                        "stok_kodu": secili_stok["stok_kodu"] if secili_stok else guncel_kalemler[0].get("stok_kodu", ""),
                        "stok_adi": urun_sorgu or guncel_kalemler[0].get("stok_adi", ""),
                        "birim": birim_temiz_duz,
                        "miktar": miktar_val_duz,
                        "birim_fiyat": fiyat_val_duz,
                        "tutar": round(miktar_val_duz * fiyat_val_duz, 2),
                    }
                elif not guncel_kalemler and urun_sorgu and miktar_val_duz > 0:
                    guncel_kalemler.append(
                        {
                            "stok_id": secili_stok["id"] if secili_stok else None,
                            "stok_kodu": secili_stok["stok_kodu"] if secili_stok else "",
                            "stok_adi": urun_sorgu,
                            "birim": birim_temiz_duz,
                            "miktar": miktar_val_duz,
                            "birim_fiyat": fiyat_val_duz,
                            "tutar": round(miktar_val_duz * fiyat_val_duz, 2),
                        }
                    )

                if not temiz_belge_no:
                    st.error("Belge / İrsaliye numarası boş bırakılamaz.")
                elif not guncel_kalemler:
                    st.error("Güncellemek için en az bir stok kalemi ekleyin veya geçerli miktar girin.")
                else:
                    cari_adi_kayit = cari_sorgu or "Genel Tedarikçi"
                    ok, msg = belgeyi_veritabanina_kaydet(
                        belge_no=temiz_belge_no,
                        irsaliyeli=st.session_state["giris_irsaliyeli"],
                        islem_tarihi=islem_tarihi,
                        vade_tarihi=islem_tarihi,
                        cari_id=secili_cari["id"] if secili_cari else None,
                        cari_unvan=cari_adi_kayit,
                        kalemler=guncel_kalemler,
                        kdv_orani=kdv_orani,
                        duzenlenen_id=st.session_state["giris_secili_id"],
                    )
                    if ok:
                        formu_temizle()
                        st.session_state["giris_bildirim"] = ("ok", msg)
                        st.rerun()
                    else:
                        st.error(msg)

        with satir2_col1:
            if st.button(
                "🗑️ Sil",
                type="primary" if sil_primary else "secondary",
                disabled=duzenle_pasif,
                use_container_width=True,
                key=f"giris_sil_btn_{rev}",
            ):
                ok, msg = belgeyi_veritabanindan_sil(st.session_state["giris_secili_id"])
                if ok:
                    formu_temizle()
                    st.session_state["giris_bildirim"] = ("warn", msg)
                    st.rerun()
                else:
                    st.error(msg)

        with satir2_col2:
            if st.button(
                "🧹 Temizle",
                type="secondary",
                use_container_width=True,
                key=f"giris_temizle_btn_{rev}",
            ):
                formu_temizle()
                st.rerun()

    with st.expander(f"📋 Stok Giriş Listesi ({len(tum_belgeler)} Kayıt)", expanded=False):
        if not tum_belgeler:
            st.info("Henüz kaydedilmiş stok girişi veya alış faturası bulunmuyor. Yukarıdaki formdan ilk belgenizi ekleyebilirsiniz.")
        else:
            arama_key = f"giris_arama_{rev}"
            if st.session_state.get("giris_arama_temizle_bekliyor"):
                st.session_state[arama_key] = ""
                st.session_state["giris_arama_temizle_bekliyor"] = False

            def _arama_bitti_uygula():
                girilen = str(st.session_state.get(arama_key) or "").strip()
                st.session_state["giris_liste_filtre"] = girilen
                st.session_state["giris_arama_temizle_bekliyor"] = True

            st.text_input(
                "Ara",
                placeholder="🔍 Ara...",
                label_visibility="collapsed",
                key=arama_key,
                on_change=_arama_bitti_uygula,
            )

            aktif_filtre = str(st.session_state.get("giris_liste_filtre") or "").strip()
            if aktif_filtre:
                f_col1, f_col2 = st.columns([4.2, 1.3], gap="small")
                with f_col1:
                    st.caption(f"Filtre: **{aktif_filtre}**")
                with f_col2:
                    if st.button("Temizle", key=f"giris_filtre_temizle_{rev}", use_container_width=True):
                        st.session_state["giris_liste_filtre"] = ""
                        st.session_state["giris_arama_temizle_bekliyor"] = True
                        st.rerun()

            filtre_col1, filtre_col2 = st.columns(2, gap="small")
            with filtre_col1:
                tur_secenekleri = ["Tüm Türler", "İrsaliye", "Alış Faturası"]
                secilen_tur = st.selectbox(
                    "Belge Türü",
                    tur_secenekleri,
                    index=tur_secenekleri.index(st.session_state["giris_tur_filtre_kalici"])
                    if st.session_state["giris_tur_filtre_kalici"] in tur_secenekleri
                    else 0,
                    key=f"giris_tur_filtre_{rev}",
                )
                st.session_state["giris_tur_filtre_kalici"] = secilen_tur
            with filtre_col2:
                gorunum_secenekleri = ["Mobil Kartlar", "Özet Tablo"]
                gorunum_turu = st.selectbox(
                    "Görünüm Türü",
                    gorunum_secenekleri,
                    index=gorunum_secenekleri.index(st.session_state["giris_gorunum_kalici"])
                    if st.session_state["giris_gorunum_kalici"] in gorunum_secenekleri
                    else 0,
                    key=f"giris_gorunum_{rev}",
                )
                st.session_state["giris_gorunum_kalici"] = gorunum_turu

            filtrelenen = tum_belgeler
            if secilen_tur != "Tüm Türler":
                filtrelenen = [b for b in filtrelenen if (b.get("belge_turu") or "Alış Faturası") == secilen_tur]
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
                st.info("Gösterilecek stok giriş belgesi bulunamadı.")
            elif gorunum_turu == "Mobil Kartlar":
                kart_alani = st.container(height=620, border=False)
                with kart_alani:
                    for b in filtrelenen:
                        b_id = int(b["id"])
                        cari_ad = baslik_harfleri_buyut(b.get("cari_unvan") or "Genel Tedarikçi")
                        belge_tur = b.get("belge_turu") or "Alış Faturası"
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
                                        help="Belge kalemlerini ve detayını tam ekran aç",
                                    ):
                                        belge_kalem_tam_ekran_ac(b)

                            st.markdown(
                                f"""<div style="font-size:12px; color:#334155; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin:6px 0 6px 0;">
<span>📌 Durum: <strong style="color:#0f766e;">{b['durum']}</strong></span>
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
                    cari_ad = baslik_harfleri_buyut(b.get("cari_unvan") or "Genel Tedarikçi")
                    kalem_ozet = "<br>".join(
                        f"{baslik_harfleri_buyut(k['stok_adi'])} ({format_tr(k['miktar'])} {k['birim']} × ₺ {format_tr(k['birim_fiyat'])})"
                        for k in (b.get("kalemler") or [])
                    ) or "-"
                    satirlar_html.append(
                        f"<tr>"
                        f"<td><strong>{b['belge_no']}</strong><br><span style=\"font-size:11px;color:#475569;\">{b.get('belge_turu') or 'Alış Faturası'}</span></td>"
                        f"<td>{_tarih_tr(b.get('islem_tarihi'))}</td>"
                        f"<td>{cari_ad}</td>"
                        f"<td style=\"white-space:normal;min-width:160px;\">{kalem_ozet}</td>"
                        f"<td class=\"num-col\">₺ {format_tr(b.get('ara_toplam', 0.0))}</td>"
                        f"<td class=\"num-col\">%{format_tr(b.get('kdv_orani', 0.0))}<br><span style=\"font-size:11px;color:#475569;\">₺ {format_tr(b.get('kdv_tutari', 0.0))}</span></td>"
                        f"<td style=\"color:#0f766e;font-weight:700;\">{b.get('durum') or 'STOK İŞLENDİ'}</td>"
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
<th>Tarih</th>
<th>Tedarikçi / Cari</th>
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
                    f"{b['belge_no']} - {baslik_harfleri_buyut(b.get('cari_unvan') or 'Genel Tedarikçi')}": int(b["id"])
                    for b in filtrelenen
                }
                secilen_etiket = st.selectbox(
                    "Düzenlemek için belge seçin",
                    ["— Belge Seçin —"] + list(secenekler.keys()),
                    key=f"giris_tablo_sec_{rev}",
                )
                if secilen_etiket != "— Belge Seçin —":
                    st.button(
                        "📌 Seçili Kaydı Forma Aktar",
                        type="secondary",
                        on_click=belgeyi_forma_aktar,
                        args=(secenekler[secilen_etiket],),
                        use_container_width=True,
                        key=f"giris_tablo_aktar_{rev}",
                    )

    cari_onerileri_veri = [
        {
            "unvan": baslik_harfleri_buyut(c.get("unvan")),
            "kod": str(c.get("cari_kodu") or ""),
            "alt": f"{c.get('cari_kodu') or ''} • {c.get('grup') or 'Tedarikçi'}".strip(" •"),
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

    kamera_ve_karekod_okuyucu_bileseni(cari_onerileri_veri, stok_onerileri_veri)
    canli_para_formati_aktif_et()
    tiklaninca_buyuyen_kutulari_aktif_et()
    acilir_oneri_listesini_aktif_et(cari_onerileri_veri, stok_onerileri_veri)


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Giriş / İrsaliye", layout="wide", initial_sidebar_state="collapsed")
    fatura_giris_ekrani_bileseni()