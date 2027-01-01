import html
import json
import os
import re
import sys
import pandas as pd
import psycopg
from psycopg import errors as pg_errors
import streamlit as st
import streamlit.components.v1 as components

try:
    from psycopg_pool import ConnectionPool
except ImportError:
    ConnectionPool = None

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_BASE_DIR)
if _ROOT_DIR and _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

BIRIM_SECENEKLERI = ["Adet", "m²", "m³", "mtül", "Kg", "Litre", "Paket", "Kutu", "Metre"]
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"Geçersiz SQL tanımlayıcısı: {name!r}")
    return f'"{name}"'


def _get_database_url() -> str:
    """Veritabanı adresini ortak bağlantı katmanından alır; bulunamazsa env/secrets'a düşer."""
    try:
        from database.db_baglanti import get_database_url

        url = str(get_database_url() or "").strip()
        if url:
            return url
    except ModuleNotFoundError:
        pass

    env_url = str(os.environ.get("DATABASE_URL") or "").strip()
    if env_url:
        return env_url
    try:
        return str(st.secrets.get("DATABASE_URL", "") or "").strip()
    except Exception:
        return ""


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


def _sayi_etiket(val) -> str:
    try:
        num = float(val or 0.0)
    except (ValueError, TypeError):
        num = 0.0
    return str(int(num)) if num.is_integer() else format_tr(num)


@st.cache_resource
def get_pg_pool(dsn: str):
    if not dsn or ConnectionPool is None:
        return None
    return ConnectionPool(
        dsn,
        min_size=1,
        max_size=5,
        kwargs={"prepare_threshold": None},
    )


class _PgPoolConn:
    def __init__(self, dsn: str):
        self._dsn = dsn
        self._pool = get_pg_pool(dsn)
        self._conn = None
        self._from_pool = False

    def __enter__(self):
        if self._pool is not None:
            self._conn = self._pool.getconn()
            self._from_pool = True
        else:
            self._conn = psycopg.connect(self._dsn, prepare_threshold=None)
            self._from_pool = False
        return self._conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._conn is None:
            return False
        try:
            if exc_type is not None:
                self._conn.rollback()
            else:
                self._conn.commit()
        finally:
            if self._from_pool and self._pool is not None:
                self._pool.putconn(self._conn)
            else:
                self._conn.close()
        return False


def get_connection():
    return _PgPoolConn(_get_database_url())


def _get_stok_table_columns(cur) -> set:
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'stok_kartlari'
        """
    )
    return {row[0] for row in cur.fetchall()}


def _kod_stok_kartinda_var_mi(cur, kod: str, haric_id: int | None = None) -> bool:
    temiz = str(kod or "").strip()
    if not temiz:
        return False
    sutunlar = _get_stok_table_columns(cur)
    if "stok_kodu" not in sutunlar:
        return False
    if haric_id is not None:
        cur.execute(
            """
            SELECT 1 FROM public.stok_kartlari
            WHERE LOWER(TRIM(stok_kodu)) = LOWER(TRIM(%s)) AND id <> %s
            LIMIT 1
            """,
            (temiz, int(haric_id)),
        )
    else:
        cur.execute(
            """
            SELECT 1 FROM public.stok_kartlari
            WHERE LOWER(TRIM(stok_kodu)) = LOWER(TRIM(%s))
            LIMIT 1
            """,
            (temiz,),
        )
    return cur.fetchone() is not None


def _kod_stok_girisinde_var_mi(cur, kod: str) -> bool:
    temiz = str(kod or "").strip()
    if not temiz:
        return False
    cur.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'stok_giris_belgeleri'
        """
    )
    if cur.fetchone() is None:
        return False
    cur.execute(
        """
        SELECT 1 FROM public.stok_giris_belgeleri
        WHERE LOWER(TRIM(belge_no)) = LOWER(TRIM(%s))
        LIMIT 1
        """,
        (temiz,),
    )
    return cur.fetchone() is not None


def stok_kodu_cakisma_kaynagi(kod: str, haric_id: int | None = None) -> str | None:
    """Önce stok_kartlari, sonra stok_giris_belgeleri kontrol eder."""
    temiz = str(kod or "").strip()
    if not temiz:
        return None
    with get_connection() as conn:
        with conn.cursor() as cur:
            if _kod_stok_kartinda_var_mi(cur, temiz, haric_id=haric_id):
                return "stok_kartlari"
            if _kod_stok_girisinde_var_mi(cur, temiz):
                return "stok_giris_belgeleri"
    return None


@st.cache_data(ttl=300)
def verileri_getir():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM public.stok_kartlari ORDER BY id DESC")
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description] if cur.description else []
    df = pd.DataFrame(rows, columns=cols)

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

    if "stok_kodu" not in df.columns:
        df["stok_kodu"] = ""
    df["stok_kodu"] = df["stok_kodu"].fillna("").astype(str)

    if "stok_adi" not in df.columns:
        df["stok_adi"] = ""
    df["stok_adi"] = df["stok_adi"].fillna("").astype(str)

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


def stok_sil(stok_id: int) -> tuple[bool, str]:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT stok_kodu, stok_adi FROM public.stok_kartlari WHERE id = %s", (int(stok_id),))
                row = cur.fetchone()
                etiket = (row[0] or row[1] or f"#{stok_id}") if row else f"#{stok_id}"
                cur.execute("DELETE FROM public.stok_kartlari WHERE id = %s", (int(stok_id),))
        verileri_getir.clear()
        return True, f"{etiket} stok kartı silindi."
    except Exception as exc:
        return False, f"Silme sırasında hata oluştu: {exc}"


def otomatik_kod_uret(df):
    sayilar = []
    if not df.empty and "stok_kodu" in df.columns:
        for kod in df["stok_kodu"].dropna():
            m = re.search(r"(\d+)$", str(kod))
            if m:
                sayilar.append(int(m.group(1)))
    aday_no = (max(sayilar) + 1) if sayilar else (len(df) + 1 if not df.empty else 1)

    with get_connection() as conn:
        with conn.cursor() as cur:
            while True:
                aday = f"STK-{aday_no:04d}"
                if not _kod_stok_kartinda_var_mi(cur, aday) and not _kod_stok_girisinde_var_mi(cur, aday):
                    return aday
                aday_no += 1


def metni_sayiya_cevir(deger: str) -> float:
    if not deger or not str(deger).strip():
        return 0.0
    ham = str(deger).strip()
    if "," in ham:
        parcalar = ham.split(",", 1)
        tam_kisim = re.sub(r"[^\d]", "", parcalar[0]) or "0"
        kurus_kisim = re.sub(r"[^\d]", "", parcalar[1])[:2]
        return float(f"{tam_kisim}.{kurus_kisim}" if kurus_kisim else tam_kisim)
    if "." in ham:
        nokta_parcalar = ham.split(".")
        if len(nokta_parcalar) == 2 and nokta_parcalar[1].isdigit() and len(nokta_parcalar[1]) in (1, 2):
            return float(f"{nokta_parcalar[0] or '0'}.{nokta_parcalar[1]}")
        if all(p.isdigit() for p in nokta_parcalar):
            return float("".join(nokta_parcalar))
    temiz = re.sub(r"[^\d]", "", ham)
    return float(temiz) if temiz else 0.0


