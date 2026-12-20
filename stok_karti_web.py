import json
import os
import re
import pandas as pd
import psycopg
from psycopg import errors as pg_errors
import streamlit as st
import streamlit.components.v1 as components

BIRIM_SECENEKLERI = ["Adet", "m²", "m³", "mtül", "Kg", "Litre", "Paket", "Kutu", "Metre"]


def _get_database_url() -> str:
    url = ""
    try:
        if "DATABASE_URL" in st.secrets:
            url = str(st.secrets["DATABASE_URL"]).strip()
    except Exception:
        url = ""
    if not url:
        url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL bulunamadı. Streamlit Secrets veya ortam değişkenini kontrol edin.")
    return url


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


def format_tr(val) -> str:
    try:
        num = float(val or 0.0)
    except (ValueError, TypeError):
        num = 0.0
    return f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def get_connection():
    return psycopg.connect(_get_database_url(), prepare_threshold=None)


def verileri_getir():
    with get_connection() as conn:
        df = pd.read_sql_query("SELECT * FROM public.stok_kartlari ORDER BY id DESC", conn)

    for alt_isim in ["stok_turu", "tur", "grup"]:
        if alt_isim in df.columns and "kategori" not in df.columns:
            df["kategori"] = df[alt_isim]
    if "kategori" not in df.columns:
        df["kategori"] = "Genel"
    df["kategori"] = df["kategori"].fillna("Genel").replace("", "Genel")

    for alt_kritik in ["kritik_seviye", "kritik_miktar", "min_stok"]:
        if "kritik_stok" not in df.columns and alt_kritik in df.columns:
            df["kritik_stok"] = df[alt_kritik]
    if "kritik_stok" not in df.columns:
        df["kritik_stok"] = 0.0
    df["kritik_stok"] = pd.to_numeric(df["kritik_stok"], errors="coerce").fillna(0.0)

    for col, varsayilan in [
        ("birim", "Adet"),
        ("alis_fiyati", 0.0),
        ("satis_fiyati", 0.0),
        ("miktar", 0.0),
    ]:
        if col not in df.columns:
            df[col] = varsayilan
        elif col != "birim":
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(varsayilan)
    df["birim"] = df["birim"].fillna("Adet").replace("", "Adet")
    return df


def otomatik_kod_uret(df):
    if df.empty or "stok_kodu" not in df.columns:
        return "STK-0001"
    sayilar = []
    for kod in df["stok_kodu"].dropna():
        m = re.search(r"(\d+)$", str(kod))
        if m:
            sayilar.append(int(m.group(1)))
    yeni_no = (max(sayilar) + 1) if sayilar else (len(df) + 1)
    return f"STK-{yeni_no:04d}"


def metni_sayiya_cevir(deger: str) -> float:
    if not deger or not str(deger).strip():
        return 0.0
    deger = str(deger).strip()
    eslesme = re.match(r"^([\d.]+)[.,](\d{1,2})$", deger)
    if eslesme:
        tam_kisim = eslesme.group(1).replace(".", "")
        kurus_kisim = eslesme.group(2)
        return float(f"{tam_kisim}.{kurus_kisim}")
    temiz = re.sub(r"[^\d]", "", deger)
    return float(temiz) if temiz else 0.0


