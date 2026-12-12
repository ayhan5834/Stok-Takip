# -*- coding: utf-8 -*-
"""
Profesyonel Fatura Giriş Ekranı
--------------------------------
PyQt5 + SQLite. Musteriler, StokKarti, FaturaBaslik, FaturaDetay ve
StokGirisOdemesi tablolarıyla çalışır; stok ve cari hareketlerini günceller.

Dosyalar:
    FaturaGirisEkrani.py
    FaturaGirisEkrani.ui
    Veritabani.db
"""

from __future__ import annotations

import csv
import os
import sqlite3
import sys
import tempfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape as html_escape
from pathlib import Path

from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtCore import QDate, Qt
from PyQt5.QtWidgets import QInputDialog, QMainWindow, QTableWidgetItem, QMessageBox
from PyQt5.uic import loadUi
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

try:
    from PyQt5 import sip
except ImportError:
    import sip


BASE_DIR = Path(__file__).resolve().parent

UI_FILE = BASE_DIR / "FaturaGirisEkrani.ui"
DB_FILE = BASE_DIR / "Veritabani.db"

PARA_KURU = Decimal("0.01")


def _nesne_silinmis_mi(obj) -> bool:
    if obj is None:
        return True
    try:
        return bool(sip.isdeleted(obj))
    except Exception:
        try:
            _ = obj.objectName()
            return False
        except RuntimeError:
            return True


def db_connect():
    """SQLite bağlantısını yabancı anahtar ve bekleme ayarlarıyla açar."""
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def _baglanti_ve_imlec(conn_or_cursor) -> tuple[sqlite3.Connection, sqlite3.Cursor]:
    """Connection veya Cursor nesnesinden (conn, cursor) ikilisi döndürür."""
    if isinstance(conn_or_cursor, sqlite3.Connection):
        return conn_or_cursor, conn_or_cursor.cursor()
    conn = getattr(conn_or_cursor, "connection", None)
    if isinstance(conn, sqlite3.Connection):
        return conn, conn_or_cursor
    raise TypeError("Geçerli bir sqlite3 bağlantısı veya imleci bekleniyor.")


def sayiya_cevir(deger) -> Decimal:
    """
    Türkçe/uluslararası sayı girişini Decimal'e çevirir.
    - Virgül varsa: nokta binlik ayırıcı, virgül ondalık sayılır (1.234,56 -> 1234.56)
    - Virgül yoksa ve tam 3 haneli tek nokta varsa (örn: 60.000): binlik ayırıcı sayılır -> 60000
    - Virgül yoksa ve ondalık nokta varsa (örn: 60.5 veya 60.25): ondalık sayılır -> 60.5
    """
    if deger is None:
        return Decimal("0")

    metin = str(deger).strip()
    metin = metin.replace("₺", "").replace("TL", "").replace(" ", "")
    if not metin:
        return Decimal("0")

    if "," in metin:
        metin = metin.replace(".", "").replace(",", ".")
    elif "." in metin:
        parcalar = metin.split(".")
        if len(parcalar) > 2:
            metin = "".join(parcalar)
        elif len(parcalar) == 2 and len(parcalar[1]) == 3 and parcalar[0].lstrip("-").isdigit():
            metin = parcalar[0] + parcalar[1]

    try:
        sonuc = Decimal(metin)
    except InvalidOperation as hata:
        raise ValueError(f"Geçersiz sayı: {deger}") from hata

    if not sonuc.is_finite():
        raise ValueError(f"Geçersiz sayı: {deger}")
    return sonuc


def para_yuvarla(deger: Decimal) -> Decimal:
    return deger.quantize(PARA_KURU, rounding=ROUND_HALF_UP)


def tl_format(deger) -> str:
    """Decimal veya sayısal değeri 1.234,56 biçiminde gösterir."""
    deger = para_yuvarla(Decimal(str(deger)))
    metin = f"{deger:,.2f}"
    return metin.replace(",", "X").replace(".", ",").replace("X", ".")


def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
    return {row["name"] for row in conn.execute(f'PRAGMA table_info("{tablo_adi}")').fetchall()}


def _mevcut_tablolar(conn: sqlite3.Connection) -> set[str]:
    return {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }


class AlignDelegate(QtWidgets.QStyledItemDelegate):
    """Tablo hücrelerinin yatay hizalamasını düzenler."""

    def __init__(self, alignment, parent=None):
        super().__init__(parent)
        self.alignment = alignment

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.displayAlignment = self.alignment | Qt.AlignVCenter


class NumericFormatDelegate(QtWidgets.QStyledItemDelegate):
    """
    Miktar ve birim fiyat hücrelerinde yazarken Türkçe sayı biçimini uygular:
    60000 -> 60.000, 60000,5 -> 60.000,5
    """

    def __init__(self, parent=None):
        super().__init__(parent)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.displayAlignment = Qt.AlignRight | Qt.AlignVCenter

    def createEditor(self, parent, option, index):
        editor = QtWidgets.QLineEdit(parent)
        editor.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        editor.setStyleSheet("QLineEdit { qproperty-alignment: AlignRight; }")
        editor.textEdited.connect(
            lambda metin, alan=editor: self._yazarken_bicimlendir(alan, metin)
        )
        return editor

    @staticmethod
    def _yazarken_bicimlendir(editor, metin):
        imlec = editor.cursorPosition()
        imlec_oncesi = metin[:imlec]
        anlamli_karakter_sayisi = sum(
            karakter.isdigit() or karakter == ","
            for karakter in imlec_oncesi
        )

        temiz = metin.replace(".", "").replace(" ", "")
        negatif = temiz.startswith("-")
        temiz = temiz.lstrip("-")
        temiz = "".join(
            karakter for karakter in temiz
            if karakter.isdigit() or karakter == ","
        )

        if "," in temiz:
            tam, ondalik = temiz.split(",", 1)
            ondalik = "".join(ch for ch in ondalik if ch.isdigit())[:2]
            virgul_var = True
        else:
            tam, ondalik = temiz, ""
            virgul_var = False

        tam = tam or "0"
        gruplu = f"{int(tam):,}".replace(",", ".")
        yeni = ("-" if negatif else "") + gruplu
        if virgul_var:
            yeni += "," + ondalik

        blocker = QtCore.QSignalBlocker(editor)
        editor.setText(yeni)
        del blocker

        if anlamli_karakter_sayisi == 0:
            yeni_imlec = 0
        else:
            sayilan = 0
            yeni_imlec = len(yeni)
            for konum, karakter in enumerate(yeni):
                if karakter.isdigit() or karakter == ",":
                    sayilan += 1
                    if sayilan == anlamli_karakter_sayisi:
                        yeni_imlec = konum + 1
                        break

        editor.setCursorPosition(min(yeni_imlec, len(yeni)))

    def setEditorData(self, editor, index):
        metin = str(index.data(Qt.EditRole) or "")
        editor.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        editor.setText(metin)
        editor.setCursorPosition(len(metin))

    def setModelData(self, editor, model, index):
        metin = editor.text().strip()
        if not metin or metin in ("-", ","):
            model.setData(index, "", Qt.EditRole)
            return

        try:
            sayi = sayiya_cevir(metin)
            model.setData(index, tl_format(sayi), Qt.EditRole)
        except (ValueError, InvalidOperation):
            model.setData(index, metin, Qt.EditRole)


class StokAdiSecimDelegate(QtWidgets.QStyledItemDelegate):
    """Stok adı seçildiğinde kodunu doldurur; bulunamazsa ana ekrana bildirir."""

    stok_bulunamadi = QtCore.pyqtSignal(str, int)

    def __init__(self, stoklar, parent=None):
        super().__init__(parent)
        self.stoklar = {
            str(ad).casefold(): (str(kod), str(ad))
            for kod, ad in stoklar
            if ad
        }

    def createEditor(self, parent, option, index):
        editor = QtWidgets.QLineEdit(parent)
        completer = QtWidgets.QCompleter(
            [ad for _, ad in self.stoklar.values()], editor
        )
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
        editor.setCompleter(completer)
        return editor

    def setModelData(self, editor, model, index):
        ad = editor.text().strip()
        kayit = self.stoklar.get(ad.casefold())
        if kayit:
            kod, resmi_ad = kayit
            model.setData(index, resmi_ad)
            model.setData(model.index(index.row(), 0), kod)
        else:
            model.setData(index, ad)
            model.setData(model.index(index.row(), 0), "")
            if ad:
                QtCore.QTimer.singleShot(
                    0,
                    lambda stok_ad=ad, row=index.row():
                    self.stok_bulunamadi.emit(stok_ad, row)
                )


class BirimSecimDelegate(QtWidgets.QStyledItemDelegate):
    """Birim sütunu için açılır tamamlayıcı sağlar."""

    def __init__(self, birimler, parent=None):
        super().__init__(parent)
        self.birimler = sorted(list(set(str(b) for b in birimler if b)))

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.displayAlignment = Qt.AlignCenter | Qt.AlignVCenter

    def createEditor(self, parent, option, index):
        editor = QtWidgets.QLineEdit(parent)
        editor.setAlignment(Qt.AlignCenter | Qt.AlignVCenter)
        completer = QtWidgets.QCompleter(self.birimler, editor)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
        editor.setCompleter(completer)
        return editor

    def setModelData(self, editor, model, index):
        model.setData(index, editor.text().strip())
        model.setData(index, Qt.AlignCenter | Qt.AlignVCenter, Qt.TextAlignmentRole)


