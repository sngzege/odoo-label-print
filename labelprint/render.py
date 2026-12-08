import base64
import io
from datetime import date
from pathlib import Path

from PIL import Image
from reportlab.graphics.barcode import code128
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
]

_FONTS = None


def fonts() -> tuple[str, str]:
    global _FONTS
    if _FONTS:
        return _FONTS
    for regular, bold in FONT_CANDIDATES:
        if Path(regular).exists() and Path(bold).exists():
            pdfmetrics.registerFont(TTFont("LabelSans", regular))
            pdfmetrics.registerFont(TTFont("LabelSans-Bold", bold))
            _FONTS = ("LabelSans", "LabelSans-Bold")
            return _FONTS
    _FONTS = ("Helvetica", "Helvetica-Bold")
    return _FONTS


# Layout in mm, origin top-left, designed for a 100 x 70 mm label.
LAYOUT_W = 100.0
LAYOUT_H = 70.0
PAD_X = 1.0
TOP = 1.5
HEADER_H = 9.0
IMG_W_RATIO = 0.30
ROWS = [("reference", "Reference:", 7.0), ("customer_ref", "Customer Ref:", 6.0),
        ("description", "Description:", 13.0), ("transfer_ref", "Transfer Ref:", 7.0)]
PO_ROW_H = 7.0
BARCODE_BAND_H = 13.0
LOT_ROW_H = 5.0
LABEL_COL_W = 17.0
LINE_W = 0.25


def _decode_image(b64: str | bytes | None):
    if not b64:
        return None
    try:
        raw = base64.b64decode(b64) if isinstance(b64, str) else b64
        img = Image.open(io.BytesIO(raw))
        img.load()
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
        return img
    except Exception:
        return None


def _load_file_image(path: Path | None):
    if not path or not path.exists():
        return None
    return _decode_image(path.read_bytes())


