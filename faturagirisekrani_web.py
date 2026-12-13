import os
import re
import sqlite3
from datetime import date, datetime
import streamlit as st
import streamlit.components.v1 as components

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


def kamera_ve_karekod_okuyucu_bileseni():
    components.html(
        r"""
        <script>
        (() => {
            const doc = window.parent.document;
            const win = doc.defaultView || window.parent;

            if (!win || !doc.body) return;

            let gizliDosya = null;
            let gizliCanvas = null;
            let analizDevamEdiyor = false;

            function normalize(str) {
                return String(str || "")
                    .replace(/İ/g, "i")
                    .replace(/I/g, "ı")
                    .toLocaleLowerCase("tr-TR")
                    .replace(/\s+/g, " ")
                    .trim();
            }

            function durumBildir(mesaj, renk = "#0f766e") {
                let rozet = doc.getElementById("qr-anlik-bildirim");

                if (!rozet) {
                    rozet = doc.createElement("div");
                    rozet.id = "qr-anlik-bildirim";

                    rozet.style.cssText = `
                        position:fixed;
                        top:12px;
                        left:50%;
                        transform:translateX(-50%);
                        z-index:9999999;
                        padding:10px 16px;
                        border-radius:10px;
                        color:white;
                        font-size:13px;
                        font-weight:700;
                        box-shadow:0 5px 20px rgba(0,0,0,.25);
                        max-width:92vw;
                        text-align:center;
                    `;

                    doc.body.appendChild(rozet);
                }

                rozet.style.background = renk;
                rozet.textContent = mesaj;
                rozet.style.display = "block";

                clearTimeout(rozet._timer);

                rozet._timer = win.setTimeout(() => {
                    rozet.style.display = "none";
                }, 4500);
            }

            function trBaslik(str) {
                return String(str || "")
                    .trim()
                    .split(/\s+/)
                    .filter(Boolean)
                    .map(kelime => {
                        const low = kelime
                            .replace(/İ/g, "i")
                            .replace(/I/g, "ı")
                            .toLocaleLowerCase("tr-TR");
                        const ilk = low.charAt(0);
                        const ilkBuyuk = ilk === "i"
                            ? "İ"
                            : (ilk === "ı" ? "I" : ilk.toLocaleUpperCase("tr-TR"));
                        return ilkBuyuk + low.slice(1);
                    })
                    .join(" ");
            }

            function etiketliKutuBul(etiketParca) {
                let hedef = null;
                const aranan = normalize(etiketParca);

                doc.querySelectorAll(
                    'div[data-testid="stTextInput"]'
                ).forEach(wrap => {
                    if (hedef) return;

                    const lbl = wrap.querySelector("label");
                    const inp = wrap.querySelector("input");

                    if (
                        lbl &&
                        inp &&
                        normalize(lbl.textContent).includes(aranan)
                    ) {
                        hedef = inp;
                    }
                });

                return hedef;
            }

            function nativeDegerYaz(input, deger) {
                if (!input || deger === undefined || deger === null) {
                    return false;
                }

                const metin = String(deger).trim();

                if (!metin || input.disabled) return false;

                const inputWindow = input.ownerDocument.defaultView || win;
                const proto = inputWindow.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(
                    proto,
                    "value"
                )?.set;

                if (setter) {
                    setter.call(input, metin);
                } else {
                    input.value = metin;
                }

                if (input._valueTracker) {
                    input._valueTracker.setValue("");
                }

                input.dispatchEvent(
                    new inputWindow.Event("input", {
                        bubbles: true
                    })
                );

                input.dispatchEvent(
                    new inputWindow.Event("change", {
                        bubbles: true
                    })
                );

                return true;
            }

            function birimNormalizeEt(birim) {
                const low = normalize(birim)
                    .replace(/ı/g, "i")
                    .replace(/ü/g, "u")
                    .replace(/²/g, "2")
                    .replace(/³/g, "3");

                if (/^(mtul|mdul|mt|md)$/.test(low)) {
                    return "mtül";
                }

                if (low === "m2") return "m²";
                if (low === "m3") return "m³";

                if (low.includes("adet")) return "Adet";
                if (low === "kg") return "Kg";
                if (low.includes("litre") || low === "lt") {
                    return "Litre";
                }

                if (low.includes("paket")) return "Paket";
                if (low.includes("kutu")) return "Kutu";
                if (low.includes("metre")) return "Metre";

                return "";
            }

            function birimSeciminiGuncelle(birimAdi) {
                if (!birimAdi) return false;

                let hedefSel = null;

                doc.querySelectorAll(
                    'div[data-baseweb="select"]'
                ).forEach(sel => {
                    if (hedefSel) return;
                    const wrap = sel.closest(
                        'div[data-testid="stSelectbox"]'
                    );
                    const lbl = wrap
                        ? wrap.querySelector("label")
                        : null;

                    if (
                        lbl &&
                        normalize(lbl.textContent).includes("birim")
                    ) {
                        hedefSel = sel;
                    }
                });

                if (!hedefSel) return false;

                const mevcutMetin = normalize(hedefSel.textContent);
                if (mevcutMetin.includes(normalize(birimAdi))) return true;

                const tiklanabilir = hedefSel.querySelector('[role="combobox"], div') || hedefSel;
                ["pointerdown", "mousedown", "click"].forEach(ev => {
                    tiklanabilir.dispatchEvent(new win.MouseEvent(ev, { bubbles: true, cancelable: true }));
                });

                [120, 280, 500].forEach(gecikme => {
                    win.setTimeout(() => {
                        if (normalize(hedefSel.textContent).includes(normalize(birimAdi))) return;
                        const secenekler = doc.querySelectorAll('[role="option"], li[role="option"], [data-baseweb="menu"] li');
                        secenekler.forEach(opt => {
                            const optText = normalize(opt.textContent);
                            if (optText === normalize(birimAdi) || optText.startsWith(normalize(birimAdi))) {
                                ["pointerdown", "mousedown", "click"].forEach(ev => {
                                    opt.dispatchEvent(new win.MouseEvent(ev, { bubbles: true, cancelable: true }));
                                });
                                opt.click();
                            }
                        });
                    }, gecikme);
                });

                return true;
            }

            function kutuphaneYukle(url, globalAd) {
                return new Promise(resolve => {
                    const bulGlobal = () => win[globalAd] || window[globalAd] || null;
                    const mevcut = bulGlobal();
                    if (mevcut) {
                        resolve(mevcut);
                        return;
                    }

                    const id = "qr-lib-" + globalAd;

                    let script = doc.getElementById(id);

                    if (!script) {
                        script = doc.createElement("script");
                        script.id = id;
                        script.src = url;
                        script.async = true;
                        doc.head.appendChild(script);
                    }

                    let tamamlandi = false;

                    const bitir = () => {
                        if (tamamlandi) return;
                        tamamlandi = true;
                        resolve(bulGlobal());
                    };

                    script.addEventListener("load", bitir, { once: true });
                    script.addEventListener("error", bitir, { once: true });

                    win.setTimeout(bitir, 25000);
                });
            }

            function jsQrYukle() {
                return kutuphaneYukle(
                    "https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.min.js",
                    "jsQR"
                );
            }

            function ocrYukle() {
                return kutuphaneYukle(
                    "https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js",
                    "Tesseract"
                );
            }

            function veriyiFormKutularinaAktar(hamMetin) {
                const metin = String(hamMetin || "").trim();

                if (!metin) return false;

                const belgeInp = etiketliKutuBul("Fiş / Fatura No");
                const cariInp = etiketliKutuBul("Tedarikçi / Cari");
                const urunInp = etiketliKutuBul("Ürün Adı");
                const miktarInp = etiketliKutuBul("Miktar");
                const fiyatInp = etiketliKutuBul("Alış Fiyat");
                const kdvInp = etiketliKutuBul("KDV");

                let aktarildi = false;
                let jsonObj = null;

                try {
                    const aday = JSON.parse(metin);

                    if (aday && typeof aday === "object") {
                        jsonObj = aday;
                    }
                } catch (_) {}

                if (jsonObj) {
                    const alanYaz = (input, deger) => {
                        if (deger !== undefined && deger !== null &&
                            String(deger).trim() !== "") {
                            if (nativeDegerYaz(input, deger)) {
                                aktarildi = true;
                            }
                        }
                    };

                    alanYaz(
                        belgeInp,
                        jsonObj.belgeNo ||
                        jsonObj.faturaNo ||
                        jsonObj.ettn ||
                        jsonObj.no
                    );

                    alanYaz(
                        cariInp,
                        jsonObj.tedarikci ||
                        jsonObj.satici ||
                        jsonObj.cari ||
                        jsonObj.unvan
                    );

                    alanYaz(
                        urunInp,
                        jsonObj.urun ||
                        jsonObj.urunAdi ||
                        jsonObj.malzeme
                    );

                    alanYaz(miktarInp, jsonObj.miktar);
                    alanYaz(fiyatInp, jsonObj.birimFiyat);
                    alanYaz(kdvInp, jsonObj.kdvOrani);
                }

                const desenler = [
                    {
                        input: belgeInp,
                        regex: /(?:ettn|belge\s*no|fatura\s*no|fatura\s*numaras[ıi]|fiş\s*no|fis\s*no|irsaliye\s*no)\s*[:=\-#]?\s*([A-Z0-9\-_/]{4,30})/i,
                        upper: true
                    },
                    {
                        input: cariInp,
                        regex: /(?:unvan|tedarikçi|tedarikci|cari|firma|satıcı|satici)\s*[:=]\s*([^\n|;]+)/i
                    },
                    {
                        input: urunInp,
                        regex: /(?:ürün|urun|kalem|malzeme|stok|hizmet)\s*[:=]\s*([^\n|;]+)/i
                    },
                    {
                        input: miktarInp,
                        regex: /(?:miktar)\s*[:=]?\s*([0-9.,]+)/i
                    },
                    {
                        input: fiyatInp,
                        regex: /(?:birim\s*fiyat|alış\s*fiyat|alis\s*fiyat|fiyat)\s*[:=]?\s*([0-9.,]+)/i
                    },
                    {
                        input: kdvInp,
                        regex: /(?:kdv\s*oran[ıi]?|kdv)\s*[:=%]?\s*(\d{1,2})/i
                    }
                ];

                desenler.forEach(item => {
                    if (!item.input) return;

                    const sonuc = metin.match(item.regex);

                    if (sonuc && sonuc[1]) {
                        let deger = sonuc[1].trim();

                        if (item.upper) {
                            deger = deger.toUpperCase();
                        }

                        if (nativeDegerYaz(item.input, deger)) {
                            aktarildi = true;
                        }
                    }
                });

                if (!aktarildi && belgeInp) {
                    const kod = metin.toUpperCase().match(
                        /\b[A-Z]{2,5}\d{4,}[A-Z0-9\-_/]*\b/
                    );

                    if (kod) {
                        aktarildi = nativeDegerYaz(
                            belgeInp,
                            kod[0]
                        );
                    }
                }

                if (aktarildi) {
                    durumBildir(
                        "QR / Barkod okundu. Bilgiler aktarıldı.",
                        "#0f766e"
                    );
                }

                return aktarildi;
            }

            function resimMetnindenAlanlariAyikla(hamMetin) {
                const metin = String(hamMetin || "").trim();

                if (!metin) return false;

                const belgeInp = etiketliKutuBul("Fiş / Fatura No");
                const cariInp = etiketliKutuBul("Tedarikçi / Cari");
                const urunInp = etiketliKutuBul("Ürün Adı");
                const miktarInp = etiketliKutuBul("Miktar");
                const fiyatInp = etiketliKutuBul("Alış Fiyat");
                const kdvInp = etiketliKutuBul("KDV");

                let yazildi = false;

                function yaz(input, deger) {
                    if (
                        input &&
                        deger !== undefined &&
                        deger !== null &&
                        String(deger).trim()
                    ) {
                        if (nativeDegerYaz(input, deger)) {
                            yazildi = true;
                        }
                    }
                }

                const faturaNo = metin.match(
                    /(?:Fatura\s*Numaras[ıi]|Fatura\s*No|Belge\s*No|Fiş\s*No|Fis\s*No)\s*[:\-]?\s*([A-Z0-9]{4,30})/i
                );

                if (faturaNo) {
                    yaz(belgeInp, faturaNo[1].toUpperCase());
                }

                const satirlar = metin
                    .split(/\r?\n/)
                    .map(s => s.replace(/\s+/g, " ").trim())
                    .filter(Boolean);

                const etiketSatirMi = s =>
                    /^(miktar|m[ıi]ktan|m[ıi]ktar|birim|binim|al[ıi][şs]?fiyat[ıi]?|al[ıi][şs]?\s*fiyat[ıi]?|fiyat|kdv|ürün|urun|cari|tedarikçi|tedarikci)\b/i.test(s);

                const cariEtiket = metin.match(
                    /(?:tedarikçi|tedarikci|firma|unvan|satıcı|satici)\s*[:\-]\s*([^\n]+)/i
                );

                if (cariEtiket) {
                    yaz(cariInp, trBaslik(cariEtiket[1]));
                }

                // İlk satırdaki cari ve ürün bilgisini ayır
                if (satirlar.length > 0 && !etiketSatirMi(satirlar[0])) {
                    const ilkSatir = satirlar[0];
                    const urunAyrac = ilkSatir.match(
                        /\b(Elma|Afyon|Dolamit|Granit|Uludağ|Spider|Mermer|Plaka|Kuvars|Porselen)\b/i
                    );

                    if (urunAyrac && urunAyrac.index !== undefined) {
                        const solParca = ilkSatir.slice(0, urunAyrac.index);
                        const sagParca = ilkSatir.slice(urunAyrac.index);

                        const temizCari = solParca
                            .replace(/[^A-Za-zÇĞİÖŞÜçğıöşü\s]/g, " ")
                            .replace(/\s+/g, " ")
                            .trim();
                        const temizUrun = sagParca
                            .replace(/[^A-Za-zÇĞİÖŞÜçğıöşü\s]/g, " ")
                            .replace(/\s+/g, " ")
                            .trim();

                        if (temizCari.length >= 2) {
                            yaz(cariInp, trBaslik(temizCari));
                        }
                        if (temizUrun.length >= 2) {
                            yaz(urunInp, trBaslik(temizUrun));
                        }
                    } else {
                        const bolunmus = ilkSatir.split(/\s{2,}/);
                        const adayCari = (bolunmus[0] || "")
                            .replace(/[^A-Za-zÇĞİÖŞÜçğıöşü\s]/g, " ")
                            .replace(/\s+/g, " ")
                            .trim();
                        if (adayCari.length >= 2) {
                            yaz(cariInp, trBaslik(adayCari));
                        }
                        if (bolunmus[1]) {
                            const adayUrun = bolunmus[1]
                                .replace(/[^A-Za-zÇĞİÖŞÜçğıöşü\s]/g, " ")
                                .replace(/\s+/g, " ")
                                .trim();
                            if (adayUrun.length >= 2) {
                                yaz(urunInp, trBaslik(adayUrun));
                            }
                        }
                    }
                }

                if (cariInp && !cariInp.value) {
                    const firma = satirlar.find(s =>
                        /(MERMER|GRANİT|GRANIT|İNŞAAT|INSAAT|TİCARET|TICARET|LİMİTED|LIMITED|LTD|A\.Ş|ANONİM|SANAYİ|SANAYI|YAPI)/i.test(s) &&
                        !/^SAYIN\b/i.test(s)
                    );

                    if (firma) {
                        yaz(cariInp, trBaslik(firma.slice(0, 65)));
                    }
                }

                const urunEtiket = metin.match(
                    /(?:ürün|urun|malzeme|stok|kalem)\s*[:\-]\s*([^\n]+)/i
                );

                if (urunEtiket) {
                    yaz(urunInp, trBaslik(urunEtiket[1]));
                }

                if (urunInp && !urunInp.value) {
                    const urunSatiri = satirlar.find(s =>
                        /\b(ELMA|BELENCO|AFYON|DOLAMİT|DOLAMIT|GRANİT|GRANIT|ULUDAĞ|SPİDER|SPIDER|MERMER|PLAKA|KUVARS|PORSELEN)\b/i.test(s) &&
                        !/\b(VERGİ|VERGI|SİCİL|SICIL|TELEFON)\b/i.test(s)
                    );

                    if (urunSatiri) {
                        const eslesme = urunSatiri.match(
                            /\b(Elma|Belenco|Afyon|Dolamit|Granit|Uludağ|Spider|Mermer|Plaka|Kuvars|Porselen)\b/i
                        );
                        yaz(urunInp, trBaslik(eslesme ? eslesme[0] : urunSatiri.slice(0, 60)));
                    }
                }

                const birimMatch = metin.match(
                    /\b(mtül|mtul|mdül|mdul|m²|m2|m³|m3|adet|litre|paket|kutu|metre|kg)\b/i
                );

                if (birimMatch) {
                    const birim = birimNormalizeEt(birimMatch[1]);

                    if (birim && birimSeciminiGuncelle(birim)) {
                        yazildi = true;
                    }
                }

                const sayiDeseni =
                    /\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+/;

                const miktarMatch = metin.match(
                    new RegExp(
                        "(?:miktar|m[ıi]ktan|m[ıi]ktar)\\s*[:=]?\\s*(" +
                        sayiDeseni.source + ")",
                        "i"
                    )
                );

                if (miktarMatch) {
                    yaz(miktarInp, miktarMatch[1]);
                }

                const fiyatMatch = metin.match(
                    new RegExp(
                        "(?:al[ıi][şs]?\\s*fiyat[ıi]?|birim\\s*fiyat)\\s*[:=]?\\s*(" +
                        sayiDeseni.source + ")",
                        "i"
                    )
                );

                if (fiyatMatch) {
                    yaz(fiyatInp, fiyatMatch[1]);
                }

                const etiketIndex = satirlar.findIndex(s => etiketSatirMi(s));
                if (etiketIndex !== -1) {
                    const sonrakiSatir = satirlar.slice(etiketIndex + 1).find(s =>
                        /\d/.test(s) && !etiketSatirMi(s)
                    );
                    if (sonrakiSatir) {
                        const satirdakiBirim = sonrakiSatir.match(
                            /\b(mtül|mtul|mdül|mdul|m²|m2|m³|m3|adet|litre|paket|kutu|metre|kg)\b/i
                        );
                        if (satirdakiBirim) {
                            const normBirim = birimNormalizeEt(satirdakiBirim[1]);
                            if (normBirim) birimSeciminiGuncelle(normBirim);
                        }

                        const sayilar = sonrakiSatir.match(
                            /\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+/g
                        ) || [];

                        if (sayilar.length >= 1) yaz(miktarInp, sayilar[0]);
                        if (sayilar.length >= 2) yaz(fiyatInp, sayilar[1]);
                        if (sayilar.length >= 3) yaz(kdvInp, sayilar[2]);
                    }
                }

                if (
                    (!miktarMatch || !fiyatMatch) &&
                    (!miktarInp?.value || !fiyatInp?.value)
                ) {
                    const sayisalSatir = satirlar.find(s =>
                        /\d/.test(s) &&
                        !etiketSatirMi(s) &&
                        !/TELEFON|VERGİ|VERGI|SİCİL|SICIL|TARİH|TARIH|SAYIN|CAD\.|SOK\./i.test(s)
                    );

                    if (sayisalSatir) {
                        const sayilar = sayisalSatir.match(
                            /\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+/g
                        ) || [];

                        if (sayilar.length >= 1 && !miktarInp?.value) {
                            yaz(miktarInp, sayilar[0]);
                        }

                        if (sayilar.length >= 2 && !fiyatInp?.value) {
                            yaz(fiyatInp, sayilar[1]);
                        }
                    }
                }

                const kdvMatch = metin.match(
                    /K\s*D\s*V[^0-9\n]{0,18}(\d{1,2})\s*%?/i
                );

                if (kdvMatch) {
                    yaz(kdvInp, kdvMatch[1]);
                }

                if (yazildi) {
                    durumBildir(
                        "Resim analiz edildi. Bulunan bilgiler aktarıldı.",
                        "#0f766e"
                    );
                }

                return yazildi;
            }

            function canvasHazirla(kaynak, maxBoyut, kontrast) {
                if (!gizliCanvas) return null;

                const w = kaynak.naturalWidth || kaynak.width || 0;
                const h = kaynak.naturalHeight || kaynak.height || 0;

                if (!w || !h) return null;

                const oran = Math.min(
                    1,
                    maxBoyut / Math.max(w, h)
                );

                gizliCanvas.width = Math.round(w * oran);
                gizliCanvas.height = Math.round(h * oran);

                const ctx = gizliCanvas.getContext("2d", {
                    willReadFrequently: true
                });

                ctx.filter = kontrast
                    ? "grayscale(100%) contrast(210%) brightness(105%)"
                    : "none";

                ctx.drawImage(
                    kaynak,
                    0,
                    0,
                    gizliCanvas.width,
                    gizliCanvas.height
                );

                ctx.filter = "none";

                return gizliCanvas;
            }

            async function canvasDanJsQrIleOku(kaynak) {
                try {
                    const cnv = canvasHazirla(
                        kaynak,
                        1600,
                        false
                    );

                    if (!cnv) return false;

                    const jsQR = await jsQrYukle();

                    if (!jsQR) return false;

                    const ctx = cnv.getContext("2d");

                    const veri = ctx.getImageData(
                        0,
                        0,
                        cnv.width,
                        cnv.height
                    );

                    const sonuc = jsQR(
                        veri.data,
                        veri.width,
                        veri.height,
                        {
                            inversionAttempts: "attemptBoth"
                        }
                    );

                    if (sonuc && sonuc.data) {
                        return veriyiFormKutularinaAktar(
                            sonuc.data
                        );
                    }

                } catch (hata) {
                    console.error("QR okuma hatası:", hata);
                }

                return false;
            }

            async function canvasDanOcrIleOku(kaynak) {
                try {
                    durumBildir(
                        "QR bulunamadı. Fatura resmi okunuyor...",
                        "#164e63"
                    );

                    const cnv = canvasHazirla(
                        kaynak,
                        2200,
                        true
                    );

                    if (!cnv) return false;

                    const Tesseract = await ocrYukle();

                    if (!Tesseract) {
                        durumBildir(
                            "OCR kütüphanesi yüklenemedi. İnternet bağlantısını kontrol edin.",
                            "#b45309"
                        );
                        return false;
                    }

                    const sonuc = await Tesseract.recognize(
                        cnv,
                        "tur+eng",
                        {
                            logger: bilgi => {
                                if (
                                    bilgi.status === "recognizing text" &&
                                    bilgi.progress !== undefined
                                ) {
                                    const yuzde = Math.round(
                                        bilgi.progress * 100
                                    );

                                    durumBildir(
                                        "Fatura okunuyor: %" + yuzde,
                                        "#164e63"
                                    );
                                }
                            }
                        }
                    );

                    const metin =
                        sonuc && sonuc.data
                            ? sonuc.data.text
                            : "";

                    console.log("OCR sonucu:", metin);

                    const metin =
                        sonuc && sonuc.data
                            ? sonuc.data.text
                            : "";

                    alert(metin);

                    return resimMetnindenAlanlariAyikla(metin);

                } catch (hata) {
                    console.error("OCR hatası:", hata);
                    return false;
                }
            }

            async function cekilenResmiAnalizEt(img) {
                if (!img) return false;

                if (win.BarcodeDetector) {
                    try {
                        const okuyucu = new win.BarcodeDetector({
                            formats: [
                                "qr_code",
                                "data_matrix",
                                "pdf417",
                                "aztec",
                                "code_128",
                                "ean_13",
                                "ean_8",
                                "code_39"
                            ]
                        });

                        const sonuc = await okuyucu.detect(img);

                        if (sonuc && sonuc.length) {
                            for (const kod of sonuc) {
                                if (kod.rawValue) {
                                    if (
                                        veriyiFormKutularinaAktar(
                                            kod.rawValue
                                        )
                                    ) {
                                        return true;
                                    }
                                }
                            }
                        }

                    } catch (hata) {
                        console.warn(
                            "BarcodeDetector kullanılamadı:",
                            hata
                        );
                    }
                }

                const qrOk = await canvasDanJsQrIleOku(img);

                if (qrOk) return true;

                return await canvasDanOcrIleOku(img);
            }

            function gizliAraclariHazirla() {
                gizliDosya = doc.getElementById(
                    "qr-gizli-fotograf-input"
                );

                if (!gizliDosya) {
                    gizliDosya = doc.createElement("input");

                    gizliDosya.id = "qr-gizli-fotograf-input";
                    gizliDosya.type = "file";
                    gizliDosya.accept = "image/*";
                    gizliDosya.setAttribute(
                        "capture",
                        "environment"
                    );

                    gizliDosya.style.cssText = `
                        position:fixed;
                        width:1px;
                        height:1px;
                        opacity:0;
                        pointer-events:none;
                        left:-10000px;
                    `;

                    doc.body.appendChild(gizliDosya);
                }

                gizliCanvas = doc.getElementById(
                    "qr-gizli-canvas"
                );

                if (!gizliCanvas) {
                    gizliCanvas = doc.createElement("canvas");
                    gizliCanvas.id = "qr-gizli-canvas";
                    gizliCanvas.style.display = "none";
                    doc.body.appendChild(gizliCanvas);
                }

                if (gizliDosya.dataset.qrChangeBagli !== "1") {
                    gizliDosya.dataset.qrChangeBagli = "1";

                    gizliDosya.addEventListener(
                        "change",
                        async e => {
                            const dosya =
                                e.target.files &&
                                e.target.files[0];

                            if (!dosya) return;

                            if (analizDevamEdiyor) return;

                            if (!dosya.type.startsWith("image/")) {
                                durumBildir(
                                    "Lütfen bir resim seçin.",
                                    "#b45309"
                                );
                                gizliDosya.value = "";
                                return;
                            }

                            analizDevamEdiyor = true;

                            durumBildir(
                                "Fotoğraf analiz ediliyor...",
                                "#164e63"
                            );

                            const url = win.URL.createObjectURL(dosya);
                            const img = new win.Image();

                            img.onload = async () => {
                                try {
                                    const ok =
                                        await cekilenResmiAnalizEt(img);

                                    if (!ok) {
                                        durumBildir(
                                            "Bilgi okunamadı. Daha net ve yakın çekim deneyin.",
                                            "#b45309"
                                        );
                                    }

                                } catch (hata) {
                                    console.error(hata);

                                    durumBildir(
                                        "Analiz sırasında hata oluştu.",
                                        "#b45309"
                                    );

                                } finally {
                                    win.URL.revokeObjectURL(url);
                                    gizliDosya.value = "";
                                    analizDevamEdiyor = false;
                                }
                            };

                            img.onerror = () => {
                                win.URL.revokeObjectURL(url);
                                gizliDosya.value = "";
                                analizDevamEdiyor = false;

                                durumBildir(
                                    "Fotoğraf açılamadı.",
                                    "#b45309"
                                );
                            };

                            img.src = url;
                        }
                    );
                }
            }

            function dogrudanResimCekmeyiAc() {
                if (analizDevamEdiyor) {
                    durumBildir(
                        "Önceki fotoğraf analiz ediliyor.",
                        "#b45309"
                    );
                    return;
                }

                gizliAraclariHazirla();

                if (!gizliDosya) {
                    durumBildir(
                        "Kamera aracı oluşturulamadı.",
                        "#b45309"
                    );
                    return;
                }

                gizliDosya.click();
            }

            function kameraButonlariniBagla() {
                const butonlar = doc.querySelectorAll(
                    'div[class*="st-key-giris_kamera_btn_"] button'
                );

                butonlar.forEach(btn => {
                    if (
                        btn.dataset.dogrudanKameraBagli === "true"
                    ) {
                        return;
                    }

                    btn.dataset.dogrudanKameraBagli = "true";

                    btn.addEventListener(
                        "click",
                        e => {
                            e.preventDefault();
                            e.stopPropagation();
                            e.stopImmediatePropagation();

                            dogrudanResimCekmeyiAc();
                        },
                        true
                    );
                });
            }

            gizliAraclariHazirla();
            kameraButonlariniBagla();

            if (win.__qrKameraObserver) {
                win.__qrKameraObserver.disconnect();
            }

            win.__qrKameraObserver = new win.MutationObserver(() => {
                kameraButonlariniBagla();
            });

            win.__qrKameraObserver.observe(doc.body, {
                childList: true,
                subtree: true
            });

        })();
        </script>
        """,
        height=0,
        width=0,
    )

