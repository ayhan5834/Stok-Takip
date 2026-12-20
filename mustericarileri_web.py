import html
import json
import os
import re
import pandas as pd
import psycopg
from psycopg import errors as pg_errors
import streamlit as st
import streamlit.components.v1 as components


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
        raise RuntimeError(
            "DATABASE_URL bulunamadı. Streamlit Secrets veya ortam değişkenini kontrol edin."
        )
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


def _get_conn():
    return psycopg.connect(_get_database_url(), prepare_threshold=None)


def _normalize_text(val):
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() == "none" else s


def _sanitize_vergi_no(val):
    rakamlar = re.sub(r"\D", "", _normalize_text(val))
    return rakamlar[:11]


def _format_telefon(val):
    rakamlar = re.sub(r"\D", "", _normalize_text(val))
    if not rakamlar:
        return ""
    if not rakamlar.startswith("0"):
        rakamlar = ("0" + rakamlar)[:11]
    else:
        rakamlar = rakamlar[:11]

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
        return False, "Lütfen geçerli bir e-posta adresi girin (örnek: ad@firma.com)."

    ilce_temiz = _normalize_text(ilce)
    if ilce_temiz and re.search(r"[0-9\u0660-\u0669\u06F0-\u06F9]", ilce_temiz):
        return False, "İlçe alanına rakam girilemez."

    vd_temiz = _normalize_text(vergi_dairesi)
    if vd_temiz and re.search(r"[0-9\u0660-\u0669\u06F0-\u06F9]", vd_temiz):
        return False, "Vergi Dairesi alanına rakam girilemez."

    return True, ""