def sayiyi_metne_cevir(sayi: float) -> str:
    if sayi is None or float(sayi) == 0.0:
        return "0,00"
    return f"{float(sayi):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def canli_para_formati_aktif_et():
    components.html(
        r"""
        <script>
        (function() {
            const win = window.parent;
            const doc = win.document;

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
                    return tamRakam + "," + (blurTamamla ? noktaParcalar[1].padEnd(2, "0") : noktaParcalar[1]);
                }
                let safRakam = val.replace(/\D/g, "");
                if (!safRakam) return "";
                if (safRakam.length > 1 && safRakam.startsWith("0")) {
                    safRakam = safRakam.replace(/^0+/, "") || "0";
                }
                const formatliTam = safRakam.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
                return blurTamamla ? (formatliTam + ",00") : formatliTam;
            }

            function formatlaOlay(e) {
                if (!e || e.isTrusted === false) return;
                const input = e.target;
                const eskiDeger = input.value;
                const yeniDeger = degeriFormatla(eskiDeger, e.type === "change" || e.type === "blur");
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

            function bagla() {
                const kutular = doc.querySelectorAll('div[data-testid="stTextInput"] input[placeholder="0,00"]');
                kutular.forEach(input => {
                    input.setAttribute("inputmode", "decimal");
                    input.style.textOverflow = "clip";
                    if (!input.dataset.formatBagli) {
                        input.dataset.formatBagli = "true";
                        input.addEventListener("input", formatlaOlay);
                        input.addEventListener("change", formatlaOlay);
                        input.addEventListener("blur", formatlaOlay);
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


def stok_oneri_listesini_aktif_et(stok_onerileri):
    veri = json.dumps(stok_onerileri if isinstance(stok_onerileri, list) else [], ensure_ascii=False).replace("<", "\\u003c")
    html_kod = r"""
<script>
(function () {
  const win = window.parent;
  const doc = win.document;
  const veri = __VERI__;
  const sahip = 'stok-eslesik-oneri-sayisal';
  if (win[sahip] && win[sahip].temizle) win[sahip].temizle();
  const kontrol = new AbortController();
  const durum = { veri, temizle: () => { kontrol.abort(); kapat(); } };
  win[sahip] = durum;
  if (!doc.getElementById('stok-eslesik-oneri-stil')) {
    const stil = doc.createElement('style');
    stil.id = 'stok-eslesik-oneri-stil';
    stil.textContent = `.cikis-eslesik-oneri-menu {position:fixed;z-index:99998;background:#2c3e50;border:1px solid #4a587f;border-radius:10px;box-shadow:0 12px 28px #0f172a50;max-height:240px;overflow-y:auto;padding:4px 0;box-sizing:border-box}
    .cikis-eslesik-oneri-satir {display:block;width:100%;padding:8px 12px;border:0;border-bottom:1px solid #ffffff18;background:transparent;color:#fff;text-align:left;cursor:pointer;font:12.5px sans-serif}
    .cikis-eslesik-oneri-satir:hover,.cikis-eslesik-oneri-satir:focus {background:#164e63;outline:2px solid #80d0dd}
    .cikis-eslesik-oneri-alt {display:block;color:#cbd5e1;font-size:11px;margin-top:2px}`;
    doc.head.appendChild(stil);
  }
  const wrap = el => el && el.closest?.('div[data-testid="stTextInput"]');
  const etiket = el => wrap(el)?.querySelector('label')?.textContent?.trim() || '';
  const tur = el => {
    const t = etiket(el);
    if (t.includes('Stok Adı')) return 'stok';
    if (t.includes('Stok Türü / Kategori')) return 'kategori';
    return null;
  };
  function kucuk(v) { return String(v || '').replace(/İ/g, 'i').replace(/I/g, 'ı').toLocaleLowerCase('tr-TR'); }
  function trBaslik(str) {
    return String(str || '').split(/(\s+)/).map(parca => {
      if (/^\s+$/.test(parca) || !parca) return parca;
      const low = kucuk(parca);
      const ilk = low.charAt(0);
      const ilkBuyuk = ilk === 'i' ? 'İ' : (ilk === 'ı' ? 'I' : ilk.toLocaleUpperCase('tr-TR'));
      return ilkBuyuk + low.slice(1);
    }).join('');
  }
  function ata(el, value) {
    const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set;
    setter.call(el, value);
    if (el._valueTracker) el._valueTracker.setValue('');
    el.dispatchEvent(new win.Event('input', { bubbles: true }));
    el.dispatchEvent(new win.Event('change', { bubbles: true }));
  }
  function kapat() { doc.getElementById('cikis-eslesik-oneri-aktif')?.remove(); }
  function oneriGoster(el) {
    kapat();
    if (tur(el) !== 'stok') return;
    const q = kucuk(el.value).trim();
    if (!q) return;
    const list = durum.veri.filter(x => kucuk(x.ad).includes(q) || kucuk(x.kod).includes(q)).slice(0, 8);
    if (!list.length) return;
    const r = el.getBoundingClientRect();
    const menu = doc.createElement('div');
    menu.id = 'cikis-eslesik-oneri-aktif';
    menu.className = 'cikis-eslesik-oneri-menu';
    const w = Math.min(Math.max(r.width, 240), doc.documentElement.clientWidth - 16);
    menu.style.width = w + 'px';
    menu.style.left = Math.max(8, Math.min(r.left, doc.documentElement.clientWidth - w - 8)) + 'px';
    menu.style.top = (r.bottom + 4) + 'px';
    for (const x of list) {
      const b = doc.createElement('button');
      b.type = 'button';
      b.className = 'cikis-eslesik-oneri-satir';
      const title = doc.createElement('strong');
      title.textContent = x.ad;
      const sub = doc.createElement('span');
      sub.className = 'cikis-eslesik-oneri-alt';
      sub.textContent = [x.kod, x.kategori, x.birim].filter(Boolean).join(' • ');
      b.append(title, sub);
      b.addEventListener('pointerdown', e => e.preventDefault());
      b.addEventListener('click', () => { ata(el, x.ad); kapat(); });
      menu.appendChild(b);
    }
    doc.body.appendChild(menu);
  }
  doc.addEventListener('focusin', e => { if (tur(e.target) === 'stok') oneriGoster(e.target); }, { signal: kontrol.signal });
  doc.addEventListener('input', e => {
    const el = e.target;
    const t = tur(el);
    if (!t || !e.isTrusted) return;
    const bas = el.selectionStart ?? el.value.length;
    const son = el.selectionEnd ?? el.value.length;
    const yeni = trBaslik(el.value);
    if (yeni !== el.value) {
      ata(el, yeni);
      try { el.setSelectionRange(bas, son); } catch (_) {}
    }
    if (t === 'stok') oneriGoster(el);
  }, { signal: kontrol.signal });
  doc.addEventListener('focusout', e => {
    if (tur(e.target) === 'stok') {
      setTimeout(() => { if (win[sahip] === durum && !doc.getElementById('cikis-eslesik-oneri-aktif')?.contains(doc.activeElement)) kapat(); }, 150);
    }
  }, { signal: kontrol.signal });
  doc.addEventListener('pointerdown', e => {
    const menu = doc.getElementById('cikis-eslesik-oneri-aktif');
    if (menu && !menu.contains(e.target) && !tur(e.target)) kapat();
  }, { capture: true, signal: kontrol.signal });
  win.addEventListener('scroll', kapat, { capture: true, signal: kontrol.signal });
})();
</script>
""".replace("__VERI__", veri)
    components.html(html_kod, height=0, width=0)


def _stok_detay_icerigi_ciz(row_dict: dict):
    ad = html.escape(baslik_harfleri_buyut(row_dict.get("stok_adi") or "-"))
    kod = html.escape(str(row_dict.get("stok_kodu") or "-"))
    kat = html.escape(str(row_dict.get("kategori") or "Genel").upper())
    birim = html.escape(str(row_dict.get("birim") or "Adet"))
    miktar = float(row_dict.get("miktar") or 0.0)
    alis = float(row_dict.get("alis_fiyati") or 0.0)
    satis = float(row_dict.get("satis_fiyati") or 0.0)
    kritik = float(row_dict.get("kritik_stok") or 0.0)
    deger = round(miktar * satis, 2)

    st.markdown(
        f"""
        <div class="sg-detay-panel">
          <div class="sg-detay-baslik"><span>{kat}</span><span>Kod: {kod}</span></div>
          <div class="sg-detay-bilgi"><span>Ürün: <b>{ad}</b></span><span style="color:#0f766e"><b>Birim: {birim}</b></span></div>
          <div class="sg-detay-cizgi"></div>
          <table class="sg-detay-ozet" style="width:100%; margin-top:0;"><tbody>
            <tr><td>Mevcut Miktar</td><td>{format_tr(miktar)} {birim}</td></tr>
            <tr><td>Kritik Uyarı</td><td>{_sayi_etiket(kritik)} {birim}</td></tr>
            <tr><td>Alış Fiyatı</td><td>₺ {format_tr(alis)}</td></tr>
            <tr><td>Satış Fiyatı</td><td>₺ {format_tr(satis)}</td></tr>
            <tr><td>Stok Değeri (Satış)</td><td>₺ {format_tr(deger)}</td></tr>
          </tbody></table>
        </div>
        """,
        unsafe_allow_html=True,
    )


if hasattr(st, "dialog"):
    @st.dialog("Stok Kartı Detayı")
    def _stok_tam_ekran_dialog(row_dict: dict):
        _stok_detay_icerigi_ciz(row_dict)


def stok_tam_ekran_ac(row_dict: dict):
    st.session_state["stk_onizleme_kayit"] = dict(row_dict)


def stok_onizleme_kapat():
    st.session_state["stk_onizleme_kayit"] = None


def stok_karti_yandan_detay_goster(row_dict: dict):
    st.markdown(
        """
        <style>
        @keyframes stkSlideInRight {
            from { transform: translateX(100%); opacity: .4; }
            to { transform: translateX(0); opacity: 1; }
        }
        .stk-detay-overlay {
            position: fixed !important; inset: 0 !important;
            width: 100vw !important; max-width: 100vw !important;
            z-index: 99990 !important; overflow-y: auto !important;
            background: #f4f6f8 !important;
            padding: 10px 8px 130px !important;
            animation: stkSlideInRight .28s ease-out;
        }
        .stk-detay-kagit {
            width: 100%; max-width: 960px; margin: 48px auto 30px;
            background: white; border-radius: 12px; padding: 14px 10px;
            box-shadow: 0 6px 24px rgba(15,23,42,.12);
        }
        div[class*="st-key-stk_onizleme_kapat"] {
            position: fixed !important; top: 10px !important; right: 10px !important;
            width: auto !important; z-index: 2147483647 !important;
        }
        div[class*="st-key-stk_onizleme_kapat"] button {
            min-width: 96px !important; height: 34px !important;
            min-height: 34px !important; background: #0f4c5c !important;
            color: white !important; border-radius: 8px !important;
            padding: 0 12px !important; font-size: 12px !important;
            font-weight: 700 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.button("‹ Geri Dön", key="stk_onizleme_kapat", on_click=stok_onizleme_kapat)

    ad = html.escape(baslik_harfleri_buyut(row_dict.get("stok_adi") or "-"))
    kod = html.escape(str(row_dict.get("stok_kodu") or "-"))
    kategori = html.escape(str(row_dict.get("kategori") or "Genel"))
    birim = html.escape(str(row_dict.get("birim") or "Adet"))
    miktar = float(row_dict.get("miktar") or 0)
    alis = float(row_dict.get("alis_fiyati") or 0)
    satis = float(row_dict.get("satis_fiyati") or 0)
    kritik = float(row_dict.get("kritik_stok") or 0)
    deger = round(miktar * satis, 2)
    satirlar = [
        ("Stok Kodu", kod),
        ("Stok Türü / Kategori", kategori),
        ("Birim", birim),
        ("Mevcut Miktar", f"{format_tr(miktar)} {birim}"),
        ("Kritik Uyarı", f"{_sayi_etiket(kritik)} {birim}"),
        ("Alış Fiyatı", f"₺ {format_tr(alis)}"),
        ("Satış Fiyatı", f"₺ {format_tr(satis)}"),
        ("Stok Değeri (Satış)", f"₺ {format_tr(deger)}"),
    ]
    rows = "".join(f"<tr><td>{label}</td><td>{value}</td></tr>" for label, value in satirlar)
    st.markdown(
        f"""
        <div class="stk-detay-overlay"><div class="stk-detay-kagit">
          <div style="font-size:17px;font-weight:800;color:#0f4c5c;border-bottom:3px solid #0f766e;padding-bottom:8px;margin-bottom:12px;">STOK KARTI DETAYI</div>
          <div style="font-size:16px;font-weight:800;color:#0f172a;margin-bottom:12px;">{ad}</div>
          <div class="sg-detay-panel"><table class="sg-detay-ozet" style="width:100%;margin:0;">
          <tbody>{rows}</tbody></table></div>
        </div></div>
        """,
        unsafe_allow_html=True,
    )


def apply_cikis_eslesik_styles():
    st.markdown(
        """
        <style>
        *, *::before, *::after { box-sizing: border-box !important; }
        html, body, .stApp { overflow-x: hidden !important; max-width: 100vw !important; background-color: #f4f6f8; }
        .main .block-container { padding-bottom: 5.5rem !important; }
        input, select, textarea { font-size: 16px !important; }
        div[data-testid="stVerticalBlock"] > div { gap: 0.42rem; }
        div[data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: nowrap !important; align-items: center !important; width: 100% !important; max-width: 100% !important; gap: 0.35rem !important; }
        div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
        div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] { flex: 1 1 0% !important; width: 0 !important; min-width: 0 !important; max-width: 100% !important; }
        div[data-testid="stTextInput"], div[data-testid="stSelectbox"], div[data-baseweb="input"], div[data-baseweb="select"] { width: 100% !important; max-width: 100% !important; min-width: 0 !important; }

        .sg-hero-box { background: linear-gradient(135deg, #164e63 0%, #0f766e 100%); border-radius: 16px; padding: 14px 12px; color: #ffffff; margin-bottom: 10px; box-shadow: 0 4px 12px rgba(15, 118, 110, 0.16); }
        .sg-hero-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; width: 100%; margin-top: 10px; }
        .sg-hero-col { text-align: center; background: rgba(255, 255, 255, 0.12); border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 10px; padding: 8px 4px; min-width: 0; }
        .sg-hero-lbl { font-size: 10.5px; color: #ccfbf1; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-hero-val { font-size: 13.5px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .sg-header-bar { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 10px 14px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04); }

        .genel-toplam-kart { background: #ecfdf5; border: 1.5px solid #0f766e; border-radius: 11px; padding: 9px 12px; display: flex; justify-content: space-between; align-items: center; margin: 8px 0 10px 0; gap: 8px; }
        .genel-toplam-sol { font-size: 0.74rem; color: #334155; line-height: 1.4; }
        .genel-toplam-sag { font-size: 1.15rem; font-weight: 800; color: #0f766e; white-space: nowrap; }

        div[data-testid="stTextInput"] label, div[data-testid="stSelectbox"] label { font-size: 0.74rem !important; font-weight: 600 !important; color: #334155 !important; margin-bottom: 2px !important; white-space: nowrap !important; overflow: hidden !important; text-overflow: ellipsis !important; }
        div[data-testid="stTextInput"] input { padding: 0.38rem 0.48rem !important; border-radius: 8px !important; border: 1px solid #cbd5e1 !important; background-color: #ffffff !important; min-width: 0 !important; }
        div[data-baseweb="select"] > div { padding-left: 0.35rem !important; padding-right: 0.35rem !important; min-height: 36px !important; border-radius: 8px !important; }

        div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_liste_gorunum"]) > div:first-child { flex: 1 1 auto !important; width: auto !important; min-width: 0 !important; }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_liste_gorunum"]) > div:last-child { flex: 0 0 118px !important; width: 118px !important; min-width: 118px !important; max-width: 118px !important; }

        div.stButton > button[kind="primary"], div.stButton > button[data-testid="stBaseButton-primary"] { background-color: #164e63 !important; border-color: #164e63 !important; color: #ffffff !important; font-weight: 700 !important; border-radius: 8px !important; }
        div.stButton > button[kind="primary"]:hover, div.stButton > button[data-testid="stBaseButton-primary"]:hover { background-color: #0f766e !important; border-color: #0f766e !important; }
        div.stButton > button[kind="secondary"], div.stButton > button[data-testid="stBaseButton-secondary"], div.stButton > button:disabled { background-color: #ffffff !important; border-color: #cbd5e1 !important; color: #0f172a !important; font-weight: 600 !important; border-radius: 8px !important; opacity: 1 !important; }
        div.stButton > button[kind="secondary"], div.stButton > button[data-testid="stBaseButton-secondary"] { height: 30px !important; min-height: 30px !important; padding: 0 6px !important; line-height: 1 !important; }
        div.stButton > button:disabled { color: #94a3b8 !important; cursor: not-allowed !important; }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_kaydet_btn_"]) { gap: 4px !important; }
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_kaydet_btn_"]) button { height: 34px !important; min-height: 34px !important; padding: 0 2px !important; font-size: 11px !important; white-space: nowrap !important; letter-spacing: -0.2px !important; }

        [class*="st-key-stk_liste_kart_"] { background: linear-gradient(90deg, #c5eafb 0%, #e2f3fc 26%, #ffffff 68%) !important; border: 1px solid #cfe2ee !important; border-left: 4px solid #0F8A72 !important; border-radius: 9px !important; padding: 7px 10px !important; min-height: 62px !important; margin-bottom: 5px !important; box-shadow: 0 2px 6px rgba(15, 23, 42, .04) !important; }
        [class*="st-key-stk_liste_kart_"] div[data-testid="stVerticalBlockBorderWrapper"] { background: transparent !important; border: 0 !important; padding: 0 !important; }
        [class*="st-key-stk_liste_kart_"] div[data-testid="stVerticalBlock"] { gap: 0 !important; }
        [class*="st-key-stk_liste_kart_"] div[data-testid="stMarkdownContainer"] p { margin: 0 !important; }
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"] { display: flex !important; flex-wrap: nowrap !important; align-items: flex-start !important; gap: 6px !important; }
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div:first-child { flex: 1 1 auto !important; width: auto !important; min-width: 0 !important; }

        /* Sağ sütun: rakam + tarih tek dikey eksende sağa yaslı */
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div:last-child,
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div[data-testid="stColumn"]:last-child {
            flex: 0 0 124px !important;
            width: 124px !important;
            min-width: 124px !important;
            max-width: 124px !important;
            margin-left: auto !important;
            display: flex !important;
            flex-direction: column !important;
            align-items: flex-end !important;
            text-align: right !important;
        }
        .gecmis-kart > div:first-child { font-size: .78rem; height: 19px; line-height: 19px; }
        .gecmis-kart > div:nth-child(2) { margin-top: 6px !important; height: 16px; line-height: 16px; }
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_kart_guncelle_"],
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_kart_guncelle_"] > div {
            height: 19px !important;
            display: flex !important;
            justify-content: flex-end !important;
            align-items: center !important;
            width: 100% !important;
        }
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_kart_guncelle_"] button {
            height: 19px !important; min-height: 19px !important; max-height: 19px !important;
            padding: 0 !important; margin: 0 !important; border: 0 !important; box-shadow: none !important;
            background: transparent !important; color: #087b74 !important; font-size: .78rem !important;
            font-weight: 800 !important; line-height: 19px !important; white-space: nowrap !important;
            width: auto !important; min-width: 0 !important; text-align: right !important; justify-content: flex-end !important;
        }
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_kart_guncelle_"] button:hover { color: #0F8A72 !important; }
        .gecmis-tarih { font-size: .69rem !important; color: #64748b !important; text-align: right !important; width: 100% !important; white-space: nowrap !important; height: 16px !important; line-height: 16px !important; margin: 6px 0 0 !important; }

        /* Alt eylem satırı: Sil solda, Düzenle sağ sütunla aynı çizgide */
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_liste_sil_"]) {
            display: flex !important; flex-wrap: nowrap !important; align-items: center !important;
            justify-content: space-between !important; margin-top: 4px !important; width: 100% !important;
        }
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_liste_sil_"]) > div:first-child {
            flex: 0 0 auto !important; width: auto !important; min-width: 0 !important;
            margin-left: 0 !important; margin-right: auto !important; text-align: left !important;
        }
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_liste_sil_"]) > div:last-child,
        [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_liste_sil_"]) > div[data-testid="stColumn"]:last-child {
            flex: 0 0 124px !important; width: 124px !important; min-width: 124px !important;
            max-width: 124px !important; margin-left: auto !important; display: flex !important;
            justify-content: flex-end !important; text-align: right !important;
        }
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_liste_sil_"] button {
            background: transparent !important; border: none !important; box-shadow: none !important;
            border-radius: 0 !important; padding: 2px 0 !important; margin: 3px auto 0 0 !important;
            min-height: 22px !important; height: 22px !important; width: auto !important;
            color: #dc2626 !important; font-size: .72rem !important; font-weight: 700 !important; line-height: 18px !important;
        }
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_liste_duzenle_"],
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_liste_duzenle_"] > div {
            width: 100% !important; display: flex !important; justify-content: flex-end !important;
        }
        [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_liste_duzenle_"] button {
            background: transparent !important; border: none !important; box-shadow: none !important;
            border-radius: 0 !important; padding: 2px 0 !important; margin: 3px 0 0 !important;
            min-height: 22px !important; height: 22px !important; width: auto !important; min-width: 0 !important;
            color: #087b74 !important; font-size: .72rem !important; font-weight: 700 !important;
            line-height: 18px !important; justify-content: flex-end !important; text-align: right !important;
        }

        .sg-detay-panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; color: #0f172a; font-size: .72rem; overflow-x: auto; }
        .sg-detay-baslik { display: flex; justify-content: space-between; gap: 8px; font-weight: 800; }
        .sg-detay-bilgi { display: flex; justify-content: space-between; gap: 8px; margin-top: 5px; }
        .sg-detay-cizgi { border-top: 1px dashed #cbd5e1; margin: 11px 0; }
        .sg-detay-tablo { width: 100%; border-collapse: collapse; font-size: .70rem; }
        .sg-detay-tablo th { background: #164e63; color: #fff; padding: 9px 6px; text-align: left; }
        .sg-detay-tablo td { background: #fff; border: 1px solid #e2e8f0; padding: 9px 6px; }
        .sg-detay-ozet { width: 75%; margin: 12px 0 0 auto; border-collapse: collapse; font-size: .7rem; }
        .sg-detay-ozet td { border: 1px solid #e2e8f0; padding: 7px 6px; }
        .sg-detay-ozet td:last-child { text-align: right; font-weight: 700; }
        .sg-detay-ozet tr:last-child td { background: #e2e8f0; font-weight: 800; }

        @media screen and (max-width: 480px) {
            [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:first-child > div:last-child,
            [class*="st-key-stk_liste_kart_"] div[data-testid="stHorizontalBlock"]:has([class*="st-key-stk_liste_sil_"]) > div:last-child {
                flex: 0 0 112px !important; width: 112px !important; min-width: 112px !important; max-width: 112px !important;
            }
            [class*="st-key-stk_liste_kart_"] [class*="st-key-stk_kart_guncelle_"] button { font-size: .74rem !important; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


@st.dialog("Stok Kartı İşlem Sonucu")
def stok_kayit_sonuc_dialog():
    sonuc = st.session_state.get("stk_kayit_sonucu")
    if not sonuc:
        return
    basarili = bool(sonuc.get("ok"))
    renk = "#0f766e" if basarili else "#b91c1c"
    arka = "#ecfdf5" if basarili else "#fef2f2"
    simge = "✓" if basarili else "!"
    baslik = html.escape(str(sonuc.get("baslik") or ("Kayıt Başarıyla Tamamlandı" if basarili else "Kayıt Tamamlanamadı")))
    mesaj = html.escape(str(sonuc.get("mesaj") or ""))
    kod = html.escape(str(sonuc.get("stok_kodu") or ""))
    kod_html = (
        f'<div style="margin-top:14px;padding:10px;border-radius:9px;background:#f1f5f9;color:#0f172a;font-size:13px;">Stok Kodu: <b>{kod}</b></div>'
        if basarili and kod else ""
    )
    st.markdown(
        f"""<div style="text-align:center;padding:12px 6px 16px;">
        <div style="display:grid;place-items:center;width:60px;height:60px;margin:0 auto 12px;border-radius:50%;background:{arka};color:{renk};font-size:34px;font-weight:800;">{simge}</div>
        <div style="font-size:19px;font-weight:800;color:{renk};">{baslik}</div>
        <div style="margin-top:10px;font-size:13px;color:#475569;overflow-wrap:anywhere;">{mesaj}</div>
        {kod_html}</div>""",
        unsafe_allow_html=True,
    )
    if st.button("Tamam", type="primary", use_container_width=True, key="stk_kayit_tamam"):
        st.session_state["stk_kayit_sonucu"] = None
        st.rerun()


def stok_karti_bileseni():
    apply_cikis_eslesik_styles()
    if st.session_state.get("stk_onizleme_kayit") is not None:
        stok_karti_yandan_detay_goster(st.session_state["stk_onizleme_kayit"])
        return

    duzenleme_aktif = bool(st.session_state.get("secili_id"))
    kaydet_primary = not duzenleme_aktif
    guncelle_primary = duzenleme_aktif
    guncelle_pasif = not duzenleme_aktif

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

    for key, val in [
        ("form_rev", 0),
        ("secili_id", None),
        ("stk_sil_onay_liste_id", None),
        ("stk_tur_filtre_kalici", "Tüm Türler"),
    ]:
        st.session_state.setdefault(key, val)

    rev = st.session_state["form_rev"]
    k_kod = f"stk_kod_input_{rev}"
    k_ad = f"stk_adi_input_{rev}"
    k_birim = f"stk_birim_input_{rev}"
    k_kat = f"stk_kat_input_{rev}"
    k_alis = f"stk_alis_input_{rev}"
    k_satis = f"stk_satis_input_{rev}"
    k_kritik = f"stk_kritik_input_{rev}"

    for k in (k_ad, k_kat, k_alis, k_satis, k_kritik):
        st.session_state.setdefault(k, "")
    st.session_state.setdefault(k_birim, "Adet")

    if not duzenleme_aktif:
        mevcut_kod = str(st.session_state.get(k_kod) or "").strip()
        if not mevcut_kod or stok_kodu_cakisma_kaynagi(mevcut_kod) is not None:
            st.session_state[k_kod] = otomatik_kod_uret(df_all)
            st.rerun()
    else:
        st.session_state.setdefault(k_kod, "")

    def formu_hazirla(row_dict=None):
        st.session_state["form_rev"] += 1
        yeni_rev = st.session_state["form_rev"]
        st.session_state["stk_sil_onay_liste_id"] = None
        if not row_dict:
            st.session_state["secili_id"] = None
            st.session_state[f"stk_kod_input_{yeni_rev}"] = otomatik_kod_uret(verileri_getir())
            st.session_state[f"stk_adi_input_{yeni_rev}"] = ""
            st.session_state[f"stk_birim_input_{yeni_rev}"] = "Adet"
            st.session_state[f"stk_kat_input_{yeni_rev}"] = ""
            st.session_state[f"stk_alis_input_{yeni_rev}"] = ""
            st.session_state[f"stk_satis_input_{yeni_rev}"] = ""
            st.session_state[f"stk_kritik_input_{yeni_rev}"] = ""
        else:
            st.session_state["stk_liste_acik"] = True
            st.session_state["secili_id"] = int(row_dict["id"])
            st.session_state[f"stk_kod_input_{yeni_rev}"] = str(row_dict.get("stok_kodu") or "")
            st.session_state[f"stk_adi_input_{yeni_rev}"] = baslik_harfleri_buyut(row_dict.get("stok_adi") or "")
            birim_val = str(row_dict.get("birim") or "Adet")
            st.session_state[f"stk_birim_input_{yeni_rev}"] = birim_val if birim_val in BIRIM_SECENEKLERI else "Adet"
            st.session_state[f"stk_kat_input_{yeni_rev}"] = baslik_harfleri_buyut(row_dict.get("kategori") or "")
            st.session_state[f"stk_alis_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("alis_fiyati", 0.0))
            st.session_state[f"stk_satis_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("satis_fiyati", 0.0))
            st.session_state[f"stk_kritik_input_{yeni_rev}"] = sayiyi_metne_cevir(row_dict.get("kritik_stok", 0.0))

    toplam_kart = len(df_all)
    stok_turu_sayisi = df_all["kategori"].nunique() if not df_all.empty else 0
    toplam_miktar = float(df_all["miktar"].sum()) if not df_all.empty else 0.0

    st.markdown(
        f"""<div class="sg-hero-box">
<div style="display:flex; justify-content:space-between; align-items:center;">
<div>
<div style="font-size:16px; font-weight:700;">📦 Stok Kartı Yönetimi</div>
<div style="font-size:12px; color:#ccfbf1; margin-top:2px;">Ürün tanımlama, otomatik kod üretimi ve katalog</div>
</div>
<div style="background:rgba(255,255,255,0.15); padding:6px 10px; border-radius:10px; text-align:center; font-size:12px; font-weight:700;">
{toplam_kart}<br><span style="font-size:10px; font-weight:400;">Kart</span>
</div>
</div>
<div class="sg-hero-grid">
<div class="sg-hero-col"><div class="sg-hero-lbl">Toplam Kart</div><div class="sg-hero-val">{toplam_kart}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Stok Türü</div><div class="sg-hero-val">{stok_turu_sayisi}</div></div>
<div class="sg-hero-col"><div class="sg-hero-lbl">Toplam Miktar</div><div class="sg-hero-val">{format_tr(toplam_miktar)}</div></div>
</div>
</div>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        """<div class="sg-header-bar">
<span style="font-weight:700; color:#0f172a;">🏷️ Stok Kartı Bilgileri</span>
<span style="font-size:12px; font-weight:700; color:#0284c7;">✨ Otomatik Kod Aktif</span>
</div>""",
        unsafe_allow_html=True,
    )

    if "_bildirim" in st.session_state and st.session_state["_bildirim"]:
        tur_msg, icerik_msg = st.session_state["_bildirim"]
        st.session_state["_bildirim"] = None
        st.session_state["stk_kayit_sonucu"] = {
            "ok": tur_msg != "error",
            "mesaj": icerik_msg,
            "baslik": "Kayıt Silindi" if tur_msg == "warning" else (
                "Kayıt Güncellendi" if tur_msg == "success" else "İşlem Tamamlanamadı"
            ),
        }

    with st.container(border=True):
        c_head, c_rozet = st.columns([1.6, 1.0], gap="small")
        with c_head:
            st.markdown("#### ✏️ Düzenleme" if duzenleme_aktif else "Stok Kartı")
        with c_rozet:
            if duzenleme_aktif:
                st.caption(f"Seçili ID: #{st.session_state['secili_id']}")

        c1, c2 = st.columns([1.0, 1.4], gap="small")
        with c1:
            otomatik_kod = str(st.session_state.get(k_kod) or otomatik_kod_uret(df_all))
            st.text_input("Stok Kodu", value=otomatik_kod, disabled=True)
        with c2:
            stok_adi = st.text_input("Stok Adı *", placeholder="", key=k_ad)

        c3, c4 = st.columns([0.8, 1.6], gap="small")
        with c3:
            birim = st.selectbox("Birim", BIRIM_SECENEKLERI, key=k_birim)
        with c4:
            kategori = st.text_input("Stok Türü / Kategori", placeholder="", key=k_kat)

        with st.expander("⚙️ Fiyat & Kritik Stok Seviyesi (Opsiyonel)", expanded=False):
            f_col1, f_col2, f_col3 = st.columns(3, gap="small")
            with f_col1:
                alis_str = st.text_input("Alış Fiyatı (₺)", placeholder="0,00", key=k_alis)
            with f_col2:
                satis_str = st.text_input("Satış Fiyatı (₺)", placeholder="0,00", key=k_satis)
            with f_col3:
                kritik_str = st.text_input("Kritik Uyarı", placeholder="0,00", key=k_kritik)

        alis_val = metni_sayiya_cevir(alis_str)
        satis_val = metni_sayiya_cevir(satis_str)
        kritik_val = metni_sayiya_cevir(kritik_str)

        st.markdown(
            f"""
            <div class="genel-toplam-kart">
                <div class="genel-toplam-sol">
                    Alış Fiyatı: <b>{format_tr(alis_val)} ₺</b><br/>
                    Kritik Uyarı: <b>{_sayi_etiket(kritik_val)} {html.escape(birim)}</b>
                </div>
                <div class="genel-toplam-sag">{format_tr(satis_val)} ₺</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        btn_kaydet_col, btn_guncelle_col, btn_temizle_col = st.columns(3, gap="small")

        with btn_kaydet_col:
            if st.button("💾 Kaydet", type="primary" if kaydet_primary else "secondary", disabled=duzenleme_aktif, use_container_width=True, key=f"stk_kaydet_btn_{rev}"):
                ad_temiz = baslik_harfleri_buyut(stok_adi)
                kat_kayit = baslik_harfleri_buyut(kategori) or "Genel"
                kod_aday = str(st.session_state.get(k_kod) or "").strip()
                if not ad_temiz:
                    st.session_state["stk_kayit_sonucu"] = {"ok": False, "mesaj": "Lütfen Stok Adı giriniz."}
                    st.rerun()
                else:
                    cakisma = stok_kodu_cakisma_kaynagi(kod_aday)
                    if cakisma == "stok_kartlari":
                        yeni_kod = otomatik_kod_uret(verileri_getir())
                        st.session_state["stk_kayit_sonucu"] = {"ok": False, "mesaj": f"'{kod_aday}' kodu stok kartlarında zaten kayıtlı! Kayıt yapılmadı. Önerilen yeni kod: {yeni_kod}"}
                        st.rerun()
                    elif cakisma == "stok_giris_belgeleri":
                        yeni_kod = otomatik_kod_uret(verileri_getir())
                        st.session_state["stk_kayit_sonucu"] = {"ok": False, "mesaj": f"'{kod_aday}' kodu stok giriş belgelerinde zaten kayıtlı! Kayıt yapılmadı. Önerilen yeni kod: {yeni_kod}"}
                        st.rerun()
                    else:
                        try:
                            with get_connection() as conn:
                                with conn.cursor() as cur:
                                    sutunlar = _get_stok_table_columns(cur)
                                    mevcut_kodlar = []
                                    if "stok_kodu" in sutunlar:
                                        cur.execute("SELECT stok_kodu FROM public.stok_kartlari")
                                        mevcut_kodlar = [r[0] for r in cur.fetchall()]
                                    kod_kayit = kod_aday or otomatik_kod_uret(pd.DataFrame({"stok_kodu": mevcut_kodlar}))
                                    kat_kolon = next((c for c in ["kategori", "stok_turu", "tur", "grup"] if c in sutunlar), None)
                                    kritik_kolon = next((c for c in ["kritik_stok", "kritik_seviye", "kritik_miktar", "min_stok"] if c in sutunlar), None)
                                    eklendi = False
                                    for _ in range(50):
                                        alanlar = {}
                                        if "stok_kodu" in sutunlar: alanlar["stok_kodu"] = kod_kayit
                                        if "stok_adi" in sutunlar: alanlar["stok_adi"] = ad_temiz
                                        if "birim" in sutunlar: alanlar["birim"] = birim
                                        if kat_kolon: alanlar[kat_kolon] = kat_kayit
                                        if "alis_fiyati" in sutunlar: alanlar["alis_fiyati"] = alis_val
                                        if "satis_fiyati" in sutunlar: alanlar["satis_fiyati"] = satis_val
                                        if "miktar" in sutunlar: alanlar["miktar"] = 0.0
                                        if kritik_kolon: alanlar[kritik_kolon] = kritik_val
                                        cols_sql = ", ".join(_quote_ident(k) for k in alanlar.keys())
                                        vals_sql = ", ".join(["%s"] * len(alanlar))
                                        try:
                                            cur.execute("SAVEPOINT sp_stok_insert")
                                            cur.execute(
                                                f"INSERT INTO public.stok_kartlari ({cols_sql}) VALUES ({vals_sql})",
                                                list(alanlar.values()),
                                            )
                                            cur.execute("RELEASE SAVEPOINT sp_stok_insert")
                                            eklendi = True
                                            break
                                        except pg_errors.UniqueViolation:
                                            cur.execute("ROLLBACK TO SAVEPOINT sp_stok_insert")
                                            m = re.search(r"(\d+)$", kod_kayit)
                                            kod_kayit = f"STK-{(int(m.group(1)) + 1) if m else 1:04d}"
                                    if not eklendi:
                                        raise RuntimeError("Otomatik kod üretilemedi")
                            verileri_getir.clear()
                            st.session_state["stk_kayit_sonucu"] = {"ok": True, "mesaj": f"'{ad_temiz}' başarıyla kaydedildi!", "stok_kodu": kod_kayit}
                            formu_hazirla(None)
                            st.rerun()
                        except Exception as exc:
                            st.session_state["stk_kayit_sonucu"] = {"ok": False, "mesaj": f"Kayıt eklenirken hata oluştu: {exc}"}
                            st.rerun()

        with btn_guncelle_col:
            if st.button("✏️ Güncelle", type="primary" if guncelle_primary else "secondary", disabled=guncelle_pasif, use_container_width=True, key=f"stk_guncelle_btn_{rev}"):
                ad_temiz = baslik_harfleri_buyut(stok_adi)
                kod_aday = str(st.session_state.get(k_kod) or "").strip()
                if not ad_temiz:
                    st.error("Lütfen Stok Adı giriniz.")
                else:
                    cakisma = stok_kodu_cakisma_kaynagi(kod_aday, haric_id=int(st.session_state["secili_id"]))
                    if cakisma == "stok_kartlari":
                        st.error(f"'{kod_aday}' kodu başka bir stok kartında kayıtlı! Güncelleme yapılmadı.")
                    elif cakisma == "stok_giris_belgeleri":
                        st.error(f"'{kod_aday}' kodu stok giriş belgelerinde kayıtlı! Güncelleme yapılmadı.")
                    else:
                        try:
                            with get_connection() as conn:
                                with conn.cursor() as cur:
                                    sutunlar = _get_stok_table_columns(cur)
                                    kat_kolon = next((c for c in ["kategori", "stok_turu", "tur", "grup"] if c in sutunlar), None)
                                    kritik_kolon = next((c for c in ["kritik_stok", "kritik_seviye", "kritik_miktar", "min_stok"] if c in sutunlar), None)
                                    alanlar = {}
                                    if "stok_adi" in sutunlar: alanlar["stok_adi"] = ad_temiz
                                    if "birim" in sutunlar: alanlar["birim"] = birim
                                    if kat_kolon: alanlar[kat_kolon] = baslik_harfleri_buyut(kategori) or "Genel"
                                    if "alis_fiyati" in sutunlar: alanlar["alis_fiyati"] = alis_val
                                    if "satis_fiyati" in sutunlar: alanlar["satis_fiyati"] = satis_val
                                    if kritik_kolon: alanlar[kritik_kolon] = kritik_val
                                    set_sql = ", ".join(f"{_quote_ident(k)}=%s" for k in alanlar.keys())
                                    cur.execute(
                                        f"UPDATE public.stok_kartlari SET {set_sql} WHERE id=%s",
                                        list(alanlar.values()) + [int(st.session_state["secili_id"])],
                                    )
                            verileri_getir.clear()
                            st.session_state["_bildirim"] = ("success", "Stok kartı güncellendi!")
                            formu_hazirla(None)
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Güncelleme sırasında hata oluştu: {exc}")

        with btn_temizle_col:
            st.button("🧹 Temizle", type="secondary", on_click=formu_hazirla, args=(None,), use_container_width=True, key=f"stk_temizle_btn_{rev}")

    if not df_all.empty:
        def _stk_liste_acik_tut():
            st.session_state["stk_liste_acik"] = True

        with st.expander(
            f"📋 Stok Kartı Listesi ({len(df_all)} Kayıt)",
            expanded=bool(st.session_state.get("stk_liste_acik", False)),
        ):
            col_ara, col_menu = st.columns([1.95, 0.72], gap="small")
            with col_ara:
                arama_metni = st.text_input(
                    "Arama",
                    placeholder="🔍 Ara...",
                    label_visibility="collapsed",
                    key="stk_liste_arama",
                    on_change=_stk_liste_acik_tut,
                )
            with col_menu:
                gorunum_secimi = st.selectbox(
                    "Görünüm",
                    options=["MobilKart", "ÖzelTablo"],
                    label_visibility="collapsed",
                    key="stk_liste_gorunum",
                    on_change=_stk_liste_acik_tut,
                )

            df_filt = df_all.copy()
            q = tr_lower(arama_metni.strip())
            if q:
                df_filt = df_filt[
                    df_filt["stok_adi"].apply(lambda x: q in tr_lower(x))
                    | df_filt["stok_kodu"].apply(lambda x: q in tr_lower(x))
                    | df_filt["kategori"].apply(lambda x: q in tr_lower(x))
                ]

            if df_filt.empty:
                st.markdown(
                    """<div class="sd-bos-durum" style="background:#f8fafc;border:1px dashed #cbd5e1;border-radius:14px;padding:1.5rem 1rem;text-align:center;color:#475569;margin-top:0.5rem;"><div style="font-size:1.4rem;margin-bottom:0.35rem;">📦</div><div style="font-weight:700;color:#1e293b;font-size:0.9rem;">Kayıt Bulunamadı</div><div style="font-size:0.78rem;color:#64748b;margin-top:0.2rem;">Arama veya filtre kriterlerine uygun stok kaydı mevcut değil.</div></div>""",
                    unsafe_allow_html=True,
                )
            elif gorunum_secimi == "ÖzelTablo":
                ozet_tablo_satirlari = [
                    {
                        "Stok Adı": baslik_harfleri_buyut(r.get("stok_adi") or "-"),
                        "Kod": str(r.get("stok_kodu") or "-"),
                        "Kategori": str(r.get("kategori") or "Genel"),
                        "Miktar": f"{format_tr(r.get('miktar', 0.0))} {r.get('birim') or 'Adet'}",
                        "Alış": f"{format_tr(r.get('alis_fiyati', 0.0))} ₺",
                        "Satış": f"{format_tr(r.get('satis_fiyati', 0.0))} ₺",
                    }
                    for _, r in df_filt.iterrows()
                ]
                st.dataframe(
                    ozet_tablo_satirlari,
                    width="stretch",
                    hide_index=True,
                    key="stk_ozet_tablo_df",
                )
            else:
                liste_yuksekligi = 420 if len(df_filt) > 4 else "content"
                with st.container(height=liste_yuksekligi, border=False):
                    for _, r in df_filt.iterrows():
                        r_dict = r.to_dict()
                        r_id = int(r["id"])
                        aktif_kart = st.session_state.get("secili_id") == r_id
                        kart_stil = "background:#f0fdfa; border-radius:8px;" if aktif_kart else ""
                        stok_kod_str = html.escape(str(r.get("stok_kodu") or "-"))
                        with st.container(border=True, key=f"stk_liste_kart_{r_id}"):
                            col_kart, col_ok = st.columns([4.8, 1.7], gap="small")
                            with col_kart:
                                st.markdown(
                                    f'<div class="gecmis-kart" style="{kart_stil}">'
                                    f'<div style="font-size:0.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:#0f172a;"><b>{html.escape(baslik_harfleri_buyut(r["stok_adi"]))}</b></div>'
                                    f'<div style="font-size:0.69rem; color:#64748b; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">{stok_kod_str} • {html.escape(str(r["kategori"]))} • {format_tr(r["miktar"])} {html.escape(str(r["birim"]))}</div>'
                                    f'</div>',
                                    unsafe_allow_html=True,
                                )
                            with col_ok:
                                st.button(
                                    f"{format_tr(r['satis_fiyati'])} ₺ ›",
                                    key=f"stk_kart_guncelle_{r_id}",
                                    on_click=stok_tam_ekran_ac,
                                    args=(r_dict,),
                                    help="Stok kartı detayını aç",
                                    width="content",
                                )
                                st.markdown(f'<div class="gecmis-tarih">Alış: ₺ {format_tr(r["alis_fiyati"])}</div>', unsafe_allow_html=True)

                            eylem_sol, eylem_sag = st.columns([4.8, 1.7], gap="small")
                            with eylem_sol:
                                if st.button(
                                    "🗑 Sil",
                                    key=f"stk_liste_sil_{r_id}",
                                    help="Bu kaydı sil",
                                    width="content",
                                ):
                                    st.session_state["stk_liste_acik"] = True
                                    st.session_state["stk_sil_onay_liste_id"] = r_id
                                    st.rerun()
                            with eylem_sag:
                                st.button(
                                    "›  Düzenle",
                                    key=f"stk_liste_duzenle_{r_id}",
                                    help="Bu stok kartını düzenle",
                                    width="content",
                                    on_click=formu_hazirla,
                                    args=(r_dict,),
                                )

                            if st.session_state.get("stk_sil_onay_liste_id") == r_id:
                                st.warning(f"**{stok_kod_str}** stok kartını silmek istediğinize emin misiniz?")
                                o1, o2 = st.columns(2, gap="small")
                                with o1:
                                    if st.button("✅ Onayla", type="primary", key=f"conf_liste_stk_{r_id}", use_container_width=True):
                                        st.session_state["stk_liste_acik"] = True
                                        st.session_state["stk_sil_onay_liste_id"] = None
                                        ok, mesaj = stok_sil(r_id)
                                        if ok:
                                            if st.session_state.get("secili_id") == r_id:
                                                formu_hazirla(None)
                                            st.toast(mesaj, icon="🗑️")
                                            st.rerun()
                                        else:
                                            st.error(mesaj)
                                with o2:
                                    if st.button("✖ Vazgeç", type="secondary", key=f"canc_liste_stk_{r_id}", use_container_width=True):
                                        st.session_state["stk_liste_acik"] = True
                                        st.session_state["stk_sil_onay_liste_id"] = None
                                        st.rerun()

    stok_onerileri = [
        {"ad": baslik_harfleri_buyut(r["stok_adi"]), "kod": str(r["stok_kodu"] or ""), "kategori": str(r["kategori"] or "Genel"), "birim": str(r["birim"] or "Adet")}
        for _, r in df_all.iterrows()
    ]
    if st.session_state.get("stk_kayit_sonucu") is not None:
        stok_kayit_sonuc_dialog()
    canli_para_formati_aktif_et()
    stok_oneri_listesini_aktif_et(stok_onerileri)


if __name__ == "__main__":
    st.set_page_config(page_title="STOK TAKİP PROGRAMI", layout="wide", initial_sidebar_state="collapsed")
    stok_karti_bileseni()