def canli_baslik_harfi_aktif_et():
    components.html(
        r"""
        <script>
        (function() {
            const doc = window.parent.document;

            function trKucuk(str) {
                return String(str || "")
                    .replace(/İ/g, "i")
                    .replace(/I/g, "ı")
                    .toLocaleLowerCase("tr-TR");
            }

            function trBuyukIlk(kelime) {
                if (!kelime) return "";
                const low = trKucuk(kelime);
                const ilk = low.charAt(0);
                const ilkBuyuk = ilk === "i"
                    ? "İ"
                    : (ilk === "ı" ? "I" : ilk.toLocaleUpperCase("tr-TR"));
                return ilkBuyuk + low.slice(1);
            }

            function baslikFormatla(deger) {
                const ham = String(deger || "");
                const bosluklaBitiyor = /\s$/.test(ham);
                const kelimeler = ham.trim().split(/\s+/).filter(Boolean);
                if (!kelimeler.length) return "";
                const formatli = kelimeler.map(trBuyukIlk).join(" ");
                return bosluklaBitiyor ? (formatli + " ") : formatli;
            }

            function hedefMetinKutusuMu(input) {
                if (!input || input.disabled || input.readOnly) return false;
                if (input.getAttribute("placeholder") === "0,00") return false;
                const wrap = input.closest('div[data-testid="stTextInput"]');
                const lbl = wrap ? wrap.querySelector("label") : null;
                if (!lbl) return false;
                const txt = lbl.textContent || "";
                return txt.includes("Tedarikçi / Cari") || txt.includes("Ürün Adı");
            }

            function nativeDegerYaz(input, deger) {
                const proto = window.HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
                if (setter) {
                    setter.call(input, deger);
                } else {
                    input.value = deger;
                }
                if (input._valueTracker) {
                    input._valueTracker.setValue("");
                }
                input.dispatchEvent(new Event("input", { bubbles: true }));
            }

            function formatlaOlay(e) {
                if (!e || e.isTrusted === false) return;
                const inp = e.target;
                if (!hedefMetinKutusuMu(inp)) return;
                const eski = inp.value;
                const yeni = baslikFormatla(eski);
                if (eski !== yeni) {
                    const imlec = typeof inp.selectionStart === "number" ? inp.selectionStart : yeni.length;
                    nativeDegerYaz(inp, yeni);
                    try {
                        if (typeof inp.setSelectionRange === "function") {
                            const yeniPos = Math.max(0, Math.min(imlec + (yeni.length - eski.length), yeni.length));
                            inp.setSelectionRange(yeniPos, yeniPos);
                        }
                    } catch (_) {}
                }
            }

            function bagla() {
                doc.querySelectorAll('div[data-testid="stTextInput"] input').forEach(inp => {
                    if (!hedefMetinKutusuMu(inp)) return;
                    if (!inp.dataset.baslikHarfiBagli) {
                        inp.dataset.baslikHarfiBagli = "true";
                        inp.addEventListener("input", formatlaOlay);
                        inp.addEventListener("blur", formatlaOlay);
                    }
                    if (inp.value && doc.activeElement !== inp) {
                        const fmt = baslikFormatla(inp.value).trim();
                        if (fmt && inp.value !== fmt) {
                            nativeDegerYaz(inp, fmt);
                        }
                    }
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
    components.html(
        f"""
        <script>
        (function() {{
            const doc = window.parent.document;
            const cariList = {cari_onerileri};
            const stokList = {stok_onerileri};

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
                    baslik.textContent = tur === "cari" ? item.unvan : item.ad;

                    const alt = doc.createElement("span");
                    alt.className = "acilir-oneri-alt";
                    alt.textContent = tur === "cari"
                        ? (item.alt || item.kod || "Cari Kart")
                        : (item.kod ? (item.kod + " • " + item.birim) : item.birim);

                    satir.appendChild(baslik);
                    satir.appendChild(alt);

                    satir.addEventListener("pointerdown", function(e) {{
                        e.preventDefault();
                        e.stopPropagation();
                        if (tur === "cari") {{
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
                if (!lbl) return null;
                if (lbl.textContent.includes("Tedarikçi / Cari")) return "cari";
                if (lbl.textContent.includes("Ürün Adı")) return "stok";
                return null;
            }}

            function bagla() {{
                doc.querySelectorAll('div[data-testid="stTextInput"] input').forEach(inp => {{
                    const tur = kutuTurunuBul(inp);
                    if (!tur || inp.dataset.acilirOneriBagli === "true") return;
                    inp.dataset.acilirOneriBagli = "true";

                    inp.addEventListener("input", () => menuyuGoster(inp, tur));
                    inp.addEventListener("focus", () => menuyuGoster(inp, tur));
                    inp.addEventListener("click", () => menuyuGoster(inp, tur));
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
               COALESCE(grup, 'Tedarikçi') AS grup, COALESCE(bakiye, 0.0) AS bakiye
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
            SELECT belge_id, stok_adi, miktar, birim, birim_fiyat, tutar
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


def _cari_kaydi_al_veya_olustur(cur, cari_unvan_temiz):
    if not cari_unvan_temiz or tr_lower(cari_unvan_temiz) == "genel tedarikçi":
        return None, "Genel Tedarikçi"

    cur.execute("SELECT id, unvan FROM cariler")
    for row in cur.fetchall():
        if tr_lower(row["unvan"]) == tr_lower(cari_unvan_temiz):
            return int(row["id"]), baslik_harfleri_buyut(row["unvan"])

    cur.execute(
        """
        INSERT INTO cariler (unvan, grup, bakiye)
        VALUES (?, 'Tedarikçi', 0.0)
        """,
        (cari_unvan_temiz,),
    )
    return int(cur.lastrowid), cari_unvan_temiz


def _stok_kaydi_al_veya_olustur(cur, kalem):
    stok_adi_temiz = baslik_harfleri_buyut(kalem.get("stok_adi"))
    birim_temiz = normalize_birim(kalem.get("birim"))
    fiyat_val = float(kalem.get("birim_fiyat") or 0.0)

    if kalem.get("stok_id"):
        cur.execute("SELECT id, stok_adi FROM stok_kartlari WHERE id = ?", (int(kalem["stok_id"]),))
        row = cur.fetchone()
        if row:
            return int(row["id"]), stok_adi_temiz

    if stok_adi_temiz:
        cur.execute("SELECT id, stok_adi FROM stok_kartlari")
        for row in cur.fetchall():
            if tr_lower(row["stok_adi"]) == tr_lower(stok_adi_temiz):
                return int(row["id"]), baslik_harfleri_buyut(row["stok_adi"])

        cur.execute(
            """
            INSERT INTO stok_kartlari (stok_adi, birim, stok_turu, miktar, alis_fiyati, satis_fiyati)
            VALUES (?, ?, 'Plaka', 0.0, ?, 0.0)
            """,
            (stok_adi_temiz, birim_temiz, fiyat_val),
        )
        return int(cur.lastrowid), stok_adi_temiz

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

    conn = get_connection()
    cur = conn.cursor()
    try:
        hedef_cari_id, hedef_cari_unvan = _cari_kaydi_al_veya_olustur(cur, cari_unvan_temiz)
        if hedef_cari_id is None and cari_id:
            cur.execute("SELECT id, unvan FROM cariler WHERE id = ?", (int(cari_id),))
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
                    hedef_cari_id,
                    hedef_cari_unvan,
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
                    hedef_cari_id,
                    hedef_cari_unvan,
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

        if hedef_cari_id:
            cur.execute(
                "UPDATE cariler SET bakiye = COALESCE(bakiye, 0.0) - ? WHERE id = ?",
                (genel_toplam, hedef_cari_id),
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
                "📷",
                key=f"giris_kamera_btn_{rev}",
                use_container_width=False,
                help="Resim çek ve QR / belge verisini oku",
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
<div style="color:#0f766e; font-weight:700; margin-top:2px;">{b.get('durum') or 'STOK İŞLENDİ'}</div>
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

                st.markdown(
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

    kamera_ve_karekod_okuyucu_bileseni()
    canli_baslik_harfi_aktif_et()
    canli_para_formati_aktif_et()
    tiklaninca_buyuyen_kutulari_aktif_et()
    acilir_oneri_listesini_aktif_et(cari_onerileri_veri, stok_onerileri_veri)


if __name__ == "__main__":
    st.set_page_config(page_title="Stok Giriş / İrsaliye", layout="wide", initial_sidebar_state="collapsed")
    fatura_giris_ekrani_bileseni()