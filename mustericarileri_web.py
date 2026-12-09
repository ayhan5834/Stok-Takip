import os
import re
import sqlite3
import html
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stok_takip.db")


def _get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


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
        const doc = window.parent.document;

        function nativeInputSet(input, value) {
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
            setter.call(input, value);
            input.dispatchEvent(new Event("input", { bubbles: true }));
        }

        function formatTelStr(raw) {
            let digits = (raw || "").replace(/\D/g, "");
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
            const formatted = formatTelStr(input.value);
            if (input.value !== formatted) {
                nativeInputSet(input, formatted);
            }
        }

        function formatVnoInput(e) {
            if (e.isTrusted === false) return;
            const input = e.target;
            const cleaned = (input.value || "").replace(/\D/g, "").slice(0, 11);
            if (input.value !== cleaned) {
                nativeInputSet(input, cleaned);
            }
        }

        function stripDigits(val) {
            return (val || "").replace(/[0-9\u0660-\u0669\u06F0-\u06F9]/g, "");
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
        </script>
        """,
        height=0,
        width=0,
    )


def _get_table_columns(c):
    return {row[1]: row for row in c.execute("PRAGMA table_info(cariler)").fetchall()}


def init_cari_db():
    conn = _get_conn()
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS cariler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cari_kodu TEXT UNIQUE,
            grubu TEXT DEFAULT 'GENEL',
            ticari_unvan TEXT NOT NULL,
            unvan TEXT,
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
            bakiye REAL DEFAULT 0.0
        )
        """
    )
    mevcut_sutunlar = _get_table_columns(c)
    gerekli_sutunlar = {
        "cari_kodu": "TEXT",
        "grubu": "TEXT DEFAULT 'GENEL'",
        "ticari_unvan": "TEXT",
        "unvan": "TEXT",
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
        "bakiye": "REAL DEFAULT 0.0",
    }
    for sutun, tip in gerekli_sutunlar.items():
        if sutun not in mevcut_sutunlar:
            c.execute(f"ALTER TABLE cariler ADD COLUMN {sutun} {tip}")

    mevcut_sutunlar = _get_table_columns(c)

    c.execute(
        "UPDATE cariler SET ticari_unvan = '' WHERE LOWER(TRIM(COALESCE(ticari_unvan, ''))) = 'none'"
    )
    if "unvan" in mevcut_sutunlar:
        c.execute(
            "UPDATE cariler SET unvan = '' WHERE LOWER(TRIM(COALESCE(unvan, ''))) = 'none'"
        )
        c.execute(
            """
            UPDATE cariler
            SET unvan = COALESCE(NULLIF(TRIM(ticari_unvan), ''), '')
            WHERE unvan IS NULL OR TRIM(unvan) = ''
            """
        )
        c.execute(
            """
            UPDATE cariler
            SET ticari_unvan = COALESCE(NULLIF(TRIM(unvan), ''), '')
            WHERE ticari_unvan IS NULL OR TRIM(ticari_unvan) = ''
            """
        )

    conn.commit()
    conn.close()


def _generate_next_code_from_cursor(c):
    c.execute("SELECT cari_kodu FROM cariler WHERE cari_kodu IS NOT NULL")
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
    conn = _get_conn()
    c = conn.cursor()
    try:
        return _generate_next_code_from_cursor(c)
    finally:
        conn.close()