def _canli_tel_ve_vno_aktif_et():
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

            function formatTelStr(raw) {
                let digits = String(raw || "").replace(/\\D/g, "");
                if (!digits) return "";
                if (!digits.startsWith("0")) {
                    digits = ("0" + digits).slice(0, 11);
                } else {
                    digits = digits.slice(0, 11);
                }
                if (digits.length <= 1) return "0 (";
                if (digits.length <= 4) return "0 (" + digits.slice(1);
                if (digits.length <= 7) return "0 (" + digits.slice(1, 4) + ") " + digits.slice(4);
                if (digits.length <= 9) return "0 (" + digits.slice(1, 4) + ") " + digits.slice(4, 7) + " " + digits.slice(7);
                return "0 (" + digits.slice(1, 4) + ") " + digits.slice(4, 7) + " " + digits.slice(7, 9) + " " + digits.slice(9, 11);
            }

            function formatTelInput(e) {
                if (e.isTrusted === false) return;
                const input = e.target;
                const raw = String(input.value || "");
                const digits = raw.replace(/\\D/g, "");

                if (!digits) {
                    if (input.value !== "") nativeInputSet(input, "");
                    return;
                }

                const prevLen = raw.length;
                const caret = typeof input.selectionStart === "number" ? input.selectionStart : prevLen;
                const formatted = formatTelStr(raw);

                if (input.value !== formatted) {
                    nativeInputSet(input, formatted);
                    try {
                        const nextPos = Math.max(0, Math.min(formatted.length, caret + (formatted.length - prevLen)));
                        input.setSelectionRange(nextPos, nextPos);
                    } catch (_) {}
                }
            }

            function formatVnoInput(e) {
                if (e.isTrusted === false) return;
                const input = e.target;
                const cleaned = String(input.value || "").replace(/\\D/g, "").slice(0, 11);
                if (input.value !== cleaned) {
                    nativeInputSet(input, cleaned);
                }
            }

            function stripDigits(val) {
                return String(val || "").replace(/[0-9\\u0660-\\u0669\\u06F0-\\u06F9]/g, "");
            }

            function blockDigitsKeydown(e) {
                if (e.ctrlKey || e.metaKey || e.altKey) return;
                if (/^[0-9]$/.test(e.key) || (e.code && e.code.startsWith("Numpad") && e.key.length === 1 && /[0-9]/.test(e.key))) {
                    e.preventDefault();
                }
            }

            function blockDigitsInput(e) {
                if (e.isTrusted === false) return;
                const input = e.target;
                const cleaned = stripDigits(input.value);
                if (input.value !== cleaned) {
                    nativeInputSet(input, cleaned);
                }
            }

            function blockDigitsPaste(e) {
                const clipboardData = e.clipboardData || window.clipboardData;
                if (!clipboardData) return;
                const pasted = clipboardData.getData("text") || "";
                const cleaned = stripDigits(pasted);
                if (pasted !== cleaned) {
                    e.preventDefault();
                    const input = e.target;
                    const start = input.selectionStart ?? input.value.length;
                    const end = input.selectionEnd ?? input.value.length;
                    const nextVal = stripDigits(input.value.slice(0, start) + cleaned + input.value.slice(end));
                    nativeInputSet(input, nextVal);
                }
            }

            function getLabelText(input) {
                const field = input.closest('[data-testid="stTextInput"]');
                if (!field) return "";
                const lbl = field.querySelector("label");
                const aria = input.getAttribute("aria-label") || "";
                return ((lbl ? lbl.innerText : "") + " " + aria).toLowerCase().trim();
            }

            function bagla() {
                const inputs = doc.querySelectorAll('[data-testid="stTextInput"] input');
                inputs.forEach(input => {
                    const lblText = getLabelText(input);
                    if (lblText.includes("telefon") && !input.dataset.telFormatBagli) {
                        input.dataset.telFormatBagli = "true";
                        input.setAttribute("inputmode", "tel");
                        input.setAttribute("maxlength", "17");
                        input.addEventListener("beforeinput", function(e) {
                            if (e.inputType === "deleteContentBackward" && input.value === "0 (") {
                                e.preventDefault();
                                nativeInputSet(input, "");
                            }
                        });
                        input.addEventListener("input", formatTelInput);
                    }
                    if ((lblText.includes("vergi no") || lblText.includes("tckn")) && !input.dataset.vnoFormatBagli) {
                        input.dataset.vnoFormatBagli = "true";
                        input.setAttribute("inputmode", "numeric");
                        input.setAttribute("maxlength", "11");
                        input.addEventListener("input", formatVnoInput);
                    }
                    if ((lblText.includes("ilçe") || lblText.includes("ilce") || lblText.includes("vergi dairesi")) && !input.dataset.noDigitBagli) {
                        input.dataset.noDigitBagli = "true";
                        input.addEventListener("keydown", blockDigitsKeydown);
                        input.addEventListener("input", blockDigitsInput);
                        input.addEventListener("paste", blockDigitsPaste);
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


def _cari_oneri_ve_buyuk_harf_aktif_et(cari_onerileri):
    cari_js = json.dumps(cari_onerileri if isinstance(cari_onerileri, list) else [], ensure_ascii=False)
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const cariList = {cari_js};

            if (!doc.getElementById("acilir-oneri-stil-cari")) {{
                const style = doc.createElement("style");
                style.id = "acilir-oneri-stil-cari";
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

            function nativeDegerAta(inp, val) {{
                const proto = window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) setter.call(inp, val);
                else inp.value = val;
                if (inp._valueTracker) inp._valueTracker.setValue("");
                inp.dispatchEvent(new Event("input", {{ bubbles: true }}));
            }}

            function kapat() {{
                const m = doc.getElementById("aktif-acilir-oneri-menu-cari");
                if (m) m.remove();
            }}

            function goster(inp) {{
                kapat();
                const q = trKucuk(inp.value).trim();
                if (!q) return;
                const eslesen = cariList.filter(x =>
                    trKucuk(x.unvan).includes(q) ||
                    trKucuk(x.kod).includes(q) ||
                    trKucuk(x.yetkili).includes(q) ||
                    trKucuk(x.konum).includes(q)
                ).slice(0, 8);
                if (!eslesen.length) return;

                const rect = inp.getBoundingClientRect();
                if (!rect.width) return;

                const menu = doc.createElement("div");
                menu.id = "aktif-acilir-oneri-menu-cari";
                menu.className = "acilir-oneri-menu";
                menu.style.left = Math.max(8, rect.left) + "px";
                menu.style.top = (rect.bottom + 4) + "px";
                menu.style.width = Math.max(rect.width, 240) + "px";

                eslesen.forEach(item => {{
                    const div = doc.createElement("div");
                    div.className = "acilir-oneri-oge";
                    div.innerHTML = `<span class="acilir-oneri-baslik">${{item.unvan}}</span><span class="acilir-oneri-alt">${{item.kod}} • ${{item.grup}}</span>`;
                    div.addEventListener("pointerdown", e => {{
                        e.preventDefault();
                        nativeDegerAta(inp, item.unvan);
                        kapat();
                    }});
                    menu.appendChild(div);
                }});
                doc.body.appendChild(menu);
            }}

            function bagla() {{
                doc.querySelectorAll('[data-testid="stTextInput"] input').forEach(inp => {{
                    const wrap = inp.closest('[data-testid="stTextInput"]');
                    const lbl = wrap ? wrap.querySelector("label") : null;
                    const lblText = lbl ? lbl.textContent : "";
                    const ph = inp.getAttribute("placeholder") || "";

                    const buyukHarfHedefi =
                        lblText.includes("Ticari Ünvan") ||
                        lblText.includes("Yetkili Kişi") ||
                        lblText.includes("Mahalle") ||
                        lblText.includes("Cadde") ||
                        lblText.includes("Sokak") ||
                        lblText.includes("İlçe") ||
                        lblText.includes("Vergi Dairesi") ||
                        ph.includes("Ara");

                    if (!buyukHarfHedefi || inp.dataset.cariOneriBagli) return;
                    inp.dataset.cariOneriBagli = "true";

                    inp.addEventListener("input", () => {{
                        const bas = inp.selectionStart ?? inp.value.length;
                        const son = inp.selectionEnd ?? inp.value.length;
                        const yeni = trBaslik(inp.value);
                        if (yeni !== inp.value) {{
                            nativeDegerAta(inp, yeni);
                            try {{ inp.setSelectionRange(bas, son); }} catch (_) {{}}
                        }}
                        if (ph.includes("Ara")) goster(inp);
                    }});
                    inp.addEventListener("focus", () => {{
                        if (ph.includes("Ara")) goster(inp);
                    }});
                }});
            }}

            if (!doc.body.dataset.cariOneriGlobal) {{
                doc.body.dataset.cariOneriGlobal = "true";
                doc.addEventListener("pointerdown", e => {{
                    const m = doc.getElementById("aktif-acilir-oneri-menu-cari");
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


def _get_table_columns(c):
    c.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'cariler'
        """
    )
    return {row[0]: row[0] for row in c.fetchall()}


def init_cari_db():
    with _get_conn() as conn:
        with conn.cursor() as c:
            mevcut_sutunlar = _get_table_columns(c)
            if not mevcut_sutunlar:
                return
            if "ticari_unvan" in mevcut_sutunlar:
                c.execute(
                    "UPDATE public.cariler SET ticari_unvan = '' WHERE LOWER(TRIM(COALESCE(ticari_unvan, ''))) = 'none'"
                )
            if "unvan" in mevcut_sutunlar:
                c.execute(
                    "UPDATE public.cariler SET unvan = '' WHERE LOWER(TRIM(COALESCE(unvan, ''))) = 'none'"
                )
            if {"unvan", "ticari_unvan"}.issubset(mevcut_sutunlar):
                c.execute(
                    """
                    UPDATE public.cariler
                    SET unvan = COALESCE(NULLIF(TRIM(ticari_unvan), ''), '')
                    WHERE unvan IS NULL OR TRIM(unvan) = ''
                    """
                )
                c.execute(
                    """
                    UPDATE public.cariler
                    SET ticari_unvan = COALESCE(NULLIF(TRIM(unvan), ''), '')
                    WHERE ticari_unvan IS NULL OR TRIM(ticari_unvan) = ''
                    """
                )
            if {"cari_adi", "ticari_unvan"}.issubset(mevcut_sutunlar):
                c.execute(
                    """
                    UPDATE public.cariler
                    SET cari_adi = COALESCE(NULLIF(TRIM(ticari_unvan), ''), cari_adi)
                    WHERE (cari_adi IS NULL OR TRIM(cari_adi) = '')
                      AND COALESCE(TRIM(ticari_unvan), '') <> ''
                    """
                )
        conn.commit()


def _generate_next_code_from_cursor(c):
    c.execute("SELECT cari_kodu FROM public.cariler WHERE cari_kodu IS NOT NULL")
    rows = c.fetchall()
    used_nums = set()
    used_codes = set()
    max_num = 0
    for row in rows:
        kod = _normalize_text(row[0])
        if kod:
            used_codes.add(kod.upper())
        rakamlar = "".join(filter(str.isdigit, kod))
        if rakamlar:
            try:
                n = int(rakamlar)
                used_nums.add(n)
                if n > max_num:
                    max_num = n
            except Exception:
                pass

    aday = max_num + 1
    while True:
        aday_kod = f"CR-{aday:04d}"
        if aday not in used_nums and aday_kod.upper() not in used_codes:
            return aday_kod
        aday += 1


def get_next_cari_kodu():
    with _get_conn() as conn:
        with conn.cursor() as c:
            return _generate_next_code_from_cursor(c)


def get_all_cariler():
    with _get_conn() as conn:
        df = pd.read_sql_query("SELECT * FROM public.cariler ORDER BY id DESC", conn)
    if not df.empty:
        if "ticari_unvan" not in df.columns:
            if "cari_adi" in df.columns:
                df["ticari_unvan"] = df["cari_adi"]
            elif "unvan" in df.columns:
                df["ticari_unvan"] = df["unvan"]
        else:
            df["ticari_unvan"] = df.apply(
                lambda r: (
                    _normalize_text(r.get("ticari_unvan"))
                    or _normalize_text(r.get("cari_adi"))
                    or _normalize_text(r.get("unvan"))
                ),
                axis=1,
            )
        for col, default in [
            ("grubu", "GENEL"),
            ("yetkili_kisi", ""),
            ("vergi_dairesi", ""),
            ("vergi_no", ""),
            ("telefon", ""),
            ("eposta", ""),
            ("il", ""),
            ("ilce", ""),
            ("mahalle", ""),
            ("cadde", ""),
            ("sokak", ""),
            ("kapi_no", ""),
            ("bakiye", 0.0),
        ]:
            if col not in df.columns:
                df[col] = default
    return df


def add_cari(
    cari_kodu,
    grubu,
    ticari_unvan,
    yetkili_kisi,
    vergi_dairesi,
    vergi_no,
    telefon,
    eposta,
    il,
    ilce,
    mahalle,
    cadde,
    sokak,
    kapi_no,
):
    valid, err = _validate_cari_fields(ticari_unvan, eposta, ilce, vergi_dairesi)
    if not valid:
        return False, err

    try:
        with _get_conn() as conn:
            with conn.cursor() as c:
                unvan_temiz = baslik_harfleri_buyut(ticari_unvan)
                mevcut_sutunlar = _get_table_columns(c)
                has_unvan = "unvan" in mevcut_sutunlar
                has_ticari_unvan = "ticari_unvan" in mevcut_sutunlar
                has_cari_adi = "cari_adi" in mevcut_sutunlar

                kod_adayi = _normalize_text(cari_kodu) or _generate_next_code_from_cursor(c)
                last_err = None

                for _ in range(100):
                    try:
                        alan_degerleri = {
                            "cari_kodu": kod_adayi,
                            "grubu": _normalize_text(grubu) or "GENEL",
                            "yetkili_kisi": baslik_harfleri_buyut(yetkili_kisi),
                            "vergi_dairesi": baslik_harfleri_buyut(vergi_dairesi),
                            "vergi_no": _sanitize_vergi_no(vergi_no),
                            "telefon": _format_telefon(telefon),
                            "eposta": _normalize_text(eposta),
                            "il": baslik_harfleri_buyut(il),
                            "ilce": baslik_harfleri_buyut(ilce),
                            "mahalle": baslik_harfleri_buyut(mahalle),
                            "cadde": baslik_harfleri_buyut(cadde),
                            "sokak": baslik_harfleri_buyut(sokak),
                            "kapi_no": _normalize_text(kapi_no),
                            "bakiye": 0.0,
                        }
                        if has_cari_adi:
                            alan_degerleri["cari_adi"] = unvan_temiz
                        if has_ticari_unvan:
                            alan_degerleri["ticari_unvan"] = unvan_temiz
                        if has_unvan:
                            alan_degerleri["unvan"] = unvan_temiz

                        kolon_adlari = [k for k in alan_degerleri.keys() if k in mevcut_sutunlar]
                        placeholders = ", ".join(["%s"] * len(kolon_adlari))
                        kolon_sql = ", ".join(kolon_adlari)
                        params = [alan_degerleri[k] for k in kolon_adlari]

                        c.execute("SAVEPOINT sp_cari_insert")
                        c.execute(
                            f"INSERT INTO public.cariler ({kolon_sql}) VALUES ({placeholders})",
                            params,
                        )
                        c.execute("RELEASE SAVEPOINT sp_cari_insert")
                        conn.commit()
                        return True, f"Cari hesap başarıyla kaydedildi. (Cari Kodu: {kod_adayi})"
                    except pg_errors.UniqueViolation as e:
                        c.execute("ROLLBACK TO SAVEPOINT sp_cari_insert")
                        last_err = str(e)
                        kod_adayi = _generate_next_code_from_cursor(c)
                    except psycopg.IntegrityError as e:
                        c.execute("ROLLBACK TO SAVEPOINT sp_cari_insert")
                        return False, f"Kayıt kısıtlaması hatası: {e}"
                return False, f"Otomatik cari kodu üretilemedi! ({last_err or 'Bilinmeyen çakışma'})"
    except Exception as e:
        return False, f"Hata oluştu: {e}"


def update_cari(
    cari_id,
    cari_kodu,
    grubu,
    ticari_unvan,
    yetkili_kisi,
    vergi_dairesi,
    vergi_no,
    telefon,
    eposta,
    il,
    ilce,
    mahalle,
    cadde,
    sokak,
    kapi_no,
):
    valid, err = _validate_cari_fields(ticari_unvan, eposta, ilce, vergi_dairesi)
    if not valid:
        return False, err

    try:
        with _get_conn() as conn:
            with conn.cursor() as c:
                unvan_temiz = baslik_harfleri_buyut(ticari_unvan)
                mevcut_sutunlar = _get_table_columns(c)
                has_unvan = "unvan" in mevcut_sutunlar
                has_ticari_unvan = "ticari_unvan" in mevcut_sutunlar
                has_cari_adi = "cari_adi" in mevcut_sutunlar

                guncel_alanlar = {
                    "cari_kodu": _normalize_text(cari_kodu),
                    "grubu": _normalize_text(grubu) or "GENEL",
                    "yetkili_kisi": baslik_harfleri_buyut(yetkili_kisi),
                    "vergi_dairesi": baslik_harfleri_buyut(vergi_dairesi),
                    "vergi_no": _sanitize_vergi_no(vergi_no),
                    "telefon": _format_telefon(telefon),
                    "eposta": _normalize_text(eposta),
                    "il": baslik_harfleri_buyut(il),
                    "ilce": baslik_harfleri_buyut(ilce),
                    "mahalle": baslik_harfleri_buyut(mahalle),
                    "cadde": baslik_harfleri_buyut(cadde),
                    "sokak": baslik_harfleri_buyut(sokak),
                    "kapi_no": _normalize_text(kapi_no),
                }
                if has_cari_adi:
                    guncel_alanlar["cari_adi"] = unvan_temiz
                if has_ticari_unvan:
                    guncel_alanlar["ticari_unvan"] = unvan_temiz
                if has_unvan:
                    guncel_alanlar["unvan"] = unvan_temiz

                kolon_adlari = [k for k in guncel_alanlar.keys() if k in mevcut_sutunlar]
                set_sql = ", ".join([f"{k}=%s" for k in kolon_adlari])
                params = [guncel_alanlar[k] for k in kolon_adlari] + [cari_id]

                c.execute(f"UPDATE public.cariler SET {set_sql} WHERE id=%s", params)
            conn.commit()
        return True, "Cari hesap güncellendi."
    except pg_errors.UniqueViolation:
        return False, "Bu cari kodu başka bir kayıtta kullanılıyor!"
    except psycopg.IntegrityError as e:
        return False, f"Güncelleme kısıtlaması hatası: {e}"
    except Exception as e:
        return False, f"Güncelleme hatası: {e}"


def delete_cari(cari_id):
    with _get_conn() as conn:
        with conn.cursor() as c:
            c.execute("DELETE FROM public.cariler WHERE id=%s", (cari_id,))
        conn.commit()


def format_tl(val):
    try:
        v = float(val)
    except Exception:
        v = 0.0
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"₺ {s}"


def _format_acik_adres(row):
    mah = baslik_harfleri_buyut(_normalize_text(row.get("mahalle")))
    cad = baslik_harfleri_buyut(_normalize_text(row.get("cadde")))
    sok = baslik_harfleri_buyut(_normalize_text(row.get("sokak")))
    no = _normalize_text(row.get("kapi_no"))
    ilce = baslik_harfleri_buyut(_normalize_text(row.get("ilce")))
    il = baslik_harfleri_buyut(_normalize_text(row.get("il")))

    parcalar = []
    if mah:
        parcalar.append(f"{mah} Mah.")
    if cad:
        parcalar.append(f"{cad} Cad.")
    if sok:
        parcalar.append(f"{sok} Sok.")
    if no:
        parcalar.append(f"No: {no}")

    il_ilce = "/".join([p for p in [ilce, il] if p])
    if il_ilce:
        parcalar.append(il_ilce)

    return " ".join(parcalar) if parcalar else "-"


def _cari_detay_icerigi_ciz(row_dict: dict):
    grp = _normalize_text(row_dict.get("grubu")).upper() or "GENEL"
    unvan = baslik_harfleri_buyut(
        _normalize_text(row_dict.get("ticari_unvan"))
        or _normalize_text(row_dict.get("cari_adi"))
        or _normalize_text(row_dict.get("unvan"))
        or "İsimsiz Cari"
    )
    bakiye = float(row_dict.get("bakiye") or 0.0)
    bakiye_etiket = (
        f"{format_tl(bakiye)} Alacak"
        if bakiye > 0
        else (f"{format_tl(bakiye)} Borç" if bakiye < 0 else "₺ 0,00")
    )

    st.markdown(
        f"""
        <div style="display:flex; justify-content:space-between; border-bottom:1px dashed #cbd5e1; padding-bottom:8px; margin-bottom:10px; gap:8px; flex-wrap:wrap; font-size:13px;">
            <div>
                <div style="font-weight:700; color:#0f172a; font-size:14px;">{html.escape(unvan)}</div>
                <div>Kod: <strong>{html.escape(_normalize_text(row_dict.get('cari_kodu')) or '-')}</strong> • Grup: <strong>{html.escape(grp)}</strong></div>
                <div>Yetkili: <strong>{html.escape(baslik_harfleri_buyut(_normalize_text(row_dict.get('yetkili_kisi'))) or '-')}</strong></div>
            </div>
            <div style="text-align:right;">
                <div>Tel: <strong>{html.escape(_normalize_text(row_dict.get('telefon')) or '-')}</strong></div>
                <div>E-Posta: <strong>{html.escape(_normalize_text(row_dict.get('eposta')) or '-')}</strong></div>
                <div style="color:#0f766e; font-weight:700;">{html.escape(bakiye_etiket)}</div>
            </div>
        </div>
        <div style="font-size:12.5px; color:#0f172a; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px;">
            <div><strong>Vergi:</strong> {html.escape(_normalize_text(row_dict.get('vergi_dairesi')) or '-')} / {html.escape(_normalize_text(row_dict.get('vergi_no')) or '-')}</div>
            <div style="margin-top:4px;"><strong>Adres:</strong> {html.escape(_format_acik_adres(row_dict))}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Cari Hesap Detayı")
    def _cari_tam_ekran_dialog(row_dict: dict):
        _cari_detay_icerigi_ciz(row_dict)


def cari_tam_ekran_ac(row_dict: dict):
    if hasattr(st, "dialog"):
        _cari_tam_ekran_dialog(row_dict)
    else:
        st.session_state["cari_tam_ekran_kayit"] = row_dict
        st.rerun()


def cari_hesaplar_bileseni():
    init_cari_db()

    st.markdown(
        """
        <style>
        * { box-sizing: border-box !important; }
        html, body, .stApp { background-color: #f4f6f8; overflow-x: hidden !important; max-width: 100vw !important; }
        .main .block-container { max-width: 100% !important; padding-top: 0.75rem !important; padding-bottom: 2rem !important; padding-left: 0.75rem !important; padding-right: 0.75rem !important; }
        .cari-hero-box { background: linear-gradient(135deg, #164e63 0%, #0f766e 100%); border-radius: 16px; padding: 15px 12px; color: #ffffff; margin-bottom: 12px; box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16); }
        .cari-hero-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
        .cari-hero-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; text-align: center; margin-top: 10px; }
        .cari-hero-item { background: rgba(255, 255, 255, 0.12); border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 10px; padding: 8px 4px; min-width: 0; }
        .cari-hero-label { font-size: 10.5px; color: #ccfbf1; font-weight: 600; margin-bottom: 2px; }
        .cari-hero-val { font-size: 15px; font-weight: 800; color: #ffffff; line-height: 1.15; }
        .cari-header-bar { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 11px 14px; margin: 10px 0 10px 0; display: flex; justify-content: space-between; align-items: center; gap: 8px; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04); }
        .form-sec-title { font-size: 13px; font-weight: 800; color: #164e63; margin: 8px 0 6px 0; }
        div[data-testid="stForm"] label, div[data-testid="stExpander"] label { white-space: nowrap !important; font-size: 12.5px !important; }
        div[data-testid="stForm"] div[data-baseweb="select"] span, div[data-testid="stExpander"] div[data-baseweb="select"] span { white-space: nowrap !important; overflow: hidden !important; text-overflow: ellipsis !important; font-size: 12.5px !important; }
        .badge-musteri { display: inline-block; background: #278046; color: #ffffff; font-size: 10px; font-weight: 800; padding: 2px 8px; border-radius: 6px; }
        .badge-tedarikci { display: inline-block; background: #b5891d; color: #ffffff; font-size: 10px; font-weight: 800; padding: 2px 8px; border-radius: 6px; }
        .badge-genel { display: inline-block; background: #164e63; color: #ffffff; font-size: 10px; font-weight: 800; padding: 2px 8px; border-radius: 6px; }
        .cari-title { font-size: 14px; font-weight: 800; color: #0f172a; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .cari-loc { font-size: 12px; color: #475569; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .bal-alacak { display: inline-block; background: #e6f4ea; color: #1e6e3a; font-size: 11px; font-weight: 800; padding: 3px 7px; border-radius: 6px; white-space: nowrap; }
        .bal-borc { display: inline-block; background: #fce8e6; color: #b3261e; font-size: 11px; font-weight: 800; padding: 3px 7px; border-radius: 6px; white-space: nowrap; }
        .bal-notr { display: inline-block; background: #f1f5f9; color: #475569; font-size: 11px; font-weight: 700; padding: 3px 7px; border-radius: 6px; white-space: nowrap; }
        .ozet-tablo-wrap { width: 100%; overflow-x: auto; border-radius: 10px; border: 1px solid #e2e8f0; background: #ffffff; margin-top: 6px; margin-bottom: 10px; box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08); -webkit-overflow-scrolling: touch; }
        .ozet-tablo { width: 100%; border-collapse: collapse; font-size: 12px; background: #ffffff; }
        .ozet-tablo thead tr { background-color: #164e63; color: #ffffff; text-align: left; }
        .ozet-tablo th, .ozet-tablo td { padding: 8px 10px; border-bottom: 1px solid #f1f5f9; white-space: nowrap; color: #0f172a; vertical-align: top; }
        .ozet-tablo th { color: #ffffff; font-weight: 700; }
        .ozet-tablo tbody tr:nth-child(even) { background-color: #f8fafc; }
        .ozet-tablo tbody tr:hover { background-color: #f0fdfa; }
        .ozet-liste-ozet-kutu { margin-top: 8px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 12px; display: flex; justify-content: flex-end; box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04); }
        .sub-meta { display: block; font-size: 11px; color: #64748b; margin-top: 2px; }
        .num-col { text-align: right !important; font-variant-numeric: tabular-nums; }
        div[data-testid="stFormSubmitButton"] > button { background-color: #164e63 !important; color: #ffffff !important; border: none !important; border-radius: 10px !important; font-weight: 700 !important; padding: 0.55rem 0.9rem !important; }
        div[data-testid="stFormSubmitButton"] > button:hover { background-color: #0f766e !important; color: #ffffff !important; }
        div[class*="st-key-kart_duzenle_"], div[class*="st-key-kart_tam_ekran_"] { display: flex !important; justify-content: flex-end !important; align-items: center !important; }
        div[class*="st-key-kart_duzenle_"] button, div[class*="st-key-kart_tam_ekran_"] button { background-color: #f8fafc !important; border: 1px solid #cbd5e1 !important; border-radius: 10px !important; padding: 6px 6px !important; min-height: 36px !important; height: 36px !important; font-size: 14px !important; line-height: 1 !important; width: 34px !important; min-width: 34px !important; max-width: 34px !important; }
        @media screen and (max-width: 480px) {
            .main .block-container { padding-left: 6px !important; padding-right: 6px !important; padding-top: 8px !important; }
            [data-testid="stHorizontalBlock"] { display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; gap: 4px !important; }
            [data-testid="stHorizontalBlock"] > div { flex: 1 1 0 !important; min-width: 0 !important; }
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-kart_duzenle_"]),
            [data-testid="stHorizontalBlock"] > div:has(div[class*="st-key-kart_tam_ekran_"]) { flex: 0 0 auto !important; min-width: 34px !important; }
            div[class*="st-key-kart_duzenle_"] button, div[class*="st-key-kart_tam_ekran_"] button { width: 32px !important; min-width: 32px !important; max-width: 32px !important; font-size: 12px !important; padding: 4px !important; }
            .cari-hero-box { padding: 11px 8px !important; border-radius: 12px !important; }
            .cari-hero-label { font-size: 9px !important; }
            .cari-hero-val { font-size: 12px !important; }
            .ozet-tablo { min-width: 600px !important; font-size: 10px !important; }
            .ozet-tablo th, .ozet-tablo td { padding: 5px 6px !important; }
            div[data-testid="stTextInput"] input, div[data-baseweb="select"] > div { font-size: 12px !important; }
            div.stButton > button:not([class*="kart_duzenle"]):not([class*="kart_tam_ekran"]),
            div[data-testid="stFormSubmitButton"] > button { width: 100% !important; min-width: 0 !important; font-size: 10px !important; padding: 6px 2px !important; white-space: nowrap !important; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.get("cari_tam_ekran_kayit") and not hasattr(st, "dialog"):
        with st.container(border=True):
            b_sol, b_sag = st.columns([5.2, 1.4], gap="small")
            with b_sol:
                st.markdown("### 🖥️ Cari Hesap Detayı")
            with b_sag:
                if st.button("✖ Kapat", key="cari_tam_ekran_kapat", use_container_width=True):
                    st.session_state["cari_tam_ekran_kayit"] = None
                    st.rerun()
            _cari_detay_icerigi_ciz(st.session_state["cari_tam_ekran_kayit"])

    df = get_all_cariler()
    toplam_cari = len(df)
    musteri_sayisi = int((df["grubu"].fillna("").str.upper() == "MÜŞTERİ").sum()) if not df.empty else 0
    tedarikci_sayisi = int((df["grubu"].fillna("").str.upper() == "TEDARİKÇİ").sum()) if not df.empty else 0

    st.markdown(
        f"""
        <div class="cari-hero-box">
            <div class="cari-hero-top">
                <div>
                    <div style="font-size:16px; font-weight:800;">🏢 Cari Hesap Yönetimi</div>
                    <div style="font-size:11.5px; color:#ccfbf1; margin-top:2px;">Müşteri, tedarikçi ve bakiye takibi</div>
                </div>
                <div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
                    {toplam_cari}<br><span style="font-size:10px; font-weight:400;">Cari</span>
                </div>
            </div>
            <div class="cari-hero-grid">
                <div class="cari-hero-item"><div class="cari-hero-label">Toplam Cari</div><div class="cari-hero-val">{toplam_cari}</div></div>
                <div class="cari-hero-item"><div class="cari-hero-label">Müşteri</div><div class="cari-hero-val">{musteri_sayisi}</div></div>
                <div class="cari-hero-item"><div class="cari-hero-label">Tedarikçi</div><div class="cari-hero-val">{tedarikci_sayisi}</div></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if "edit_cari_id" not in st.session_state:
        st.session_state.edit_cari_id = None
    if "cari_form_rev" not in st.session_state:
        st.session_state.cari_form_rev = 0
    if "cari_liste_filtre" not in st.session_state:
        st.session_state.cari_liste_filtre = ""
    if "cari_arama_temizle_bekliyor" not in st.session_state:
        st.session_state.cari_arama_temizle_bekliyor = False
    if "cari_grup_filtre_kalici" not in st.session_state:
        st.session_state.cari_grup_filtre_kalici = "Tümü"
    if "cari_gorunum_kalici" not in st.session_state:
        st.session_state.cari_gorunum_kalici = "Mobil Kartlar"

    rev = st.session_state.cari_form_rev
    edit_row = None
    if st.session_state.edit_cari_id is not None and not df.empty:
        matched = df[df["id"] == st.session_state.edit_cari_id]
        if not matched.empty:
            edit_row = matched.iloc[0]

    otomatik_kod = get_next_cari_kodu()

    expander_label = "✏️ Cari Hesabı Düzenle" if edit_row is not None else "➕ Yeni Cari Hesap Ekle"
    with st.expander(expander_label, expanded=True):
        with st.form(f"cari_kayit_formu_{rev}", clear_on_submit=(edit_row is None)):
            st.markdown('<div class="form-sec-title">1. Temel Bilgiler</div>', unsafe_allow_html=True)
            t1_a, t1_b = st.columns([1, 1], gap="small")
            with t1_a:
                default_kod = _normalize_text(edit_row["cari_kodu"]) if edit_row is not None else otomatik_kod
                st.text_input("Cari Kodu", value=default_kod or otomatik_kod, disabled=True)
            with t1_b:
                gruplar = ["GENEL", "MÜŞTERİ", "TEDARİKÇİ"]
                edit_grp = _normalize_text(edit_row["grubu"]).upper() if edit_row is not None else ""
                def_grp_idx = gruplar.index(edit_grp) if edit_grp in gruplar else 0
                grubu = st.selectbox("Grubu", gruplar, index=def_grp_idx)

            u1_a, u1_b = st.columns([1.2, 1], gap="small")
            with u1_a:
                edit_unvan_val = (
                    baslik_harfleri_buyut(
                        _normalize_text(edit_row.get("ticari_unvan"))
                        or _normalize_text(edit_row.get("cari_adi"))
                        or _normalize_text(edit_row.get("unvan"))
                    )
                    if edit_row is not None
                    else ""
                )
                ticari_unvan = st.text_input("Ticari Ünvan *", value=edit_unvan_val, placeholder="")
            with u1_b:
                yetkili_kisi = st.text_input(
                    "Yetkili Kişi",
                    value=baslik_harfleri_buyut(_normalize_text(edit_row["yetkili_kisi"])) if edit_row is not None else "",
                )

            i1_a, i1_b = st.columns([1, 1], gap="small")
            with i1_a:
                telefon = st.text_input(
                    "Telefon",
                    value=_format_telefon(edit_row["telefon"]) if edit_row is not None else "",
                    max_chars=17,
                    placeholder="",
                )
            with i1_b:
                eposta = st.text_input(
                    "E-Posta",
                    value=_normalize_text(edit_row["eposta"]) if edit_row is not None else "",
                )

            with st.expander("⚙️ Adres & Vergi Bilgileri (Opsiyonel)", expanded=(edit_row is not None)):
                s1_a, s1_b = st.columns([1, 1], gap="small")
                with s1_a:
                    mahalle = st.text_input("Mahalle", value=baslik_harfleri_buyut(_normalize_text(edit_row["mahalle"])) if edit_row is not None else "")
                with s1_b:
                    cadde = st.text_input("Cadde", value=baslik_harfleri_buyut(_normalize_text(edit_row["cadde"])) if edit_row is not None else "")

                s2_a, s2_b = st.columns([1.3, 0.7], gap="small")
                with s2_a:
                    sokak = st.text_input("Sokak", value=baslik_harfleri_buyut(_normalize_text(edit_row["sokak"])) if edit_row is not None else "")
                with s2_b:
                    kapi_no = st.text_input("No", value=_normalize_text(edit_row["kapi_no"]) if edit_row is not None else "")

                s3_a, s3_b = st.columns([1, 1], gap="small")
                with s3_a:
                    ilce = st.text_input("İlçe", value=baslik_harfleri_buyut(_normalize_text(edit_row["ilce"])) if edit_row is not None else "")
                with s3_b:
                    iller = ["İl Seçiniz", "İstanbul", "Ankara", "İzmir", "Bursa", "Antalya", "Adana", "Konya", "Gaziantep", "Kocaeli", "Mersin", "Diğer"]
                    def_il = baslik_harfleri_buyut(_normalize_text(edit_row["il"])) if edit_row is not None else ""
                    il_idx = iller.index(def_il) if def_il in iller else 0
                    il_secim = st.selectbox("İl", iller, index=il_idx)
                    il = "" if il_secim == "İl Seçiniz" else il_secim

                s4_a, s4_b = st.columns([1, 1], gap="small")
                with s4_a:
                    vergi_dairesi = st.text_input("Vergi Dairesi", value=baslik_harfleri_buyut(_normalize_text(edit_row["vergi_dairesi"])) if edit_row is not None else "")
                with s4_b:
                    vergi_no = st.text_input("Vergi No", value=_sanitize_vergi_no(edit_row["vergi_no"]) if edit_row is not None else "", max_chars=11, placeholder="")

            btn_label = "Değişiklikleri Güncelle" if edit_row is not None else "Cari Hesabı Kaydet"
            submitted = st.form_submit_button(btn_label, use_container_width=True)

            if submitted:
                valid, err = _validate_cari_fields(ticari_unvan, eposta, ilce, vergi_dairesi)
                if not valid:
                    st.error(err)
                elif edit_row is not None:
                    ok, msg = update_cari(
                        int(edit_row["id"]),
                        _normalize_text(edit_row["cari_kodu"]) or get_next_cari_kodu(),
                        grubu, ticari_unvan, yetkili_kisi, vergi_dairesi, vergi_no, telefon, eposta, il, ilce, mahalle, cadde, sokak, kapi_no,
                    )
                    if ok:
                        st.session_state.edit_cari_id = None
                        st.session_state.cari_form_rev += 1
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)
                else:
                    ok, msg = add_cari(
                        "", grubu, ticari_unvan, yetkili_kisi, vergi_dairesi, vergi_no, telefon, eposta, il, ilce, mahalle, cadde, sokak, kapi_no,
                    )
                    if ok:
                        st.session_state.cari_form_rev += 1
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

        if edit_row is not None:
            if st.button("Düzenlemeyi İptal Et", use_container_width=True):
                st.session_state.edit_cari_id = None
                st.session_state.cari_form_rev += 1
                st.rerun()

    with st.expander(f"📋 Kayıtlı Cariler ({toplam_cari} Kayıt)", expanded=True):
        if df.empty:
            st.info("Kayıtlı cari hesap bulunamadı. Yukarıdaki formdan yeni cari ekleyebilirsiniz.")
        else:
            arama_key = f"cari_arama_{rev}"
            if st.session_state.get("cari_arama_temizle_bekliyor"):
                st.session_state[arama_key] = ""
                st.session_state.cari_arama_temizle_bekliyor = False

            def _arama_bitti_uygula():
                st.session_state.cari_liste_filtre = str(st.session_state.get(arama_key) or "").strip()
                st.session_state.cari_arama_temizle_bekliyor = True

            st.text_input("Cari Ara", placeholder="🔍 Ara...", label_visibility="collapsed", key=arama_key, on_change=_arama_bitti_uygula)

            aktif_filtre = str(st.session_state.get("cari_liste_filtre") or "").strip()
            if aktif_filtre:
                f_col1, f_col2 = st.columns([4.2, 1.3], gap="small")
                with f_col1:
                    st.caption(f"Filtre: **{aktif_filtre}**")
                with f_col2:
                    if st.button("Temizle", key=f"cari_filtre_temizle_{rev}", use_container_width=True):
                        st.session_state.cari_liste_filtre = ""
                        st.session_state.cari_arama_temizle_bekliyor = True
                        st.rerun()

            f_col1, f_col2 = st.columns(2, gap="small")
            grup_secenekleri = ["Tümü", "MÜŞTERİ", "TEDARİKÇİ", "GENEL"]
            gorunum_secenekleri = ["Mobil Kartlar", "Özet Tablo"]
            with f_col1:
                grup_filtre = st.selectbox(
                    "Grup Filtresi",
                    grup_secenekleri,
                    index=grup_secenekleri.index(st.session_state.cari_grup_filtre_kalici)
                    if st.session_state.cari_grup_filtre_kalici in grup_secenekleri else 0,
                    label_visibility="collapsed",
                    key=f"cari_grup_filtre_{rev}",
                )
                st.session_state.cari_grup_filtre_kalici = grup_filtre
            with f_col2:
                gorunum_turu = st.selectbox(
                    "Görünüm Türü",
                    gorunum_secenekleri,
                    index=gorunum_secenekleri.index(st.session_state.cari_gorunum_kalici)
                    if st.session_state.cari_gorunum_kalici in gorunum_secenekleri else 0,
                    label_visibility="collapsed",
                    key=f"cari_gorunum_{rev}",
                )
                st.session_state.cari_gorunum_kalici = gorunum_turu

            filtered_df = df.copy()
            if grup_filtre != "Tümü":
                filtered_df = filtered_df[filtered_df["grubu"].fillna("").str.upper() == grup_filtre]
            if aktif_filtre:
                q = tr_lower(aktif_filtre)
                mask = (
                    filtered_df["ticari_unvan"].apply(lambda x: q in tr_lower(x))
                    | filtered_df["cari_kodu"].apply(lambda x: q in tr_lower(x))
                    | filtered_df["telefon"].apply(lambda x: q in tr_lower(x))
                    | filtered_df["yetkili_kisi"].apply(lambda x: q in tr_lower(x))
                    | filtered_df["eposta"].apply(lambda x: q in tr_lower(x))
                    | filtered_df["il"].apply(lambda x: q in tr_lower(x))
                    | filtered_df["ilce"].apply(lambda x: q in tr_lower(x))
                )
                filtered_df = filtered_df[mask]

            st.caption(f"Gösterilen kayıt: {len(filtered_df)} / {len(df)}")

            if filtered_df.empty:
                st.info("Gösterilecek cari hesap bulunamadı.")
            elif gorunum_turu == "Mobil Kartlar":
                with st.container(height=620, border=False):
                    for _, r in filtered_df.iterrows():
                        r_dict = r.to_dict()
                        r_id = int(r["id"])
                        grp = _normalize_text(r["grubu"]).upper() or "GENEL"
                        badge_cls = "badge-musteri" if grp == "MÜŞTERİ" else ("badge-tedarikci" if grp == "TEDARİKÇİ" else "badge-genel")
                        unvan_goster = baslik_harfleri_buyut(
                            _normalize_text(r.get("ticari_unvan"))
                            or _normalize_text(r.get("cari_adi"))
                            or _normalize_text(r.get("unvan"))
                            or "İsimsiz Cari"
                        )
                        konum = baslik_harfleri_buyut(_normalize_text(r["il"]) or _normalize_text(r["ilce"])) or "Belirtilmedi"
                        bakiye = float(r["bakiye"] or 0.0)
                        bal_html = (
                            f'<span class="bal-alacak">{format_tl(bakiye)} Alacak</span>' if bakiye > 0
                            else (f'<span class="bal-borc">{format_tl(bakiye)} Borç</span>' if bakiye < 0 else '<span class="bal-notr">₺ 0,00 Bakiye</span>')
                        )

                        with st.container(border=True):
                            kart_ust_sol, kart_ust_sag = st.columns([4.2, 2.4], gap="small")
                            with kart_ust_sol:
                                st.markdown(
                                    f"""<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
<span class="cari-title" title="{html.escape(unvan_goster)}">{html.escape(unvan_goster)}</span>
<span class="{badge_cls}">{html.escape(grp)}</span>
</div>
<div class="cari-loc">{html.escape(_normalize_text(r.get('cari_kodu')) or '-')} • 📍 {html.escape(konum)}</div>""",
                                    unsafe_allow_html=True,
                                )
                            with kart_ust_sag:
                                b_duz, b_tam = st.columns(2, gap="small")
                                with b_duz:
                                    if st.button("✏️", key=f"kart_duzenle_{r_id}_{rev}", help="Düzenle"):
                                        st.session_state.edit_cari_id = r_id
                                        st.session_state.cari_form_rev += 1
                                        st.rerun()
                                with b_tam:
                                    if st.button("⛶", key=f"kart_tam_ekran_{r_id}_{rev}", help="Detayı tam ekran aç"):
                                        cari_tam_ekran_ac(r_dict)

                            st.markdown(
                                f"""<div style="font-size:12px; color:#334155; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin:6px 0 4px 0;">
<span>{bal_html}</span>
<span>📞 {html.escape(_normalize_text(r.get('telefon')) or '-')}</span>
</div>
<details style="border-top:1px solid #e2e8f0; padding-top:6px; margin-top:4px;">
<summary style="list-style:none; cursor:pointer; font-size:12px; font-weight:700; color:#0f766e;">&gt; Detay &amp; İşlem</summary>
<div style="margin-top:6px; font-size:12px; color:#0f172a;">
Yetkili: <strong>{html.escape(baslik_harfleri_buyut(_normalize_text(r.get('yetkili_kisi'))) or '-')}</strong> • Adres: <strong>{html.escape(_format_acik_adres(r_dict))}</strong>
</div>
</details>""",
                                unsafe_allow_html=True,
                            )
            else:
                satirlar_html = []
                secenekler = {}
                for _, r in filtered_df.iterrows():
                    grp = _normalize_text(r["grubu"]).upper() or "GENEL"
                    kod_goster = _normalize_text(r.get("cari_kodu")) or "-"
                    unvan_goster = baslik_harfleri_buyut(
                        _normalize_text(r.get("ticari_unvan"))
                        or _normalize_text(r.get("cari_adi"))
                        or _normalize_text(r.get("unvan"))
                        or "İsimsiz Cari"
                    )
                    yetkili_goster = baslik_harfleri_buyut(_normalize_text(r.get("yetkili_kisi"))) or "-"
                    tel_goster = _normalize_text(r.get("telefon")) or "-"
                    eposta_goster = _normalize_text(r.get("eposta")) or "-"
                    vd_goster = baslik_harfleri_buyut(_normalize_text(r.get("vergi_dairesi"))) or "-"
                    vno_goster = _normalize_text(r.get("vergi_no")) or "-"
                    adres_goster = _format_acik_adres(r)
                    bakiye = float(r["bakiye"] or 0.0)
                    bakiye_metin = f"{format_tl(bakiye)} A" if bakiye > 0 else (f"{format_tl(bakiye)} B" if bakiye < 0 else "₺ 0,00")

                    iletisim_satirlari = [html.escape(yetkili_goster)]
                    if tel_goster != "-":
                        iletisim_satirlari.append(f"📞 {html.escape(tel_goster)}")
                    if eposta_goster != "-":
                        iletisim_satirlari.append(f"✉️ {html.escape(eposta_goster)}")
                    vergi_satiri = f"{html.escape(vd_goster)} / {html.escape(vno_goster)}" if (vd_goster != "-" or vno_goster != "-") else "-"

                    satirlar_html.append(
                        f"<tr>"
                        f"<td><strong>{html.escape(unvan_goster)}</strong><span class=\"sub-meta\">{html.escape(kod_goster)} • {html.escape(grp)}</span></td>"
                        f"<td>{'<span class=\"sub-meta\">'.join(iletisim_satirlari)}</td>"
                        f"<td>{vergi_satiri}</td>"
                        f"<td class=\"num-col\"><strong>{html.escape(bakiye_metin)}</strong></td>"
                        f"<td>{html.escape(adres_goster)}</td>"
                        f"</tr>"
                    )
                    secenekler[f"{kod_goster} - {unvan_goster}"] = int(r["id"])

                alacak_top = float(filtered_df.loc[filtered_df["bakiye"] > 0, "bakiye"].sum()) if not filtered_df.empty else 0.0
                borc_top = float(filtered_df.loc[filtered_df["bakiye"] < 0, "bakiye"].abs().sum()) if not filtered_df.empty else 0.0
                net_top = float(filtered_df["bakiye"].sum()) if not filtered_df.empty else 0.0

                st.markdown(
                    f"""<div class="ozet-tablo-wrap">
<table class="ozet-tablo"><thead><tr><th>Cari / Kod</th><th>Yetkili &amp; İletişim</th><th>Vergi Dairesi / No</th><th class="num-col">Bakiye</th><th>Adres</th></tr></thead><tbody>{''.join(satirlar_html)}</tbody></table>
</div>
<div class="ozet-liste-ozet-kutu">
<table style="width:280px; max-width:100%; border-collapse:collapse; font-size:13px;">
<tr><td style="padding:4px 6px; color:#334155;">Toplam Alacak</td><td style="padding:4px 6px; text-align:right; font-weight:600; color:#1e6e3a;">{format_tl(alacak_top)}</td></tr>
<tr><td style="padding:4px 6px; color:#334155;">Toplam Borç</td><td style="padding:4px 6px; text-align:right; font-weight:600; color:#b3261e;">{format_tl(borc_top)}</td></tr>
<tr style="background:#e2e8f0;"><td style="padding:6px 6px; font-weight:700;">Net Bakiye</td><td style="padding:6px 6px; text-align:right; font-weight:700;">{format_tl(net_top)}</td></tr>
</table>
</div>""",
                    unsafe_allow_html=True,
                )

                secilen_etiket = st.selectbox("Düzenlemek için cari seçin", ["— Cari Hesap Seçin —"] + list(secenekler.keys()), key=f"cari_tablo_sec_{rev}")
                if secilen_etiket != "— Cari Hesap Seçin —":
                    if st.button("📌 Seçili Cariyi Forma Aktar", use_container_width=True, key=f"cari_tablo_aktar_{rev}"):
                        st.session_state.edit_cari_id = secenekler[secilen_etiket]
                        st.session_state.cari_form_rev += 1
                        st.rerun()

    cari_onerileri = [
        {
            "unvan": baslik_harfleri_buyut(
                _normalize_text(r.get("ticari_unvan"))
                or _normalize_text(r.get("cari_adi"))
                or _normalize_text(r.get("unvan"))
            ),
            "kod": _normalize_text(r.get("cari_kodu")),
            "grup": _normalize_text(r.get("grubu")) or "GENEL",
            "yetkili": baslik_harfleri_buyut(_normalize_text(r.get("yetkili_kisi"))),
            "konum": baslik_harfleri_buyut(_normalize_text(r.get("il")) or _normalize_text(r.get("ilce"))),
        }
        for _, r in df.iterrows()
    ]

    _canli_tel_ve_vno_aktif_et()
    _cari_oneri_ve_buyuk_harf_aktif_et(cari_onerileri)


musteri_carileri_bileseni = cari_hesaplar_bileseni


if __name__ == "__main__":
    st.set_page_config(page_title="Cari Hesaplar", layout="wide", initial_sidebar_state="collapsed")
    musteri_carileri_bileseni()