def sayiyi_metne_cevir(sayi: float) -> str:
    if sayi is None or float(sayi) == 0.0:
        return "0,00"
    return f"{float(sayi):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def canli_para_formati_aktif_et():
    components.html(
        """
        <script>
        (function() {
            const doc = window.parent.document;

            function nativeInputSet(input, value) {
                const proto = window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) setter.call(input, value);
                else input.value = value;
                if (input._valueTracker) input._valueTracker.setValue("");
                input.dispatchEvent(new Event("input", { bubbles: true }));
            }

            function formatla(e) {
                if (e.isTrusted === false) return;
                const input = e.target;
                let val = String(input.value || "").replace(/[^0-9.,]/g, "");

                let kurusKismi = "";
                let tamKisim = val;

                const kurusMatch = val.match(/([.,])(\\d{0,2})$/);
                if (kurusMatch) {
                    const ayrac = kurusMatch[1];
                    const rakamlar = kurusMatch[2];
                    const oncesi = val.slice(0, val.length - kurusMatch[0].length);
                    if (ayrac === "," || rakamlar.length < 3) {
                        tamKisim = oncesi;
                        kurusKismi = "," + rakamlar;
                    }
                }

                let safRakam = tamKisim.replace(/\\D/g, "");
                if (safRakam.length > 1 && safRakam.startsWith("0")) {
                    safRakam = safRakam.replace(/^0+/, "") || "0";
                }
                const formatliTam = safRakam.replace(/\\B(?=(\\d{3})+(?!\\d))/g, ".");
                const yeniDeger = (safRakam || kurusKismi) ? (formatliTam + kurusKismi) : "";

                if (input.value !== yeniDeger) {
                    nativeInputSet(input, yeniDeger);
                }
            }

            function bagla() {
                const kutular = doc.querySelectorAll('div[data-testid="stTextInput"] input[placeholder="0,00"]');
                kutular.forEach(input => {
                    input.setAttribute("inputmode", "decimal");
                    input.style.textOverflow = "clip";
                    if (!input.dataset.formatBagli) {
                        input.dataset.formatBagli = "true";
                        input.addEventListener("input", formatla);
                    }
                });
            }

            bagla();
            const observer = new MutationObserver(bagla);
            observer.observe(doc.body, { childList: true, subtree: true });
        })();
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
            const hedefler = ["Alış Fiyatı", "Satış Fiyatı", "Kritik Uyarı"];

            if (!doc.getElementById("genis-kutu-stil-stk")) {
                const style = doc.createElement("style");
                style.id = "genis-kutu-stil-stk";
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

            function kapatTum(haric = null) {
                doc.querySelectorAll(".genis-kutu-aktif").forEach(el => {
                    if (el !== haric) el.classList.remove("genis-kutu-aktif");
                });
            }

            function bagla() {
                doc.querySelectorAll('div[data-testid="stTextInput"]').forEach(wrap => {
                    const lbl = wrap.querySelector("label");
                    const inp = wrap.querySelector('input[placeholder="0,00"]');
                    if (!lbl || !inp) return;
                    if (!hedefler.some(h => lbl.textContent.includes(h))) return;
                    if (inp.dataset.genisKutuBagli) return;
                    inp.dataset.genisKutuBagli = "true";

                    inp.addEventListener("focus", () => {
                        kapatTum(wrap);
                        wrap.classList.add("genis-kutu-aktif");
                    });
                    inp.addEventListener("keydown", e => {
                        if (e.key === "Enter" || e.key === "Escape") {
                            wrap.classList.remove("genis-kutu-aktif");
                            inp.blur();
                        }
                    });
                    inp.addEventListener("blur", () => {
                        setTimeout(() => {
                            if (doc.activeElement !== inp && !wrap.contains(doc.activeElement)) {
                                wrap.classList.remove("genis-kutu-aktif");
                            }
                        }, 180);
                    });
                });
            }

            if (!doc.body.dataset.genisKutuGlobalStk) {
                doc.body.dataset.genisKutuGlobalStk = "true";
                doc.addEventListener("pointerdown", e => {
                    const aktif = doc.querySelector(".genis-kutu-aktif");
                    if (!aktif || aktif.contains(e.target)) return;
                    if (e.target && e.target.closest && e.target.closest("iframe")) return;
                    kapatTum(null);
                }, true);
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


def acilir_oneri_listesini_aktif_et(stok_onerileri):
    stok_js = json.dumps(stok_onerileri if isinstance(stok_onerileri, list) else [], ensure_ascii=False)
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const stokList = {stok_js};

            if (!doc.getElementById("acilir-oneri-stil-stk")) {{
                const style = doc.createElement("style");
                style.id = "acilir-oneri-stil-stk";
                style.textContent = `
                    .acilir-oneri-menu {{
                        position: fixed !important;
                        z-index: 99998 !important;
                        background: #2c3e50 !important;
                        border: 1px solid #4a587f !important;
                        border-radius: 10px !important;
                        box-shadow: 0 12px 28px rgba(15, 23, 42, 0.35) !important;
                        max-height: 220px !important;
                        overflow-y: auto !important;
                        padding: 4px 0 !important;
                    }}
                    .acilir-oneri-oge {{
                        padding: 8px 12px !important;
                        cursor: pointer !important;
                        color: #f8fafc !important;
                        border-bottom: 1px solid rgba(255, 255, 255, 0.08) !important;
                        font-size: 12.5px !important;
                    }}
                    .acilir-oneri-oge:hover {{ background: #164e63 !important; }}
                    .acilir-oneri-baslik {{ font-weight: 700 !important; display: block !important; }}
                    .acilir-oneri-alt {{ font-size: 11px !important; color: #cbd5e1 !important; display: block !important; }}
                `;
                doc.head.appendChild(style);
            }}

            function trKucuk(s) {{
                return String(s || "").replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase();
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

            function kapat() {{
                const m = doc.getElementById("aktif-acilir-oneri-menu-stk");
                if (m) m.remove();
            }}

            function goster(inp) {{
                kapat();
                const q = trKucuk(inp.value).trim();
                if (!q) return;
                const eslesen = stokList.filter(x =>
                    trKucuk(x.ad).includes(q) || trKucuk(x.kod).includes(q) || trKucuk(x.kategori).includes(q)
                ).slice(0, 8);
                if (!eslesen.length) return;

                const rect = inp.getBoundingClientRect();
                if (!rect.width) return;

                const menu = doc.createElement("div");
                menu.id = "aktif-acilir-oneri-menu-stk";
                menu.className = "acilir-oneri-menu";
                menu.style.left = Math.max(8, rect.left) + "px";
                menu.style.top = (rect.bottom + 4) + "px";
                menu.style.width = Math.max(rect.width, 240) + "px";

                eslesen.forEach(item => {{
                    const div = doc.createElement("div");
                    div.className = "acilir-oneri-oge";
                    div.innerHTML = `<span class="acilir-oneri-baslik">${{item.ad}}</span><span class="acilir-oneri-alt">${{item.kod}} • ${{item.kategori}}</span>`;
                    div.addEventListener("pointerdown", e => {{
                        e.preventDefault();
                        const proto = window.HTMLInputElement.prototype;
                        const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                        if (setter) setter.call(inp, item.ad);
                        else inp.value = item.ad;
                        if (inp._valueTracker) inp._valueTracker.setValue("");
                        inp.dispatchEvent(new Event("input", {{ bubbles: true }}));
                        kapat();
                    }});
                    menu.appendChild(div);
                }});
                doc.body.appendChild(menu);
            }}

            function bagla() {{
                doc.querySelectorAll('div[data-testid="stTextInput"] input').forEach(inp => {{
                    const wrap = inp.closest('div[data-testid="stTextInput"]');
                    const lbl = wrap ? wrap.querySelector("label") : null;
                    const ph = inp.getAttribute("placeholder") || "";
                    const lblText = lbl ? lbl.textContent : "";

                    const buyukHarfHedefi =
                        lblText.includes("Stok Adı") ||
                        lblText.includes("Stok Türü / Kategori") ||
                        ph.includes("Ara");

                    if (!buyukHarfHedefi || inp.dataset.oneriStk) return;
                    inp.dataset.oneriStk = "true";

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
                        if (ph.includes("Ara")) goster(inp);
                    }});
                    inp.addEventListener("focus", () => {{
                        if (ph.includes("Ara")) goster(inp);
                    }});
                }});
            }}

            if (!doc.body.dataset.oneriGlobalStk) {{
                doc.body.dataset.oneriGlobalStk = "true";
                doc.addEventListener("pointerdown", e => {{
                    const m = doc.getElementById("aktif-acilir-oneri-menu-stk");
                    if (m && !m.contains(e.target) && e.target.tagName !== "INPUT") kapat();
                }}, true);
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


def _stok_detay_icerigi_ciz(row_dict: dict):
    st.markdown(
        f"""
        <div style="display:flex; justify-content:space-between; border-bottom:1px dashed #cbd5e1; padding-bottom:8px; margin-bottom:10px; gap:8px; flex-wrap:wrap; font-size:13px;">
            <div>
                <div style="font-weight:700; color:#0f172a; font-size:14px;">{baslik_harfleri_buyut(row_dict.get('stok_adi'))}</div>
                <div>Kod: <strong>{row_dict.get('stok_kodu') or '-'}</strong></div>
                <div>Kategori: <strong>{row_dict.get('kategori') or 'Genel'}</strong></div>
            </div>
            <div style="text-align:right;">
                <div>Birim: <strong>{row_dict.get('birim') or 'Adet'}</strong></div>
                <div>Kritik Uyarı: <strong>{format_tr(row_dict.get('kritik_stok', 0.0))}</strong></div>
                <div style="color:#0f766e; font-weight:700;">Mevcut: {format_tr(row_dict.get('miktar', 0.0))}</div>
            </div>
        </div>
        <div style="overflow-x:auto; background:#ffffff; border:1px solid #e2e8f0; border-radius:8px;">
            <table style="width:100%; border-collapse:collapse; font-size:13px;">
                <thead>
                    <tr style="background:#164e63; color:#ffffff;">
                        <th style="padding:8px 10px; text-align:left;">Alış Fiyatı</th>
                        <th style="padding:8px 10px; text-align:right;">Satış Fiyatı</th>
                        <th style="padding:8px 10px; text-align:right;">Stok Değeri (Satış)</th>
                    </tr>
                </thead>
                <tbody>
                    <tr>
                        <td style="padding:8px 10px; font-weight:600; color:#0f172a;">₺ {format_tr(row_dict.get('alis_fiyati', 0.0))}</td>
                        <td style="padding:8px 10px; text-align:right; font-weight:600; color:#0f172a;">₺ {format_tr(row_dict.get('satis_fiyati', 0.0))}</td>
                        <td style="padding:8px 10px; text-align:right; font-weight:700; color:#0f766e;">₺ {format_tr(float(row_dict.get('miktar', 0.0) or 0.0) * float(row_dict.get('satis_fiyati', 0.0) or 0.0))}</td>
                    </tr>
                </tbody>
            </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Stok Kartı Detayı")
    def _stok_tam_ekran_dialog(row_dict: dict):
        _stok_detay_icerigi_ciz(row_dict)


def stok_tam_ekran_ac(row_dict: dict):
    if hasattr(st, "dialog"):
        _stok_tam_ekran_dialog(row_dict)
    else:
        st.session_state["stk_tam_ekran_kayit"] = row_dict
        st.rerun()


def stok_karti_bileseni():
    duzenleme_aktif = bool(st.session_state.get("secili_id"))
    kaydet_primary = not duzenleme_aktif
    guncelle_primary = duzenleme_aktif
    sil_primary = duzenleme_aktif
    guncelle_pasif = not duzenleme_aktif

    st.markdown("""
<style>
*{ box-sizing:border-box !important; }
html, body, .stApp{
    background-color:#f4f6f8;
    overflow-x:hidden !important;
    max-width:100vw !important;
}
.main .block-container{
    max-width:100% !important;
    padding-top:0.75rem !important;
    padding-bottom:2rem !important;
    padding-left:0.75rem !important;
    padding-right:0.75rem !important;
}
.stk-banner{
    background:linear-gradient(135deg,#164e63 0%,#0f766e 100%);
    color:white;
    padding:15px 12px;
    border-radius:16px;
    margin-bottom:12px;
    box-shadow:0 4px 12px rgba(15,118,110,0.16);
}
.stk-stat-grid{
    display:grid;
    grid-template-columns:repeat(3,minmax(0,1fr));
    gap:6px;
    margin-top:10px;
}
.stk-stat-box{
    background:rgba(255,255,255,.12);
    border:1px solid rgba(255,255,255,.18);
    border-radius:10px;
    padding:8px 4px;
    text-align:center;
    min-width:0;
}
.stk-stat-label{ font-size:10.5px; color:#ccfbf1; }
.stk-stat-val{ font-size:14px; font-weight:700; margin-top:2px; }
.stk-header-bar{
    background:#ffffff;
    border:1px solid #e2e8f0;
    border-radius:12px;
    padding:11px 14px;
    margin-bottom:10px;
    display:flex;
    justify-content:space-between;
    align-items:center;
    box-shadow:0 1px 3px rgba(0,0,0,.04);
}
div.stButton > button[kind="primary"],
div.stButton > button[data-testid="stBaseButton-primary"]{
    background-color:#164e63 !important;
    border-color:#164e63 !important;
    color:#ffffff !important;
    font-weight:700 !important;
    opacity:1 !important;
}
div.stButton > button[kind="primary"]:hover,
div.stButton > button[data-testid="stBaseButton-primary"]:hover{
    background-color:#0f766e !important;
    border-color:#0f766e !important;
    color:#ffffff !important;
}
div.stButton > button[secondary],
div.stButton > button[kind="secondary"],
div.stButton > button[data-testid="stBaseButton-secondary"],
div.stButton > button:disabled{
    background-color:#ffffff !important;
    border-color:#cbd5e1 !important;
    color:#0f172a !important;
    font-weight:600 !important;
    opacity:1 !important;
}
div.stButton > button:disabled{ color:#94a3b8 !important; cursor:not-allowed !important; }
.ozet-tablo-wrap{
    width:100%;
    overflow-x:auto;
    border-radius:10px;
    border:1px solid #e2e8f0;
    background:white;
    margin-top:8px;
    box-shadow:0 6px 18px rgba(15,23,42,.08);
    -webkit-overflow-scrolling:touch;
}
.ozet-tablo{ width:100%; border-collapse:collapse; font-size:13px; background:#ffffff; }
.ozet-tablo thead tr{ background-color:#164e63; color:#ffffff; text-align:left; }
.ozet-tablo th, .ozet-tablo td{ padding:8px 10px; border-bottom:1px solid #f1f5f9; white-space:nowrap; color:#0f172a; }
.ozet-tablo th{ color:#ffffff; font-weight:700; }
.ozet-tablo tbody tr:nth-child(even){ background-color:#f8fafc; }
.ozet-tablo tbody tr:hover{ background-color:#f0fdfa; }
.ozet-liste-ozet-kutu{
    margin-top:10px;
    background:#ffffff;
    border:1px solid #e2e8f0;
    border-radius:10px;
    padding:10px 12px;
    display:flex;
    justify-content:flex-end;
    box-shadow:0 2px 8px rgba(15,23,42,.04);
}
.num-col{ text-align:right !important; font-variant-numeric:tabular-nums; }
.kat-rozet{
    background:#e0f2fe;
    color:#0369a1;
    font-size:11px;
    font-weight:700;
    padding:3px 10px;
    border-radius:99px;
    white-space:nowrap;
}
div[class*="st-key-kart_duzenle_"],
div[class*="st-key-kart_tam_ekran_"]{
    display:flex !important;
    justify-content:flex-end !important;
    align-items:center !important;
}
div[class*="st-key-kart_duzenle_"] button,
div[class*="st-key-kart_tam_ekran_"] button{
    background-color:#f8fafc !important;
    border:1px solid #cbd5e1 !important;
    border-radius:10px !important;
    padding:6px 6px !important;
    min-height:36px !important;
    height:36px !important;
    font-size:14px !important;
    line-height:1 !important;
    width:34px !important;
    min-width:34px !important;
    max-width:34px !important;
    box-shadow:0 1px 2px rgba(15,23,42,.06) !important;
}
div[class*="st-key-kart_duzenle_"] button:hover,
div[class*="st-key-kart_tam_ekran_"] button:hover{
    background-color:#e0f2fe !important;
    border-color:#0284c7 !important;
}
@media screen and (max-width:480px){
    .main .block-container{ padding-left:6px !important; padding-right:6px !important; padding-top:8px !important; }
    [data-testid="stHorizontalBlock"]{ display:flex !important; flex-direction:row !important; flex-wrap:nowrap !important; gap:4px !important; }
    [data-testid="stHorizontalBlock"] > div{ flex:1 1 0 !important; min-width:0 !important; }
    [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-kart_duzenle_"]),
    [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-kart_tam_ekran_"]){
        flex:0 0 auto !important;
        min-width:34px !important;
    }
    div[class*="st-key-kart_duzenle_"] button,
    div[class*="st-key-kart_tam_ekran_"] button{
        width:32px !important; min-width:32px !important; max-width:32px !important; font-size:12px !important; padding:4px !important;
    }
    .stk-banner{ padding:11px 8px !important; border-radius:12px !important; }
    .stk-stat-label{ font-size:9px !important; }
    .stk-stat-val{ font-size:11.5px !important; }
    .stk-header-bar{ padding:8px 10px !important; font-size:11px !important; }
    .kat-rozet{ font-size:9px !important; padding:2px 6px !important; }
    .ozet-tablo{ min-width:460px !important; font-size:10px !important; }
    .ozet-tablo th, .ozet-tablo td{ padding:5px 6px !important; }
    div[data-testid="stTextInput"] input, div[data-baseweb="select"] > div{ font-size:12px !important; }
    div.stButton > button:not([class*="kart_duzenle"]):not([class*="kart_tam_ekran"]){
        width:100% !important; min-width:0 !important; font-size:10px !important; padding:6px 2px !important; white-space:nowrap !important;
    }
}
</style>
""", unsafe_allow_html=True)

    if st.session_state.get("stk_tam_ekran_kayit") and not hasattr(st, "dialog"):
        with st.container(border=True):
            b_sol, b_sag = st.columns([5.2, 1.4], gap="small")
            with b_sol:
                st.markdown("### 🖥️ Stok Kartı Detayı")
            with b_sag:
                if st.button("✖ Kapat", key="stk_tam_ekran_kapat", use_container_width=True):
                    st.session_state["stk_tam_ekran_kayit"] = None
                    st.rerun()
            _stok_detay_icerigi_ciz(st.session_state["stk_tam_ekran_kayit"])

    df_all = verileri_getir()

    if "form_rev" not in st.session_state:
        st.session_state["form_rev"] = 0
    if "secili_id" not in st.session_state:
        st.session_state["secili_id"] = None
    if "stk_liste_filtre" not in st.session_state:
        st.session_state["stk_liste_filtre"] = ""
    if "stk_arama_temizle_bekliyor" not in st.session_state:
        st.session_state["stk_arama_temizle_bekliyor"] = False
    if "stk_tur_filtre_kalici" not in st.session_state:
        st.session_state["stk_tur_filtre_kalici"] = "Tüm Türler"
    if "stk_gorunum_kalici" not in st.session_state:
        st.session_state["stk_gorunum_kalici"] = "Mobil Kartlar"

    rev = st.session_state["form_rev"]
    k_ad = f"stk_adi_input_{rev}"
    k_birim = f"stk_birim_input_{rev}"
    k_kat = f"stk_kat_input_{rev}"
    k_alis = f"stk_alis_input_{rev}"
    k_satis = f"stk_satis_input_{rev}"
    k_kritik = f"stk_kritik_input_{rev}"

    if k_alis not in st.session_state:
        st.session_state[k_alis] = ""
    if k_satis not in st.session_state:
        st.session_state[k_satis] = ""
    if k_kritik not in st.session_state:
        st.session_state[k_kritik] = ""

    def formu_hazirla(row_dict=None):
        st.session_state["form_rev"] += 1
        yeni_rev = st.session_state["form_rev"]
        if not row_dict:
            st.session_state["secili_id"] = None
            st.session_state[f"stk_adi_input_{yeni_rev}"] = ""
            st.session_state[f"stk_birim_input_{yeni_rev}"] = "Adet"
            st.session_state[f"stk_kat_input_{yeni_rev}"] = ""
            st.session_state[f"stk_alis_input_{yeni_rev}"] = ""
            st.session_state[f"stk_satis_input_{yeni_rev}"] = ""
            st.session_state[f"stk_kritik_input_{yeni_rev}"] = ""
        else:
            st.session_state["secili_id"] = int(row_dict["id"])
            st.session_state[f"stk_adi_input_{yeni_rev}"] = baslik_harfleri_buyut(row_dict.get("stok_adi") or "")
            birim_val = str(row_dict.get("birim") or "Adet")
            st.session_state[f"stk_birim_input_{yeni_rev}"] = birim_val if birim_val in BIRIM_SECENEKLERI else "Adet"
            st.session_state[f"stk_kat_input_{yeni_rev}"] = baslik_harfleri_buyut(row_dict.get("kategori") or "")
            st.session_state[f"stk_alis_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("alis_fiyati", 0.0))
            st.session_state[f"stk_satis_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("satis_fiyati", 0.0))
            st.session_state[f"stk_kritik_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("kritik_stok", 5.0))

    toplam_kart = len(df_all)
    stok_turu_sayisi = df_all["kategori"].nunique() if not df_all.empty else 0
    toplam_miktar = df_all["miktar"].sum() if not df_all.empty else 0.0

    st.markdown(
        f"""<div class="stk-banner">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">📦 Stok Kartı Yönetimi</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Ürün tanımlama, otomatik kod üretimi ve katalog</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{toplam_kart}<br><span style="font-size:10px; font-weight:400;">Kart</span>
</div>
</div>
<div class="stk-stat-grid">
<div class="stk-stat-box"><div class="stk-stat-label">Toplam Kart</div><div class="stk-stat-val">{toplam_kart}</div></div>
<div class="stk-stat-box"><div class="stk-stat-label">Stok Türü</div><div class="stk-stat-val">{stok_turu_sayisi}</div></div>
<div class="stk-stat-box"><div class="stk-stat-label">Toplam Miktar</div><div class="stk-stat-val">{format_tr(toplam_miktar)}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="stk-header-bar">
<span style="font-weight:700; color:#0f172a;">🏷️ Stok Kartı Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Kod Aktif</span>
</div>""",
        unsafe_allow_html=True,
    )

    if "_bildirim" in st.session_state and st.session_state["_bildirim"]:
        tur_msg, icerik_msg = st.session_state["_bildirim"]
        st.session_state["_bildirim"] = None
        if tur_msg == "success":
            st.success(icerik_msg)
        elif tur_msg == "warning":
            st.warning(icerik_msg)
        elif tur_msg == "error":
            st.error(icerik_msg)

    with st.container(border=True):
        c_head, c_rozet = st.columns([1.6, 1.0], gap="small")
        with c_head:
            st.markdown("#### ✏️ Düzenleme" if duzenleme_aktif else "Stok Kartı")
        with c_rozet:
            if duzenleme_aktif:
                st.caption(f"Seçili ID: #{st.session_state['secili_id']}")

        c_sol, c_sag = st.columns(2, gap="small")
        with c_sol:
            otomatik_kod = otomatik_kod_uret(df_all)
            st.text_input("Stok Kodu", value=otomatik_kod, disabled=True)
            birim = st.selectbox("Birim", BIRIM_SECENEKLERI, key=k_birim)
        with c_sag:
            stok_adi = st.text_input("Stok Adı *", placeholder="", key=k_ad)
            kategori = st.text_input("Stok Türü / Kategori", placeholder="", key=k_kat)

        if hasattr(st, "dialog"):
            @st.dialog("Fiyat & Kritik Stok")
            def fiyat_kritik_genis_pencere(birim_etiketi: str):
                st.text_input("Alış Fiyatı (₺)", value=st.session_state.get(k_alis, ""), placeholder="0,00", key=f"_dlg_alis_{rev}")
                st.text_input("Satış Fiyatı (₺)", value=st.session_state.get(k_satis, ""), placeholder="0,00", key=f"_dlg_satis_{rev}")
                st.text_input(f"Kritik Uyarı ({birim_etiketi})", value=st.session_state.get(k_kritik, ""), placeholder="0,00", key=f"_dlg_kritik_{rev}")
                if st.button("Tamam", type="primary", use_container_width=True, key=f"_dlg_tamam_{rev}"):
                    st.session_state[k_alis] = st.session_state.get(f"_dlg_alis_{rev}", "")
                    st.session_state[k_satis] = st.session_state.get(f"_dlg_satis_{rev}", "")
                    st.session_state[k_kritik] = st.session_state.get(f"_dlg_kritik_{rev}", "")
                    st.rerun()

        with st.expander("⚙️ Fiyat & Kritik Stok Seviyesi (Opsiyonel)", expanded=False):
            f_col1, f_col2, f_col3 = st.columns(3, gap="small")
            with f_col1:
                alis_str = st.text_input("Alış Fiyatı (₺)", placeholder="0,00", key=k_alis)
            with f_col2:
                satis_str = st.text_input("Satış Fiyatı (₺)", placeholder="0,00", key=k_satis)
            with f_col3:
                kritik_str = st.text_input("Kritik Uyarı", placeholder="0,00", key=k_kritik)
            if hasattr(st, "dialog") and st.button("⛶ Geniş Ekranda Düzenle", use_container_width=True, key=f"fiyat_kritik_genis_btn_{rev}"):
                fiyat_kritik_genis_pencere(birim)

        satir1_col1, satir1_col2 = st.columns(2, gap="small")
        satir2_col1, satir2_col2 = st.columns(2, gap="small")

        with satir1_col1:
            if st.button("💾 Kaydet", type="primary" if kaydet_primary else "secondary", disabled=duzenleme_aktif, use_container_width=True):
                ad_temiz = baslik_harfleri_buyut(stok_adi)
                kat_kayit = baslik_harfleri_buyut(kategori) or "Genel"
                if not ad_temiz:
                    st.error("Lütfen Stok Adı giriniz.")
                else:
                    try:
                        with get_connection() as conn:
                            with conn.cursor() as cur:
                                cur.execute("SELECT stok_kodu FROM public.stok_kartlari")
                                mevcut_kodlar = [r[0] for r in cur.fetchall()]
                                guncel_df = pd.DataFrame({"stok_kodu": mevcut_kodlar})
                                kod_kayit = otomatik_kod_uret(guncel_df)
                                eklendi = False
                                for _ in range(50):
                                    try:
                                        cur.execute("SAVEPOINT sp_stok_insert")
                                        cur.execute(
                                            """
                                            INSERT INTO public.stok_kartlari
                                            (stok_kodu, stok_adi, birim, kategori, alis_fiyati, satis_fiyati, miktar, kritik_stok)
                                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                                            """,
                                            (
                                                kod_kayit, ad_temiz, birim, kat_kayit,
                                                metni_sayiya_cevir(alis_str), metni_sayiya_cevir(satis_str),
                                                0.0, metni_sayiya_cevir(kritik_str),
                                            ),
                                        )
                                        cur.execute("RELEASE SAVEPOINT sp_stok_insert")
                                        eklendi = True
                                        break
                                    except pg_errors.UniqueViolation:
                                        cur.execute("ROLLBACK TO SAVEPOINT sp_stok_insert")
                                        m = re.search(r"(\d+)$", kod_kayit)
                                        yeni_s = (int(m.group(1)) + 1) if m else 1
                                        kod_kayit = f"STK-{yeni_s:04d}"
                                if not eklendi:
                                    raise RuntimeError("Otomatik kod üretilemedi")
                            conn.commit()
                        st.session_state["_bildirim"] = ("success", f"'{ad_temiz}' ({kod_kayit}) kaydedildi!")
                        formu_hazirla(None)
                        st.rerun()
                    except pg_errors.UniqueViolation:
                        st.error("Bu stok kodu zaten kayıtlı!")
                    except Exception as exc:
                        st.error(f"Kayıt eklenirken hata oluştu: {exc}")

        with satir1_col2:
            if st.button("✏️ Güncelle", type="primary" if guncelle_primary else "secondary", disabled=guncelle_pasif, use_container_width=True):
                ad_temiz = baslik_harfleri_buyut(stok_adi)
                if not ad_temiz:
                    st.error("Lütfen Stok Adı giriniz.")
                else:
                    try:
                        with get_connection() as conn:
                            with conn.cursor() as cur:
                                cur.execute(
                                    """
                                    UPDATE public.stok_kartlari
                                    SET stok_adi=%s, birim=%s, kategori=%s, alis_fiyati=%s, satis_fiyati=%s, kritik_stok=%s
                                    WHERE id=%s
                                    """,
                                    (
                                        ad_temiz, birim, baslik_harfleri_buyut(kategori) or "Genel",
                                        metni_sayiya_cevir(alis_str), metni_sayiya_cevir(satis_str),
                                        metni_sayiya_cevir(kritik_str), st.session_state["secili_id"],
                                    ),
                                )
                            conn.commit()
                        st.session_state["_bildirim"] = ("success", "Stok kartı güncellendi!")
                        formu_hazirla(None)
                        st.rerun()
                    except pg_errors.UniqueViolation:
                        st.error("Bu stok kodu başka bir kayıt tarafından kullanılıyor!")
                    except Exception as exc:
                        st.error(f"Güncelleme sırasında hata oluştu: {exc}")

        with satir2_col1:
            if st.button("🗑️ Sil", type="primary" if sil_primary else "secondary", disabled=guncelle_pasif, use_container_width=True):
                try:
                    with get_connection() as conn:
                        with conn.cursor() as cur:
                            cur.execute("DELETE FROM public.stok_kartlari WHERE id=%s", (st.session_state["secili_id"],))
                        conn.commit()
                    st.session_state["_bildirim"] = ("warning", "Kayıt silindi.")
                    formu_hazirla(None)
                    st.rerun()
                except Exception as exc:
                    st.error(f"Silme sırasında hata oluştu: {exc}")

        with satir2_col2:
            st.button("🧹 Temizle", type="secondary", on_click=formu_hazirla, args=(None,), use_container_width=True)

    with st.expander(f"📋 Stok Kartı Listesi ({len(df_all)} Kayıt)", expanded=False):
        if df_all.empty:
            st.info("Henüz kayıtlı stok kartı bulunmuyor. Yukarıdaki formdan ilk ürün kartınızı ekleyebilirsiniz.")
        else:
            arama_key = f"stk_arama_{rev}"
            if st.session_state.get("stk_arama_temizle_bekliyor"):
                st.session_state[arama_key] = ""
                st.session_state["stk_arama_temizle_bekliyor"] = False

            def _arama_bitti_uygula():
                st.session_state["stk_liste_filtre"] = str(st.session_state.get(arama_key) or "").strip()
                st.session_state["stk_arama_temizle_bekliyor"] = True

            st.text_input("Ara", placeholder="🔍 Ara...", label_visibility="collapsed", key=arama_key, on_change=_arama_bitti_uygula)

            aktif_filtre = str(st.session_state.get("stk_liste_filtre") or "").strip()
            if aktif_filtre:
                f_col1, f_col2 = st.columns([4.2, 1.3], gap="small")
                with f_col1:
                    st.caption(f"Filtre: **{aktif_filtre}**")
                with f_col2:
                    if st.button("Temizle", key=f"stk_filtre_temizle_{rev}", use_container_width=True):
                        st.session_state["stk_liste_filtre"] = ""
                        st.session_state["stk_arama_temizle_bekliyor"] = True
                        st.rerun()

            filtre_col1, filtre_col2 = st.columns(2, gap="small")
            with filtre_col1:
                mevcut_turler = ["Tüm Türler"] + sorted(df_all["kategori"].unique().tolist())
                secilen_tur = st.selectbox(
                    "Stok Türü",
                    mevcut_turler,
                    index=mevcut_turler.index(st.session_state["stk_tur_filtre_kalici"])
                    if st.session_state["stk_tur_filtre_kalici"] in mevcut_turler else 0,
                    key=f"stk_tur_filtre_{rev}",
                )
                st.session_state["stk_tur_filtre_kalici"] = secilen_tur
            with filtre_col2:
                gorunum_secenekleri = ["Mobil Kartlar", "Özet Tablo"]
                gorunum_turu = st.selectbox(
                    "Görünüm Türü",
                    gorunum_secenekleri,
                    index=gorunum_secenekleri.index(st.session_state["stk_gorunum_kalici"])
                    if st.session_state["stk_gorunum_kalici"] in gorunum_secenekleri else 0,
                    key=f"stk_gorunum_{rev}",
                )
                st.session_state["stk_gorunum_kalici"] = gorunum_turu

            df_filt = df_all.copy()
            if secilen_tur != "Tüm Türler":
                df_filt = df_filt[df_filt["kategori"] == secilen_tur]
            if aktif_filtre:
                q = tr_lower(aktif_filtre)
                df_filt = df_filt[
                    df_filt["stok_adi"].apply(lambda x: q in tr_lower(x))
                    | df_filt["stok_kodu"].apply(lambda x: q in tr_lower(x))
                    | df_filt["kategori"].apply(lambda x: q in tr_lower(x))
                ]

            st.caption(f"Gösterilen kayıt: {len(df_filt)} / {len(df_all)}")

            if df_filt.empty:
                st.info("Gösterilecek stok kartı bulunamadı.")
            elif gorunum_turu == "Mobil Kartlar":
                kart_alani = st.container(height=620, border=False)
                with kart_alani:
                    for _, r in df_filt.iterrows():
                        r_dict = r.to_dict()
                        r_id = int(r["id"])
                        with st.container(border=True):
                            kart_ust_sol, kart_ust_sag = st.columns([4.2, 2.4], gap="small")
                            with kart_ust_sol:
                                st.markdown(
                                    f"""<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
<span style="font-weight:700; font-size:15px; color:#0f172a;">{baslik_harfleri_buyut(r['stok_adi'])}</span>
<span class="kat-rozet">{r['kategori']}</span>
</div>
<div style="font-size:12px; color:#64748b; margin-top:2px;">{r['stok_kodu']} • Birim: {r['birim']}</div>""",
                                    unsafe_allow_html=True,
                                )
                            with kart_ust_sag:
                                b_duz, b_tam = st.columns(2, gap="small")
                                with b_duz:
                                    st.button(
                                        "✏️",
                                        key=f"kart_duzenle_{r_id}_{rev}",
                                        on_click=formu_hazirla,
                                        args=(r_dict,),
                                        help="Kartı düzenlemek için forma aktar",
                                    )
                                with b_tam:
                                    if st.button("⛶", key=f"kart_tam_ekran_{r_id}_{rev}", help="Detayı tam ekran aç"):
                                        stok_tam_ekran_ac(r_dict)

                            st.markdown(
                                f"""<div style="font-size:12px; color:#334155; display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; margin:6px 0 4px 0;">
<span>📊 Mevcut: <strong style="color:#0f766e;">{format_tr(r['miktar'])} {r['birim']}</strong></span>
<span>💰 Satış: <strong style="color:#0f766e;">₺ {format_tr(r['satis_fiyati'])}</strong></span>
</div>
<details style="border-top:1px solid #e2e8f0; padding-top:6px; margin-top:4px;">
<summary style="list-style:none; cursor:pointer; font-size:12px; font-weight:700; color:#0f766e;">&gt; Detay &amp; Fiyat</summary>
<div style="margin-top:6px; font-size:12px; color:#0f172a;">
Alış: <strong>₺ {format_tr(r['alis_fiyati'])}</strong> • Satış: <strong>₺ {format_tr(r['satis_fiyati'])}</strong> • Kritik: <strong>{format_tr(r['kritik_stok'])}</strong>
</div>
</details>""",
                                unsafe_allow_html=True,
                            )
            else:
                satirlar_html = "".join(
                    f"<tr><td><strong>{baslik_harfleri_buyut(r['stok_adi'])}</strong><br><span style=\"font-size:11px;color:#64748b;\">{r['stok_kodu']}</span></td>"
                    f"<td>{r['kategori']}</td>"
                    f"<td class=\"num-col\">{format_tr(r['miktar'])} {r['birim']}</td>"
                    f"<td class=\"num-col\">₺ {format_tr(r['alis_fiyati'])}</td>"
                    f"<td class=\"num-col\"><strong>₺ {format_tr(r['satis_fiyati'])}</strong></td></tr>"
                    for _, r in df_filt.iterrows()
                )
                liste_miktar_top = float(df_filt["miktar"].sum())
                liste_satis_deger_top = float((df_filt["miktar"] * df_filt["satis_fiyati"]).sum())
                st.markdown(
                    f"""<div class="ozet-tablo-wrap">
<table class="ozet-tablo">
<thead><tr><th>Ürün / Kod</th><th>Tür</th><th class="num-col">Mevcut</th><th class="num-col">Alış</th><th class="num-col">Satış</th></tr></thead>
<tbody>{satirlar_html}</tbody>
</table>
</div>
<div class="ozet-liste-ozet-kutu">
<table style="width:280px; max-width:100%; border-collapse:collapse; font-size:13px;">
<tr><td style="padding:4px 6px; color:#334155;">Toplam Miktar</td><td style="padding:4px 6px; text-align:right; font-weight:600;">{format_tr(liste_miktar_top)}</td></tr>
<tr style="background:#e2e8f0;"><td style="padding:6px 6px; font-weight:700;">Stok Değeri (Satış)</td><td style="padding:6px 6px; text-align:right; font-weight:700;">₺ {format_tr(liste_satis_deger_top)}</td></tr>
</table>
</div>""",
                    unsafe_allow_html=True,
                )
                secenekler = {f"{r['stok_kodu']} - {baslik_harfleri_buyut(r['stok_adi'])}": r.to_dict() for _, r in df_filt.iterrows()}
                secilen_etiket = st.selectbox("Düzenlemek için stok seçin", ["— Stok Kartı Seçin —"] + list(secenekler.keys()), key=f"stk_tablo_sec_{rev}")
                if secilen_etiket != "— Stok Kartı Seçin —":
                    st.button(
                        "📌 Seçili Kaydı Forma Aktar",
                        type="secondary",
                        on_click=formu_hazirla,
                        args=(secenekler[secilen_etiket],),
                        use_container_width=True,
                        key=f"stk_tablo_aktar_{rev}",
                    )

    stok_onerileri = [
        {
            "ad": baslik_harfleri_buyut(r["stok_adi"]),
            "kod": str(r["stok_kodu"] or ""),
            "kategori": str(r["kategori"] or "Genel"),
        }
        for _, r in df_all.iterrows()
    ]

    canli_para_formati_aktif_et()
    tiklaninca_buyuyen_kutulari_aktif_et()
    acilir_oneri_listesini_aktif_et(stok_onerileri)


if __name__ == "__main__":
    st.set_page_config(page_title="STOK TAKİP PROGRAMI", layout="wide", initial_sidebar_state="collapsed")
    stok_karti_bileseni()