def get_all_cariler():
    conn = _get_conn()
    df = pd.read_sql_query("SELECT * FROM cariler ORDER BY id DESC", conn)
    conn.close()
    if not df.empty:
        if "ticari_unvan" not in df.columns and "unvan" in df.columns:
            df["ticari_unvan"] = df["unvan"]
        elif "ticari_unvan" in df.columns and "unvan" in df.columns:
            df["ticari_unvan"] = df.apply(
                lambda r: _normalize_text(r.get("ticari_unvan")) or _normalize_text(r.get("unvan")),
                axis=1,
            )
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

    conn = _get_conn()
    c = conn.cursor()
    try:
        unvan_temiz = _normalize_text(ticari_unvan)
        mevcut_sutunlar = _get_table_columns(c)
        has_unvan = "unvan" in mevcut_sutunlar
        has_ticari_unvan = "ticari_unvan" in mevcut_sutunlar

        kod_adayi = _normalize_text(cari_kodu) or _generate_next_code_from_cursor(c)
        last_err = None

        for _ in range(100):
            try:
                alan_degerleri = {
                    "cari_kodu": kod_adayi,
                    "grubu": _normalize_text(grubu) or "GENEL",
                    "yetkili_kisi": _normalize_text(yetkili_kisi),
                    "vergi_dairesi": _normalize_text(vergi_dairesi),
                    "vergi_no": _sanitize_vergi_no(vergi_no),
                    "telefon": _format_telefon(telefon),
                    "eposta": _normalize_text(eposta),
                    "il": _normalize_text(il),
                    "ilce": _normalize_text(ilce),
                    "mahalle": _normalize_text(mahalle),
                    "cadde": _normalize_text(cadde),
                    "sokak": _normalize_text(sokak),
                    "kapi_no": _normalize_text(kapi_no),
                    "bakiye": 0.0,
                }
                if has_ticari_unvan:
                    alan_degerleri["ticari_unvan"] = unvan_temiz
                if has_unvan:
                    alan_degerleri["unvan"] = unvan_temiz

                kolon_adlari = [k for k in alan_degerleri.keys() if k in mevcut_sutunlar]
                placeholders = ", ".join(["?"] * len(kolon_adlari))
                kolon_sql = ", ".join(kolon_adlari)
                params = [alan_degerleri[k] for k in kolon_adlari]

                c.execute(
                    f"INSERT INTO cariler ({kolon_sql}) VALUES ({placeholders})",
                    params,
                )
                conn.commit()
                return True, f"Cari hesap başarıyla kaydedildi. (Cari Kodu: {kod_adayi})"
            except sqlite3.IntegrityError as e:
                last_err = str(e)
                if "UNIQUE" in last_err.upper() or "cari_kodu" in last_err.lower():
                    kod_adayi = _generate_next_code_from_cursor(c)
                else:
                    return False, f"Kayıt kısıtlaması hatası: {last_err}"
        return False, f"Otomatik cari kodu üretilemedi! ({last_err or 'Bilinmeyen çakışma'})"
    except Exception as e:
        return False, f"Hata oluştu: {e}"
    finally:
        conn.close()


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

    conn = _get_conn()
    c = conn.cursor()
    try:
        unvan_temiz = _normalize_text(ticari_unvan)
        mevcut_sutunlar = _get_table_columns(c)
        has_unvan = "unvan" in mevcut_sutunlar
        has_ticari_unvan = "ticari_unvan" in mevcut_sutunlar

        guncel_alanlar = {
            "cari_kodu": _normalize_text(cari_kodu),
            "grubu": _normalize_text(grubu) or "GENEL",
            "yetkili_kisi": _normalize_text(yetkili_kisi),
            "vergi_dairesi": _normalize_text(vergi_dairesi),
            "vergi_no": _sanitize_vergi_no(vergi_no),
            "telefon": _format_telefon(telefon),
            "eposta": _normalize_text(eposta),
            "il": _normalize_text(il),
            "ilce": _normalize_text(ilce),
            "mahalle": _normalize_text(mahalle),
            "cadde": _normalize_text(cadde),
            "sokak": _normalize_text(sokak),
            "kapi_no": _normalize_text(kapi_no),
        }
        if has_ticari_unvan:
            guncel_alanlar["ticari_unvan"] = unvan_temiz
        if has_unvan:
            guncel_alanlar["unvan"] = unvan_temiz

        kolon_adlari = [k for k in guncel_alanlar.keys() if k in mevcut_sutunlar]
        set_sql = ", ".join([f"{k}=?" for k in kolon_adlari])
        params = [guncel_alanlar[k] for k in kolon_adlari] + [cari_id]

        c.execute(f"UPDATE cariler SET {set_sql} WHERE id=?", params)
        conn.commit()
        return True, "Cari hesap güncellendi."
    except sqlite3.IntegrityError as e:
        err_msg = str(e)
        if "UNIQUE" in err_msg.upper() or "cari_kodu" in err_msg.lower():
            return False, "Bu cari kodu başka bir kayıtta kullanılıyor!"
        return False, f"Güncelleme kısıtlaması hatası: {err_msg}"
    except Exception as e:
        return False, f"Güncelleme hatası: {e}"
    finally:
        conn.close()


def delete_cari(cari_id):
    conn = _get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM cariler WHERE id=?", (cari_id,))
    conn.commit()
    conn.close()