class LabelRenderer:
    def __init__(self, title="Product Label", date_format="%d-%m-%Y",
                 logo_right: Path | None = None, logo_left: Path | None = None,
                 calibration: dict | None = None):
        cal = calibration or {}
        self.w = LAYOUT_W
        self.h = LAYOUT_H
        self.page_w = float(cal.get("width_mm") or 100.0)
        self.page_h = float(cal.get("height_mm") or 70.0)
        self.offset_x = float(cal.get("offset_x_mm") or 0.0)
        self.offset_y = float(cal.get("offset_y_mm") or 0.0)
        self.scale_x = float(cal.get("scale_x_pct") or 100.0) / 100.0
        self.scale_y = float(cal.get("scale_y_pct") or 100.0) / 100.0
        self.title = title
        self.date_format = date_format
        self.regular, self.bold = fonts()
        self.logo_right = _load_file_image(logo_right)
        self.logo_left = _load_file_image(logo_left)

    # helpers ---------------------------------------------------------------
    def _y(self, top_mm: float) -> float:
        return (self.h - top_mm) * mm

    def _fit_font(self, text, font, size, max_w_mm, min_size=4.5):
        while size > min_size and pdfmetrics.stringWidth(text, font, size) > max_w_mm * mm:
            size -= 0.25
        if pdfmetrics.stringWidth(text, font, size) > max_w_mm * mm:
            while text and pdfmetrics.stringWidth(text + "…", font, size) > max_w_mm * mm:
                text = text[:-1]
            text += "…"
        return text, size

    def _text(self, c, text, x_mm, top_mm, h_mm, font, size, max_w_mm, align="left"):
        if not text:
            return
        text, size = self._fit_font(str(text), font, size, max_w_mm)
        baseline = top_mm + h_mm / 2 + size * 0.35 / mm
        c.setFont(font, size)
        if align == "right":
            c.drawRightString((x_mm + max_w_mm) * mm, self._y(baseline), text)
        elif align == "center":
            c.drawCentredString((x_mm + max_w_mm / 2) * mm, self._y(baseline), text)
        else:
            c.drawString(x_mm * mm, self._y(baseline), text)

    def _paragraph(self, c, text, x_mm, top_mm, h_mm, font, size, max_w_mm, pad_top_mm=1.6):
        if not text:
            return
        lead = size * 1.15
        while True:
            lines = simpleSplit(str(text), font, size, max_w_mm * mm)
            max_lines = max(1, int((h_mm - pad_top_mm) * mm // lead))
            if len(lines) <= max_lines or size <= 4.5:
                break
            size -= 0.25
            lead = size * 1.15
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            last = lines[-1]
            while last and pdfmetrics.stringWidth(last + "…", font, size) > max_w_mm * mm:
                last = last[:-1]
            lines[-1] = last + "…"
        c.setFont(font, size)
        y = top_mm + pad_top_mm + size * 0.75 / mm
        for line in lines:
            c.drawString(x_mm * mm, self._y(y), line)
            y += lead / mm

    def _image(self, c, img, x_mm, top_mm, w_mm, h_mm, align="center"):
        if img is None:
            return
        iw, ih = img.size
        scale = min(w_mm / iw, h_mm / ih)
        dw, dh = iw * scale, ih * scale
        if align == "right":
            dx = x_mm + w_mm - dw
        elif align == "left":
            dx = x_mm
        else:
            dx = x_mm + (w_mm - dw) / 2
        dy = top_mm + (h_mm - dh) / 2
        c.drawImage(ImageReader(img), dx * mm, self._y(dy + dh), dw * mm, dh * mm)

    def _rect(self, c, x_mm, top_mm, w_mm, h_mm):
        c.rect(x_mm * mm, self._y(top_mm + h_mm), w_mm * mm, h_mm * mm, stroke=1, fill=0)

    def _hline(self, c, x1_mm, x2_mm, top_mm):
        c.line(x1_mm * mm, self._y(top_mm), x2_mm * mm, self._y(top_mm))

    def _barcode(self, c, value, x_mm, top_mm, w_mm, h_mm):
        try:
            probe = code128.Code128(value, barWidth=1, barHeight=h_mm * mm, humanReadable=False, quiet=False)
            bw = (w_mm * mm) / probe.width
            bw = min(bw, 0.5 * mm)
            bc = code128.Code128(value, barWidth=bw, barHeight=h_mm * mm, humanReadable=False, quiet=False)
            dx = x_mm + (w_mm - bc.width / mm) / 2
            bc.drawOn(c, dx * mm, self._y(top_mm + h_mm))
            return True
        except Exception:
            return False

    # label -----------------------------------------------------------------
    def draw_label(self, c, d: dict):
        x0 = PAD_X
        cw = self.w - 2 * PAD_X
        c.setLineWidth(LINE_W * mm)

        # Header
        top = TOP
        self._text(c, self.title, x0 + 1.5, top, HEADER_H, self.bold, 9, 40)
        logo_w, ce_w, logo_h = 26.0, 9.0, 5.5
        right_x = x0 + cw - 1.5 - logo_w
        self._image(c, self.logo_right, right_x, top + (HEADER_H - logo_h) / 2, logo_w, logo_h, "right")
        ce_x = right_x - 3 - ce_w
        self._image(c, self.logo_left, ce_x, top + (HEADER_H - logo_h) / 2, ce_w, logo_h, "right")

        # Image + info table
        top += HEADER_H
        img_w = cw * IMG_W_RATIO
        tx = x0 + img_w
        tw = cw - img_w
        block_h = sum(r[2] for r in ROWS)
        self._image(c, _decode_image(d.get("image")), x0 + 1, top + 1, img_w - 2, block_h - 2)

        self._rect(c, tx, top, tw, block_h + PO_ROW_H)
        y = top
        vx = tx + LABEL_COL_W
        vw = tw - LABEL_COL_W - 1.5
        for key, caption, h in ROWS:
            if y > top:
                self._hline(c, tx, tx + tw, y)
            big = key == "reference"
            if key == "description":
                self._text(c, caption, tx + 1.2, y, 5.5, self.bold, 5.5, LABEL_COL_W - 1.5)
                self._paragraph(c, d.get(key, ""), vx, y, h, self.regular, 6.5, vw)
            else:
                self._text(c, caption, tx + 1.2, y, h, self.bold, 6.5 if big else 5.5, LABEL_COL_W - 1.5)
                self._text(c, d.get(key, ""), vx, y, h, self.regular, 7.5 if big else 6.5, vw)
            y += h

        # PO / Order Ref row
        self._hline(c, tx, tx + tw, y)
        self._rect(c, x0, y, img_w, PO_ROW_H)
        self._text(c, "PO:", x0 + 1.2, y, PO_ROW_H, self.bold, 7, 7)
        self._text(c, d.get("po", ""), x0 + 7, y, PO_ROW_H, self.regular, 6.5, img_w - 8)
        self._text(c, "Order Ref:", tx + 1.2, y, PO_ROW_H, self.bold, 5.5, LABEL_COL_W - 1.5)
        self._text(c, d.get("order_ref", ""), vx, y, PO_ROW_H, self.regular, 6.5, vw)
        y += PO_ROW_H

        # Barcode band
        bc_x, bc_w, bars_h = x0 + 2, 45.0, 10.0
        barcode = d.get("barcode", "")
        if barcode:
            ok = self._barcode(c, barcode, bc_x, y + 1.2, bc_w, bars_h)
            self._text(c, barcode, bc_x, y + 1.2 + bars_h, 3.4, self.regular, 7, bc_w, "center")
            if not ok:
                self._text(c, barcode, bc_x, y + 1.2, bars_h, self.bold, 9, bc_w, "center")
        dx = x0 + 52
        dval = d.get("date")
        dtext = dval.strftime(self.date_format) if isinstance(dval, date) else str(dval or "")
        self._text(c, "Date:", dx, y + 1, 6, self.regular, 7, 12)
        self._text(c, dtext, dx + 12, y + 1, 6, self.regular, 7, x0 + cw - 2 - dx - 12, "right")
        lot = d.get("lot", "")
        if lot:
            self._text(c, "Lot/Seri:", dx, y + 7, 5, self.regular, 6.5, 12)
            self._text(c, lot, dx + 12, y + 7, 5, self.regular, 6.5, x0 + cw - 2 - dx - 12, "right")

    def _begin_page(self, c):
        c.saveState()
        c.translate(self.offset_x * mm, (self.page_h - self.offset_y - LAYOUT_H * self.scale_y) * mm)
        c.scale(self.scale_x, self.scale_y)

    def _canvas(self, out_path, title):
        c = canvas.Canvas(str(out_path), pagesize=(self.page_w * mm, self.page_h * mm))
        c.setTitle(title)
        return c

    def render(self, labels: list[tuple[dict, int]], out_path: str | Path) -> int:
        c = self._canvas(out_path, "Etiket")
        pages = 0
        for data, copies in labels:
            for _ in range(max(0, int(copies))):
                self._begin_page(c)
                self.draw_label(c, data)
                c.restoreState()
                c.showPage()
                pages += 1
        if pages:
            c.save()
        return pages

    def render_test(self, out_path: str | Path) -> int:
        """Kalibrasyon etiketi: kenar çerçevesi, merkez işareti ve 5 mm cetvel."""
        c = self._canvas(out_path, "Kalibrasyon")
        self._begin_page(c)
        c.setLineWidth(0.2 * mm)
        self._rect(c, 1, 1, LAYOUT_W - 2, LAYOUT_H - 2)
        cx, cy = LAYOUT_W / 2, LAYOUT_H / 2
        self._hline(c, cx - 5, cx + 5, cy)
        c.line(cx * mm, self._y(cy - 5), cx * mm, self._y(cy + 5))
        c.setFont(self.regular, 5)
        for x in range(0, int(LAYOUT_W) + 1, 5):
            tick = 3 if x % 10 == 0 else 1.5
            c.line(x * mm, self._y(1), x * mm, self._y(1 + tick))
            if x % 10 == 0 and 0 < x < LAYOUT_W:
                c.drawCentredString(x * mm, self._y(1 + tick + 2), str(x))
        for y in range(0, int(LAYOUT_H) + 1, 5):
            tick = 3 if y % 10 == 0 else 1.5
            c.line(1 * mm, self._y(y), (1 + tick) * mm, self._y(y))
            if y % 10 == 0 and 0 < y < LAYOUT_H:
                c.drawString((1 + tick + 0.8) * mm, self._y(y + 0.6), str(y))
        info = [
            f"Sayfa: {self.page_w:g} x {self.page_h:g} mm",
            f"Kaydırma X/Y: {self.offset_x:g} / {self.offset_y:g} mm",
            f"Ölçek X/Y: %{self.scale_x * 100:g} / %{self.scale_y * 100:g}",
            "Çerçeve kenara 1 mm, merkez işareti",
            f"{cx:g} / {cy:g} mm konumunda olmalıdır.",
        ]
        c.setFont(self.regular, 6.5)
        for i, line in enumerate(info):
            c.drawCentredString(cx * mm, self._y(cy + 9 + i * 3.2), line)
        c.restoreState()
        c.showPage()
        c.save()
        return 1
