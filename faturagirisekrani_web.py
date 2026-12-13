import json
import re
import sqlite3
from datetime import date, datetime
import streamlit as st
import streamlit.components.v1 as components

DB_PATH = "stok_takip.db"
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


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_columns(cur, table_name, expected_cols):
    cur.execute(f"PRAGMA table_info({table_name})")
    existing = {row[1] for row in cur.fetchall()}
    for col_name, col_def in expected_cols.items():
        if col_name not in existing:
            cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


def init_db():
    conn = get_connection()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cariler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cari_kodu TEXT UNIQUE,
            unvan TEXT NOT NULL,
            grup TEXT DEFAULT 'Tedarikçi',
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
    ensure_columns(
        cur,
        "cariler",
        {
            "cari_kodu": "TEXT",
            "grup": "TEXT DEFAULT 'Tedarikçi'",
            "vergi_dairesi": "TEXT",
            "vergi_no": "TEXT",
            "telefon": "TEXT",
            "il": "TEXT",
            "ilce": "TEXT",
            "adres": "TEXT",
            "bakiye": "REAL DEFAULT 0.0",
        },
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
    ensure_columns(
        cur,
        "stok_kartlari",
        {
            "stok_kodu": "TEXT",
            "birim": "TEXT DEFAULT 'm²'",
            "stok_turu": "TEXT DEFAULT 'Plaka'",
            "miktar": "REAL DEFAULT 0.0",
            "alis_fiyati": "REAL DEFAULT 0.0",
            "satis_fiyati": "REAL DEFAULT 0.0",
        },
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS stok_giris_belgeleri (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            belge_no TEXT UNIQUE NOT NULL,
            belge_turu TEXT DEFAULT 'Alış Faturası',
            islem_tarihi TEXT NOT NULL,
            vade_tarihi TEXT,
            cari_id INTEGER,
            cari_unvan TEXT,
            ara_toplam REAL DEFAULT 0.0,
            kdv_orani REAL DEFAULT 0.0,
            kdv_tutari REAL DEFAULT 0.0,
            genel_toplam REAL DEFAULT 0.0,
            durum TEXT DEFAULT 'STOK İŞLENDİ',
            olusturma_zamani TEXT
        )
        """
    )
    ensure_columns(
        cur,
        "stok_giris_belgeleri",
        {
            "belge_turu": "TEXT DEFAULT 'Alış Faturası'",
            "vade_tarihi": "TEXT",
            "cari_id": "INTEGER",
            "cari_unvan": "TEXT",
            "ara_toplam": "REAL DEFAULT 0.0",
            "kdv_orani": "REAL DEFAULT 0.0",
            "kdv_tutari": "REAL DEFAULT 0.0",
            "genel_toplam": "REAL DEFAULT 0.0",
            "durum": "TEXT DEFAULT 'STOK İŞLENDİ'",
            "olusturma_zamani": "TEXT",
        },
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS stok_giris_kalemleri (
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
    ensure_columns(
        cur,
        "stok_giris_kalemleri",
        {
            "stok_id": "INTEGER",
            "stok_kodu": "TEXT",
            "birim": "TEXT DEFAULT 'm²'",
            "miktar": "REAL DEFAULT 0.0",
            "birim_fiyat": "REAL DEFAULT 0.0",
            "tutar": "REAL DEFAULT 0.0",
        },
    )

    conn.commit()
    conn.close()


def format_tr(val):
    try:
        num = float(val or 0.0)
    except (ValueError, TypeError):
        num = 0.0
    formatted = f"{num:,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def metni_sayiya_cevir(deger: str) -> float:
    if deger is None:
        return 0.0

    deger = str(deger).strip().replace("\u00a0", "").replace(" ", "")
    if not deger:
        return 0.0

    son_nokta = deger.rfind(".")
    son_virgul = deger.rfind(",")

    if son_nokta >= 0 and son_virgul >= 0:
        ondalik_ayrac = "." if son_nokta > son_virgul else ","
        binlik_ayrac = "," if ondalik_ayrac == "." else "."
        deger = deger.replace(binlik_ayrac, "")
        deger = deger.replace(ondalik_ayrac, ".")
    elif son_virgul >= 0:
        son_grup = deger[son_virgul + 1:]
        if len(son_grup) in (1, 2) and son_grup.isdigit():
            deger = deger[:son_virgul].replace(".", "").replace(",", "") + "." + son_grup
        else:
            deger = deger.replace(",", "")
    elif son_nokta >= 0:
        son_grup = deger[son_nokta + 1:]
        if len(son_grup) in (1, 2) and son_grup.isdigit():
            deger = deger[:son_nokta].replace(".", "") + "." + son_grup
        else:
            deger = deger.replace(".", "")

    deger = re.sub(r"[^0-9.]", "", deger)
    if not deger or deger == ".":
        return 0.0

    try:
        return float(deger)
    except ValueError:
        return 0.0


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


def canli_baslik_harfi_aktif_et():
    components.html(
        r"""
        <script>
        (function() {
            const doc = window.parent.document;
            let composing = false;

            function trLower(str) {
                return str.replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase();
            }

            function kelimeIlkHarfBuyut(kelime) {
                if (!kelime) return "";
                const kucuk = trLower(kelime);
                const ilk = kucuk.charAt(0);
                let ilkBuyuk;
                if (ilk === "i") {
                    ilkBuyuk = "İ";
                } else if (ilk === "ı") {
                    ilkBuyuk = "I";
                } else {
                    ilkBuyuk = ilk.toLocaleUpperCase("tr-TR");
                }
                return ilkBuyuk + kucuk.slice(1);
            }

            function baslikBuyutYazarken(deger) {
                if (!deger) return "";
                const leadingMatch = deger.match(/^\s*/);
                const leading = leadingMatch ? leadingMatch[0] : "";
                const trailingMatch = deger.match(/\s*$/);
                const trailing = trailingMatch ? trailingMatch[0] : "";
                const orta = deger.slice(leading.length, deger.length - trailing.length);
                if (!orta) return leading + trailing;
                const kelimeler = orta.split(/\s+/).map(kelimeIlkHarfBuyut).join(" ");
                return leading + kelimeler + trailing;
            }

            function reactSetValue(input, value) {
                const proto = window.HTMLInputElement.prototype;
                const nativeSetter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (nativeSetter) {
                    nativeSetter.call(input, value);
                } else {
                    input.value = value;
                }
                const tracker = input._valueTracker;
                if (tracker) {
                    tracker.setValue("");
                }
                input.dispatchEvent(new Event("input", { bubbles: true }));
            }

            function formatla(input) {
                if (composing || !input) return;
                const eski = input.value;
                const yeni = baslikBuyutYazarken(eski);
                if (yeni && eski !== yeni) {
                    const pos = input.selectionStart;
                    reactSetValue(input, yeni);
                    try {
                        if (typeof pos === "number") {
                            const safePos = Math.min(pos, yeni.length);
                            input.setSelectionRange(safePos, safePos);
                        }
                    } catch (_) {}
                }
            }

            function bagla() {
                doc.querySelectorAll('div[data-testid="stTextInput"]').forEach(wrap => {
                    const inp = wrap.querySelector("input");
                    if (!inp || inp.dataset.baslikBuyukBagli) return;
                    if (inp.getAttribute("placeholder") === "0,00") return;
                    if (inp.getAttribute("inputmode") === "decimal") return;

                    inp.dataset.baslikBuyukBagli = "true";

                    inp.addEventListener("compositionstart", () => {
                        composing = true;
                    });
                    inp.addEventListener("compositionend", (e) => {
                        composing = false;
                        formatla(e.target);
                    });
                    inp.addEventListener("input", (e) => {
                        if (e.isTrusted === false) return;
                        formatla(e.target);
                    });
                    inp.addEventListener("keyup", (e) => {
                        formatla(e.target);
                    });
                });
            }

            bagla();
            const obs = new MutationObserver(bagla);
            obs.observe(doc.body, { childList: true, subtree: true });
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def acilir_oneri_listesi_aktif_et(cariler_data, stoklar_data):
    cariler_json = json.dumps(cariler_data, ensure_ascii=False)
    stoklar_json = json.dumps(stoklar_data, ensure_ascii=False)
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const win = window.parent;
            const CARILER = {cariler_json};
            const STOKLAR = {stoklar_json};

            function trLower(str) {{
                return String(str || "").replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase().trim();
            }}

            function trTitle(str) {{
                const temiz = String(str || "").trim().replace(/\\s+/g, " ");
                if (!temiz) return "";
                return temiz.split(" ").map(k => {{
                    if (!k) return "";
                    const lc = trLower(k);
                    const ch0 = lc.charAt(0);
                    let up0;
                    if (ch0 === "i") up0 = "İ";
                    else if (ch0 === "ı") up0 = "I";
                    else up0 = ch0.toLocaleUpperCase("tr-TR");
                    return up0 + lc.slice(1);
                }}).join(" ");
            }}

            function reactSetValue(input, value) {{
                const proto = win.HTMLInputElement.prototype;
                const nativeSetter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (nativeSetter) {{
                    nativeSetter.call(input, value);
                }} else {{
                    input.value = value;
                }}
                const tracker = input._valueTracker;
                if (tracker) {{
                    tracker.setValue("");
                }}
                input.dispatchEvent(new Event("input", {{ bubbles: true }}));
                input.dispatchEvent(new Event("change", {{ bubbles: true }}));
            }}

            if (!doc.getElementById("sg-acilir-oneri-stil")) {{
                const style = doc.createElement("style");
                style.id = "sg-acilir-oneri-stil";
                style.textContent = `
                    #sg-acilir-oneri-kutu {{
                        position: fixed;
                        z-index: 999999;
                        background: #2c3e50;
                        color: #ffffff;
                        border: 1px solid #4a587f;
                        border-radius: 12px;
                        padding: 6px;
                        box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
                        max-height: 290px;
                        overflow-y: auto;
                        display: none;
                        font-family: inherit;
                    }}
                    .sg-oneri-satir {{
                        padding: 8px 10px;
                        border-radius: 8px;
                        border-bottom: 1px solid #34495e;
                        cursor: pointer;
                        color: #ffffff;
                    }}
                    .sg-oneri-satir:last-child {{
                        border-bottom: none;
                    }}
                    .sg-oneri-satir:hover,
                    .sg-oneri-satir.aktif {{
                        background: #34495e;
                    }}
                    .sg-oneri-baslik {{
                        font-size: 13px;
                        font-weight: 700;
                        color: #ffffff;
                        line-height: 1.3;
                    }}
                    .sg-oneri-alt {{
                        font-size: 11px;
                        color: #cbd5e1;
                        margin-top: 2px;
                        line-height: 1.25;
                    }}
                `;
                doc.head.appendChild(style);
            }}

            let popup = doc.getElementById("sg-acilir-oneri-kutu");
            if (!popup) {{
                popup = doc.createElement("div");
                popup.id = "sg-acilir-oneri-kutu";
                doc.body.appendChild(popup);
            }}

            let aktifInput = null;
            let aktifTip = null;
            let aktifIndex = -1;
            let mevcutOneriler = [];

            function popupGizle() {{
                popup.style.display = "none";
                popup.innerHTML = "";
                aktifIndex = -1;
                mevcutOneriler = [];
            }}

            function popupKonumlandir(input) {{
                if (!input) return;
                const rect = input.getBoundingClientRect();
                const genislik = Math.max(rect.width, 280);
                const sol = Math.min(rect.left, win.innerWidth - genislik - 8);
                popup.style.left = Math.max(8, sol) + "px";
                popup.style.top = (rect.bottom + 4) + "px";
                popup.style.width = genislik + "px";
            }}

            function fiyatKutusuDoldur(fiyatDeger) {{
                if (!fiyatDeger || Number(fiyatDeger) <= 0) return;
                const formatted = Number(fiyatDeger).toLocaleString("tr-TR", {{
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                }});
                doc.querySelectorAll('div[data-testid="stTextInput"]').forEach(wrap => {{
                    const lbl = wrap.querySelector("label");
                    const inp = wrap.querySelector("input");
                    if (lbl && inp && lbl.textContent.includes("Alış Fiyat")) {{
                        if (!inp.value || inp.value.trim() === "") {{
                            reactSetValue(inp, formatted);
                        }}
                    }}
                }});
            }}

            function birimKutusuSec(birimAdi) {{
                if (!birimAdi) return;
                doc.querySelectorAll('div[data-testid="stSelectbox"]').forEach(wrap => {{
                    const lbl = wrap.querySelector("label");
                    if (!lbl || !lbl.textContent.includes("Birim")) return;
                    const inp = wrap.querySelector("input");
                    const valDiv = wrap.querySelector('[data-testid="stMarkdownContainer"] p, [class*="singleValue"], span');
                    if (inp) {{
                        reactSetValue(inp, birimAdi);
                        inp.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", keyCode: 13, bubbles: true }}));
                    }} else if (valDiv && valDiv.textContent.trim() !== birimAdi) {{
                        const clickable = wrap.querySelector('[data-baseweb="select"] > div');
                        if (clickable) clickable.click();
                    }}
                }});
            }}

            function oneriSec(item) {{
                if (!aktifInput || !item) return;
                if (aktifTip === "cari") {{
                    const unvan = trTitle(item.unvan);
                    reactSetValue(aktifInput, unvan);
                }} else if (aktifTip === "stok") {{
                    const ad = trTitle(item.stok_adi);
                    reactSetValue(aktifInput, ad);
                    if (item.birim) birimKutusuSec(item.birim);
                    if (item.alis_fiyati) fiyatKutusuDoldur(item.alis_fiyati);
                }}
                popupGizle();
            }}

            function aktifSatiriGuncelle() {{
                const satirlar = popup.querySelectorAll(".sg-oneri-satir");
                satirlar.forEach((s, idx) => {{
                    s.classList.toggle("aktif", idx === aktifIndex);
                    if (idx === aktifIndex) {{
                        s.scrollIntoView({{ block: "nearest" }});
                    }}
                }});
            }}

            function onerileriGoster(input, tip) {{
                const q = trLower(input.value);
                if (!q) {{
                    popupGizle();
                    return;
                }}

                aktifInput = input;
                aktifTip = tip;
                let eslesenler = [];

                if (tip === "cari") {{
                    const baslayan = [];
                    const iceren = [];
                    CARILER.forEach(c => {{
                        const u = trLower(c.unvan);
                        const k = trLower(c.cari_kodu);
                        const a = trLower(c.adres_ozet);
                        if (u.startsWith(q) || (k && k.startsWith(q))) {{
                            baslayan.push(c);
                        }} else if (u.includes(q) || (k && k.includes(q)) || (a && a.includes(q))) {{
                            iceren.push(c);
                        }}
                    }});
                    eslesenler = baslayan.concat(iceren).slice(0, 20);
                }} else {{
                    const baslayan = [];
                    const iceren = [];
                    STOKLAR.forEach(s => {{
                        const ad = trLower(s.stok_adi);
                        const kod = trLower(s.stok_kodu);
                        if (ad.startsWith(q) || (kod && kod.startsWith(q))) {{
                            baslayan.push(s);
                        }} else if (ad.includes(q) || (kod && kod.includes(q))) {{
                            iceren.push(s);
                        }}
                    }});
                    eslesenler = baslayan.concat(iceren).slice(0, 20);
                }}

                mevcutOneriler = eslesenler;
                if (!eslesenler.length) {{
                    popupGizle();
                    return;
                }}

                popup.innerHTML = "";
                aktifIndex = 0;

                eslesenler.forEach((item, idx) => {{
                    const div = doc.createElement("div");
                    div.className = "sg-oneri-satir" + (idx === 0 ? " aktif" : "");

                    const baslik = doc.createElement("div");
                    baslik.className = "sg-oneri-baslik";

                    const alt = doc.createElement("div");
                    alt.className = "sg-oneri-alt";

                    if (tip === "cari") {{
                        const kodEk = item.cari_kodu ? ` (${{item.cari_kodu}})` : "";
                        baslik.textContent = `${{trTitle(item.unvan)}}${{kodEk}}`;
                        alt.textContent = item.adres_ozet || item.grup || "Cari Kartı";
                    }} else {{
                        const kodEk = item.stok_kodu ? ` (${{item.stok_kodu}})` : "";
                        baslik.textContent = `${{trTitle(item.stok_adi)}}${{kodEk}}`;
                        alt.textContent = `Birim: ${{item.birim || "m²"}}`;
                    }}

                    div.appendChild(baslik);
                    div.appendChild(alt);

                    div.addEventListener("mousedown", (e) => {{
                        e.preventDefault();
                        oneriSec(item);
                    }});
                    div.addEventListener("mouseenter", () => {{
                        aktifIndex = idx;
                        aktifSatiriGuncelle();
                    }});

                    popup.appendChild(div);
                }});

                popupKonumlandir(input);
                popup.style.display = "block";
            }}

            function hedefTipiBul(input) {{
                const wrap = input.closest('div[data-testid="stTextInput"]');
                if (!wrap) return null;
                const lbl = wrap.querySelector("label");
                if (!lbl) return null;
                const txt = lbl.textContent || "";
                if (txt.includes("Tedarikçi / Cari")) return "cari";
                if (txt.includes("Ürün Adı")) return "stok";
                return null;
            }}

            function kutulariBagla() {{
                doc.querySelectorAll('div[data-testid="stTextInput"] input').forEach(inp => {{
                    const tip = hedefTipiBul(inp);
                    if (!tip || inp.dataset.oneriListeBagli) return;
                    inp.dataset.oneriListeBagli = "true";

                    inp.addEventListener("input", () => onerileriGoster(inp, tip));
                    inp.addEventListener("focus", () => {{
                        if (inp.value && inp.value.trim()) {{
                            onerileriGoster(inp, tip);
                        }}
                    }});
                    inp.addEventListener("keydown", (e) => {{
                        if (popup.style.display !== "block" || !mevcutOneriler.length) return;
                        if (e.key === "ArrowDown") {{
                            e.preventDefault();
                            aktifIndex = (aktifIndex + 1) % mevcutOneriler.length;
                            aktifSatiriGuncelle();
                        }} else if (e.key === "ArrowUp") {{
                            e.preventDefault();
                            aktifIndex = (aktifIndex - 1 + mevcutOneriler.length) % mevcutOneriler.length;
                            aktifSatiriGuncelle();
                        }} else if (e.key === "Enter" && aktifIndex >= 0) {{
                            e.preventDefault();
                            e.stopPropagation();
                            oneriSec(mevcutOneriler[aktifIndex]);
                        }} else if (e.key === "Escape") {{
                            popupGizle();
                        }}
                    }});
                    inp.addEventListener("blur", () => {{
                        setTimeout(() => {{
                            if (doc.activeElement !== inp) {{
                                popupGizle();
                            }}
                        }}, 160);
                    }});
                }});
            }}

            doc.addEventListener("click", (e) => {{
                if (!popup.contains(e.target) && e.target !== aktifInput) {{
                    popupGizle();
                }}
            }});
            win.addEventListener("resize", () => {{
                if (popup.style.display === "block" && aktifInput) {{
                    popupKonumlandir(aktifInput);
                }}
            }});
            win.addEventListener("scroll", () => {{
                if (popup.style.display === "block" && aktifInput) {{
                    popupKonumlandir(aktifInput);
                }}
            }}, true);

            kutulariBagla();
            const obs = new MutationObserver(kutulariBagla);
            obs.observe(doc.body, {{ childList: true, subtree: true }});
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def genis_ekran_liste_koprusu_aktif_et(genis_ekran_aktif: bool):
    aktif_str = "true" if genis_ekran_aktif else "false"
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const win = window.parent;
            const GENIS_EKRAN_AKTIF = {aktif_str};

            function senkronizeEt() {{
                const tamListeVar = !!doc.querySelector(".sg-tam-ekran-liste");
                const tamAktif = !!(GENIS_EKRAN_AKTIF || tamListeVar);

                if (tamAktif) {{
                    doc.body.classList.add("sg-tam-ekran-liste-modu");
                }} else {{
                    doc.body.classList.remove("sg-tam-ekran-liste-modu");
                }}

                doc.querySelectorAll(".sg-sabit-ust-kutu").forEach(sabitIc => {{
                    const ustBlok = sabitIc.closest('div[data-testid="stVerticalBlock"]');
                    if (ustBlok && ustBlok !== sabitIc) {{
                        if (tamAktif) {{
                            ustBlok.classList.add("sg-sabit-ust-kutu");
                        }} else {{
                            ustBlok.classList.remove("sg-sabit-ust-kutu");
                        }}
                    }}
                }});

                const expanders = Array.from(doc.querySelectorAll('div[data-testid="stExpander"]'));
                const listeExp = expanders.find(el =>
                    (el.textContent || "").includes("Stok Giriş Listesi")
                );
                if (!listeExp) return;

                const summary = listeExp.querySelector("summary");
                const detayDiv = listeExp.querySelector('[data-testid="stExpanderDetails"]');
                const acikMi = !!(
                    (summary && summary.getAttribute("aria-expanded") === "true") ||
                    (detayDiv && detayDiv.offsetParent !== null)
                );

                if (acikMi && GENIS_EKRAN_AKTIF) {{
                    listeExp.classList.add("sg-tam-ekran-expander");
                }} else {{
                    listeExp.classList.remove("sg-tam-ekran-expander");
                }}
            }}

            senkronizeEt();
            const obs = new MutationObserver(senkronizeEt);
            obs.observe(doc.body, {{
                childList: true,
                subtree: true,
                attributes: true,
                attributeFilter: ["aria-expanded"]
            }});
            win.addEventListener("resize", senkronizeEt);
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
        const doc = window.parent.document;

        function nativeInputSet(input, value) {
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
            setter.call(input, value);
            input.dispatchEvent(new Event("input", { bubbles: true }));
        }

        function formatla(e) {
            if (e.isTrusted === false) return;
            const input = e.target;
            let val = input.value;
            val = val.replace(/[^0-9.,]/g, '');

            let kurusKismi = '';
            let tamKisim = val;

            const kurusMatch = val.match(/([.,])(\d{0,2})$/);
            if (kurusMatch) {
                const ayrac = kurusMatch[1];
                const rakamlar = kurusMatch[2];
                const oncesi = val.slice(0, val.length - kurusMatch[0].length);
                if (ayrac === ',' || rakamlar.length < 3) {
                    tamKisim = oncesi;
                    kurusKismi = ',' + rakamlar;
                }
            }

            let safRakam = tamKisim.replace(/\D/g, '');
            if (safRakam.length > 1 && safRakam.startsWith('0')) {
                safRakam = safRakam.replace(/^0+/, '') || '0';
            }
            const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
            const yeniDeger = (safRakam || kurusKismi) ? (formatliTam + kurusKismi) : '';

            if (input.value !== yeniDeger) {
                nativeInputSet(input, yeniDeger);
            }
        }

        function bagla() {
            const kutular = doc.querySelectorAll('input[placeholder="0,00"]');
            kutular.forEach(input => {
                if (!input.dataset.formatBagli) {
                    input.dataset.formatBagli = "true";
                    input.setAttribute("inputmode", "decimal");
                    input.addEventListener("input", formatla);
                }
            });
        }

        bagla();
        const observer = new MutationObserver(bagla);
        observer.observe(doc.body, { childList: true, subtree: true });
        </script>
        """,
        height=0,
        width=0,
    )


def tiklaninca_buyuyen_kutulari_aktif_et():
    components.html(
        """
        <script>
        (function() {
            const doc = window.parent.document;
            const hedefler = ["En (cm)", "Boy (cm)", "Adet", "Miktar", "Alış Fiyatı", "KDV"];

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

            function temizleOncekiler(haricKutusu) {
                doc.querySelectorAll(".genis-kutu-aktif").forEach(el => {
                    if (el !== haricKutusu) {
                        el.classList.remove("genis-kutu-aktif");
                    }
                });
            }

            function baglaGenisKutular() {
                doc.querySelectorAll('div[data-testid="stTextInput"]').forEach(wrap => {
                    const lbl = wrap.querySelector("label");
                    const inp = wrap.querySelector('input[placeholder="0,00"]');
                    if (!lbl || !inp) return;
                    const eslesiyor = hedefler.some(h => lbl.textContent.includes(h));
                    if (!eslesiyor || inp.dataset.genisKutuBagli) return;
                    inp.dataset.genisKutuBagli = "true";

                    inp.addEventListener("focus", function() {
                        temizleOncekiler(wrap);
                        wrap.classList.add("genis-kutu-aktif");
                    });

                    inp.addEventListener("blur", function() {
                        setTimeout(() => {
                            if (doc.activeElement !== inp) {
                                wrap.classList.remove("genis-kutu-aktif");
                            }
                        }, 120);
                    });
                });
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


def sonraki_belge_no(irsaliyeli=False):
    prefix = "IRS" if irsaliyeli else "ALS"
    yil = date.today().year
    like_pattern = f"{prefix}-{yil}-%"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT belge_no FROM stok_giris_belgeleri WHERE belge_no LIKE ? ORDER BY id DESC LIMIT 1",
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
        SELECT id, COALESCE(cari_kodu, '') AS cari_kodu, unvan,
               COALESCE(grup, 'Tedarikçi') AS grup,
               COALESCE(il, '') AS il, COALESCE(ilce, '') AS ilce,
               COALESCE(adres, '') AS adres,
               COALESCE(bakiye, 0.0) AS bakiye
        FROM cariler
        ORDER BY CASE WHEN COALESCE(grup, '') LIKE '%Tedarik%' THEN 0 ELSE 1 END, unvan ASC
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
               COALESCE(birim, 'm²') AS birim, COALESCE(miktar, 0.0) AS miktar,
               COALESCE(alis_fiyati, 0.0) AS alis_fiyati
        FROM stok_kartlari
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
        "SELECT COALESCE(SUM(genel_toplam), 0.0) FROM stok_giris_belgeleri WHERE islem_tarihi = ?",
        (bugun_str,),
    )
    bugun_giris = float(cur.fetchone()[0] or 0.0)

    cur.execute("SELECT COUNT(*), COALESCE(SUM(genel_toplam), 0.0) FROM stok_giris_belgeleri")
    row_all = cur.fetchone()
    belge_adedi = int(row_all[0] or 0)
    genel_toplam = float(row_all[1] or 0.0)

    cur.execute(
        """
        SELECT id, belge_no, belge_turu, islem_tarihi, vade_tarihi,
               cari_id, cari_unvan, ara_toplam, kdv_orani, kdv_tutari, genel_toplam, durum
        FROM stok_giris_belgeleri
        ORDER BY id DESC
        """
    )
    belgeler = [dict(r) for r in cur.fetchall()]

    kalem_map = {}
    if belgeler:
        cur.execute(
            """
            SELECT belge_id, stok_id, stok_kodu, stok_adi, miktar, birim, birim_fiyat, tutar
            FROM stok_giris_kalemleri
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
    cur.execute("SELECT * FROM stok_giris_belgeleri WHERE id = ?", (belge_id,))
    belge_row = cur.fetchone()
    if not belge_row:
        conn.close()
        return None, []
    cur.execute(
        """
        SELECT stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
        FROM stok_giris_kalemleri
        WHERE belge_id = ?
        ORDER BY id ASC
        """,
        (belge_id,),
    )
    kalemler = [dict(r) for r in cur.fetchall()]
    conn.close()
    return dict(belge_row), kalemler


def _belge_etkilerini_geri_al(cur, belge_id):
    cur.execute("SELECT cari_id, genel_toplam FROM stok_giris_belgeleri WHERE id = ?", (belge_id,))
    eski_belge = cur.fetchone()
    if not eski_belge:
        return
    cur.execute("SELECT stok_id, miktar FROM stok_giris_kalemleri WHERE belge_id = ?", (belge_id,))
    eski_kalemler = cur.fetchall()
    for k in eski_kalemler:
        if k["stok_id"]:
            cur.execute(
                """
                UPDATE stok_kartlari
                SET miktar = COALESCE(miktar, 0.0) - ?
                WHERE id = ?
                """,
                (float(k["miktar"] or 0.0), k["stok_id"]),
            )
    if eski_belge["cari_id"]:
        cur.execute(
            "UPDATE cariler SET bakiye = COALESCE(bakiye, 0.0) + ? WHERE id = ?",
            (float(eski_belge["genel_toplam"] or 0.0), eski_belge["cari_id"]),
        )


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

    conn = get_connection()
    cur = conn.cursor()
    try:
        if duzenlenen_id is not None:
            _belge_etkilerini_geri_al(cur, duzenlenen_id)
            cur.execute("DELETE FROM stok_giris_kalemleri WHERE belge_id = ?", (duzenlenen_id,))
            cur.execute(
                """
                UPDATE stok_giris_belgeleri
                SET belge_no = ?, belge_turu = ?, islem_tarihi = ?, vade_tarihi = ?,
                    cari_id = ?, cari_unvan = ?, ara_toplam = ?, kdv_orani = ?,
                    kdv_tutari = ?, genel_toplam = ?, durum = 'STOK İŞLENDİ'
                WHERE id = ?
                """,
                (
                    belge_no,
                    belge_turu,
                    islem_tarihi.strftime("%Y-%m-%d"),
                    vade_str,
                    cari_id,
                    cari_unvan_temiz,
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
                INSERT INTO stok_giris_belgeleri (
                    belge_no, belge_turu, islem_tarihi, vade_tarihi,
                    cari_id, cari_unvan, ara_toplam, kdv_orani,
                    kdv_tutari, genel_toplam, durum, olusturma_zamani
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'STOK İŞLENDİ', ?)
                """,
                (
                    belge_no,
                    belge_turu,
                    islem_tarihi.strftime("%Y-%m-%d"),
                    vade_str,
                    cari_id,
                    cari_unvan_temiz,
                    round(ara_toplam, 2),
                    kdv_orani,
                    kdv_tutari,
                    genel_toplam,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            belge_id = cur.lastrowid
            mesaj_ek = "kaydedildi"

        for k in hazir_kalemler:
            cur.execute(
                """
                INSERT INTO stok_giris_kalemleri (
                    belge_id, stok_id, stok_kodu, stok_adi, birim, miktar, birim_fiyat, tutar
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    belge_id,
                    k["stok_id"],
                    k["stok_kodu"],
                    k["stok_adi"],
                    k["birim"],
                    float(k["miktar"]),
                    float(k["birim_fiyat"]),
                    float(k["tutar"]),
                ),
            )
            if k["stok_id"]:
                cur.execute(
                    """
                    UPDATE stok_kartlari
                    SET stok_adi = ?,
                        miktar = COALESCE(miktar, 0.0) + ?,
                        alis_fiyati = ?
                    WHERE id = ?
                    """,
                    (k["stok_adi"], float(k["miktar"]), float(k["birim_fiyat"]), k["stok_id"]),
                )

        if cari_id:
            cur.execute(
                "UPDATE cariler SET bakiye = COALESCE(bakiye, 0.0) - ? WHERE id = ?",
                (genel_toplam, cari_id),
            )

        conn.commit()
        return True, f"{belge_no} başarıyla {mesaj_ek} ve stoklara işlendi."
    except sqlite3.IntegrityError:
        conn.rollback()
        return False, f"{belge_no} belge numarası zaten kayıtlı. Lütfen yeni numara girin."
    except Exception as exc:
        conn.rollback()
        return False, f"Kayıt sırasında hata oluştu: {exc}"
    finally:
        conn.close()


def belgeyi_veritabanindan_sil(belge_id):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT belge_no FROM stok_giris_belgeleri WHERE id = ?", (belge_id,))
        row = cur.fetchone()
        belge_no = row["belge_no"] if row else "Belge"
        _belge_etkilerini_geri_al(cur, belge_id)
        cur.execute("DELETE FROM stok_giris_kalemleri WHERE belge_id = ?", (belge_id,))
        cur.execute("DELETE FROM stok_giris_belgeleri WHERE id = ?", (belge_id,))
        conn.commit()
        return True, f"{belge_no} silindi ve stok/cari etkileri geri alındı."
    except Exception as exc:
        conn.rollback()
        return False, f"Silme sırasında hata oluştu: {exc}"
    finally:
        conn.close()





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
            padding: 0.75rem 0.75rem 5rem 0.75rem !important;
        }
        /* iPhone otomatik yakınlaştırmayı (zoom) ve kutu büyümesini engeller */
input, select, textarea {
    font-size: 16px !important;
}


        /* Üst özet kartı */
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

        /* Başlık ve toplam şeritleri */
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

        /* Liste panelleri ve tam ekran modu */
        .sg-scroll-panel {
            max-height: 490px;
            overflow-y: auto;
            overflow-x: hidden;
            margin-top: 6px;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            background: #f8fafc;
            padding: 8px;
            -webkit-overflow-scrolling: touch;
        }
        .sg-tam-ekran-liste {
            max-height: calc(100vh - 180px);
            overflow-y: auto;
            overflow-x: hidden;
            border: 1px solid #cbd5e1;
            border-radius: 12px;
            background: #f8fafc;
            padding: 8px 10px;
            -webkit-overflow-scrolling: touch;
        }
        .sg-sabit-filtre-kutu {
            background: #f4f6f8;
            border: 1px solid #cbd5e1;
            border-radius: 12px;
            padding: 8px 8px 6px 8px;
            margin-bottom: 8px;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.06);
        }
        .sg-sabit-ust-kutu {
            background-color: #f4f6f8 !important;
            padding: 6px 4px 8px 4px !important;
            border-bottom: 1px solid #cbd5e1 !important;
        }
        body.sg-tam-ekran-liste-modu .main .block-container {
            max-width: 100% !important;
            width: 100% !important;
            padding: 0 8px 5rem 8px !important;
        }
        body.sg-tam-ekran-liste-modu .main .block-container > div > div > div:not(:has(.sg-sabit-ust-kutu)):not(:has(.sg-tam-ekran-liste)):not(:has(.ozet-tablo-wrap)) {
            display: none !important;
        }
        body.sg-tam-ekran-liste-modu .sg-sabit-ust-kutu {
            position: fixed !important;
            top: 5px !important;
            left: 0 !important;
            right: 0 !important;
            width: 100vw !important;
            z-index: 9999 !important;
            padding: 6px 10px !important;
            background-color: #f4f6f8 !important;
            border-bottom: 1px solid #cbd5e1 !important;
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.10) !important;
        }
        body.sg-tam-ekran-liste-modu .sg-tam-ekran-liste {
            margin-top: 20px !important;
            max-height: calc(100vh - 66px) !important;
            overflow-y: auto !important;
        }
        body.sg-tam-ekran-liste-modu .sg-tam-ekran-liste > div:empty,
        body.sg-tam-ekran-liste-modu .sg-tam-ekran-liste [data-testid="stVerticalBlock"] > div:empty,
        body.sg-tam-ekran-liste-modu .sg-tam-ekran-liste [data-testid="stVerticalBlockBorderWrapper"]:empty,
        body.sg-tam-ekran-liste-modu .sg-tam-ekran-liste .stMarkdown:has(div:empty),
        body.sg-tam-ekran-liste-modu .sg-tam-ekran-liste div[data-testid="stMarkdownContainer"]:has(p:empty) {
            display: none !important;
            height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
            border: none !important;
        }

        /* Genel buton stilleri */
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

        /* Özet tablo ve rozet */
        .ozet-tablo-wrap {
            width: 100%;
            overflow-x: auto;
            border-radius: 12px;
            border: 1px solid #e2e8f0;
            background: #ffffff;
            margin-top: 8px;
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.05);
            -webkit-overflow-scrolling: touch;
        }
        .ozet-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 13px;
        }
        .ozet-tablo thead tr {
            background-color: #164e63;
            color: #ffffff;
            text-align: left;
        }
        .ozet-tablo th,
        .ozet-tablo td {
            padding: 10px 12px;
            border-bottom: 1px solid #f1f5f9;
            white-space: nowrap;
            color: #1e293b;
        }
        .ozet-tablo th {
            color: #ffffff;
        }
        .ozet-tablo tbody tr:nth-child(even) {
            background-color: #f8fafc;
        }
        .ozet-tablo tbody tr:hover {
            background-color: #f0fdfa;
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

        /* Kart ve kalem aksiyon butonları */
        div[data-testid="stHorizontalBlock"] div.stButton > button.kalem-btn-ozel,
        div[class*="st-key-kart_duzenle_"] button,
        div[class*="st-key-giris_klm_duzenle_"] button {
            background-color: #f8fafc !important;
            border: 1px solid #cbd5e1 !important;
            border-radius: 8px !important;
            padding: 4px 8px !important;
            min-height: 32px !important;
            height: 32px !important;
            font-size: 14px !important;
            line-height: 1 !important;
            min-width: 34px !important;
        }
        div[class*="st-key-kart_duzenle_"] button {
            width: 36px !important;
            min-width: 36px !important;
        }
        div[class*="st-key-giris_klm_duzenle_"] button {
            width: 100% !important;
        }
        div[class*="st-key-kart_duzenle_"] button:hover,
        div[class*="st-key-giris_klm_duzenle_"] button:hover {
            background-color: #e0f2fe !important;
            border-color: #0284c7 !important;
        }
        div[class*="st-key-kart_duzenle_"] {
            position: relative !important;
            z-index: 5 !important;
            width: 36px !important;
            margin-left: auto !important;
            margin-top: -112px !important;
            margin-bottom: 78px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
        }
        div[class*="st-key-giris_klm_duzenle_"] {
            display: flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
        }

        /* Geniş ekran / geri butonları */
        div[class*="st-key-giris_genis_ekran_btn_"] button {
            background-color: #ffffff !important;
            border: 2.5px solid #0f172a !important;
            border-radius: 10px !important;
            color: #0f172a !important;
            width: 100% !important;
            min-width: 40px !important;
            height: 40px !important;
            min-height: 40px !important;
            padding: 0 !important;
            margin: 0 !important;
            font-size: 24px !important;
            font-weight: 900 !important;
            line-height: 1 !important;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.16) !important;
            transition: transform 0.12s ease, background-color 0.15s ease !important;
        }
        div[class*="st-key-giris_genis_ekran_btn_"] button:hover,
        div[class*="st-key-giris_genis_ekran_btn_"] button:focus {
            background-color: #f1f5f9 !important;
            border-color: #000000 !important;
            color: #000000 !important;
        }
        div[class*="st-key-giris_genis_ekran_btn_"] button:active {
            transform: scale(0.95) !important;
            background-color: #e2e8f0 !important;
        }
        div[class*="st-key-giris_tam_ekran_geri_"] button {
            background-color: #164e63 !important;
            border: 1.5px solid #164e63 !important;
            border-radius: 10px !important;
            color: #ffffff !important;
            width: 100% !important;
            min-width: 40px !important;
            height: 40px !important;
            min-height: 40px !important;
            padding: 0 !important;
            margin: 0 !important;
            font-size: 20px !important;
            font-weight: 700 !important;
            line-height: 1 !important;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            box-shadow: 0 2px 6px rgba(22, 78, 99, 0.2) !important;
            transition: transform 0.12s ease, background-color 0.15s ease !important;
        }
        div[class*="st-key-giris_tam_ekran_geri_"] button:hover,
        div[class*="st-key-giris_tam_ekran_geri_"] button:focus {
            background-color: #0f766e !important;
            border-color: #0f766e !important;
            color: #ffffff !important;
        }
        div[class*="st-key-giris_tam_ekran_geri_"] button:active {
            transform: scale(0.95) !important;
        }

        /* Kalem satırı ve form alanları */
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
        div[data-testid="stDateInput"] > div > div {
            min-width: 0 !important;
        }
        div[data-testid="stDateInput"] input {
            padding: 0 4px 0 8px !important;
            font-size: 12.5px !important;
        }

        /* Mobil düzenlemeler */
        @media screen and (max-width: 480px) {
            .main .block-container {
                padding: 8px 6px 5.5rem 6px !important;
            }
            [data-testid="stHorizontalBlock"] {
                display: flex !important;
                flex-direction: row !important;
                flex-wrap: nowrap !important;
                align-items: flex-start !important;
                gap: 4px !important;
                width: 100% !important;
            }
            [data-testid="stHorizontalBlock"] > div {
                flex: 1 1 0 !important;
                min-width: 0 !important;
            }
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-giris_genis_ekran_btn_"]),
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-giris_tam_ekran_geri_"]) {
                flex: 0 0 42px !important;
                min-width: 42px !important;
                max-width: 42px !important;
                align-self: center !important;
            }
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-kart_duzenle_"]),
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-giris_klm_duzenle_"]) {
                flex: 0 0 40px !important;
                min-width: 40px !important;
            }
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-giris_klm_sil_"]) {
                flex: 0 0 46px !important;
                min-width: 46px !important;
            }
            div[data-testid="stDateInput"] input {
                font-size: 12px !important;
                padding: 0 2px 0 6px !important;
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
            .sg-scroll-panel {
                max-height: 470px !important;
                padding: 6px !important;
            }
            .sg-tam-ekran-liste {
                max-height: calc(100vh - 175px) !important;
                padding: 6px !important;
            }
            body.sg-tam-ekran-liste-modu .sg-sabit-ust-kutu {
                top: 5px !important;
            }
            body.sg-tam-ekran-liste-modu .sg-tam-ekran-liste {
                margin-top: 20px !important;
                max-height: calc(100vh - 66px) !important;
                overflow-y: auto !important;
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
            div.stButton > button:not(.kalem-btn-ozel) {
                width: 100% !important;
                min-width: 0 !important;
                font-size: 10.5px !important;
                padding: 6px 4px !important;
                white-space: nowrap !important;
            }
            div[class*="st-key-giris_genis_ekran_btn_"] button,
            div[class*="st-key-giris_tam_ekran_geri_"] button {
                width: 38px !important;
                min-width: 38px !important;
                height: 38px !important;
                min-height: 38px !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )



def _tarih_tr(iso_str):
    if not iso_str:
        return "-"
    try:
        return datetime.strptime(str(iso_str)[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return str(iso_str)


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
    if "giris_liste_sonuc" not in st.session_state:
        st.session_state["giris_liste_sonuc"] = ""
    if "giris_tam_ekran_liste_acik" not in st.session_state:
        st.session_state["giris_tam_ekran_liste_acik"] = False
    if "giris_liste_acik" not in st.session_state:
        st.session_state["giris_liste_acik"] = False

    def genis_ekrani_sifirla():
        st.session_state["giris_tam_ekran_liste_acik"] = False
        st.session_state["giris_liste_acik"] = False

    def genis_ekrani_ac():
        st.session_state["giris_liste_acik"] = True
        st.session_state["giris_tam_ekran_liste_acik"] = True

    def formu_temizle():
        yeni_rev = st.session_state["giris_form_rev"] + 1
        irs_mod = bool(st.session_state.get("giris_irsaliyeli", False))
        st.session_state["giris_form_rev"] = yeni_rev
        st.session_state["giris_secili_id"] = None
        st.session_state["giris_secili_cari_id"] = None
        st.session_state["giris_secili_stok_id"] = None
        st.session_state["giris_kalemler"] = []
        st.session_state[f"giris_belge_no_input_{yeni_rev}"] = sonraki_belge_no(irs_mod)
        st.session_state[f"giris_islem_tar_{yeni_rev}"] = date.today()
        st.session_state[f"giris_vade_tar_{yeni_rev}"] = date.today()
        st.session_state[f"giris_cari_ara_{yeni_rev}"] = ""
        st.session_state[f"giris_urun_ara_{yeni_rev}"] = ""
        st.session_state[f"giris_miktar_input_{yeni_rev}"] = ""
        st.session_state[f"giris_birim_sec_{yeni_rev}"] = "m²"
        st.session_state[f"giris_fiyat_input_{yeni_rev}"] = ""
        st.session_state[f"giris_kdv_sec_{yeni_rev}"] = ""
        st.session_state[f"giris_en_input_{yeni_rev}"] = ""
        st.session_state[f"giris_boy_input_{yeni_rev}"] = ""
        st.session_state[f"giris_adet_input_{yeni_rev}"] = ""
        st.session_state["giris_tam_ekran_liste_acik"] = False

    def belgeyi_forma_aktar(belge_id):
        belge_row, kalemler = get_belge_detay(belge_id)
        if not belge_row:
            return
        yeni_rev = st.session_state["giris_form_rev"] + 1
        irs_mod = str(belge_row.get("belge_turu") or "") == "İrsaliye"
        st.session_state["giris_form_rev"] = yeni_rev
        st.session_state["giris_secili_id"] = int(belge_row["id"])
        st.session_state["giris_irsaliyeli"] = irs_mod
        st.session_state["giris_tam_ekran_liste_acik"] = False

        if belge_row.get("islem_tarihi"):
            try:
                st.session_state[f"giris_islem_tar_{yeni_rev}"] = datetime.strptime(
                    str(belge_row["islem_tarihi"])[:10], "%Y-%m-%d"
                ).date()
            except ValueError:
                st.session_state[f"giris_islem_tar_{yeni_rev}"] = date.today()
        else:
            st.session_state[f"giris_islem_tar_{yeni_rev}"] = date.today()

        if belge_row.get("vade_tarihi"):
            try:
                st.session_state[f"giris_vade_tar_{yeni_rev}"] = datetime.strptime(
                    str(belge_row["vade_tarihi"])[:10], "%Y-%m-%d"
                ).date()
            except ValueError:
                st.session_state[f"giris_vade_tar_{yeni_rev}"] = st.session_state[f"giris_islem_tar_{yeni_rev}"]
        else:
            st.session_state[f"giris_vade_tar_{yeni_rev}"] = st.session_state[f"giris_islem_tar_{yeni_rev}"]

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
        st.session_state[f"giris_kdv_sec_{yeni_rev}"] = sayiyi_metne_cevir(kdv_val) if kdv_val else ""
        st.session_state[f"giris_en_input_{yeni_rev}"] = ""
        st.session_state[f"giris_boy_input_{yeni_rev}"] = ""
        st.session_state[f"giris_adet_input_{yeni_rev}"] = ""

    rev = st.session_state["giris_form_rev"]
    k_belge_no = f"giris_belge_no_input_{rev}"
    k_islem_tar = f"giris_islem_tar_{rev}"
    k_vade_tar = f"giris_vade_tar_{rev}"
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
    if k_vade_tar not in st.session_state:
        st.session_state[k_vade_tar] = st.session_state[k_islem_tar]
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

    if st.session_state.pop("giris_clear_liste", False):
        st.session_state[f"giris_arama_{rev}"] = ""

    def _on_liste_enter(inp_key):
        txt = str(st.session_state.get(inp_key) or "").strip()
        if txt:
            st.session_state["giris_liste_sonuc"] = txt
            st.session_state["giris_clear_liste"] = True

    if "giris_bildirim" in st.session_state and st.session_state["giris_bildirim"]:
        tur, mesaj = st.session_state.pop("giris_bildirim")
        if tur == "ok":
            st.success(mesaj)
        elif tur == "warn":
            st.warning(mesaj)
        else:
            st.error(mesaj)

    bugun_giris, belge_adedi, genel_toplam, tum_belgeler = get_ozet_ve_gecmis()

    def _liste_icerigini_renderla(tam_ekran_modu: bool):
        if not tum_belgeler:
            st.info(
                "Henüz kaydedilmiş stok girişi veya alış faturası bulunmuyor. Yukarıdaki formdan ilk belgenizi ekleyebilirsiniz."
            )
            return

        with st.container():
            st.markdown(
                '<div class="sg-sabit-ust-kutu">',
                unsafe_allow_html=True,
            )

            if tam_ekran_modu:
                ust_col1, ust_col2 = st.columns([0.85, 5.15], gap="small", vertical_alignment="center")
                with ust_col1:
                    if st.button(
                        "🡸",
                        type="secondary",
                        use_container_width=True,
                        key=f"giris_tam_ekran_geri_{rev}",
                        help="Geri Dön",
                    ):
                        genis_ekrani_sifirla()
                        st.rerun()
                with ust_col2:
                    st.text_input(
                        "Ara",
                        placeholder="🔍",
                        label_visibility="collapsed",
                        key=f"giris_arama_tam_{rev}",
                        on_change=_on_liste_enter,
                        args=(f"giris_arama_tam_{rev}",),
                    )
            else:
                ust_satir_sol, ust_satir_sag = st.columns([4.4, 0.8], gap="small", vertical_alignment="center")
                with ust_satir_sol:
                    st.text_input(
                        "Ara",
                        placeholder="🔍",
                        label_visibility="collapsed",
                        key=f"giris_arama_{rev}",
                        on_change=_on_liste_enter,
                        args=(f"giris_arama_{rev}",),
                    )
                with ust_satir_sag:
                    if st.button(
                        "🔲",
                        type="secondary",
                        use_container_width=True,
                        key=f"giris_genis_ekran_btn_{rev}",
                        help="Geniş ekranda aç",
                    ):
                        genis_ekrani_ac()
                        st.rerun()

            aktif_liste_arama = str(st.session_state.get("giris_liste_sonuc") or "").strip()
            if aktif_liste_arama:
                f_col1, f_col2 = st.columns([4.2, 1.2], gap="small")
                with f_col1:
                    st.caption(f"Filtre: **{aktif_liste_arama}**")
                with f_col2:
                    if st.button("Temizle", key=f"giris_filtre_sifirla_{rev}", use_container_width=True):
                        st.session_state["giris_liste_sonuc"] = ""
                        st.rerun()

            filtre_col1, filtre_col2 = st.columns(2, gap="small")
            with filtre_col1:
                secilen_tur = st.selectbox(
                    "Belge Türü",
                    ["Tüm Türler", "İrsaliye", "Alış Faturası"],
                    key=f"giris_tur_filtre_{rev}_{'tam' if tam_ekran_modu else 'norm'}",
                )
            with filtre_col2:
                gorunum_turu = st.selectbox(
                    "Görünüm Türü",
                    ["Mobil Kartlar", "Özet Tablo"],
                    key=f"giris_gorunum_{rev}_{'tam' if tam_ekran_modu else 'norm'}",
                )

            st.markdown(
                "</div>",
                unsafe_allow_html=True,
            )

        filtrelenen = tum_belgeler
        if secilen_tur != "Tüm Türler":
            filtrelenen = [b for b in filtrelenen if (b.get("belge_turu") or "Alış Faturası") == secilen_tur]
        if aktif_liste_arama:
            q = tr_lower(aktif_liste_arama)
            filtrelenen = [
                b
                for b in filtrelenen
                if q in tr_lower(b.get("belge_no"))
                or q in tr_lower(b.get("cari_unvan"))
                or q in tr_lower(b.get("islem_tarihi"))
                or q in tr_lower(_tarih_tr(b.get("islem_tarihi")))
                or any(
                    q in tr_lower(k.get("stok_adi"))
                    or q in tr_lower(k.get("stok_kodu"))
                    for k in (b.get("kalemler") or [])
                )
            ]

        if not tam_ekran_modu:
            st.caption(f"Gösterilen kayıt: {len(filtrelenen)} (Toplam: {len(tum_belgeler)})")

        if not filtrelenen:
            st.info("Gösterilecek stok giriş belgesi bulunamadı.")
        elif gorunum_turu == "Mobil Kartlar":
                    kapsayici_sinif = "sg-tam-ekran-liste" if tam_ekran_modu else "sg-scroll-panel"
                    st.markdown(f'<div class="{kapsayici_sinif}">', unsafe_allow_html=True)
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
            <td style="padding:6px 8px; border-bottom:1px solid #f1f5f9; font-weight:600; color:#0f172a;">{baslik_harfleri_buyut(k['stok_adi'])}</td>
            <td style="padding:6px 8px; border-bottom:1px solid #f1f5f9; text-align:right; color:#334155; white-space:nowrap;">{format_tr(k['miktar'])} {k['birim']} × ₺ {format_tr(k['birim_fiyat'])}</td>
            <td style="padding:6px 8px; border-bottom:1px solid #f1f5f9; text-align:right; font-weight:700; color:#0f172a; white-space:nowrap;">₺ {format_tr(k['tutar'])}</td>
            </tr>"""
                            for k in (b.get("kalemler") or [])
                        ) or """<tr>
            <td colspan="3" style="padding:8px; text-align:center; color:#64748b;">Kalem kaydı bulunmuyor</td>
            </tr>"""

                        st.markdown(
                                            f"""<div style="position:relative; background:#ffffff; border:1px solid #e2e8f0; border-radius:12px; padding:10px 48px 10px 12px; margin-bottom:8px; box-shadow:0 1px 3px rgba(0,0,0,0.04);">
                            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                            <span style="font-weight:700; font-size:14px; color:#0f172a;">{b['belge_no']}</span>
                            <span class="kat-rozet">{belge_tur}</span>
                            </div>
                            <div style="font-size:12px; color:#64748b; margin-top:2px;">{cari_ad} • {_tarih_tr(b['islem_tarihi'])}</div>
                            <div style="font-size:12px; color:#334155; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin:6px 0;">
                            <span>📌 Durum: <strong>{b['durum']}</strong></span>
                            <span>💰 Genel Toplam: <strong style="color:#0f766e;">₺ {format_tr(genel_top_b)}</strong></span>
                            </div>
                            <details style="border-top:1px solid #cbd5e1; padding-top:8px; margin-top:4px;">
                            <summary style="list-style:none; cursor:pointer; font-size:12px; font-weight:700; color:#0f766e;">
                            &gt; Detay &amp; İşlem
                            </summary>
                            <div style="margin-top:8px; background:#f4f8f9; border:1px solid #cce3e6; border-radius:10px; padding:10px; font-size:12px; color:#1e293b;">
                            <div style="display:flex; justify-content:space-between; border-bottom:1px dashed #b2d3d8; padding-bottom:8px; margin-bottom:8px; gap:8px; flex-wrap:wrap;">
                            <div>
                            <div style="font-weight:700; color:#164e63; font-size:13px;">{belge_tur.upper()}</div>
                            <div style="color:#475569; margin-top:2px;">Belge No: <strong>{b['belge_no']}</strong></div>
                            <div style="color:#475569;">Cari: <strong>{cari_ad}</strong></div>
                            </div>
                            <div style="text-align:right;">
                            <div style="color:#475569;">İşlem: <strong>{_tarih_tr(b.get('islem_tarihi'))}</strong></div>
                            <div style="color:#0f766e; font-weight:700; margin-top:2px;">{b.get('durum') or 'STOK İŞLENDİ'}</div>
                            </div>
                            </div>
                            <div style="overflow-x:auto; background:#ffffff; border:1px solid #cce3e6; border-radius:8px;">
                            <table style="width:100%; border-collapse:collapse; font-size:11.5px;">
                            <thead>
                            <tr style="background:#164e63; color:#ffffff;">
                            <th style="padding:6px 8px; text-align:left; color:#ffffff;">Ürün / Kalem</th>
                            <th style="padding:6px 8px; text-align:right; color:#ffffff;">Miktar × Fiyat</th>
                            <th style="padding:6px 8px; text-align:right; color:#ffffff;">Tutar</th>
                            </tr>
                            </thead>
                            <tbody>
                            {kalem_satirlari_html}
                            </tbody>
                            </table>
                            </div>
                            <div style="margin-top:8px; display:flex; justify-content:flex-end;">
                            <table style="width:240px; max-width:100%; border-collapse:collapse; font-size:12px; background:#ffffff; border:1px solid #cce3e6; border-radius:8px; overflow:hidden;">
                            <tr>
                            <td style="padding:4px 8px; text-align:left; color:#334155;">Ara Toplam</td>
                            <td style="padding:4px 8px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(ara_top_b)}</td>
                            </tr>
                            <tr>
                            <td style="padding:4px 8px; text-align:left; color:#334155;">KDV (%{format_tr(kdv_orani_b)})</td>
                            <td style="padding:4px 8px; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">₺ {format_tr(kdv_tut_b)}</td>
                            </tr>
                            <tr style="background:#dff2ef; border-top:1px solid #0f766e;">
                            <td style="padding:5px 8px; text-align:left; font-weight:700; color:#164e63;">Genel Toplam</td>
                            <td style="padding:5px 8px; text-align:right; font-weight:700; color:#164e63; white-space:nowrap;">₺ {format_tr(genel_top_b)}</td>
                            </tr>
                            </table>
                            </div>
                            </div>
                            </details>
                            </div>""",
                                            unsafe_allow_html=True,
                                        )
                        st.button(
                            "✏️",
                            key=f"kart_duzenle_{b_id}_{rev}_{'tam' if tam_ekran_modu else 'norm'}",
                            on_click=belgeyi_forma_aktar,
                            args=(b_id,),
                            help="Belgeyi düzenlemek için forma aktar",
                        )
                    st.markdown("</div>", unsafe_allow_html=True)
            
##########################################################3
        else:
            satirlar_html = []
            for b in filtrelenen:
                cari_tablo = baslik_harfleri_buyut(b.get("cari_unvan") or "Genel Tedarikçi")
                kalem_ozet = "<br>".join(
                    f"{baslik_harfleri_buyut(k['stok_adi'])} ({format_tr(k['miktar'])} {k['birim']} × ₺ {format_tr(k['birim_fiyat'])})"
                    for k in (b.get("kalemler") or [])
                ) or "-"
                satirlar_html.append(
                    f"<tr>"
                    f"<td><strong>{b['belge_no']}</strong><br><span style=\"font-size:11px;color:#64748b;\">{b.get('belge_turu') or 'Alış Faturası'}</span></td>"
                    f"<td>{_tarih_tr(b.get('islem_tarihi'))}</td>"
                    f"<td>{cari_tablo}</td>"
                    f"<td style=\"white-space:normal;min-width:160px;\">{kalem_ozet}</td>"
                    f"<td class=\"num-col\">₺ {format_tr(b.get('ara_toplam', 0.0))}</td>"
                    f"<td class=\"num-col\">%{format_tr(b.get('kdv_orani', 0.0))}<br><span style=\"font-size:11px;color:#64748b;\">₺ {format_tr(b.get('kdv_tutari', 0.0))}</span></td>"
                    f"<td>{b.get('durum') or 'STOK İŞLENDİ'}</td>"
                    f"<td class=\"num-col\"><strong>₺ {format_tr(b.get('genel_toplam', 0.0))}</strong></td>"
                    f"</tr>"
                )
            tablo_yuksekligi = "calc(100vh - 200px)" if tam_ekran_modu else "420px"
            st.markdown(
                f"""<div class="ozet-tablo-wrap" style="max-height:{tablo_yuksekligi}; overflow-y:auto;">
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
</div>""",
                unsafe_allow_html=True,
            )
            secenekler = {
                f"{b['belge_no']} - {baslik_harfleri_buyut(b.get('cari_unvan') or 'Genel Tedarikçi')}": int(b["id"])
                for b in filtrelenen
            }
            secilen_etiket = st.selectbox(
                "Düzenlemek için belge seçin",
                ["— Belge Seçin —"] + list(secenekler.keys()),
                key=f"giris_tablo_sec_{rev}_{'tam' if tam_ekran_modu else 'norm'}",
            )
            if secilen_etiket != "— Belge Seçin —":
                st.button(
                    "📌 Seçili Kaydı Forma Aktar",
                    type="secondary",
                    on_click=belgeyi_forma_aktar,
                    args=(secenekler[secilen_etiket],),
                    use_container_width=True,
                    key=f"giris_tablo_aktar_{rev}_{'tam' if tam_ekran_modu else 'norm'}",
                )

    if st.session_state.get("giris_tam_ekran_liste_acik"):
        _liste_icerigini_renderla(tam_ekran_modu=True)
        cariler = get_cariler()
        stoklar = get_stoklar()
        cari_oneri_veri = [
            {
                "id": c.get("id"),
                "cari_kodu": c.get("cari_kodu") or "",
                "unvan": baslik_harfleri_buyut(c.get("unvan") or ""),
                "grup": c.get("grup") or "Tedarikçi",
                "adres_ozet": ", ".join(
                    p for p in [c.get("adres"), c.get("ilce"), c.get("il")] if p and str(p).strip()
                )
                or (c.get("grup") or "Cari Kartı"),
            }
            for c in cariler
        ]
        stok_oneri_veri = [
            {
                "id": s.get("id"),
                "stok_kodu": s.get("stok_kodu") or "",
                "stok_adi": baslik_harfleri_buyut(s.get("stok_adi") or ""),
                "birim": normalize_birim(s.get("birim")),
                "alis_fiyati": float(s.get("alis_fiyati") or 0.0),
            }
            for s in stoklar
        ]
        canli_baslik_harfi_aktif_et()
        acilir_oneri_listesi_aktif_et(cari_oneri_veri, stok_oneri_veri)
        genis_ekran_liste_koprusu_aktif_et(True)
        canli_para_formati_aktif_et()
        tiklaninca_buyuyen_kutulari_aktif_et()
        return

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
        c_head, c_tog = st.columns([1.45, 1.0], gap="small")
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
                if tr_lower(c_item.get("unvan")) == q_cari:
                    secili_cari = c_item
                    break
        st.session_state["giris_secili_cari_id"] = int(secili_cari["id"]) if secili_cari else None

        urun_sorgu = baslik_harfleri_buyut(urun_ara_val)
        q_urun = tr_lower(urun_sorgu)

        secili_stok = None
        if urun_sorgu:
            tam_stok = [
                s_item
                for s_item in stoklar
                if tr_lower(s_item.get("stok_adi")) == q_urun
                or tr_lower(s_item.get("stok_kodu")) == q_urun
            ]
            if tam_stok:
                secili_stok = tam_stok[0]
            else:
                kismi_stok = [
                    s_item
                    for s_item in stoklar
                    if q_urun in tr_lower(s_item.get("stok_adi"))
                    or q_urun in tr_lower(s_item.get("stok_kodu"))
                ]
                if len(kismi_stok) == 1:
                    secili_stok = kismi_stok[0]
                elif not kismi_stok:
                    st.warning("Kayıtlı ürün bulunamadı. Sadece kayıtlı ürünlerle giriş yapılabilir.")

        st.session_state["giris_secili_stok_id"] = int(secili_stok["id"]) if secili_stok else None

        with st.expander("📐 Ölçü Gir (Opsiyonel - En × Boy × Adet)", expanded=False):
            m1, m2, m3 = st.columns(3, gap="small")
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
                yeni_rev = st.session_state["giris_form_rev"] + 1
                st.session_state["giris_form_rev"] = yeni_rev
                st.session_state[f"giris_belge_no_input_{yeni_rev}"] = belge_no
                st.session_state[f"giris_islem_tar_{yeni_rev}"] = islem_tarihi
                st.session_state[f"giris_vade_tar_{yeni_rev}"] = islem_tarihi
                st.session_state[f"giris_cari_ara_{yeni_rev}"] = cari_sorgu
                st.session_state[f"giris_urun_ara_{yeni_rev}"] = urun_sorgu
                st.session_state[f"giris_miktar_input_{yeni_rev}"] = sayiyi_metne_cevir(hesaplanan_m2)
                st.session_state[f"giris_birim_sec_{yeni_rev}"] = st.session_state.get(k_birim, "m²")
                st.session_state[f"giris_fiyat_input_{yeni_rev}"] = st.session_state.get(k_fiyat, "")
                st.session_state[f"giris_kdv_sec_{yeni_rev}"] = st.session_state.get(k_kdv, "")
                st.session_state[f"giris_en_input_{yeni_rev}"] = en_str
                st.session_state[f"giris_boy_input_{yeni_rev}"] = boy_str
                st.session_state[f"giris_adet_input_{yeni_rev}"] = adet_str
                st.rerun()

        k1, k2, k3, k4 = st.columns([1.0, 0.95, 1.15, 1.0], gap="small")
        with k1:
            miktar_str = st.text_input("Miktar", placeholder="0,00", key=k_miktar)
        with k2:
            birim_str = st.selectbox("Birim", BIRIM_SECENEKLERI, key=k_birim)
        with k3:
            fiyat_str = st.text_input("Alış Fiyat(₺)", placeholder="0,00", key=k_fiyat)
        with k4:
            kdv_str = st.text_input("KDV (%)", placeholder="0,00", key=k_kdv)

        kdv_orani = metni_sayiya_cevir(kdv_str)

        eslesen_urun_secimi = secili_stok

        if st.button("+ Kalem Ekle", type="primary", use_container_width=True, key=f"giris_kalem_ekle_btn_{rev}"):
            if not eslesen_urun_secimi:
                st.error("Mutlaka stok kartlarında kayıtlı bir ürün seçmelisiniz.")
            else:
                miktar_val = metni_sayiya_cevir(miktar_str)
                fiyat_val = metni_sayiya_cevir(fiyat_str)
                birim_temiz = normalize_birim(birim_str or eslesen_urun_secimi.get("birim") or "m²")
                if miktar_val <= 0:
                    st.error("Miktar sıfırdan büyük olmalıdır.")
                else:
                    tutar_val = round(miktar_val * fiyat_val, 2)
                    urun_adi_buyuk = baslik_harfleri_buyut(eslesen_urun_secimi["stok_adi"])
                    cari_adi_buyuk = cari_sorgu
                    st.session_state["giris_kalemler"].append(
                        {
                            "stok_id": eslesen_urun_secimi["id"],
                            "stok_kodu": eslesen_urun_secimi["stok_kodu"],
                            "stok_adi": urun_adi_buyuk,
                            "birim": birim_temiz,
                            "miktar": miktar_val,
                            "birim_fiyat": fiyat_val,
                            "tutar": tutar_val,
                        }
                    )
                    yeni_rev = st.session_state["giris_form_rev"] + 1
                    st.session_state["giris_form_rev"] = yeni_rev
                    st.session_state["giris_secili_stok_id"] = None
                    st.session_state[f"giris_belge_no_input_{yeni_rev}"] = belge_no
                    st.session_state[f"giris_islem_tar_{yeni_rev}"] = islem_tarihi
                    st.session_state[f"giris_vade_tar_{yeni_rev}"] = islem_tarihi
                    st.session_state[f"giris_cari_ara_{yeni_rev}"] = cari_adi_buyuk
                    st.session_state[f"giris_urun_ara_{yeni_rev}"] = ""
                    st.session_state[f"giris_miktar_input_{yeni_rev}"] = ""
                    st.session_state[f"giris_birim_sec_{yeni_rev}"] = "m²"
                    st.session_state[f"giris_fiyat_input_{yeni_rev}"] = ""
                    st.session_state[f"giris_kdv_sec_{yeni_rev}"] = kdv_str
                    st.session_state[f"giris_en_input_{yeni_rev}"] = ""
                    st.session_state[f"giris_boy_input_{yeni_rev}"] = ""
                    st.session_state[f"giris_adet_input_{yeni_rev}"] = ""
                    st.rerun()

        def kalemi_forma_yukle(kalem_idx):
            kalem_list = st.session_state.get("giris_kalemler") or []
            if kalem_idx < 0 or kalem_idx >= len(kalem_list):
                return
            klm = kalem_list[kalem_idx]
            yeni_rev = st.session_state["giris_form_rev"] + 1
            st.session_state["giris_form_rev"] = yeni_rev

            eslesen_s = None
            for stok in stoklar:
                if klm.get("stok_id") and stok["id"] == klm["stok_id"]:
                    eslesen_s = stok
                    break
                if tr_lower(stok["stok_adi"]) == tr_lower(klm.get("stok_adi") or ""):
                    eslesen_s = stok
                    break

            st.session_state["giris_secili_stok_id"] = int(eslesen_s["id"]) if eslesen_s else None
            st.session_state[f"giris_cari_ara_{yeni_rev}"] = cari_sorgu
            st.session_state[f"giris_urun_ara_{yeni_rev}"] = baslik_harfleri_buyut(
                eslesen_s["stok_adi"] if eslesen_s else (klm.get("stok_adi") or "")
            )
            st.session_state[f"giris_miktar_input_{yeni_rev}"] = sayiyi_metne_cevir(klm.get("miktar"))
            st.session_state[f"giris_birim_sec_{yeni_rev}"] = normalize_birim(klm.get("birim"))
            st.session_state[f"giris_fiyat_input_{yeni_rev}"] = sayiyi_metne_cevir(klm.get("birim_fiyat"))
            st.session_state[f"giris_belge_no_input_{yeni_rev}"] = belge_no
            st.session_state[f"giris_islem_tar_{yeni_rev}"] = islem_tarihi
            st.session_state[f"giris_vade_tar_{yeni_rev}"] = islem_tarihi
            st.session_state[f"giris_kdv_sec_{yeni_rev}"] = kdv_str
            st.session_state[f"giris_en_input_{yeni_rev}"] = ""
            st.session_state[f"giris_boy_input_{yeni_rev}"] = ""
            st.session_state[f"giris_adet_input_{yeni_rev}"] = ""

        kalemler = st.session_state["giris_kalemler"]
        if kalemler:
            st.markdown("**Belge Kalemleri**")
            for idx, klm in enumerate(kalemler):
                rk1, rk2, rk3 = st.columns([4.4, 0.8, 1.0], gap="small")
                with rk1:
                    st.markdown(
                        f'<div class="sg-item-row"><b>{idx + 1}. {klm["stok_adi"]}</b><br>'
                        f'{format_tr(klm["miktar"])} {klm["birim"]} × ₺ {format_tr(klm["birim_fiyat"])} = '
                        f'<b>₺ {format_tr(klm["tutar"])}</b></div>',
                        unsafe_allow_html=True,
                    )
                with rk2:
                    if st.button(
                        "✏️",
                        key=f"giris_klm_duzenle_{idx}_{rev}",
                        use_container_width=True,
                        help="Kalemi düzenlemek için forma yükle",
                    ):
                        kalemi_forma_yukle(idx)
                        st.rerun()
                with rk3:
                    if st.button("Sil", key=f"giris_klm_sil_{idx}_{rev}", use_container_width=True):
                        st.session_state["giris_kalemler"].pop(idx)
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

        kayitli_stok_idler = {int(s["id"]) for s in stoklar}
        kayitsiz_kalem_var = any(
            not k.get("stok_id") or int(k["stok_id"]) not in kayitli_stok_idler for k in kalemler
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
                elif kayitsiz_kalem_var:
                    st.error("Belgede stok kartlarında kayıtlı olmayan ürün var. Sadece kayıtlı ürünlerle giriş yapılabilir.")
                else:
                    cari_adi_kayit = baslik_harfleri_buyut(
                        secili_cari["unvan"]
                        if secili_cari
                        else (cari_sorgu or "Genel Tedarikçi")
                    )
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
                if not temiz_belge_no:
                    st.error("Belge / İrsaliye numarası boş bırakılamaz.")
                elif not kalemler:
                    st.error("Güncellemek için en az bir stok kalemi ekleyin.")
                elif kayitsiz_kalem_var:
                    st.error("Belgede stok kartlarında kayıtlı olmayan ürün var. Sadece kayıtlı ürünlerle giriş yapılabilir.")
                else:
                    cari_adi_kayit = baslik_harfleri_buyut(
                        secili_cari["unvan"]
                        if secili_cari
                        else (cari_sorgu or "Genel Tedarikçi")
                    )
                    ok, msg = belgeyi_veritabanina_kaydet(
                        belge_no=temiz_belge_no,
                        irsaliyeli=st.session_state["giris_irsaliyeli"],
                        islem_tarihi=islem_tarihi,
                        vade_tarihi=islem_tarihi,
                        cari_id=secili_cari["id"] if secili_cari else None,
                        cari_unvan=cari_adi_kayit,
                        kalemler=kalemler,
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

    liste_acik_onceki = bool(st.session_state.get("giris_liste_acik", False))
    with st.expander(
        f"📋 Stok Giriş Listesi ({len(tum_belgeler)} Kayıt)",
        expanded=liste_acik_onceki,
    ):
        st.session_state["giris_liste_acik"] = True
        _liste_icerigini_renderla(tam_ekran_modu=False)

    cari_oneri_veri = [
        {
            "id": c.get("id"),
            "cari_kodu": c.get("cari_kodu") or "",
            "unvan": baslik_harfleri_buyut(c.get("unvan") or ""),
            "grup": c.get("grup") or "Tedarikçi",
            "adres_ozet": ", ".join(
                p for p in [c.get("adres"), c.get("ilce"), c.get("il")] if p and str(p).strip()
            )
            or (c.get("grup") or "Cari Kartı"),
        }
        for c in cariler
    ]
    stok_oneri_veri = [
        {
            "id": s.get("id"),
            "stok_kodu": s.get("stok_kodu") or "",
            "stok_adi": baslik_harfleri_buyut(s.get("stok_adi") or ""),
            "birim": normalize_birim(s.get("birim")),
            "alis_fiyati": float(s.get("alis_fiyati") or 0.0),
        }
        for s in stoklar
    ]

    canli_baslik_harfi_aktif_et()
    acilir_oneri_listesi_aktif_et(cari_oneri_veri, stok_oneri_veri)
    genis_ekran_liste_koprusu_aktif_et(bool(st.session_state.get("giris_tam_ekran_liste_acik", False)))
    canli_para_formati_aktif_et()
    tiklaninca_buyuyen_kutulari_aktif_et()


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Giriş / İrsaliye", layout="wide", initial_sidebar_state="collapsed")
    fatura_giris_ekrani_bileseni()