class Fatura_GirisEkrani(QMainWindow):

    ADRES_KOLONLARI = (
        "Mahalle", "Cadde", "Sokak", "KapiNo", "Ilce", "Il",
        "mahalle", "cadde", "sokak", "ilce", "il"
    )

    def __init__(self, parent=None):
        super().__init__(parent)

        if not UI_FILE.is_file():
            raise FileNotFoundError(
                f"Arayüz dosyası bulunamadı: {UI_FILE}\n"
                "FaturaGirisEkrani.ui dosyasını Python dosyasıyla aynı "
                "klasöre koyun."
            )
        if not DB_FILE.is_file():
            raise FileNotFoundError(
                f"Veritabanı bulunamadı: {DB_FILE}\n"
                "Veritabani.db dosyasını Python dosyasıyla aynı klasöre koyun."
            )

        self._kapatiliyor = False

        loadUi(str(UI_FILE), self)

        self.showMaximized()

        self._checkbox_tik_stil_uygula(getattr(self, "checkBox_faturasizSatis", None))
        self.label_12.setText("   Fatura Girişi")
        self.setWindowTitle("Fatura Giriş Ekranı")
        self.lineEdit_12.setPlaceholderText(
            "Fatura no, cari unvanı, tarih veya işlem türü ara..."
        )
        self.lineEdit_12.setClearButtonEnabled(True)
        self.lineEdit_12.setToolTip(
            "Fatura ID, fatura numarası, müşteri adı, işlem/vade tarihi "
            "veya işlem türüne göre arama yapabilirsiniz."
        )
        self.setMinimumSize(1050, 650)

        self.secili_cari_id = None
        self.duzenlenen_fatura_id = None
        self.duzenlenen_fatura_no = None
        self._hesaplama_yapiliyor = False
        self._cari_eslestirme = {}
        self._cari_liste = []
        self._yonlendirme_devam_ediyor = False
        self._oneri_secim_yapiliyor = False
        self._kapatiliyor = False
        self._bekleyen_stok_adi = None
        self._bekleyen_stok_satiri = None
        self._arama_hedef_edit = None
        self.musteri_verileri: list[tuple[str, str]] = []
        self.musteri_kodlari: dict[str, str] = {}
        self.oner_listesi: QtWidgets.QListWidget | None = None

        self._arayuz_kontrol()

        for etiket in (self.label_16, self.label_21, self.label_22, self.label_23):
            etiket.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self._tablo_ayarlari()
        self._sinyalleri_bagla()
        self.carileri_yukle()
        self.initCompleter()
        self.AramaCompleterleri()

        self.tableWidget_detay.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tableWidget_detay.customContextMenuRequested.connect(self._sag_tik_menu_goster)

        self.yeni_fatura_hazirla()
        self.faturalari_listele()

        self.portal_arguman_isle()

        self._argumandan_fis_ve_sekme_ac()

        self.tableWidget_detay.currentItemChanged.connect(self.satir_isaretle)
        self.tableWidget_faturalar.currentItemChanged.connect(self.satir_isaretle)

        self.lineEdit_cari.setFocus()

        self.statusBar().setStyleSheet("color: #ffffff;")
        self.statusBar().showMessage(
            "Fatura Giriş ekranı hazır. (İpucu: Miktar hücresine sağ tıklayarak En x Boy ile m² hesaplatabilirsiniz)"
        )

    def satir_isaretle(self, current, previous):
        for tablo in (self.tableWidget_detay, self.tableWidget_faturalar):
            if tablo is None:
                continue
            for i in range(tablo.rowCount()):
                tablo.setVerticalHeaderItem(
                    i, QtWidgets.QTableWidgetItem(str(i + 1))
                )

        if current is not None and current.tableWidget() is not None:
            aktif_tablo = current.tableWidget()
            aktif_satir = current.row()
            if 0 <= aktif_satir < aktif_tablo.rowCount():
                ok_butonu = QtWidgets.QTableWidgetItem("▶")
                ok_butonu.setTextAlignment(QtCore.Qt.AlignCenter)
                aktif_tablo.setVerticalHeaderItem(aktif_satir, ok_butonu)

    def _oner_listesi_getir(self, olustur: bool = False) -> QtWidgets.QListWidget | None:
        if self._kapatiliyor:
            return None
        liste = getattr(self, "oner_listesi", None)
        if _nesne_silinmis_mi(liste):
            self.oner_listesi = None
            if not olustur:
                return None
            liste = QtWidgets.QListWidget(self)
            ortak_stil = """
                QListWidget {
                    background-color: #2c3e50 !important;
                    color: #ffffff;
                    border: 1px solid #4a587f;
                    border-radius: 12px;
                    padding: 6px;
                    font-size: 13px;
                    outline: none;
                }
                QListWidget::item {
                    background-color: transparent;
                    color: #ffffff;
                    min-height: 48px;
                    padding: 4px 8px;
                    border-radius: 8px;
                    border-bottom: 1px solid #34495e;
                }
                QListWidget::item:hover {
                    background-color: #34495e;
                    color: #ffffff;
                }
                QListWidget::item:selected {
                    background-color: #34495e !important;
                    color: #ffffff;
                    font-weight: bold;
                }
            """
            liste.setWindowFlags(
                Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            )
            liste.setAttribute(Qt.WA_StyledBackground, True)
            liste.setAttribute(Qt.WA_ShowWithoutActivating, True)
            liste.setFocusPolicy(Qt.NoFocus)
            liste.setStyleSheet(ortak_stil)

            golge = QtWidgets.QGraphicsDropShadowEffect(liste)
            golge.setBlurRadius(20)
            golge.setColor(QtGui.QColor(0, 0, 0, 160))
            golge.setOffset(0, 6)
            liste.setGraphicsEffect(golge)

            liste.itemPressed.connect(self.oneri_secildi)
            liste.itemClicked.connect(self.oneri_secildi)
            liste.destroyed.connect(
                lambda *_, ref=liste: (
                    setattr(self, "oner_listesi", None)
                    if getattr(self, "oner_listesi", None) is ref
                    else None
                )
            )
            self.oner_listesi = liste
        return self.oner_listesi

    def closeEvent(self, event):
        self._kapatiliyor = True
        liste = getattr(self, "oner_listesi", None)
        if not _nesne_silinmis_mi(liste):
            try:
                liste.hide()
                liste.deleteLater()
            except RuntimeError:
                pass
        self.oner_listesi = None
        super().closeEvent(event)

    @staticmethod
    def _checkbox_tik_stil_uygula(checkbox: QtWidgets.QCheckBox | None):
        if checkbox is None:
            return

        checkbox.setStyleSheet("""
            QCheckBox {
                color: rgb(255, 255, 255);
                background: transparent;
                border: none;
                spacing: 6px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border: 1.5px solid rgb(255, 255, 255);
                border-radius: 3px;
                background-color: transparent;
            }
            QCheckBox::indicator:checked {
                background-color: rgb(46, 204, 113);
                border: 1.5px solid rgb(255, 255, 255);
            }
        """)

        orijinal_paint = checkbox.paintEvent

        def _ozel_paint(event, kutu=checkbox, onceki_paint=orijinal_paint):
            onceki_paint(event)
            if not kutu.isChecked():
                return

            painter = QtGui.QPainter(kutu)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)

            opt = QtWidgets.QStyleOptionButton()
            kutu.initStyleOption(opt)
            rect = kutu.style().subElementRect(
                QtWidgets.QStyle.SE_CheckBoxIndicator, opt, kutu
            )
            if not rect.isValid() or rect.width() <= 0:
                rect = QtCore.QRect(0, (kutu.height() - 16) // 2, 16, 16)

            kalem = QtGui.QPen(QtGui.QColor(255, 255, 255), 2.2)
            kalem.setCapStyle(Qt.RoundCap)
            kalem.setJoinStyle(Qt.RoundJoin)
            painter.setPen(kalem)

            x1 = rect.left() + rect.width() * 0.22
            y1 = rect.top() + rect.height() * 0.52
            x2 = rect.left() + rect.width() * 0.44
            y2 = rect.top() + rect.height() * 0.74
            x3 = rect.left() + rect.width() * 0.78
            y3 = rect.top() + rect.height() * 0.28

            painter.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(x2, y2))
            painter.drawLine(QtCore.QPointF(x2, y2), QtCore.QPointF(x3, y3))
            painter.end()

        checkbox.paintEvent = _ozel_paint

    def sekme_sec(self, hedef):
        """tabWidget üzerinde indeks (0, 1...) veya sekme adına göre sayfa seçer."""
        tab_widget = getattr(self, "tabWidget", None)
        if tab_widget is None or hedef is None:
            return

        metin = str(hedef).strip()
        if not metin:
            return

        if metin.isdigit():
            idx = int(metin)
            if 0 <= idx < tab_widget.count():
                tab_widget.setCurrentIndex(idx)
            return

        metin_cf = self._tr_kucuk(metin)
        for i in range(tab_widget.count()):
            if metin_cf in self._tr_kucuk(tab_widget.tabText(i)):
                tab_widget.setCurrentIndex(i)
                break

    def _argumandan_fis_ve_sekme_ac(self):
        """
        Komut satırından doğrudan (fis_no, hedef_sekme) ile açıldığında
        ilgili faturayı bulup seçilen sekmeye geçer.
        """
        if len(sys.argv) < 2:
            return

        if len(sys.argv) > 4:
            if len(sys.argv) > 6:
                self.sekme_sec(sys.argv[6])
            return

        gelen_fis = str(sys.argv[1] or "").strip()
        hedef_sekme = str(sys.argv[2] or "").strip() if len(sys.argv) > 2 else ""

        if gelen_fis:
            try:
                with self._db_baglan() as conn:
                    b_meta = self._fatura_baslik_meta(conn)
                    kayit = conn.execute(
                        f"SELECT {b_meta['id']} FROM FaturaBaslik WHERE TRIM({b_meta['no']}) = TRIM(?) COLLATE NOCASE LIMIT 1",
                        (gelen_fis,)
                    ).fetchone()
                if kayit:
                    self.fatura_detaylarini_getir_id_ile(
                        int(kayit[0]),
                        hedef_sekme=hedef_sekme if hedef_sekme else None,
                    )
                else:
                    self.lineEdit_faturaNo.setText(gelen_fis)
                    if hedef_sekme:
                        self.sekme_sec(hedef_sekme)
            except Exception:
                if hedef_sekme:
                    self.sekme_sec(hedef_sekme)
        elif hedef_sekme:
            self.sekme_sec(hedef_sekme)

    @staticmethod
    def _tablo_var_mi(conn: sqlite3.Connection, tablo_adi: str) -> bool:
        return tablo_adi in _mevcut_tablolar(conn)

    @staticmethod
    def _tablo_kolonlari(conn: sqlite3.Connection, tablo_adi: str) -> set[str]:
        return _tablo_kolonlari(conn, tablo_adi)

    @staticmethod
    def _tr_kucuk(metin: str) -> str:
        return (
            str(metin or "")
            .replace("İ", "i")
            .replace("I", "ı")
            .lower()
            .strip()
        )

    def _aktif_arama_kutusu(self):
        hedef = getattr(self, "_arama_hedef_edit", None)
        if hedef is not None and not _nesne_silinmis_mi(hedef):
            return hedef
        return getattr(self, "lineEdit_12", None) or getattr(self, "lineEdit_cari", None)

    def _kutudan_oneri_goster(self, kaynak_kutu, metin: str):
        self._arama_hedef_edit = kaynak_kutu
        self.onerileri_goster(metin)

    def initCompleter(self, hedef_line_edit=None):
        """Hem lineEdit_12 hem de lineEdit_cari için açılır öneri listesi kurar."""
        hedef_kutular = []
        if hedef_line_edit is not None:
            hedef_kutular.append(hedef_line_edit)
        else:
            for ad in ("lineEdit_12", "lineEdit_cari"):
                kutucuk = getattr(self, ad, None)
                if kutucuk is not None:
                    hedef_kutular.append(kutucuk)

        if not hedef_kutular:
            return

        self._oner_listesi_getir(olustur=True)

        for kutu in hedef_kutular:
            if kutu is getattr(self, "lineEdit_cari", None):
                kutu.setCompleter(None)
            kutu.textEdited.connect(
                lambda metin, w=kutu: self._kutudan_oneri_goster(w, metin)
            )
            kutu.installEventFilter(self)

        if self._arama_hedef_edit is None:
            self._arama_hedef_edit = hedef_kutular[0]

    def AramaCompleterleri(self):
        """Müşteri unvan, kod, adres ve kasa açıklamalarını öneri listesine hazırlar."""
        self.musteri_verileri = []
        self.musteri_kodlari = {}

        try:
            with self._db_baglan() as baglanti:
                tablolar = _mevcut_tablolar(baglanti)
                musteri_adres_dict = {}
                musteriler = []

                if "Musteriler" in tablolar:
                    musteri_kolonlari = _tablo_kolonlari(baglanti, "Musteriler")
                    aktif_adres_kolonlari = [
                        col for col in self.ADRES_KOLONLARI if col in musteri_kolonlari
                    ]
                    adres_sorgu_kolonlari = ["TRIM(Unvan) AS Unvan"] + [
                        f"COALESCE({col}, '') AS {col}" for col in aktif_adres_kolonlari
                    ]
                    musteri_adres_sorgu = (
                        f"SELECT {', '.join(adres_sorgu_kolonlari)} "
                        "FROM Musteriler WHERE Unvan IS NOT NULL AND TRIM(Unvan)<>''"
                    )
                    musteriler = baglanti.execute(musteri_adres_sorgu).fetchall()

                    for m in musteriler:
                        u_key = self._tr_kucuk(m["Unvan"])
                        parcalar = []
                        for col in aktif_adres_kolonlari:
                            val = str(m[col] or "").strip()
                            if val and val != "None":
                                parcalar.append(val)
                        musteri_adres_dict[u_key] = (
                            ", ".join(parcalar) if parcalar else "Adres girilmemiş"
                        )

                if "StokGirisOdemesi" in tablolar:
                    islemler = baglanti.execute(
                        "SELECT DISTINCT TicariUnvan, MKod FROM StokGirisOdemesi "
                        "WHERE TicariUnvan IS NOT NULL AND TRIM(TicariUnvan)<>'' "
                        "ORDER BY TicariUnvan COLLATE NOCASE"
                    ).fetchall()
                    for row in islemler:
                        unvan = str(row["TicariUnvan"] or "").strip()
                        if not unvan:
                            continue
                        key = self._tr_kucuk(unvan)
                        mkod = str(row["MKod"] or "").strip()
                        if key not in self.musteri_kodlari:
                            self.musteri_kodlari[key] = mkod
                            adres_str = musteri_adres_dict.get(key, "Adres girilmemiş")
                            self.musteri_verileri.append((unvan, adres_str))

                for m in musteriler:
                    u_orj = str(m["Unvan"] or "").strip()
                    if not u_orj:
                        continue
                    key = self._tr_kucuk(u_orj)
                    if key not in self.musteri_kodlari:
                        self.musteri_kodlari[key] = ""
                        self.musteri_verileri.append(
                            (u_orj, musteri_adres_dict.get(key, "Adres girilmemiş"))
                        )

                if "KasaHareketleri" in tablolar:
                    ks_cols = _tablo_kolonlari(baglanti, "KasaHareketleri")
                    if "Aciklama" in ks_cols:
                        kasa_aciklamalar = baglanti.execute(
                            "SELECT DISTINCT TRIM(Aciklama) AS Aciklama FROM KasaHareketleri "
                            "WHERE Aciklama IS NOT NULL AND TRIM(Aciklama)<>''"
                        ).fetchall()
                        for k_row in kasa_aciklamalar:
                            acik = self._tr_kucuk(k_row["Aciklama"])
                            for u_key, adres_str in musteri_adres_dict.items():
                                if u_key and u_key in acik:
                                    unvan_orj = next(
                                        (
                                            str(m["Unvan"] or "").strip()
                                            for m in musteriler
                                            if self._tr_kucuk(m["Unvan"]) == u_key
                                        ),
                                        "",
                                    )
                                    if unvan_orj and not any(
                                        self._tr_kucuk(u) == u_key
                                        for u, _ in self.musteri_verileri
                                    ):
                                        self.musteri_kodlari.setdefault(u_key, "")
                                        self.musteri_verileri.append((unvan_orj, adres_str))
        except sqlite3.Error as exc:
            self._mesaj_hata("Arama listesi yüklenemedi", exc)

    def _oner_listesi_konumlandir(self):
        oner_listesi = self._oner_listesi_getir(olustur=False)
        hedef = self._aktif_arama_kutusu()
        if oner_listesi is None or hedef is None or _nesne_silinmis_mi(hedef):
            return
        try:
            sol_ust = hedef.mapToGlobal(QtCore.QPoint(0, hedef.height() + 4))
            genislik = max(hedef.width(), 340)
            satir_sayisi = min(oner_listesi.count(), 8)
            yukseklik = max(satir_sayisi * 52 + 12, 60)
            oner_listesi.setGeometry(sol_ust.x(), sol_ust.y(), genislik, yukseklik)
        except RuntimeError:
            self.oner_listesi = None

    def onerileri_goster(self, metin: str):
        if self._kapatiliyor:
            return
        oner_listesi = self._oner_listesi_getir(olustur=True)
        hedef = self._aktif_arama_kutusu()
        if oner_listesi is None or hedef is None or _nesne_silinmis_mi(hedef):
            return

        aranan = self._tr_kucuk(metin)
        if not aranan:
            try:
                oner_listesi.hide()
            except RuntimeError:
                self.oner_listesi = None
            return

        listeli_firmalar = set()
        if hedef is not getattr(self, "lineEdit_cari", None) and hasattr(self, "tableWidget_faturalar"):
            for r in range(self.tableWidget_faturalar.rowCount()):
                hucre = self.tableWidget_faturalar.item(r, 1)
                if hucre and hucre.text().strip():
                    listeli_firmalar.add(self._tr_kucuk(hucre.text()))

        baslayanlar = []
        icerenler = []

        for unvan, adres in self.musteri_verileri:
            key = self._tr_kucuk(unvan)
            if listeli_firmalar and key not in listeli_firmalar:
                continue
            mkod = self.musteri_kodlari.get(key, "")
            a_norm = self._tr_kucuk(adres)
            k_norm = self._tr_kucuk(mkod)

            if key.startswith(aranan) or (k_norm and k_norm.startswith(aranan)):
                baslayanlar.append((unvan, mkod, adres))
            elif aranan in key or aranan in a_norm or (k_norm and aranan in k_norm):
                icerenler.append((unvan, mkod, adres))

        eslesenler = baslayanlar + icerenler
        try:
            oner_listesi.clear()

            if not eslesenler:
                oner_listesi.hide()
                return

            for unvan, mkod, adres in eslesenler[:50]:
                etiket = f"{unvan} ({mkod})\n{adres}" if mkod else f"{unvan}\n{adres}"
                item = QtWidgets.QListWidgetItem(etiket)
                item.setData(Qt.UserRole, (unvan, mkod))
                oner_listesi.addItem(item)

            oner_listesi.setCurrentRow(0)
            oner_listesi.scrollToTop()
            self._oner_listesi_konumlandir()
            if not _nesne_silinmis_mi(oner_listesi):
                oner_listesi.show()
                oner_listesi.raise_()
        except RuntimeError:
            self.oner_listesi = None

    def oneri_secildi(self, item: QtWidgets.QListWidgetItem):
        if item is None or self._kapatiliyor:
            return
        oner_listesi = self._oner_listesi_getir(olustur=False)

        veri = item.data(Qt.UserRole)
        if isinstance(veri, (tuple, list)) and len(veri) >= 1:
            unvan, mkod = str(veri[0]), str(veri[1] if len(veri) > 1 else "")
        else:
            unvan = item.text().splitlines()[0].strip()
            mkod = self.musteri_kodlari.get(self._tr_kucuk(unvan), "")

        hedef = self._aktif_arama_kutusu()
        if hedef is None:
            hedef = getattr(self, "lineEdit_12", None) or getattr(self, "lineEdit_cari", None)
        if hedef is None or _nesne_silinmis_mi(hedef):
            return

        self._oneri_secim_yapiliyor = True
        try:
            if hedef is getattr(self, "lineEdit_12", None):
                edit12 = self.lineEdit_12
                if oner_listesi is not None and not _nesne_silinmis_mi(oner_listesi):
                    oner_listesi.hide()

                edit12.blockSignals(True)
                edit12.setText(unvan)
                edit12.blockSignals(False)

                if hasattr(self, "fatura_ara"):
                    self.fatura_ara(unvan)

                if not _nesne_silinmis_mi(edit12):
                    edit12.blockSignals(True)
                    edit12.setText(unvan)
                    edit12.setCursorPosition(len(unvan))
                    edit12.blockSignals(False)
                return

            cari_kaydi = (
                self._cari_eslestirme.get(unvan.casefold())
                if hasattr(self, "_cari_eslestirme")
                else None
            )
            if cari_kaydi:
                self._cariyi_alanlara_yaz(cari_kaydi[0], mkod or cari_kaydi[1], cari_kaydi[2])
            else:
                hedef.blockSignals(True)
                hedef.setText(unvan)
                hedef.blockSignals(False)
                if mkod and hasattr(self, "lineEdit_CariKod") and not _nesne_silinmis_mi(self.lineEdit_CariKod):
                    self.lineEdit_CariKod.blockSignals(True)
                    self.lineEdit_CariKod.setText(mkod)
                    self.lineEdit_CariKod.blockSignals(False)

            if oner_listesi is not None and not _nesne_silinmis_mi(oner_listesi):
                oner_listesi.hide()
        except RuntimeError:
            self.oner_listesi = None
        finally:
            QtCore.QTimer.singleShot(50, lambda: setattr(self, "_oneri_secim_yapiliyor", False))

    @staticmethod
    def _cari_id_kolonu(conn: sqlite3.Connection) -> str:
        cols = _tablo_kolonlari(conn, "Musteriler")
        return "Id" if "Id" in cols else "CariID"

    @staticmethod
    def _stok_id_kolonu(conn: sqlite3.Connection) -> str:
        cols = _tablo_kolonlari(conn, "StokKarti")
        return "Id" if "Id" in cols else "StokID"

    @staticmethod
    def _stok_ad_kolonu(conn: sqlite3.Connection) -> str:
        cols = _tablo_kolonlari(conn, "StokKarti")
        return "StokAd" if "StokAd" in cols else "StokAdi"

    @staticmethod
    def _fatura_baslik_meta(conn: sqlite3.Connection) -> dict[str, str]:
        cols = _tablo_kolonlari(conn, "FaturaBaslik")
        return {
            "id": "Id" if "Id" in cols else "FaturaID",
            "no": "FaturaNo" if "FaturaNo" in cols else "FaturaFisNo",
            "tur": "FaturaTipi" if "FaturaTipi" in cols else "IslemTuru",
            "tarih": "Tarih" if "Tarih" in cols else "IslemTarihi",
            "vade": "VadeTarihi" if "VadeTarihi" in cols else "",
            "mkod": "MKod" if "MKod" in cols else "",
            "unvan": "TicariUnvan" if "TicariUnvan" in cols else "",
            "ara": "AraToplam" if "AraToplam" in cols else "",
            "kdv": "KdvToplam" if "KdvToplam" in cols else "",
            "genel": "GenelToplam" if "GenelToplam" in cols else "",
        }

    @staticmethod
    def _fatura_detay_meta(conn: sqlite3.Connection) -> dict[str, str]:
        cols = _tablo_kolonlari(conn, "FaturaDetay")
        return {
            "id": "Id" if "Id" in cols else "DetayID",
            "fatura_no": "FaturaNo" if "FaturaNo" in cols else "",
            "fatura_id": "FaturaID" if "FaturaID" in cols else "",
            "stok_kod": "StokKod" if "StokKod" in cols else "",
            "stok_ad": "StokAd" if "StokAd" in cols else "",
            "stok_id": "StokID" if "StokID" in cols else "",
            "miktar": "Miktar",
            "birim": "Birim" if "Birim" in cols else "",
            "fiyat": "BirimFiyat" if "BirimFiyat" in cols else "BirimFiyati",
            "kdv_oran": "KdvOrani" if "KdvOrani" in cols else "KDVOrani",
            "kdv_tutar": "KDVTutari" if "KDVTutari" in cols else "",
            "tutar": "Tutar" if "Tutar" in cols else "SatirToplami",
        }

    @staticmethod
    def _giris_penceresi_hazirla(
        parent,
        baslik: str,
        etiket: str,
        mod,
        varsayilan,
        min_val,
        max_val,
        ondalik: int | None = None,
    ) -> QInputDialog:
        dlg = QInputDialog(parent)
        dlg.setWindowTitle(baslik)
        dlg.setLabelText(etiket)
        dlg.setInputMode(mod)
        dlg.setOkButtonText("Tamam")
        dlg.setCancelButtonText("İptal")

        if mod == QInputDialog.DoubleInput:
            dlg.setDoubleDecimals(2 if ondalik is None else ondalik)
            dlg.setDoubleRange(float(min_val), float(max_val))
            dlg.setDoubleValue(float(varsayilan))
        elif mod == QInputDialog.IntInput:
            dlg.setIntRange(int(min_val), int(max_val))
            dlg.setIntValue(int(varsayilan))

        dlg.setStyleSheet("""
            QInputDialog {
                background-color: #4a587f;
                border: 2px solid #ffffff;
                border-radius: 10px;
            }
            QLabel {
                color: #ffffff;
                font-size: 14px;
                font-weight: bold;
            }
            QDoubleSpinBox, QSpinBox, QLineEdit {
                background-color: #2c3e50;
                color: #ffffff;
                border: 1.5px solid #ffffff;
                border-radius: 6px;
            }
            QDoubleSpinBox QLineEdit, QSpinBox QLineEdit {
                background-color: #2c3e50;
                color: #ffffff;
                border: none;
            }
        """)

        for ic_edit in dlg.findChildren(QtWidgets.QLineEdit):
            ic_edit.setStyleSheet("color: #ffffff; background: transparent; border: none;")

        tamam_stil = """
            QPushButton {
                background-color: #2ecc71;
                color: #102a1c;
                font-size: 14px;
                font-weight: bold;
                border: none;
                border-radius: 8px;
                padding: 8px 20px;
                min-width: 90px;
            }
            QPushButton:hover {
                background-color: #ffffff;
                color: #1c0f45;
            }
            QPushButton:pressed {
                background-color: #27ae60;
                color: #ffffff;
            }
        """

        iptal_stil = """
            QPushButton {
                background-color: transparent;
                color: #ffffff;
                font-size: 14px;
                font-weight: bold;
                border: 1.5px solid rgba(255, 255, 255, 0.55);
                border-radius: 8px;
                padding: 8px 20px;
                min-width: 90px;
            }
            QPushButton:hover {
                background-color: #e74c3c;
                color: #ffffff;
                border: 1.5px solid #e74c3c;
            }
            QPushButton:pressed {
                background-color: #c0392b;
                border: 1.5px solid #c0392b;
            }
        """

        button_box = dlg.findChild(QtWidgets.QDialogButtonBox)
        if button_box is not None:
            for btn in button_box.buttons():
                role = button_box.buttonRole(btn)
                if role == QtWidgets.QDialogButtonBox.AcceptRole:
                    btn.setStyleSheet(tamam_stil)
                elif role == QtWidgets.QDialogButtonBox.RejectRole:
                    btn.setStyleSheet(iptal_stil)

        return dlg

    def _sag_tik_menu_goster(self, pozisyon):
        satir = self.tableWidget_detay.currentRow()
        if satir < 0:
            return
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #4a587f;
                color: #ffffff;
                border: 1.5px solid #ffffff;
                border-radius: 8px;
                padding: 6px;
                font-size: 14px;
            }
            QMenu::item {
                padding: 7px 14px;
                border-radius: 6px;
            }
            QMenu::item:selected {
                background-color: #ffffff;
                color: #1c0f45;
                font-weight: bold;
            }
        """)
        ebat_islem = menu.addAction("📐 En x Boy ile m² Hesapla (Ölçü Gir)")
        secilen = menu.exec_(self.tableWidget_detay.viewport().mapToGlobal(pozisyon))
        if secilen == ebat_islem:
            self._ebatla_miktar_hesapla(satir)

    def _ebatla_miktar_hesapla(self, satir):
        dlg1 = self._giris_penceresi_hazirla(
            self, "En Ölçüsü", "En (metre cinsinden, örn: 0.60):",
            QInputDialog.DoubleInput, 0.60, 0.01, 100.0, 2
        )
        if dlg1.exec_() != QtWidgets.QDialog.Accepted:
            return
        en_val = dlg1.doubleValue()

        dlg2 = self._giris_penceresi_hazirla(
            self, "Boy Ölçüsü", "Boy (metre cinsinden, örn: 2.40):",
            QInputDialog.DoubleInput, 2.40, 0.01, 100.0, 2
        )
        if dlg2.exec_() != QtWidgets.QDialog.Accepted:
            return
        boy_val = dlg2.doubleValue()

        dlg3 = self._giris_penceresi_hazirla(
            self, "Adet / Miktar", "Adet / Levha Sayısı:",
            QInputDialog.IntInput, 1, 1, 10000
        )
        if dlg3.exec_() != QtWidgets.QDialog.Accepted:
            return
        adet_val = dlg3.intValue()

        toplam_m2 = Decimal(str(en_val)) * Decimal(str(boy_val)) * Decimal(str(adet_val))
        toplam_m2 = toplam_m2.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        self._hucre_yaz(satir, 2, tl_format(toplam_m2))
        self._hucre_yaz(satir, 3, "m2", Qt.AlignCenter)
        self.statusBar().showMessage(
            f"Ölçü hesaplandı: {en_val} x {boy_val} x {adet_val} Adet = {toplam_m2} m²",
            6000
        )

    def portal_arguman_isle(self):
        """Cari Raporlar ekranından gelen argümanları işler ve ekranı güncelleme modunda açar."""
        if len(sys.argv) <= 4:
            return

        gelen_kod = sys.argv[1]
        gelen_firma = sys.argv[2]
        gelen_fis = sys.argv[3]
        gelen_tarih = sys.argv[4]
        tiklanan_sutun = int(sys.argv[5]) if len(sys.argv) > 5 and sys.argv[5].isdigit() else 0

        if not gelen_fis or not (gelen_kod or gelen_firma):
            return

        try:
            with self._db_baglan() as conn:
                b_meta = self._fatura_baslik_meta(conn)
                fatura_kayit = conn.execute(
                    f"""SELECT {b_meta['id']}
                        FROM FaturaBaslik
                        WHERE TRIM({b_meta['no']}) = TRIM(?)
                          AND (TRIM(COALESCE({b_meta['mkod']}, '')) = TRIM(?)
                               OR TRIM(COALESCE({b_meta['unvan']}, '')) = TRIM(?))""",
                    (gelen_fis, gelen_kod, gelen_firma)
                ).fetchone()

            if fatura_kayit:
                fatura_id = int(fatura_kayit[0])
                self.fatura_detaylarini_getir_id_ile(fatura_id)

                self.btn_faturaKaydet.setEnabled(False)
                self.Guncel.setEnabled(True)
                self.statusBar().showMessage(
                    "Fatura düzenleme modunda açıldı. Değişiklikleri 'Düzenle' butonu ile kaydedebilirsiniz.", 8000
                )

                tablo = self.tableWidget_detay
                if tablo.rowCount() > 0:
                    if tiklanan_sutun == 1:
                        self.lineEdit_faturaNo.setFocus()
                        self.lineEdit_faturaNo.selectAll()
                        return
                    elif tiklanan_sutun == 2:
                        self.date_islemTarihi.setFocus()
                        return
                    hedef_sutun = 4 if tiklanan_sutun == 4 else (2 if tiklanan_sutun == 5 else 1)
                    tablo.setCurrentCell(0, hedef_sutun)
                    tablo.setFocus()
            else:
                if gelen_firma:
                    self.lineEdit_cari.setText(gelen_firma)
                if gelen_kod:
                    self.lineEdit_CariKod.setText(gelen_kod)
                if gelen_fis:
                    self.lineEdit_faturaNo.setText(gelen_fis)
                if gelen_tarih:
                    parsed_date = QDate.fromString(gelen_tarih, "yyyy-MM-dd")
                    if not parsed_date.isValid():
                        parsed_date = QDate.fromString(gelen_tarih, "dd.MM.yyyy")
                    if parsed_date.isValid():
                        self.date_islemTarihi.setDate(parsed_date)
                self.lineEdit_faturaNo.setFocus()
        except Exception:
            pass

    def fatura_detaylarini_getir_id_ile(self, fatura_id, hedef_sekme=None):
        """Verilen fatura ID'sine ait başlık ve detay kalemlerini ekrana doldurur."""
        try:
            with self._db_baglan() as conn:
                c_id_col = self._cari_id_kolonu(conn)
                s_ad_col = self._stok_ad_kolonu(conn)
                b_meta = self._fatura_baslik_meta(conn)
                d_meta = self._fatura_detay_meta(conn)

                vade_expr = f"COALESCE({b_meta['vade']}, {b_meta['tarih']})" if b_meta["vade"] else b_meta["tarih"]
                mkod_join = f"TRIM(m.CariKod) = TRIM(fb.{b_meta['mkod']})" if b_meta["mkod"] else "1=0"
                baslik = conn.execute(
                    f"""SELECT m.{c_id_col} AS CariID,
                               COALESCE(m.CariKod, {b_meta['mkod']}, '') AS CariKod,
                               COALESCE(m.Unvan, {b_meta['unvan']}, '') AS Unvan,
                               {b_meta['no']} AS FaturaNo,
                               {b_meta['tarih']} AS Tarih,
                               {vade_expr} AS VadeTarihi,
                               {b_meta['tur']} AS FaturaTipi
                        FROM FaturaBaslik fb
                        LEFT JOIN Musteriler m ON {mkod_join}
                        WHERE fb.{b_meta['id']} = ?""",
                    (fatura_id,)
                ).fetchone()

                if not baslik:
                    return

                fatura_no_val = str(baslik["FaturaNo"] or "")
                birim_expr = f"COALESCE(d.{d_meta['birim']}, 'Adet')" if d_meta["birim"] else "'Adet'"
                kdv_tutar_expr = f"d.{d_meta['kdv_tutar']}" if d_meta["kdv_tutar"] else "NULL"

                if d_meta["fatura_no"]:
                    detay_where = f"WHERE TRIM(d.{d_meta['fatura_no']}) = TRIM(?)"
                    detay_params = (fatura_no_val,)
                else:
                    detay_where = f"WHERE d.{d_meta['fatura_id']} = ?"
                    detay_params = (fatura_id,)

                detaylar = conn.execute(
                    f"""SELECT COALESCE(d.{d_meta['stok_kod']}, sk.StokKod, '') AS StokKod,
                               COALESCE(d.{d_meta['stok_ad']}, sk.{s_ad_col}, '') AS StokAd,
                               d.{d_meta['miktar']} AS Miktar,
                               {birim_expr} AS Birim,
                               d.{d_meta['fiyat']} AS BirimFiyat,
                               d.{d_meta['kdv_oran']} AS KdvOrani,
                               {kdv_tutar_expr} AS KDVTutari,
                               d.{d_meta['tutar']} AS Tutar
                        FROM FaturaDetay d
                        LEFT JOIN StokKarti sk ON TRIM(sk.StokKod) = TRIM(d.{d_meta['stok_kod']})
                        {detay_where}
                        ORDER BY d.{d_meta['id']}""",
                    detay_params,
                ).fetchall()

            cari_id = baslik["CariID"]
            cari_kod = str(baslik["CariKod"] or "")
            unvan = str(baslik["Unvan"] or "")
            islem = str(baslik["Tarih"] or "")
            vade = str(baslik["VadeTarihi"] or "")
            islem_turu = str(baslik["FaturaTipi"] or "")

            if cari_id is not None:
                self._cariyi_alanlara_yaz(cari_id, cari_kod, unvan)
            else:
                self.secili_cari_id = None
                self.lineEdit_CariKod.blockSignals(True)
                self.lineEdit_cari.blockSignals(True)
                self.lineEdit_CariKod.setText(cari_kod)
                self.lineEdit_cari.setText(unvan)
                self.lineEdit_CariKod.blockSignals(False)
                self.lineEdit_cari.blockSignals(False)

            self.lineEdit_faturaNo.setText(fatura_no_val)
            self.date_islemTarihi.setDate(
                QDate.fromString(islem[:10], "yyyy-MM-dd") if islem else QDate.currentDate()
            )
            self.date_vadeTarihi.setDate(
                QDate.fromString(vade[:10], "yyyy-MM-dd") if vade else QDate.currentDate()
            )

            if hasattr(self, "checkBox_faturasizSatis"):
                self.checkBox_faturasizSatis.setChecked(
                    "faturasız" in islem_turu.casefold() or "faturasiz" in islem_turu.casefold()
                )

            tablo = self.tableWidget_detay
            tablo.blockSignals(True)
            tablo.setRowCount(0)
            for satir_no, detay in enumerate(detaylar):
                tablo.insertRow(satir_no)
                miktar_d = sayiya_cevir(detay["Miktar"])
                fiyat_d = sayiya_cevir(detay["BirimFiyat"])
                kdv_oran_d = sayiya_cevir(detay["KdvOrani"])
                tutar_d = sayiya_cevir(detay["Tutar"])
                if detay["KDVTutari"] is not None:
                    kdv_tutar_d = sayiya_cevir(detay["KDVTutari"])
                else:
                    ara_d = miktar_d * fiyat_d
                    kdv_tutar_d = para_yuvarla(ara_d * kdv_oran_d / Decimal("100"))
                    if tutar_d == Decimal("0") and ara_d > Decimal("0"):
                        tutar_d = para_yuvarla(ara_d + kdv_tutar_d)

                satir_degerleri = [
                    "" if detay["StokKod"] is None else str(detay["StokKod"]),
                    "" if detay["StokAd"] is None else str(detay["StokAd"]),
                    tl_format(miktar_d),
                    "Adet" if not detay["Birim"] else str(detay["Birim"]),
                    tl_format(fiyat_d),
                    str(kdv_oran_d).replace(".", ","),
                    tl_format(kdv_tutar_d),
                    tl_format(tutar_d),
                ]
                for sutun, metin in enumerate(satir_degerleri):
                    item = QTableWidgetItem(metin)
                    if sutun == 3:
                        item.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
                    if sutun in (0, 6, 7):
                        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    tablo.setItem(satir_no, sutun, item)
            tablo.blockSignals(False)

            self.duzenlenen_fatura_id = fatura_id
            self.duzenlenen_fatura_no = fatura_no_val

            self.btn_faturaKaydet.setEnabled(False)
            self.Guncel.setEnabled(True)

            self.genel_toplam_hesapla()
            if hedef_sekme is not None and str(hedef_sekme).strip() != "":
                self.sekme_sec(hedef_sekme)
            else:
                self.tabWidget.setCurrentIndex(0)
            self.statusBar().showMessage(f"{fatura_no_val or fatura_id} numaralı kayıt yüklendi.")
        except Exception as hata:
            self.tableWidget_detay.blockSignals(False)
            self._mesaj_hata("Kayıt detay yükleme hatası", hata)

    def _arayuz_kontrol(self):
        gerekli = (
            "btn_satirEkle", "btn_satirSil", "btn_faturaKaydet",
            "tableWidget_detay", "tableWidget_faturalar",
            "lineEdit_faturaNo", "lineEdit_cari", "lineEdit_CariKod",
            "date_islemTarihi", "date_vadeTarihi", "label_16", "label_21", "label_22", "label_23", "tabWidget",
            "KayitSilme", "Liste", "Excel", "Yazdir", "Yeni_Satis",
            "Guncel", "lineEdit_12", "checkBox_faturasizSatis",
        )
        eksikler = [ad for ad in gerekli if not hasattr(self, ad)]
        if eksikler:
            raise AttributeError(
                "UI dosyasında eksik bileşenler: " + ", ".join(eksikler)
            )

        if self.tableWidget_detay.columnCount() != 8:
            raise RuntimeError(
                "Fatura detay tablosu 8 sütun olmalıdır. "
                f"Mevcut sütun sayısı: {self.tableWidget_detay.columnCount()}"
            )
        if self.tableWidget_faturalar.columnCount() != 6:
            raise RuntimeError(
                "Fatura arşiv tablosu 6 sütun olmalıdır. "
                f"Mevcut sütun sayısı: {self.tableWidget_faturalar.columnCount()}"
            )

    def _db_baglan(self):
        return db_connect()

    def _mesaj_goster(self, baslik, mesaj, ikon="bilgi", onay=False, tamam_metni="Tamam"):
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(str(baslik))
        box.setText(f"<span style='color: white; font-weight: bold;'>{html_escape(str(mesaj))}</span>")

        ikonlar = {
            "bilgi": QtWidgets.QMessageBox.Information,
            "uyari": QtWidgets.QMessageBox.Warning,
            "hata": QtWidgets.QMessageBox.Critical,
            "soru": QtWidgets.QMessageBox.Question,
        }
        box.setIcon(ikonlar.get(str(ikon).lower(), QtWidgets.QMessageBox.Information))

        box.setStyleSheet("""
            QMessageBox {
                background-color: #4a587f;
                border: 2px solid #ffffff;
            }
            QLabel {
                color: white;
                font-size: 14px;
                padding: 10px;
            }
            QPushButton {
                color: white;
                font-size: 16px;
                background-color: #696969;
                border-radius: 10px;
                padding: 8px 20px;
                min-width: 100px;
            }
            QPushButton:hover {
                background-color: #ffffff;
                color: #1c0f45;
            }
            QPushButton:pressed {
                background-color: #dcdcdc;
                color: #1c0f45;
            }
        """)

        if onay:
            box.setStandardButtons(QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            evet_btn = box.button(QtWidgets.QMessageBox.Yes)
            hayir_btn = box.button(QtWidgets.QMessageBox.No)
            if evet_btn is not None:
                evet_btn.setText("Evet")
            if hayir_btn is not None:
                hayir_btn.setText("Hayır")
            box.setDefaultButton(QtWidgets.QMessageBox.No)
            return box.exec_() == QtWidgets.QMessageBox.Yes

        box.setStandardButtons(QtWidgets.QMessageBox.Ok)
        tamam_btn = box.button(QtWidgets.QMessageBox.Ok)
        if tamam_btn is not None:
            tamam_btn.setText(tamam_metni)
        box.exec_()
        return None

    def _mesaj_hata(self, baslik, hata):
        self._mesaj_goster(baslik, hata, ikon="hata", onay=False, tamam_metni="Tamam")

    def _metin_al(self, satir, sutun):
        hucre = self.tableWidget_detay.item(satir, sutun)
        return hucre.text().strip() if hucre else ""

    def _hucre_yaz(self, satir, sutun, metin, hizalama=Qt.AlignRight):
        tablo = self.tableWidget_detay
        hucre = tablo.item(satir, sutun)
        if hucre is None:
            hucre = QTableWidgetItem()
            tablo.setItem(satir, sutun, hucre)
        hucre.setText(str(metin))
        hucre.setTextAlignment(hizalama | Qt.AlignVCenter)
        hucre.setFlags(hucre.flags() & ~Qt.ItemIsEditable)

    def _sinyalleri_bagla(self):
        self.btn_satirEkle.clicked.connect(self.satir_ekle)
        self.btn_satirSil.clicked.connect(self.satir_sil)
        self.btn_faturaKaydet.clicked.connect(self.fatura_kaydet)
        self.Guncel.clicked.connect(self.fatura_guncelle)
        self.KayitSilme.clicked.connect(self.fatura_sil)
        self.Liste.clicked.connect(self.faturalari_listele)
        self.Yeni_Satis.clicked.connect(self.yeni_fatura_hazirla)
        self.Excel.clicked.connect(self.excele_aktar)
        self.Yazdir.clicked.connect(self.yazdir)

        self.tableWidget_detay.itemChanged.connect(self.satir_hesapla)

        self.tableWidget_detay.installEventFilter(self)
        self.tableWidget_detay.viewport().installEventFilter(self)

        self.date_islemTarihi.installEventFilter(self)
        if self.date_islemTarihi.lineEdit():
            self.date_islemTarihi.lineEdit().installEventFilter(self)

        self.date_vadeTarihi.installEventFilter(self)
        if self.date_vadeTarihi.lineEdit():
            self.date_vadeTarihi.lineEdit().installEventFilter(self)

        self.tableWidget_faturalar.cellDoubleClicked.connect(
            self.fatura_detaylarini_getir
        )
        self.lineEdit_CariKod.textChanged.connect(self.cari_kodu_ara)
        self.lineEdit_cari.textChanged.connect(self.cari_unvan_ara)
        self.lineEdit_12.textChanged.connect(self.fatura_ara)
        self.lineEdit_12.editingFinished.connect(self.fatura_ara_ve_ac)

    def _tablo_ayarlari(self):
        detay = self.tableWidget_detay
        detay.setAlternatingRowColors(True)
        detay.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectItems)
        detay.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        detay.setEditTriggers(
            QtWidgets.QAbstractItemView.DoubleClicked
            | QtWidgets.QAbstractItemView.EditKeyPressed
            | QtWidgets.QAbstractItemView.AnyKeyPressed
        )

        for sutun in (0, 3):
            detay.setItemDelegateForColumn(
                sutun, AlignDelegate(Qt.AlignCenter, detay)
            )
        for sutun in (2, 4, 5, 6, 7):
            detay.setItemDelegateForColumn(
                sutun, AlignDelegate(Qt.AlignRight, detay)
            )

        self.miktar_delegate = NumericFormatDelegate(detay)
        self.birim_fiyat_delegate = NumericFormatDelegate(detay)
        self.kdv_delegate = NumericFormatDelegate(detay)

        detay.setItemDelegateForColumn(2, self.miktar_delegate)
        detay.setItemDelegateForColumn(4, self.birim_fiyat_delegate)
        detay.setItemDelegateForColumn(5, self.kdv_delegate)

        detay.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.Interactive
        )
        for sutun, genislik in {
            0: 130, 1: 630, 2: 200, 3: 90,
            4: 220, 5: 80, 6: 183, 7: 300,
        }.items():
            detay.setColumnWidth(sutun, genislik)

        detay.verticalHeader().setVisible(True)
        detay.verticalHeader().setDefaultSectionSize(28)
        detay.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
        detay.verticalHeader().setFixedWidth(20)

        arsiv = self.tableWidget_faturalar
        arsiv.setHorizontalHeaderLabels([
            "Fatura ID", "Cari Unvanı", "Fatura No",
            "İşlem Tarihi", "Vade Tarihi", "İşlem Türü"
        ])
        for sutun in (0, 2, 3, 4):
            arsiv.setItemDelegateForColumn(
                sutun, AlignDelegate(Qt.AlignCenter, arsiv)
            )
        arsiv.setAlternatingRowColors(True)
        arsiv.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        arsiv.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        arsiv.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        arsiv.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.Interactive
        )
        for sutun, genislik in {
            0: 130, 1: 630, 2: 300, 3: 235, 4: 235, 5: 300,
        }.items():
            arsiv.setColumnWidth(sutun, genislik)

        arsiv.verticalHeader().setVisible(True)
        arsiv.verticalHeader().setDefaultSectionSize(28)
        arsiv.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
        arsiv.verticalHeader().setFixedWidth(22)

        header_style = (
            "::section {"
            "background-color: rgb(105, 105, 105);"
            "color: white;"
            "font-weight: bold;"
            "padding: 2px;"
            "border-right: 2px solid #000000;"
            "border-bottom: 2px solid #000000;"
            "}"
        )
        dikey_style = """
            QHeaderView {
                background-color: rgb(105, 105, 105);
            }
            QHeaderView::section:vertical {
                background-color: rgb(105, 105, 105);
                color: white;
                font-weight: 600;
                font-size: 11px;
                padding: 0px 2px;
                border-left: 2px solid #000000;
                border-right: 2px solid #000000;
                border-bottom: 2px solid #000000;
            }
        """

        detay.horizontalHeader().setStyleSheet(header_style)
        detay.verticalHeader().setStyleSheet(dikey_style)
        arsiv.horizontalHeader().setStyleSheet(header_style)
        arsiv.verticalHeader().setStyleSheet(dikey_style)

        stoklar, birim_listesi = self._stok_ve_birimleri_yukle()

        self.stok_adi_delegate = StokAdiSecimDelegate(
            stoklar, self.tableWidget_detay
        )
        self.stok_adi_delegate.stok_bulunamadi.connect(
            self.stok_karti_ekranina_yonlendir
        )
        detay.setItemDelegateForColumn(1, self.stok_adi_delegate)

        self.birim_delegate = BirimSecimDelegate(birim_listesi, self.tableWidget_detay)
        detay.setItemDelegateForColumn(3, self.birim_delegate)

    def _stok_ve_birimleri_yukle(self):
        with self._db_baglan() as conn:
            tablolar = _mevcut_tablolar(conn)
            stoklar = []
            if "StokKarti" in tablolar:
                s_ad_col = self._stok_ad_kolonu(conn)
                stoklar = [
                    (row[0], row[1])
                    for row in conn.execute(
                        f"SELECT StokKod, {s_ad_col} FROM StokKarti "
                        f"WHERE {s_ad_col} IS NOT NULL AND TRIM({s_ad_col}) <> '' "
                        f"ORDER BY {s_ad_col} COLLATE NOCASE"
                    ).fetchall()
                ]

            kayitli_birimler = []
            if "FaturaDetay" in tablolar:
                d_meta = self._fatura_detay_meta(conn)
                if d_meta["birim"]:
                    kayitli_birimler = [
                        r[0]
                        for r in conn.execute(
                            f"SELECT DISTINCT {d_meta['birim']} FROM FaturaDetay "
                            f"WHERE {d_meta['birim']} IS NOT NULL AND TRIM(CAST({d_meta['birim']} AS TEXT)) <> ''"
                        ).fetchall()
                    ]
            if "StokKarti" in tablolar and "Birim" in _tablo_kolonlari(conn, "StokKarti"):
                kayitli_birimler.extend(
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT Birim FROM StokKarti WHERE Birim IS NOT NULL AND TRIM(Birim) <> ''"
                    ).fetchall()
                )

        for b in ["Adet", "m2", "mtül", "Kg", "Lt", "Paket"]:
            if b not in kayitli_birimler:
                kayitli_birimler.append(b)
        return stoklar, sorted(set(str(b) for b in kayitli_birimler if b))

    def carileri_yukle(self):
        with self._db_baglan() as conn:
            c_id_col = self._cari_id_kolonu(conn)
            cariler = [
                tuple(row)
                for row in conn.execute(
                    f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler ORDER BY Unvan COLLATE NOCASE"
                ).fetchall()
            ]

        self._cari_eslestirme.clear()
        self._cari_liste = cariler

        for cari_id, kod, unvan in cariler:
            self._cari_eslestirme[str(kod).casefold()] = (cari_id, kod, unvan)
            self._cari_eslestirme[str(unvan).casefold()] = (cari_id, kod, unvan)

        kod_listesi = [f"{kod} - {unvan}" for _, kod, unvan in cariler]
        unvan_listesi = [str(unvan) for _, _, unvan in cariler]

        kod_model = QtCore.QStringListModel(kod_listesi, self)
        unvan_model = QtCore.QStringListModel(unvan_listesi, self)

        self._cari_kod_completer = QtWidgets.QCompleter(kod_model, self)
        self._cari_kod_completer.setCaseSensitivity(Qt.CaseInsensitive)
        self._cari_kod_completer.setFilterMode(Qt.MatchContains)
        self.lineEdit_CariKod.setCompleter(self._cari_kod_completer)

        self._cari_unvan_completer = QtWidgets.QCompleter(unvan_model, self)
        self._cari_unvan_completer.setCaseSensitivity(Qt.CaseInsensitive)
        self._cari_unvan_completer.setFilterMode(Qt.MatchContains)

        self._cari_kod_completer.activated.connect(self._cari_kod_onerisi_sec)
        self._cari_unvan_completer.activated.connect(self._cari_unvan_onerisi_sec)

    def _cari_unvan_onerisi_sec(self, metin):
        unvan = str(metin).strip()
        with self._db_baglan() as conn:
            c_id_col = self._cari_id_kolonu(conn)
            kayit = conn.execute(
                f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler "
                "WHERE Unvan = ? COLLATE NOCASE", (unvan,)
            ).fetchone()
        if kayit:
            self._cariyi_alanlara_yaz(kayit[0], kayit[1], kayit[2])

    def _cari_kod_onerisi_sec(self, metin):
        kod = str(metin).split(" - ")[0].strip()
        with self._db_baglan() as conn:
            c_id_col = self._cari_id_kolonu(conn)
            kayit = conn.execute(
                f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler "
                "WHERE CariKod = ? COLLATE NOCASE", (kod,)
            ).fetchone()
        if kayit:
            self._cariyi_alanlara_yaz(*kayit)

    def _cariyi_alanlara_yaz(self, cari_id, cari_kod, unvan):
        self.secili_cari_id = int(cari_id)
        self.lineEdit_CariKod.blockSignals(True)
        self.lineEdit_cari.blockSignals(True)
        self.lineEdit_CariKod.setText(str(cari_kod))
        self.lineEdit_cari.setText(str(unvan))
        self.lineEdit_CariKod.blockSignals(False)
        self.lineEdit_cari.blockSignals(False)

    def cari_kodu_ara(self, metin):
        metin = metin.strip()
        self.secili_cari_id = None
        if not metin:
            return
        with self._db_baglan() as conn:
            c_id_col = self._cari_id_kolonu(conn)
            kayit = conn.execute(
                f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler "
                "WHERE CariKod = ? COLLATE NOCASE", (metin,)
            ).fetchone()
        if kayit:
            self._cariyi_alanlara_yaz(*kayit)
        elif self.lineEdit_cari.text():
            self.lineEdit_cari.blockSignals(True)
            self.lineEdit_cari.clear()
            self.lineEdit_cari.blockSignals(False)

    def cari_unvan_ara(self, metin):
        metin = metin.strip()
        self.secili_cari_id = None
        if not metin:
            return
        with self._db_baglan() as conn:
            c_id_col = self._cari_id_kolonu(conn)
            kayit = conn.execute(
                f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler "
                "WHERE Unvan = ? COLLATE NOCASE", (metin,)
            ).fetchone()
        if kayit:
            self._cariyi_alanlara_yaz(*kayit)
        elif self.lineEdit_CariKod.text():
            self.lineEdit_CariKod.blockSignals(True)
            self.lineEdit_CariKod.clear()
            self.lineEdit_CariKod.blockSignals(False)

    def stok_karti_ekranina_yonlendir(self, stok_adi, satir):
        stok_adi = str(stok_adi).strip()
        if not stok_adi:
            return

        with self._db_baglan() as conn:
            s_ad_col = self._stok_ad_kolonu(conn)
            kayit = conn.execute(
                f"SELECT StokKod, {s_ad_col} FROM StokKarti "
                f"WHERE {s_ad_col} = ? COLLATE NOCASE", (stok_adi,)
            ).fetchone()
        if kayit:
            self._hucre_yaz(satir, 0, kayit[0], Qt.AlignCenter)
            self._hucre_yaz(satir, 1, kayit[1], Qt.AlignLeft)
            return

        self._bekleyen_stok_adi = stok_adi
        self._bekleyen_stok_satiri = satir
        ana_ekran = self.parent()
        if ana_ekran is None or not hasattr(ana_ekran, "StokKartiEkle"):
            self._mesaj_goster(
                "Stok kartı bulunamadı",
                f"'{stok_adi}' kayıtlı değil. Stok kartına yönlendirme için "
                "fatura ekranını AnaEkran üzerinden açmalısınız.",
                ikon="bilgi",
            )
            return

        self._mesaj_goster(
            "Yeni stok kartı",
            f"'{stok_adi}' kayıtlı değil. Stok kartı ekranı açılıyor. "
            "Stok kartını kaydedip fatura ekranına geri dönün.",
            ikon="bilgi",
        )
        try:
            ana_ekran.StokKartiEkle()
        except Exception as hata:
            self._mesaj_hata("Stok kartı ekranı açılamadı", hata)

    def ana_ekrandan_donuldu(self):
        if self._kapatiliyor:
            return
        try:
            self.AramaCompleterleri()
            cari_unvan = self.lineEdit_cari.text().strip()
            with self._db_baglan() as conn:
                c_id_col = self._cari_id_kolonu(conn)
                cariler = [
                    tuple(row)
                    for row in conn.execute(
                        f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler ORDER BY Unvan COLLATE NOCASE"
                    ).fetchall()
                ]

            self._cari_liste = cariler
            self._cari_eslestirme.clear()
            for cari_id, kod, unvan in cariler:
                self._cari_eslestirme[str(kod).casefold()] = (cari_id, kod, unvan)
                self._cari_eslestirme[str(unvan).casefold()] = (cari_id, kod, unvan)
            self._cari_kod_completer.model().setStringList(
                [f"{kod} - {unvan}" for _, kod, unvan in cariler]
            )
            self._cari_unvan_completer.model().setStringList(
                [str(unvan) for _, _, unvan in cariler]
            )

            if cari_unvan:
                with self._db_baglan() as conn:
                    c_id_col = self._cari_id_kolonu(conn)
                    cari = conn.execute(
                        f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler "
                        "WHERE Unvan = ? COLLATE NOCASE", (cari_unvan,)
                    ).fetchone()
                if cari:
                    self._cariyi_alanlara_yaz(*cari)

            stoklar, birim_listesi = self._stok_ve_birimleri_yukle()
            self.stok_adi_delegate.stoklar = {
                str(ad).casefold(): (str(kod), str(ad))
                for kod, ad in stoklar
            }
            self.birim_delegate.birimler = birim_listesi

            if self._bekleyen_stok_adi:
                stok = self.stok_adi_delegate.stoklar.get(
                    self._bekleyen_stok_adi.casefold()
                )
                satir = self._bekleyen_stok_satiri
                if stok and satir is not None and satir < self.tableWidget_detay.rowCount():
                    kod, resmi_ad = stok
                    self._hucre_yaz(satir, 0, kod, Qt.AlignCenter)
                    hucre = self.tableWidget_detay.item(satir, 1)
                    if hucre is None:
                        hucre = QTableWidgetItem()
                        self.tableWidget_detay.setItem(satir, 1, hucre)
                    hucre.setText(resmi_ad)
                self._bekleyen_stok_adi = None
                self._bekleyen_stok_satiri = None
        except sqlite3.Error as hata:
            self._mesaj_hata("Kart bilgileri yenilenemedi", hata)

    def _cariyi_islem_icin_hazirla(self, conn_or_cursor):
        conn, cur = _baglanti_ve_imlec(conn_or_cursor)
        c_id_col = self._cari_id_kolonu(conn)
        kod = self.lineEdit_CariKod.text().strip()
        unvan = self.lineEdit_cari.text().strip()
        if not kod and not unvan:
            raise ValueError("Lütfen cari kodu veya ticari unvan girin.")

        kayit = None
        if kod:
            kayit = cur.execute(
                f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler "
                "WHERE CariKod = ? COLLATE NOCASE", (kod,)
            ).fetchone()
        if kayit:
            if unvan and unvan.casefold() != str(kayit["Unvan"]).casefold():
                raise ValueError(
                    "Cari kodu ile ticari unvan farklı carilere ait. "
                    "Cari bilgilerini yeniden seçin."
                )
            self._cariyi_alanlara_yaz(kayit[0], kayit["CariKod"], kayit["Unvan"])
            return int(kayit[0]), str(kayit["CariKod"] or ""), str(kayit["Unvan"] or "")

        if unvan:
            kayit = cur.execute(
                f"SELECT {c_id_col}, CariKod, Unvan FROM Musteriler "
                "WHERE Unvan = ? COLLATE NOCASE", (unvan,)
            ).fetchone()
        if kayit:
            self._cariyi_alanlara_yaz(kayit[0], kayit["CariKod"], kayit["Unvan"])
            return int(kayit[0]), str(kayit["CariKod"] or ""), str(kayit["Unvan"] or "")

        raise ValueError(
            f"'{unvan or kod}' müşteri veritabanında kayıtlı değil. "
            "Önce Müşteri Kartı ekranından kaydedin, ardından faturaya dönün."
        )

    def event(self, event):
        if getattr(self, "_kapatiliyor", False):
            return super().event(event)

        if event.type() == QtCore.QEvent.WindowActivate:
            QtCore.QTimer.singleShot(0, self.ana_ekrandan_donuldu)

        oner_listesi = self._oner_listesi_getir(olustur=False)

        if event.type() in (QtCore.QEvent.Move, QtCore.QEvent.Resize):
            if oner_listesi is not None:
                try:
                    if oner_listesi.isVisible():
                        self._oner_listesi_konumlandir()
                except RuntimeError:
                    self.oner_listesi = None
                    oner_listesi = None

        if event.type() == QtCore.QEvent.KeyPress and isinstance(event, QtGui.QKeyEvent):
            focus_widget = self.focusWidget()
            is_in_table = focus_widget and (
                self.tableWidget_detay.isAncestorOf(focus_widget) or
                focus_widget == self.tableWidget_detay
            )

            oner_gorunur = False
            if oner_listesi is not None:
                try:
                    oner_gorunur = oner_listesi.isVisible()
                except RuntimeError:
                    self.oner_listesi = None

            if not is_in_table:
                if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Down):
                    if oner_gorunur:
                        return super().event(event)
                    self.focusNextPrevChild(True)
                    return True
                elif event.key() == Qt.Key_Up:
                    if oner_gorunur:
                        return super().event(event)
                    self.focusNextPrevChild(False)
                    return True

        return super().event(event)

    def eventFilter(self, obj, event):
        if self._kapatiliyor:
            return super().eventFilter(obj, event)

        oner_listesi = self._oner_listesi_getir(olustur=False)
        arama_kutulari = tuple(
            w
            for w in (getattr(self, "lineEdit_12", None), getattr(self, "lineEdit_cari", None))
            if w is not None and not _nesne_silinmis_mi(w)
        )
        if oner_listesi is not None and obj in arama_kutulari:
            self._arama_hedef_edit = obj
            if event.type() == QtCore.QEvent.FocusOut:
                def _gizle_eger_uygunsa():
                    if self._kapatiliyor:
                        return
                    liste = self._oner_listesi_getir(olustur=False)
                    if liste is None:
                        return
                    try:
                        if liste.underMouse() or liste.hasFocus():
                            return
                        liste.hide()
                    except RuntimeError:
                        self.oner_listesi = None

                QtCore.QTimer.singleShot(180, _gizle_eger_uygunsa)
            elif event.type() == QtCore.QEvent.KeyPress and isinstance(event, QtGui.QKeyEvent):
                try:
                    oner_gorunur = oner_listesi.isVisible()
                    row = oner_listesi.currentRow()
                    count = oner_listesi.count()
                except RuntimeError:
                    self.oner_listesi = None
                    oner_gorunur = False
                    row = -1
                    count = 0

                if oner_gorunur:
                    if event.key() == Qt.Key_Down and count > 0:
                        oner_listesi.setCurrentRow((row + 1) % count)
                        return True
                    elif event.key() == Qt.Key_Up and count > 0:
                        oner_listesi.setCurrentRow((row - 1) % count)
                        return True
                    elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and row >= 0:
                        secili = oner_listesi.item(row)
                        if secili is not None:
                            self.oneri_secildi(secili)
                            return True
                    elif event.key() == Qt.Key_Escape:
                        oner_listesi.hide()
                        return True

        if event.type() == QtCore.QEvent.KeyPress and isinstance(event, QtGui.QKeyEvent):
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if self.tableWidget_detay.isAncestorOf(obj) or obj == self.tableWidget_detay:
                    current_row = self.tableWidget_detay.currentRow()
                    current_col = self.tableWidget_detay.currentColumn()
                    total_cols = self.tableWidget_detay.columnCount()

                    if current_row < 0 or total_cols <= 0:
                        return True

                    next_col = current_col + 1
                    next_row = current_row
                    atlanacak_sutunlar = {0, 6, 7}

                    while next_col < total_cols and next_col in atlanacak_sutunlar:
                        next_col += 1

                    if next_col >= total_cols:
                        if current_row == self.tableWidget_detay.rowCount() - 1:
                            self.satir_ekle()
                            return True
                        next_row = current_row + 1
                        next_col = 1

                    self.tableWidget_detay.setCurrentCell(next_row, next_col)
                    if not self.tableWidget_detay.item(next_row, next_col):
                        self.tableWidget_detay.setItem(next_row, next_col, QTableWidgetItem(""))

                    self.tableWidget_detay.editItem(self.tableWidget_detay.item(next_row, next_col))
                    return True

                elif obj in (self.date_islemTarihi, self.date_vadeTarihi) or (
                    hasattr(self.date_islemTarihi, 'lineEdit') and obj in (self.date_islemTarihi.lineEdit(), self.date_vadeTarihi.lineEdit())
                ):
                    self.focusNextPrevChild(True)
                    return True

        return super().eventFilter(obj, event)

    def satir_ekle(self):
        tablo = self.tableWidget_detay
        satir = tablo.rowCount()
        tablo.insertRow(satir)
        degerler = ("", "", "1", "Adet", "0,00", "00", "0,00", "0,00")
        for sutun, deger in enumerate(degerler):
            hucre = QTableWidgetItem(deger)
            if sutun == 3:
                hucre.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
            if sutun in (0, 6, 7):
                hucre.setFlags(hucre.flags() & ~Qt.ItemIsEditable)
            tablo.setItem(satir, sutun, hucre)

        tablo.setCurrentCell(satir, 1)
        tablo.editItem(tablo.item(satir, 1))
        self.genel_toplam_hesapla()

    def satir_sil(self):
        satir = self.tableWidget_detay.currentRow()
        if satir < 0:
            self._mesaj_goster("Bilgi", "Silmek için satır seçin.", ikon="bilgi")
            return
        self.tableWidget_detay.removeRow(satir)
        self.genel_toplam_hesapla()

    def satir_hesapla(self, item):
        if self._hesaplama_yapiliyor or item is None:
            return

        satir = item.row()
        tablo = self.tableWidget_detay
        self._hesaplama_yapiliyor = True
        tablo.blockSignals(True)
        try:
            miktar = sayiya_cevir(self._metin_al(satir, 2))
            fiyat = sayiya_cevir(self._metin_al(satir, 4))
            kdv_orani = sayiya_cevir(self._metin_al(satir, 5))

            if miktar < Decimal("0") or fiyat < Decimal("0") or not (Decimal("0") <= kdv_orani <= Decimal("100")):
                raise ValueError("Miktar/fiyat negatif olamaz; KDV 0-100 olmalıdır.")

            ara_toplam = miktar * fiyat
            kdv_tutari = para_yuvarla(ara_toplam * kdv_orani / Decimal("100"))
            satir_toplami = para_yuvarla(ara_toplam + kdv_tutari)
            self._hucre_yaz(satir, 6, tl_format(kdv_tutari))
            self._hucre_yaz(satir, 7, tl_format(satir_toplami))
            item.setToolTip("")
        except ValueError as hata:
            self._hucre_yaz(satir, 6, "0,00")
            self._hucre_yaz(satir, 7, "0,00")
            item.setToolTip(str(hata))
        finally:
            tablo.blockSignals(False)
            self._hesaplama_yapiliyor = False
        self.genel_toplam_hesapla()

    def genel_toplam_hesapla(self):
        """Fatura alt toplamlarını satır kalemlerinden ayrı ayrı hesaplar."""
        mal_hizmet_toplami = Decimal("0")
        hesaplanan_kdv = Decimal("0")
        vergiler_dahil_toplam = Decimal("0")

        for satir in range(self.tableWidget_detay.rowCount()):
            try:
                miktar = sayiya_cevir(self._metin_al(satir, 2))
                birim_fiyat = sayiya_cevir(self._metin_al(satir, 4))
                kdv_tutari = sayiya_cevir(self._metin_al(satir, 6))
                satir_toplami = sayiya_cevir(self._metin_al(satir, 7))

                if miktar < Decimal("0") or birim_fiyat < Decimal("0"):
                    continue

                mal_hizmet_toplami += miktar * birim_fiyat
                hesaplanan_kdv += kdv_tutari
                vergiler_dahil_toplam += satir_toplami
            except ValueError:
                continue

        mal_hizmet_toplami = para_yuvarla(mal_hizmet_toplami)
        hesaplanan_kdv = para_yuvarla(hesaplanan_kdv)
        vergiler_dahil_toplam = para_yuvarla(vergiler_dahil_toplam)

        odenecek_tutar = vergiler_dahil_toplam

        self.label_16.setText(f"{tl_format(mal_hizmet_toplami)} ₺")
        self.label_21.setText(f"{tl_format(hesaplanan_kdv)} ₺")
        self.label_22.setText(f"{tl_format(vergiler_dahil_toplam)} ₺")
        self.label_23.setText(f"{tl_format(odenecek_tutar)} ₺")
        return vergiler_dahil_toplam

    def _fatura_satirlarini_dogrula(self, conn_or_cursor):
        conn, cur = _baglanti_ve_imlec(conn_or_cursor)
        s_id_col = self._stok_id_kolonu(conn)
        s_ad_col = self._stok_ad_kolonu(conn)
        satirlar = []

        for satir in range(self.tableWidget_detay.rowCount()):
            stok_kodu = self._metin_al(satir, 0)
            stok_adi = self._metin_al(satir, 1)

            if not stok_kodu and not stok_adi:
                continue
            if not stok_kodu or not stok_adi:
                raise ValueError(
                    f"{satir + 1}. satırda stok kodu ve stok adı birlikte seçilmelidir."
                )

            miktar = sayiya_cevir(self._metin_al(satir, 2))
            fiyat = sayiya_cevir(self._metin_al(satir, 4))
            kdv = sayiya_cevir(self._metin_al(satir, 5))
            if miktar <= Decimal("0"):
                raise ValueError(f"{satir + 1}. satırın miktarı sıfırdan büyük olmalı.")
            if fiyat < Decimal("0") or not (Decimal("0") <= kdv <= Decimal("100")):
                raise ValueError(f"{satir + 1}. satırın fiyat/KDV bilgisi geçersiz.")

            stok = cur.execute(
                f"SELECT {s_id_col} AS StokID, StokKod, {s_ad_col} AS StokAd "
                "FROM StokKarti WHERE StokKod = ? COLLATE NOCASE",
                (stok_kodu,)
            ).fetchone()
            if not stok or str(stok["StokAd"]).casefold() != stok_adi.casefold():
                raise ValueError(
                    f"{satir + 1}. satırdaki stok kodu/adı eşleşmiyor. "
                    "Stok kartını listeden yeniden seçin."
                )

            ara_toplam = miktar * fiyat
            kdv_tutari = para_yuvarla(ara_toplam * kdv / Decimal("100"))
            satir_toplami = para_yuvarla(ara_toplam + kdv_tutari)
            satirlar.append({
                "stok_id": int(stok["StokID"]),
                "stok_kod": str(stok["StokKod"]),
                "stok_adi": str(stok["StokAd"]),
                "birim": self._metin_al(satir, 3).strip() or "Adet",
                "birim_fiyat": para_yuvarla(fiyat),
                "miktar": miktar,
                "kdv_orani": kdv,
                "kdv_tutari": kdv_tutari,
                "satir_toplami": satir_toplami,
            })

        if not satirlar:
            raise ValueError("Kaydedilecek geçerli ürün kalemi bulunamadı.")
        return satirlar

    def _fatura_baslik_bilgileri(self):
        fatura_no = self.lineEdit_faturaNo.text().strip()
        if not fatura_no:
            raise ValueError("Lütfen fatura numarası girin.")
        islem_tarihi = self.date_islemTarihi.date().toString("yyyy-MM-dd")
        vade_tarihi = self.date_vadeTarihi.date().toString("yyyy-MM-dd")
        return fatura_no, islem_tarihi, vade_tarihi

    @staticmethod
    def _stok_miktari_kolonu_bul(conn: sqlite3.Connection):
        kolonlar = _tablo_kolonlari(conn, "StokKarti")
        for aday in ("StokMiktari", "MevcutStok", "Miktar", "KalanMiktar", "Bakiye", "Adet"):
            if aday in kolonlar:
                return aday
        return None

    def _stok_miktar_guncelle_kod_ile(self, conn_or_cursor, stok_kod: str, degisim: Decimal):
        if not stok_kod:
            return
        conn, cur = _baglanti_ve_imlec(conn_or_cursor)
        miktar_kolonu = self._stok_miktari_kolonu_bul(conn)
        if not miktar_kolonu:
            return
        cur.execute(
            f"UPDATE StokKarti SET {miktar_kolonu} = COALESCE({miktar_kolonu}, 0) + ? "
            "WHERE TRIM(StokKod) = TRIM(?) COLLATE NOCASE",
            (float(degisim), stok_kod)
        )

    @staticmethod
    def _tahsilat_id_kolonu(conn: sqlite3.Connection) -> str:
        cols = _tablo_kolonlari(conn, "StokGirisOdemesi")
        return "Id" if "Id" in cols else "KayitID"

    @staticmethod
    def _tahsilat_kayitlarini_dogrula(conn_or_cursor):
        conn, _ = _baglanti_ve_imlec(conn_or_cursor)
        tablolar = _mevcut_tablolar(conn)
        if "StokGirisOdemesi" not in tablolar:
            raise RuntimeError(
                "Tahsilat aktarımı için StokGirisOdemesi tablosu bulunamadı."
            )

        kolonlar = _tablo_kolonlari(conn, "StokGirisOdemesi")
        gerekli = {
            "MKod", "TicariUnvan", "FaturaFis", "IslemTarihi",
            "IslemTuru", "FaturaTutar", "OdemeTutar", "Aciklama",
            "VadeTarihi",
        }
        eksik = gerekli - kolonlar
        if eksik:
            raise RuntimeError(
                "StokGirisOdemesi tablosunda eksik alan(lar): "
                + ", ".join(sorted(eksik))
            )

    def _tahsilata_aktar(
        self, conn_or_cursor, cari_kod, unvan, fatura_id, fatura_no,
        islem_tarihi, vade_tarihi, toplam_tutar, eski_fatura_no=None
    ):
        conn, cur = _baglanti_ve_imlec(conn_or_cursor)
        self._tahsilat_kayitlarini_dogrula(conn)
        id_col = self._tahsilat_id_kolonu(conn)

        if eski_fatura_no and eski_fatura_no.casefold() != fatura_no.casefold():
            cur.execute(
                """DELETE FROM StokGirisOdemesi
                   WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
                     AND IslemTuru = 'Alış Faturası'
                     AND COALESCE(OdemeTutar, 0) = 0""",
                (eski_fatura_no,)
            )

        mevcut = cur.execute(
            f"""SELECT {id_col}
                FROM StokGirisOdemesi
                WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
                  AND IslemTuru = ?
                  AND COALESCE(FaturaTutar, 0) > 0
                  AND COALESCE(OdemeTutar, 0) = 0
                ORDER BY {id_col}
                LIMIT 1""",
            (fatura_no, "Alış Faturası")
        ).fetchone()

        if mevcut:
            cur.execute(
                f"""UPDATE StokGirisOdemesi
                    SET MKod = ?, TicariUnvan = ?, FaturaFis = ?, IslemTarihi = ?,
                        IslemTuru = ?, FaturaTutar = ?, OdemeTutar = 0,
                        Aciklama = ?, VadeTarihi = ?
                    WHERE {id_col} = ?""",
                (
                    cari_kod, unvan, fatura_no, islem_tarihi,
                    "Alış Faturası", float(toplam_tutar),
                    f"{fatura_no} Nolu Fatura / Fiş",
                    vade_tarihi, mevcut[0],
                )
            )
        else:
            cur.execute(
                """INSERT INTO StokGirisOdemesi
                   (MKod, TicariUnvan, FaturaFis, IslemTarihi, IslemTuru,
                    FaturaTutar, OdemeTutar, Aciklama, VadeTarihi)
                   VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    cari_kod, unvan, fatura_no, islem_tarihi,
                    "Alış Faturası", float(toplam_tutar),
                    f"{fatura_no} Nolu Fatura / Fiş",
                    vade_tarihi,
                )
            )

    def _fatura_kaydet_veya_guncelle(self, guncelle=False):
        try:
            fatura_no, islem_tarihi, vade_tarihi = self._fatura_baslik_bilgileri()
            faturasiz_mi = self.checkBox_faturasizSatis.isChecked()
            islem_turu = "Faturasız Giriş" if faturasiz_mi else "Alış Faturası"

            with self._db_baglan() as conn:
                cursor = conn.cursor()
                b_meta = self._fatura_baslik_meta(conn)
                d_meta = self._fatura_detay_meta(conn)
                if not d_meta["birim"]:
                    cursor.execute("ALTER TABLE FaturaDetay ADD COLUMN Birim TEXT")
                    d_meta = self._fatura_detay_meta(conn)

                _, cari_kod, unvan = self._cariyi_islem_icin_hazirla(cursor)
                satirlar = self._fatura_satirlarini_dogrula(cursor)

                tekrar = cursor.execute(
                    f"""SELECT {b_meta['id']}
                        FROM FaturaBaslik
                        WHERE TRIM({b_meta['no']}) = TRIM(?) COLLATE NOCASE
                          AND {b_meta['id']} != ?""",
                    (fatura_no, self.duzenlenen_fatura_id if guncelle else -1)
                ).fetchone()
                if tekrar:
                    raise ValueError(f"'{fatura_no}' numaralı kayıt zaten mevcut.")

                eski_fatura_no = None
                if guncelle:
                    if self.duzenlenen_fatura_id is None:
                        raise ValueError("Güncellemek için önce fatura listesinden bir kayıt açın.")

                    eski_baslik = cursor.execute(
                        f"SELECT {b_meta['no']} FROM FaturaBaslik WHERE {b_meta['id']} = ?",
                        (self.duzenlenen_fatura_id,)
                    ).fetchone()
                    if not eski_baslik:
                        raise ValueError("Güncellenecek kayıt artık mevcut değil.")

                    eski_fatura_no = str(eski_baslik[0] or "")

                    if d_meta["fatura_no"]:
                        eski_detaylar = cursor.execute(
                            f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                            (eski_fatura_no,)
                        ).fetchall()
                        for eski_kod, eski_miktar in eski_detaylar:
                            self._stok_miktar_guncelle_kod_ile(
                                cursor, str(eski_kod or ""), -sayiya_cevir(eski_miktar)
                            )
                        cursor.execute(
                            f"DELETE FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                            (eski_fatura_no,)
                        )
                    else:
                        eski_detaylar = cursor.execute(
                            f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                            (self.duzenlenen_fatura_id,)
                        ).fetchall()
                        for eski_kod, eski_miktar in eski_detaylar:
                            self._stok_miktar_guncelle_kod_ile(
                                cursor, str(eski_kod or ""), -sayiya_cevir(eski_miktar)
                            )
                        cursor.execute(
                            f"DELETE FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                            (self.duzenlenen_fatura_id,)
                        )

                    if faturasiz_mi and eski_fatura_no:
                        cursor.execute(
                            """DELETE FROM StokGirisOdemesi
                               WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
                                 AND IslemTuru = 'Alış Faturası'
                                 AND COALESCE(OdemeTutar, 0) = 0""",
                            (eski_fatura_no,)
                        )

                ara_toplam_genel = para_yuvarla(
                    sum((k["miktar"] * k["birim_fiyat"] for k in satirlar), Decimal("0"))
                )
                kdv_toplam_genel = para_yuvarla(
                    sum((k["kdv_tutari"] for k in satirlar), Decimal("0"))
                )
                fatura_toplami = para_yuvarla(
                    sum((k["satir_toplami"] for k in satirlar), Decimal("0"))
                )

                if guncelle:
                    set_parcalari = [
                        f"{b_meta['no']} = ?",
                        f"{b_meta['tur']} = ?",
                        f"{b_meta['tarih']} = ?",
                    ]
                    params = [fatura_no, islem_turu, islem_tarihi]
                    if b_meta["vade"]:
                        set_parcalari.append(f"{b_meta['vade']} = ?")
                        params.append(vade_tarihi)
                    if b_meta["mkod"]:
                        set_parcalari.append(f"{b_meta['mkod']} = ?")
                        params.append(cari_kod)
                    if b_meta["unvan"]:
                        set_parcalari.append(f"{b_meta['unvan']} = ?")
                        params.append(unvan)
                    if b_meta["ara"]:
                        set_parcalari.append(f"{b_meta['ara']} = ?")
                        params.append(float(ara_toplam_genel))
                    if b_meta["kdv"]:
                        set_parcalari.append(f"{b_meta['kdv']} = ?")
                        params.append(float(kdv_toplam_genel))
                    if b_meta["genel"]:
                        set_parcalari.append(f"{b_meta['genel']} = ?")
                        params.append(float(fatura_toplami))

                    params.append(self.duzenlenen_fatura_id)
                    cursor.execute(
                        f"UPDATE FaturaBaslik SET {', '.join(set_parcalari)} WHERE {b_meta['id']} = ?",
                        tuple(params)
                    )
                    fatura_id = self.duzenlenen_fatura_id
                else:
                    ins_kolonlar = [b_meta["no"], b_meta["tur"], b_meta["tarih"]]
                    ins_degerler = [fatura_no, islem_turu, islem_tarihi]
                    if b_meta["vade"]:
                        ins_kolonlar.append(b_meta["vade"])
                        ins_degerler.append(vade_tarihi)
                    if b_meta["mkod"]:
                        ins_kolonlar.append(b_meta["mkod"])
                        ins_degerler.append(cari_kod)
                    if b_meta["unvan"]:
                        ins_kolonlar.append(b_meta["unvan"])
                        ins_degerler.append(unvan)
                    if b_meta["ara"]:
                        ins_kolonlar.append(b_meta["ara"])
                        ins_degerler.append(float(ara_toplam_genel))
                    if b_meta["kdv"]:
                        ins_kolonlar.append(b_meta["kdv"])
                        ins_degerler.append(float(kdv_toplam_genel))
                    if b_meta["genel"]:
                        ins_kolonlar.append(b_meta["genel"])
                        ins_degerler.append(float(fatura_toplami))

                    placeholders = ", ".join("?" for _ in ins_kolonlar)
                    cursor.execute(
                        f"INSERT INTO FaturaBaslik ({', '.join(ins_kolonlar)}) VALUES ({placeholders})",
                        tuple(ins_degerler)
                    )
                    fatura_id = cursor.lastrowid

                for kalem in satirlar:
                    det_cols = []
                    det_vals = []
                    if d_meta["fatura_no"]:
                        det_cols.append(d_meta["fatura_no"])
                        det_vals.append(fatura_no)
                    if d_meta["fatura_id"]:
                        det_cols.append(d_meta["fatura_id"])
                        det_vals.append(fatura_id)
                    if d_meta["stok_kod"]:
                        det_cols.append(d_meta["stok_kod"])
                        det_vals.append(kalem["stok_kod"])
                    if d_meta["stok_ad"]:
                        det_cols.append(d_meta["stok_ad"])
                        det_vals.append(kalem["stok_adi"])
                    if d_meta["stok_id"]:
                        det_cols.append(d_meta["stok_id"])
                        det_vals.append(kalem["stok_id"])

                    det_cols.append(d_meta["miktar"])
                    det_vals.append(float(kalem["miktar"]))
                    if d_meta["birim"]:
                        det_cols.append(d_meta["birim"])
                        det_vals.append(kalem["birim"])
                    det_cols.append(d_meta["fiyat"])
                    det_vals.append(float(kalem["birim_fiyat"]))
                    det_cols.append(d_meta["kdv_oran"])
                    det_vals.append(float(kalem["kdv_orani"]))
                    if d_meta["kdv_tutar"]:
                        det_cols.append(d_meta["kdv_tutar"])
                        det_vals.append(float(kalem["kdv_tutari"]))
                    det_cols.append(d_meta["tutar"])
                    det_vals.append(float(kalem["satir_toplami"]))

                    det_ph = ", ".join("?" for _ in det_cols)
                    cursor.execute(
                        f"INSERT INTO FaturaDetay ({', '.join(det_cols)}) VALUES ({det_ph})",
                        tuple(det_vals)
                    )
                    self._stok_miktar_guncelle_kod_ile(
                        cursor, kalem["stok_kod"], kalem["miktar"]
                    )

                if not faturasiz_mi:
                    self._tahsilata_aktar(
                        cursor, cari_kod, unvan, fatura_id, fatura_no,
                        islem_tarihi, vade_tarihi, fatura_toplami,
                        eski_fatura_no=eski_fatura_no
                    )
                conn.commit()

            self.carileri_yukle()
            self.AramaCompleterleri()
            self._mesaj_goster(
                "Başarılı",
                "Kayıt güncellendi (Stok yeniden hesaplandı)." if guncelle
                else "Faturasız alış başarıyla kaydedildi ve stoğa eklendi." if faturasiz_mi
                else "Alış faturası kaydedildi ve stoğa eklendi.",
                ikon="bilgi",
            )
            self.yeni_fatura_hazirla()
            self.faturalari_listele()

        except (ValueError, sqlite3.Error) as hata:
            self._mesaj_hata("Fatura işlemi tamamlanamadı", hata)
        except Exception as hata:
            self._mesaj_hata("Beklenmeyen hata", hata)

    def fatura_kaydet(self):
        self._fatura_kaydet_veya_guncelle(guncelle=False)

    def fatura_guncelle(self):
        self._fatura_kaydet_veya_guncelle(guncelle=True)

    def fatura_sil(self):
        satir = self.tableWidget_faturalar.currentRow()
        if satir < 0:
            self._mesaj_goster(
                "Bilgi", "Silmek için fatura listesinden kayıt seçin.", ikon="bilgi"
            )
            return
        hucre = self.tableWidget_faturalar.item(satir, 0)
        if hucre is None:
            return
        fatura_id = int(hucre.text())

        onaylandi = self._mesaj_goster(
            "Fatura silme",
            "Seçili kaydı silmek ve depoya eklenen ürünleri stoktan geri düşmek istiyor musunuz?",
            ikon="soru",
            onay=True,
        )
        if not onaylandi:
            return

        try:
            with self._db_baglan() as conn:
                cursor = conn.cursor()
                b_meta = self._fatura_baslik_meta(conn)
                d_meta = self._fatura_detay_meta(conn)

                fatura = cursor.execute(
                    f"SELECT {b_meta['no']}, {b_meta['tur']} FROM FaturaBaslik WHERE {b_meta['id']} = ?",
                    (fatura_id,)
                ).fetchone()
                fatura_no_val = str(fatura[0] or "") if fatura else ""
                fatura_tur_val = str(fatura[1] or "") if fatura else ""

                if d_meta["fatura_no"] and fatura_no_val:
                    detaylar = cursor.execute(
                        f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                        (fatura_no_val,)
                    ).fetchall()
                    for stok_kod, miktar in detaylar:
                        self._stok_miktar_guncelle_kod_ile(
                            cursor, str(stok_kod or ""), -sayiya_cevir(miktar)
                        )
                    cursor.execute(
                        f"DELETE FROM FaturaDetay WHERE TRIM({d_meta['fatura_no']}) = TRIM(?)",
                        (fatura_no_val,)
                    )
                elif d_meta["fatura_id"]:
                    detaylar = cursor.execute(
                        f"SELECT {d_meta['stok_kod']}, {d_meta['miktar']} FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                        (fatura_id,)
                    ).fetchall()
                    for stok_kod, miktar in detaylar:
                        self._stok_miktar_guncelle_kod_ile(
                            cursor, str(stok_kod or ""), -sayiya_cevir(miktar)
                        )
                    cursor.execute(
                        f"DELETE FROM FaturaDetay WHERE {d_meta['fatura_id']} = ?",
                        (fatura_id,)
                    )

                if fatura_no_val and "faturasız" not in fatura_tur_val.casefold() and "faturasiz" not in fatura_tur_val.casefold():
                    cursor.execute(
                        """DELETE FROM StokGirisOdemesi
                           WHERE TRIM(FaturaFis) = TRIM(?) COLLATE NOCASE
                             AND IslemTuru = 'Alış Faturası'
                             AND COALESCE(OdemeTutar, 0) = 0""",
                        (fatura_no_val,)
                    )

                cursor.execute(
                    f"DELETE FROM FaturaBaslik WHERE {b_meta['id']} = ?",
                    (fatura_id,)
                )
                conn.commit()

            if self.duzenlenen_fatura_id == fatura_id:
                self.yeni_fatura_hazirla()
            self.faturalari_listele()
            self._mesaj_goster("Başarılı", "Kayıt silindi ve ürünler stoktan düşüldü.", ikon="bilgi")
        except sqlite3.Error as hata:
            self._mesaj_hata("Silme hatası", hata)

    def yeni_fatura_hazirla(self):
        self.duzenlenen_fatura_id = None
        self.duzenlenen_fatura_no = None
        self.secili_cari_id = None
        liste = self._oner_listesi_getir(olustur=False)
        if liste is not None and not _nesne_silinmis_mi(liste):
            try:
                liste.hide()
            except RuntimeError:
                self.oner_listesi = None
        self.tableWidget_detay.blockSignals(True)
        self.tableWidget_detay.setRowCount(0)
        self.tableWidget_detay.blockSignals(False)
        self.lineEdit_faturaNo.clear()
        self.lineEdit_CariKod.clear()
        self.lineEdit_cari.clear()
        if hasattr(self, "checkBox_faturasizSatis"):
            self.checkBox_faturasizSatis.setChecked(False)
        self.label_16.setText("0,00 ₺")
        self.label_21.setText("0,00 ₺")
        self.label_22.setText("0,00 ₺")
        self.label_23.setText("0,00 ₺")
        self.date_islemTarihi.setDate(QDate.currentDate())
        self.date_vadeTarihi.setDate(QDate.currentDate())

        tablo = self.tableWidget_detay
        satir = tablo.rowCount()
        tablo.insertRow(satir)
        degerler = ("", "", "1", "Adet", "0,00", "00", "0,00", "0,00")
        for sutun, deger in enumerate(degerler):
            hucre = QTableWidgetItem(deger)
            if sutun == 3:
                hucre.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
            if sutun in (0, 6, 7):
                hucre.setFlags(hucre.flags() & ~Qt.ItemIsEditable)
            tablo.setItem(satir, sutun, hucre)

        self.genel_toplam_hesapla()
        self.btn_faturaKaydet.setEnabled(True)
        self.Guncel.setEnabled(False)
        self.lineEdit_cari.setFocus()
        self.statusBar().showMessage("Yeni kayıt girişi.")

    def faturalari_listele(self):
        try:
            with self._db_baglan() as conn:
                b_meta = self._fatura_baslik_meta(conn)
                vade_expr = f"COALESCE(fb.{b_meta['vade']}, fb.{b_meta['tarih']})" if b_meta["vade"] else f"fb.{b_meta['tarih']}"
                unvan_expr = f"COALESCE(fb.{b_meta['unvan']}, m.Unvan, '')" if b_meta["unvan"] else "COALESCE(m.Unvan, '')"
                mkod_join = f"TRIM(m.CariKod) = TRIM(fb.{b_meta['mkod']})" if b_meta["mkod"] else "1=0"

                faturalar = conn.execute(
                    f"""SELECT fb.{b_meta['id']},
                               {unvan_expr},
                               fb.{b_meta['no']},
                               fb.{b_meta['tarih']},
                               {vade_expr},
                               fb.{b_meta['tur']}
                        FROM FaturaBaslik fb
                        LEFT JOIN Musteriler m ON {mkod_join}
                        WHERE LOWER(TRIM(COALESCE(fb.{b_meta['tur']}, ''))) IN (
                            'alış faturası', 'alis faturasi',
                            'faturasız giriş', 'faturasiz giris',
                            'giriş', 'giris'
                        )
                        ORDER BY DATE(fb.{b_meta['tarih']}) DESC, fb.{b_meta['id']} DESC"""
                ).fetchall()

            tablo = self.tableWidget_faturalar
            tablo.setRowCount(0)
            for satir_no, fatura in enumerate(faturalar):
                tablo.insertRow(satir_no)
                for sutun, deger in enumerate(fatura):
                    metin = "" if deger is None else str(deger)
                    if sutun in (3, 4) and metin:
                        tarih_nesne = QDate.fromString(metin[:10], "yyyy-MM-dd")
                        if tarih_nesne.isValid():
                            metin = tarih_nesne.toString("dd.MM.yyyy")
                    hucre = QTableWidgetItem(metin)
                    hucre.setFlags(hucre.flags() & ~Qt.ItemIsEditable)
                    tablo.setItem(satir_no, sutun, hucre)
            self.statusBar().showMessage(
                f"{len(faturalar)} kayıt listelendi."
            )
        except sqlite3.Error as hata:
            self._mesaj_hata("Listeleme hatası", hata)

    def fatura_ara(self, metin):
        """Fatura listesini arama metnine göre filtreler."""
        aranan = self._tr_kucuk(metin)
        if aranan and hasattr(self, "tabWidget") and self.tabWidget.count() > 1:
            self.tabWidget.setCurrentIndex(1)

        tablo = self.tableWidget_faturalar

        for satir in range(tablo.rowCount()):
            gorunur = not aranan

            if aranan:
                for sutun in range(tablo.columnCount()):
                    hucre = tablo.item(satir, sutun)

                    if hucre and aranan in self._tr_kucuk(hucre.text()):
                        gorunur = True
                        break

            tablo.setRowHidden(satir, not gorunur)

    def fatura_ara_ve_ac(self):
        """Arama tamamlandığında bulunan faturayı detay ekranında açar."""
        if getattr(self, "_oneri_secim_yapiliyor", False) or self._kapatiliyor:
            return

        aranan = self._tr_kucuk(self.lineEdit_12.text())

        if not aranan:
            return

        tablo = self.tableWidget_faturalar
        bulunan_satirlar = [
            satir
            for satir in range(tablo.rowCount())
            if not tablo.isRowHidden(satir)
        ]

        if not bulunan_satirlar:
            self.statusBar().showMessage(
                "Aradığınız faturaya ait kayıt bulunamadı.", 5000
            )
            return

        tam_eslesenler = []

        for satir in bulunan_satirlar:
            hucre = tablo.item(satir, 2)

            if hucre and self._tr_kucuk(hucre.text()) == aranan:
                tam_eslesenler.append(satir)

        if len(tam_eslesenler) == 1:
            secilen_satir = tam_eslesenler[0]

        elif len(bulunan_satirlar) == 1:
            secilen_satir = bulunan_satirlar[0]

        else:
            self.statusBar().showMessage(
                f"{len(bulunan_satirlar)} fatura bulundu. "
                "Açmak istediğiniz faturayı listeden çift tıklayarak seçin.",
                7000
            )
            return

        self.tableWidget_faturalar.selectRow(secilen_satir)
        self.fatura_detaylarini_getir(secilen_satir, 0)

        self.statusBar().showMessage(
            "Aranan fatura detayları açıldı.", 5000
        )

    def fatura_detaylarini_getir(self, satir, sutun):
        hucre = self.tableWidget_faturalar.item(satir, 0)
        if hucre is None:
            return
        try:
            fatura_id = int(hucre.text())
            self.fatura_detaylarini_getir_id_ile(fatura_id)
        except Exception as hata:
            self._mesaj_hata("Fatura detay hatası", hata)

    def excele_aktar(self):
        dosya, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Kayıt listesini dışa aktar",
            str(BASE_DIR / "Fatura_Listesi.csv"),
            "CSV dosyası (*.csv)"
        )
        if not dosya:
            return
        if not dosya.lower().endswith(".csv"):
            dosya += ".csv"

        try:
            with open(dosya, "w", newline="", encoding="utf-8-sig") as hedef:
                yazici = csv.writer(hedef, delimiter=";")
                yazici.writerow([
                    "Fatura ID", "Cari Unvanı", "Fatura No",
                    "İşlem Tarihi", "Vade Tarihi", "İşlem Türü"
                ])
                for satir in range(self.tableWidget_faturalar.rowCount()):
                    if self.tableWidget_faturalar.isRowHidden(satir):
                        continue
                    yazici.writerow([
                        self.tableWidget_faturalar.item(satir, sutun).text()
                        if self.tableWidget_faturalar.item(satir, sutun)
                        else ""
                        for sutun in range(6)
                    ])
            self._mesaj_goster(
                "Dışa aktarma", f"Dosya oluşturuldu:\n{dosya}", ikon="bilgi"
            )
        except OSError as hata:
            self._mesaj_hata("Dışa aktarma hatası", hata)

    def yazdir(self):
        satir = self.tableWidget_faturalar.currentRow()
        if satir < 0:
            self._mesaj_goster(
                "Yazdırma", "Yazdırmak için önce kayıt listesinden bir fatura seçin.", ikon="bilgi"
            )
            return
        hucre = self.tableWidget_faturalar.item(satir, 0)
        if not hucre:
            return

        fatura_id = int(hucre.text())
        self.fatura_detaylarini_getir_id_ile(fatura_id)

        try:
            pdfmetrics.registerFont(TTFont('Arial', r'C:\Windows\Fonts\Arial.ttf'))
            font_adi = 'Arial'
        except Exception:
            font_adi = 'Helvetica'

        temp_pdf = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        pdf_path = temp_pdf.name
        temp_pdf.close()

        doc = SimpleDocTemplate(
            pdf_path, pagesize=landscape(A4),
            rightMargin=18, leftMargin=18, topMargin=20, bottomMargin=20
        )
        elements = []
        styles = getSampleStyleSheet()

        fatura_no = self.lineEdit_faturaNo.text().strip()
        islem_tarihi = self.date_islemTarihi.date().toString('dd.MM.yyyy')
        vade_tarihi = self.date_vadeTarihi.date().toString('dd.MM.yyyy')

        cari_kod = ""
        cari_unvan = self.lineEdit_cari.text().strip()
        firma_adresi = "Adres girilmemiş"
        cari_vergi_dairesi = "Belirtilmemiş"
        cari_vergi_no = "Belirtilmemiş"

        try:
            with self._db_baglan() as baglanti:
                cur = baglanti.cursor()
                b_meta = self._fatura_baslik_meta(baglanti)
                m_cols = _tablo_kolonlari(baglanti, "Musteriler")

                select_cols = ["m.CariKod", "m.Unvan"]
                for col in ("Mahalle", "Cadde", "Sokak", "KapiNo", "Ilce", "Il", "VergiDairesi", "VergiNo"):
                    if col in m_cols:
                        select_cols.append(f"m.{col}")

                mkod_join = f"TRIM(m.CariKod) = TRIM(fb.{b_meta['mkod']})" if b_meta["mkod"] else "1=0"
                musteri_bilgi = cur.execute(
                    f"""SELECT {', '.join(select_cols)}
                        FROM FaturaBaslik fb
                        LEFT JOIN Musteriler m ON {mkod_join}
                        WHERE fb.{b_meta['id']} = ?""",
                    (fatura_id,)
                ).fetchone()

                if not musteri_bilgi and cari_unvan:
                    musteri_bilgi = cur.execute(
                        f"""SELECT {', '.join(select_cols)}
                            FROM Musteriler m
                            WHERE TRIM(m.Unvan) = ? COLLATE NOCASE LIMIT 1""",
                        (cari_unvan,)
                    ).fetchone()

                if musteri_bilgi:
                    keys = set(musteri_bilgi.keys())
                    if musteri_bilgi["CariKod"]:
                        cari_kod = str(musteri_bilgi["CariKod"])
                    if musteri_bilgi["Unvan"]:
                        cari_unvan = str(musteri_bilgi["Unvan"])

                    adres_parcalari = [
                        str(musteri_bilgi[col]).strip()
                        for col in ("Mahalle", "Cadde", "Sokak", "KapiNo", "Ilce", "Il")
                        if col in keys and musteri_bilgi[col] and str(musteri_bilgi[col]).strip() not in ("", "None")
                    ]
                    if adres_parcalari:
                        firma_adresi = ", ".join(adres_parcalari)

                    if "VergiDairesi" in keys and musteri_bilgi["VergiDairesi"] and str(musteri_bilgi["VergiDairesi"]).strip() not in ("", "None"):
                        cari_vergi_dairesi = str(musteri_bilgi["VergiDairesi"]).strip()
                    if "VergiNo" in keys and musteri_bilgi["VergiNo"] and str(musteri_bilgi["VergiNo"]).strip() not in ("", "None"):
                        cari_vergi_no = str(musteri_bilgi["VergiNo"]).strip()
        except Exception as e:
            self._mesaj_hata("Veritabanı okuma hatası", e)

        if not cari_kod:
            cari_kod = self.lineEdit_CariKod.text().strip()

        guvenli_firma = html_escape(cari_unvan) if cari_unvan else "Belirtilmemis"
        guvenli_adres = html_escape(firma_adresi) if firma_adresi else "Adres girilmemis"

        sol_stil = ParagraphStyle('SolStil', parent=styles['Normal'], fontName=font_adi, fontSize=9, leading=13, alignment=0)
        sag_stil = ParagraphStyle('SagStil', parent=styles['Normal'], fontName=font_adi, fontSize=10, leading=14, alignment=2)

        satici_ve_alici_bilgi = (
            "<b>AYHAN TİCARET / GRANİTAŞ</b><br/>"
            "Hürriyet 1. OSB Mah. 4. Cad. No:1<br/>"
            "Bilecik / Türkiye<br/>"
            "<b>Vergi Dairesi:</b> Merkez Vergi Dairesi<br/>"
            "<b>Vergi No:</b> 1234567890<br/>"
            "<br/>"
            f"<b>Alıcı (Müşteri):</b> {guvenli_firma} (Kod: {cari_kod})<br/>"
            f"<b>Müşteri Adresi:</b> {guvenli_adres}<br/>"
            f"<b>Vergi Dairesi:</b> {html_escape(cari_vergi_dairesi)}<br/>"
            f"<b>Vergi No:</b> {html_escape(cari_vergi_no)}"
        )

        tarih_tablo = Table([[
            Paragraph(satici_ve_alici_bilgi, sol_stil),
            Paragraph(f"<b>Belge No:</b> {fatura_no}<br/><b>Düzenleme Tarihi:</b> {islem_tarihi}<br/><b>Vade Tarihi:</b> {vade_tarihi}", sag_stil)
        ]], colWidths=[160*mm, 101*mm])

        tarih_tablo.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        elements.append(tarih_tablo)
        elements.append(Spacer(1, 15))

        faturasiz_isaretli_mi = getattr(self, "checkBox_faturasizSatis", None) and self.checkBox_faturasizSatis.isChecked()
        islem_turu_etiketi = "Faturasız Giriş" if faturasiz_isaretli_mi else "Alış Faturası"

        custom_title = ParagraphStyle('CustomTitle', parent=styles['Normal'], fontSize=14, alignment=1, fontName=font_adi, spaceAfter=10)
        baslik = Paragraph(f"<b>{islem_turu_etiketi}</b>", custom_title)
        elements.append(baslik)
        elements.append(Spacer(1, 10))

        tablo_verisi = [[
            "Stok Kodu", "Stok / Hizmet Adı", "Miktar", "Birim",
            "Birim Fiyat", "KDV %", "KDV Tutarı", "Satır Toplamı"
        ]]

        for row in range(self.tableWidget_detay.rowCount()):
            satir_elemanlari = []
            for col in range(8):
                item = self.tableWidget_detay.item(row, col)
                metin = item.text() if item else ""
                satir_elemanlari.append(metin)
            if any(satir_elemanlari):
                tablo_verisi.append(satir_elemanlari)

        col_w = [35*mm, 86*mm, 22*mm, 18*mm, 30*mm, 15*mm, 25*mm, 30*mm]
        hareket_tablo = Table(tablo_verisi, repeatRows=1, colWidths=col_w)
        hareket_tablo.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#2C3E50")),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, -1), font_adi),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('ALIGN', (2, 1), (-1, -1), 'RIGHT'),
            ('ALIGN', (0, 1), (0, -1), 'CENTER'),
            ('ALIGN', (3, 1), (3, -1), 'CENTER'),
        ]))
        elements.append(hareket_tablo)
        elements.append(Spacer(1, 15))

        alt_toplam_data = [
            ["Mal / Hizmet Toplamı", self.label_16.text()],
            ["Hesaplanan KDV", self.label_21.text()],
            ["Vergiler Dahil Toplam", self.label_22.text()],
            ["Ödenecek Tutar", self.label_23.text()]
        ]

        alt_tablo = Table(alt_toplam_data, colWidths=[55*mm, 45*mm])
        alt_tablo.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font_adi),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 0.3, colors.grey),
            ('BACKGROUND', (0, 3), (1, 3), colors.HexColor("#EBEDEF")),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
        ]))

        wrapper = Table([[alt_tablo]], colWidths=[doc.width])
        wrapper.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'RIGHT')]))
        elements.append(wrapper)

        try:
            doc.build(elements)
            if hasattr(os, "startfile"):
                os.startfile(pdf_path)
            else:
                QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(pdf_path))
            self.statusBar().showMessage(f"Fatura PDF raporu oluşturuldu: {pdf_path}", 8000)
        except Exception as exc:
            self._mesaj_hata("Hata", f"PDF Raporu oluşturulamadı:\n{str(exc)}")


FaturaGirisEkrani = Fatura_GirisEkrani


if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    try:
        pencere = FaturaGirisEkrani()
        pencere.show()
        sys.exit(app.exec_())
    except Exception as hata:
        QMessageBox.critical(None, "Uygulama başlatılamadı", str(hata))
        sys.exit(1)