def format_tl(val):
    try:
        v = float(val)
    except Exception:
        v = 0.0
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"₺ {s}"


def _format_acik_adres(row):
    mah = _normalize_text(row.get("mahalle"))
    cad = _normalize_text(row.get("cadde"))
    sok = _normalize_text(row.get("sokak"))
    no = _normalize_text(row.get("kapi_no"))
    ilce = _normalize_text(row.get("ilce"))
    il = _normalize_text(row.get("il"))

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


def cari_hesaplar_bileseni():
    init_cari_db()

    st.markdown(
        """
        <style>
        * {
            box-sizing: border-box !important;
        }

        .stApp {
            background-color: #f4f6f8;
            overflow-x: hidden !important;
        }

        .cari-hero-box {
            background: linear-gradient(135deg, #164e63 0%, #0f766e 100%);
            border-radius: 16px;
            padding: 18px 16px;
            color: #ffffff;
            margin-bottom: 14px;
            box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16);
        }

        .cari-hero-top {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
        }

        .cari-hero-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 8px;
            text-align: center;
            margin-top: 12px;
        }

        .cari-hero-item {
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.18);
            border-radius: 10px;
            padding: 10px 6px;
            min-width: 0;
        }

        .cari-hero-label {
            font-size: 11px;
            color: #ccfbf1;
            font-weight: 600;
            margin-bottom: 2px;
        }

        .cari-hero-val {
            font-size: 18px;
            font-weight: 800;
            color: #ffffff;
            line-height: 1.15;
        }

        .cari-header-bar {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 11px 14px;
            margin: 10px 0 10px 0;
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
        }

        .form-sec-title {
            font-size: 13px;
            font-weight: 800;
            color: #164e63;
            margin: 8px 0 6px 0;
            letter-spacing: 0.2px;
        }

        div[data-testid="stForm"] label,
        div[data-testid="stExpander"] label {
            white-space: nowrap !important;
            font-size: 12.5px !important;
        }

        div[data-testid="stForm"] div[data-baseweb="select"] > div,
        div[data-testid="stExpander"] div[data-baseweb="select"] > div {
            min-width: 0 !important;
        }

        div[data-testid="stForm"] div[data-baseweb="select"] span,
        div[data-testid="stExpander"] div[data-baseweb="select"] span {
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
            font-size: 12.5px !important;
        }

        .cari-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #0f766e;
            border-radius: 12px;
            padding: 11px 12px;
            margin-bottom: 6px;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
            min-width: 0;
        }

        .badge-musteri {
            display: inline-block;
            background: #278046;
            color: #ffffff;
            font-size: 10px;
            font-weight: 800;
            padding: 2px 8px;
            border-radius: 6px;
            letter-spacing: 0.3px;
            margin-bottom: 6px;
        }

        .badge-tedarikci {
            display: inline-block;
            background: #b5891d;
            color: #ffffff;
            font-size: 10px;
            font-weight: 800;
            padding: 2px 8px;
            border-radius: 6px;
            letter-spacing: 0.3px;
            margin-bottom: 6px;
        }

        .badge-genel {
            display: inline-block;
            background: #164e63;
            color: #ffffff;
            font-size: 10px;
            font-weight: 800;
            padding: 2px 8px;
            border-radius: 6px;
            letter-spacing: 0.3px;
            margin-bottom: 6px;
        }

        .cari-title {
            font-size: 14px;
            font-weight: 800;
            color: #0f172a;
            margin-bottom: 3px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .cari-loc {
            font-size: 12px;
            color: #475569;
            margin-bottom: 7px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .bal-alacak {
            display: inline-block;
            background: #e6f4ea;
            color: #1e6e3a;
            font-size: 11px;
            font-weight: 800;
            padding: 3px 7px;
            border-radius: 6px;
            white-space: nowrap;
        }

        .bal-borc {
            display: inline-block;
            background: #fce8e6;
            color: #b3261e;
            font-size: 11px;
            font-weight: 800;
            padding: 3px 7px;
            border-radius: 6px;
            white-space: nowrap;
        }

        .bal-notr {
            display: inline-block;
            background: #f1f5f9;
            color: #475569;
            font-size: 11px;
            font-weight: 700;
            padding: 3px 7px;
            border-radius: 6px;
            white-space: nowrap;
        }

        .ozet-tablo-wrap {
            width: 100%;
            overflow-x: auto;
            border-radius: 12px;
            border: 1px solid #e2e8f0;
            background: #ffffff;
            margin-top: 6px;
            margin-bottom: 10px;
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.05);
            -webkit-overflow-scrolling: touch;
        }

        .ozet-tablo {
            width: 100%;
            border-collapse: collapse;
            font-size: 12px;
        }

        .ozet-tablo thead tr {
            background-color: #164e63;
            color: #ffffff;
            text-align: left;
        }

        .ozet-tablo th,
        .ozet-tablo td {
            padding: 9px 10px;
            border-bottom: 1px solid #f1f5f9;
            white-space: nowrap;
            color: #1e293b;
            vertical-align: top;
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

        .sub-meta {
            display: block;
            font-size: 11px;
            color: #64748b;
            margin-top: 2px;
        }

        .num-col {
            text-align: right !important;
            font-variant-numeric: tabular-nums;
        }

        div[data-testid="stFormSubmitButton"] > button {
            background-color: #164e63 !important;
            color: #ffffff !important;
            border: none !important;
            border-radius: 10px !important;
            font-weight: 700 !important;
            padding: 0.55rem 0.9rem !important;
        }

        div[data-testid="stFormSubmitButton"] > button:hover {
            background-color: #0f766e !important;
            color: #ffffff !important;
        }

        @media screen and (max-width: 430px) {
            html,
            body,
            .stApp {
                overflow-x: hidden !important;
            }

            .main .block-container {
                max-width: 100% !important;
                padding-left: 6px !important;
                padding-right: 6px !important;
                padding-top: 10px !important;
            }

            [data-testid="stHorizontalBlock"] {
                display: flex !important;
                flex-direction: row !important;
                flex-wrap: nowrap !important;
                gap: 6px !important;
            }

            [data-testid="stHorizontalBlock"] > div {
                flex: 1 1 0 !important;
                min-width: 0 !important;
            }

            div[data-testid="stTextInput"] input,
            div[data-baseweb="select"] > div,
            div[data-baseweb="select"] span,
            label {
                font-size: 11px !important;
            }

            div.stButton > button,
            div[data-testid="stFormSubmitButton"] > button {
                width: 100% !important;
                min-width: 0 !important;
                font-size: 10px !important;
                padding: 6px 3px !important;
                white-space: nowrap !important;
            }

            .cari-hero-box {
                padding: 12px 10px !important;
                border-radius: 14px !important;
            }

            .cari-hero-grid {
                gap: 5px !important;
                margin-top: 8px !important;
            }

            .cari-hero-item {
                padding: 7px 4px !important;
            }

            .cari-hero-label {
                font-size: 9.5px !important;
            }

            .cari-hero-val {
                font-size: 14px !important;
            }

            .cari-header-bar {
                padding: 8px 10px !important;
                font-size: 11.5px !important;
            }

            .form-sec-title {
                font-size: 11.5px !important;
            }

            .cari-card {
                padding: 8px 9px !important;
                border-radius: 10px !important;
            }

            .badge-musteri,
            .badge-tedarikci,
            .badge-genel {
                font-size: 8.5px !important;
                padding: 2px 6px !important;
            }

            .cari-title {
                font-size: 12px !important;
            }

            .cari-loc {
                font-size: 10.5px !important;
                margin-bottom: 5px !important;
            }

            .bal-alacak,
            .bal-borc,
            .bal-notr {
                font-size: 9.5px !important;
                padding: 2px 5px !important;
            }

            .ozet-tablo {
                min-width: 680px !important;
                font-size: 10px !important;
            }

            .ozet-tablo th,
            .ozet-tablo td {
                padding: 5px 6px !important;
            }

            .sub-meta {
                font-size: 9px !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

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
                <div class="cari-hero-item">
                    <div class="cari-hero-label">Toplam Cari</div>
                    <div class="cari-hero-val">{toplam_cari}</div>
                </div>
                <div class="cari-hero-item">
                    <div class="cari-hero-label">Müşteri</div>
                    <div class="cari-hero-val">{musteri_sayisi}</div>
                </div>
                <div class="cari-hero-item">
                    <div class="cari-hero-label">Tedarikçi</div>
                    <div class="cari-hero-val">{tedarikci_sayisi}</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if "edit_cari_id" not in st.session_state:
        st.session_state.edit_cari_id = None

    edit_row = None
    if st.session_state.edit_cari_id is not None and not df.empty:
        matched = df[df["id"] == st.session_state.edit_cari_id]
        if not matched.empty:
            edit_row = matched.iloc[0]

    otomatik_kod = get_next_cari_kodu()

    expander_label = "✏️ Cari Hesabı Düzenle" if edit_row is not None else "➕ Yeni Cari Hesap Ekle"
    with st.expander(expander_label, expanded=True):
        with st.form("cari_kayit_formu", clear_on_submit=(edit_row is None)):
            st.markdown('<div class="form-sec-title">1. Temel Bilgiler</div>', unsafe_allow_html=True)
            t1_a, t1_b = st.columns([1, 1], gap="small")
            with t1_a:
                default_kod = _normalize_text(edit_row["cari_kodu"]) if edit_row is not None else otomatik_kod
                st.text_input("Cari Kodu", value=default_kod or otomatik_kod, disabled=True)
            with t1_b:
                gruplar = ["MÜŞTERİ", "TEDARİKÇİ", "GENEL"]
                edit_grp = _normalize_text(edit_row["grubu"]).upper() if edit_row is not None else ""
                def_grp_idx = gruplar.index(edit_grp) if edit_grp in gruplar else 0
                grubu = st.selectbox("Grubu", gruplar, index=def_grp_idx)

            u1_a, u1_b = st.columns([1.2, 1], gap="small")
            with u1_a:
                edit_unvan_val = (
                    _normalize_text(edit_row.get("ticari_unvan")) or _normalize_text(edit_row.get("unvan"))
                    if edit_row is not None
                    else ""
                )
                ticari_unvan = st.text_input(
                    "Ticari Ünvan *",
                    value=edit_unvan_val,
                    placeholder="",
                )
            with u1_b:
                yetkili_kisi = st.text_input(
                    "Yetkili Kişi",
                    value=_normalize_text(edit_row["yetkili_kisi"]) if edit_row is not None else "",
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
                    mahalle = st.text_input(
                        "Mahalle",
                        value=_normalize_text(edit_row["mahalle"]) if edit_row is not None else "",
                    )
                with s1_b:
                    cadde = st.text_input(
                        "Cadde",
                        value=_normalize_text(edit_row["cadde"]) if edit_row is not None else "",
                    )

                s2_a, s2_b = st.columns([1.3, 0.7], gap="small")
                with s2_a:
                    sokak = st.text_input(
                        "Sokak",
                        value=_normalize_text(edit_row["sokak"]) if edit_row is not None else "",
                    )
                with s2_b:
                    kapi_no = st.text_input(
                        "No",
                        value=_normalize_text(edit_row["kapi_no"]) if edit_row is not None else "",
                    )

                s3_a, s3_b = st.columns([1, 1], gap="small")
                with s3_a:
                    ilce = st.text_input(
                        "İlçe",
                        value=_normalize_text(edit_row["ilce"]) if edit_row is not None else "",
                    )
                with s3_b:
                    iller = [
                        "İl Seçiniz",
                        "İstanbul",
                        "Ankara",
                        "İzmir",
                        "Bursa",
                        "Antalya",
                        "Adana",
                        "Konya",
                        "Gaziantep",
                        "Kocaeli",
                        "Mersin",
                        "Diğer",
                    ]
                    def_il = _normalize_text(edit_row["il"]) if edit_row is not None else ""
                    il_idx = iller.index(def_il) if def_il in iller else 0
                    il_secim = st.selectbox("İl", iller, index=il_idx)
                    il = "" if il_secim == "İl Seçiniz" else il_secim

                s4_a, s4_b = st.columns([1, 1], gap="small")
                with s4_a:
                    vergi_dairesi = st.text_input(
                        "Vergi Dairesi",
                        value=_normalize_text(edit_row["vergi_dairesi"]) if edit_row is not None else "",
                    )
                with s4_b:
                    vergi_no = st.text_input(
                        "Vergi No",
                        value=_sanitize_vergi_no(edit_row["vergi_no"]) if edit_row is not None else "",
                        max_chars=11,
                        placeholder="",
                    )

            btn_label = "Değişiklikleri Güncelle" if edit_row is not None else "Cari Hesabı Kaydet"
            submitted = st.form_submit_button(btn_label, use_container_width=True)

            if submitted:
                valid, err = _validate_cari_fields(ticari_unvan, eposta, ilce, vergi_dairesi)
                if not valid:
                    st.error(err)
                else:
                    if edit_row is not None:
                        ok, msg = update_cari(
                            int(edit_row["id"]),
                            _normalize_text(edit_row["cari_kodu"]) or get_next_cari_kodu(),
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
                        )
                        if ok:
                            st.session_state.edit_cari_id = None
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
                    else:
                        ok, msg = add_cari(
                            "",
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
                        )
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)

        if edit_row is not None:
            if st.button("Düzenlemeyi İptal Et", use_container_width=True):
                st.session_state.edit_cari_id = None
                st.rerun()

    st.markdown(
        """
        <div class="cari-header-bar">
            <span style="font-weight:700; color:#0f172a;">📋 Kayıtlı Cariler</span>
            <span style="font-size:11.5px; font-weight:700; color:#0284c7;">Görünüm Seçilebilir</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    arama = st.text_input(
        "Cari Ara",
        placeholder="",
        label_visibility="collapsed",
    )

    f_col1, f_col2 = st.columns(2, gap="small")
    with f_col1:
        grup_filtre = st.selectbox(
            "Grup Filtresi",
            ["Tümü", "MÜŞTERİ", "TEDARİKÇİ", "GENEL"],
            label_visibility="collapsed",
        )
    with f_col2:
        gorunum_turu = st.selectbox(
            "Görünüm Türü",
            ["Mobil Kartlar", "Özet Tablo"],
            label_visibility="collapsed",
        )

    filtered_df = df.copy()
    if not filtered_df.empty:
        if grup_filtre != "Tümü":
            filtered_df = filtered_df[filtered_df["grubu"].fillna("").str.upper() == grup_filtre]
        if arama.strip():
            q = arama.strip().lower()
            mask = (
                filtered_df["ticari_unvan"].fillna("").str.lower().str.contains(q)
                | filtered_df["cari_kodu"].fillna("").str.lower().str.contains(q)
                | filtered_df["telefon"].fillna("").str.lower().str.contains(q)
                | filtered_df["yetkili_kisi"].fillna("").str.lower().str.contains(q)
                | filtered_df["eposta"].fillna("").str.lower().str.contains(q)
                | filtered_df["il"].fillna("").str.lower().str.contains(q)
                | filtered_df["ilce"].fillna("").str.lower().str.contains(q)
                | filtered_df["mahalle"].fillna("").str.lower().str.contains(q)
                | filtered_df["cadde"].fillna("").str.lower().str.contains(q)
                | filtered_df["sokak"].fillna("").str.lower().str.contains(q)
            )
            filtered_df = filtered_df[mask]

    st.caption(f"Gösterilen kayıt: {len(filtered_df)} / {len(df)}")

    if filtered_df.empty:
        st.info("Kayıtlı cari hesap bulunamadı. Yukarıdaki formdan yeni cari ekleyebilirsiniz.")
    elif gorunum_turu == "Mobil Kartlar":
        rows = list(filtered_df.iterrows())
        for i in range(0, len(rows), 2):
            cols = st.columns(2, gap="small")
            for j in range(2):
                if i + j < len(rows):
                    _, r = rows[i + j]
                    with cols[j]:
                        grp = _normalize_text(r["grubu"]).upper() or "GENEL"
                        if grp == "MÜŞTERİ":
                            badge_cls = "badge-musteri"
                        elif grp == "TEDARİKÇİ":
                            badge_cls = "badge-tedarikci"
                        else:
                            badge_cls = "badge-genel"

                        unvan_goster = (
                            _normalize_text(r.get("ticari_unvan"))
                            or _normalize_text(r.get("unvan"))
                            or "İsimsiz Cari"
                        )
                        il_goster = _normalize_text(r["il"])
                        ilce_goster = _normalize_text(r["ilce"])
                        konum = il_goster or ilce_goster or "Belirtilmedi"

                        bakiye = float(r["bakiye"] or 0.0)
                        if bakiye > 0:
                            bal_html = f'<span class="bal-alacak">{format_tl(bakiye)} Alacak</span>'
                        elif bakiye < 0:
                            bal_html = f'<span class="bal-borc">{format_tl(bakiye)} Borç</span>'
                        else:
                            bal_html = '<span class="bal-notr">₺ 0,00 Bakiye</span>'

                        st.markdown(
                            f"""
                            <div class="cari-card">
                                <span class="{badge_cls}">{html.escape(grp)}</span>
                                <div class="cari-title" title="{html.escape(unvan_goster)}">{html.escape(unvan_goster)}</div>
                                <div class="cari-loc">📍 {html.escape(konum)}</div>
                                {bal_html}
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                        act1, act2 = st.columns(2, gap="small")
                        with act1:
                            if st.button("✏️", key=f"ed_c_{r['id']}", help="Düzenle", use_container_width=True):
                                st.session_state.edit_cari_id = int(r["id"])
                                st.rerun()
                        with act2:
                            if st.button("🗑️", key=f"del_c_{r['id']}", help="Sil", use_container_width=True):
                                delete_cari(int(r["id"]))
                                st.rerun()
    else:
        satirlar_html = []
        secenekler = {}
        for _, r in filtered_df.iterrows():
            grp = _normalize_text(r["grubu"]).upper() or "GENEL"
            kod_goster = _normalize_text(r.get("cari_kodu")) or "-"
            unvan_goster = (
                _normalize_text(r.get("ticari_unvan"))
                or _normalize_text(r.get("unvan"))
                or "İsimsiz Cari"
            )
            yetkili_goster = _normalize_text(r.get("yetkili_kisi")) or "-"
            tel_goster = _normalize_text(r.get("telefon")) or "-"
            eposta_goster = _normalize_text(r.get("eposta")) or "-"
            vd_goster = _normalize_text(r.get("vergi_dairesi")) or "-"
            vno_goster = _normalize_text(r.get("vergi_no")) or "-"
            adres_goster = _format_acik_adres(r)

            bakiye = float(r["bakiye"] or 0.0)
            if bakiye > 0:
                bakiye_metin = f"{format_tl(bakiye)} A"
            elif bakiye < 0:
                bakiye_metin = f"{format_tl(bakiye)} B"
            else:
                bakiye_metin = "₺ 0,00"

            iletisim_parcalar = []
            if tel_goster != "-":
                iletisim_parcalar.append(f"📞 {html.escape(tel_goster)}")
            if eposta_goster != "-":
                iletisim_parcalar.append(f"✉️ {html.escape(eposta_goster)}")
            iletisim_html = '<span class="sub-meta">'.join(iletisim_parcalar) if iletisim_parcalar else "-"

            vergi_satiri = (
                f"{html.escape(vd_goster)} / {html.escape(vno_goster)}"
                if (vd_goster != "-" or vno_goster != "-")
                else "-"
            )

            satirlar_html.append(
                f"<tr>"
                f"<td><strong>{html.escape(unvan_goster)}</strong><span class=\"sub-meta\">{html.escape(kod_goster)} • {html.escape(grp)}</span></td>"
                f"<td>{html.escape(yetkili_goster)}</td>"
                f"<td>{iletisim_html}</td>"
                f"<td class=\"num-col\"><strong>{html.escape(bakiye_metin)}</strong></td>"
                f"<td>{vergi_satiri}</td>"
                f"<td>{html.escape(adres_goster)}</td>"
                f"</tr>"
            )
            secenekler[f"{kod_goster} - {unvan_goster}"] = int(r["id"])

        st.markdown(
            f"""
            <div class="ozet-tablo-wrap">
                <table class="ozet-tablo">
                    <thead>
                        <tr>
                            <th>Cari / Kod</th>
                            <th>Yetkili</th>
                            <th>İletişim</th>
                            <th class="num-col">Bakiye</th>
                            <th>Vergi</th>
                            <th>Adres</th>
                        </tr>
                    </thead>
                    <tbody>
                        {''.join(satirlar_html)}
                    </tbody>
                </table>
            </div>
            """,
            unsafe_allow_html=True,
        )

        secilen_etiket = st.selectbox(
            "Düzenlemek için cari seçin",
            ["— Cari Hesap Seçin —"] + list(secenekler.keys()),
        )
        if secilen_etiket != "— Cari Hesap Seçin —":
            if st.button("📌 Seçili Cariyi Forma Aktar", use_container_width=True):
                st.session_state.edit_cari_id = secenekler[secilen_etiket]
                st.rerun()

    _canli_tel_ve_vno_aktif_et()


musteri_carileri_bileseni = cari_hesaplar_bileseni


if __name__ == "__main__":
    st.set_page_config(page_title="Cari Hesaplar", layout="wide", initial_sidebar_state="collapsed")
    musteri_carileri_bileseni()