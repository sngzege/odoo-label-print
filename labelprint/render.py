import base64
import io
from datetime import date
from pathlib import Path

from PIL import Image
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from . import symbols
from .template import LabelTemplate

FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
]

_FONTS = None
PT_MM = 25.4 / 72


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


def decode_image(b64):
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


def barcode_layout(el: dict, value: str):
    sym = el.get("symbology", "code128")
    text_h = el.get("font_size", 7) * PT_MM * 1.25 if el.get("show_text", True) and sym != "qr" else 0
    if sym == "qr":
        matrix = symbols.qr_matrix(value)
        side = min(el["w"], el["h"])
        cell = side / len(matrix)
        ox = el["x"] + (el["w"] - side) / 2
        oy = el["y"] + (el["h"] - side) / 2
        rects = [(ox + c * cell, oy + r * cell, cell, cell)
                 for r, row in enumerate(matrix) for c, dark in enumerate(row) if dark]
        return rects, None
    runs, total = symbols.bars(value, sym)
    module = min(el["w"] / total, 0.5)
    ox = el["x"] + (el["w"] - module * total) / 2
    bar_h = max(1.0, el["h"] - text_h)
    rects = [(ox + start * module, el["y"], width * module, bar_h) for start, width in runs]
    text = (symbols.human_text(value, sym), el["y"] + bar_h, text_h) if text_h else None
    return rects, text


class TemplateRenderer:
    def __init__(self, template: LabelTemplate, calibration: dict | None = None, date_format="%d-%m-%Y"):
        cal = calibration or {}
        self.t = template
        self.w = template.width_mm
        self.h = template.height_mm
        custom = str(cal.get("use_template_size", "1")) in ("0", "False", "false")
        self.page_w = float(cal.get("width_mm") or self.w) if custom else self.w
        self.page_h = float(cal.get("height_mm") or self.h) if custom else self.h
        self.offset_x = float(cal.get("offset_x_mm") or 0.0)
        self.offset_y = float(cal.get("offset_y_mm") or 0.0)
        self.scale_x = float(cal.get("scale_x_pct") or 100.0) / 100.0
        self.scale_y = float(cal.get("scale_y_pct") or 100.0) / 100.0
        self.date_format = date_format
        self.regular, self.bold = fonts()
        self._static = {}

    def _y(self, top_mm: float) -> float:
        return (self.h - top_mm) * mm

    def _fit(self, text, font, size, max_w):
        while size > 4 and pdfmetrics.stringWidth(text, font, size) > max_w * mm:
            size -= 0.25
        if pdfmetrics.stringWidth(text, font, size) > max_w * mm:
            while text and pdfmetrics.stringWidth(text + "…", font, size) > max_w * mm:
                text = text[:-1]
            text += "…"
        return text, size

    def _draw_text(self, c, el, text):
        if not text:
            return
        font = self.bold if el.get("bold") else self.regular
        size = float(el.get("font_size") or 8)
        pad = 0.6
        x, w, h = el["x"] + pad, max(1.0, el["w"] - 2 * pad), el["h"]
        align = el.get("align", "left")
        if el.get("wrap"):
            lines = []
            while True:
                lines = simpleSplit(text, font, size, w * mm)
                lead = size * 1.15
                max_lines = max(1, int((h - 0.8) * mm // lead))
                if len(lines) <= max_lines or size <= 4:
                    break
                size -= 0.25
            if len(lines) > max_lines:
                lines = lines[:max_lines]
                lines[-1] = self._fit(lines[-1] + "…", font, size, w)[0]
            block = len(lines) * lead / mm
        else:
            line, size = self._fit(text, font, size, w)
            lines, lead = [line], size * 1.15
            block = size * 0.72 / mm
        valign = el.get("valign", "middle")
        if valign == "top":
            top = el["y"] + 0.8
        elif valign == "bottom":
            top = el["y"] + h - block - 0.6
        else:
            top = el["y"] + (h - block) / 2
        c.setFont(font, size)
        y = top + size * 0.72 / mm
        for line in lines:
            if align == "right":
                c.drawRightString((x + w) * mm, self._y(y), line)
            elif align == "center":
                c.drawCentredString((x + w / 2) * mm, self._y(y), line)
            else:
                c.drawString(x * mm, self._y(y), line)
            y += lead / mm

    def _draw_image(self, c, el, img):
        if img is None:
            return
        iw, ih = img.size
        scale = min(el["w"] / iw, el["h"] / ih)
        dw, dh = iw * scale, ih * scale
        dx = el["x"] + (el["w"] - dw) / 2
        dy = el["y"] + (el["h"] - dh) / 2
        c.drawImage(ImageReader(img), dx * mm, self._y(dy + dh), dw * mm, dh * mm)

    def _draw_barcode(self, c, el, value):
        if not value:
            return
        try:
            rects, text = barcode_layout(el, value)
        except Exception:
            self._draw_text(c, dict(el, align="center", wrap=False), value)
            return
        c.setFillColorRGB(0, 0, 0)
        for x, y, w, h in rects:
            c.rect(x * mm, self._y(y + h), w * mm, h * mm, stroke=0, fill=1)
        if text:
            label, top, th = text
            self._draw_text(c, dict(el, y=top, h=th, align="center", wrap=False, valign="middle",
                                    bold=False), label)

    def value_for(self, el: dict, data: dict) -> str:
        if el["type"] == "text":
            return el.get("text", "")
        raw = data.get(el["id"], "") if el.get("field") else ""
        if el["type"] == "field":
            if isinstance(raw, date):
                raw = raw.strftime(self.date_format)
            return f"{el.get('prefix', '')}{raw}" if raw else ""
        if el["type"] == "barcode":
            return str(raw or el.get("text", ""))
        return raw

    def draw_label(self, c, data: dict):
        for el in self.t.elements:
            t = el["type"]
            c.setStrokeColorRGB(0, 0, 0)
            c.setFillColorRGB(0, 0, 0)
            if t == "rect":
                c.setLineWidth(float(el.get("line_width") or 0.25) * mm)
                c.rect(el["x"] * mm, self._y(el["y"] + el["h"]), el["w"] * mm, el["h"] * mm,
                       stroke=1, fill=1 if el.get("fill") else 0)
            elif t == "line":
                c.setLineWidth(float(el.get("line_width") or 0.25) * mm)
                c.line(el["x"] * mm, self._y(el["y"]), (el["x"] + el["w"]) * mm, self._y(el["y"] + el["h"]))
            elif t in ("text", "field"):
                if el.get("border"):
                    c.setLineWidth(0.25 * mm)
                    c.rect(el["x"] * mm, self._y(el["y"] + el["h"]), el["w"] * mm, el["h"] * mm, stroke=1, fill=0)
                self._draw_text(c, el, self.value_for(el, data))
            elif t == "barcode":
                self._draw_barcode(c, el, self.value_for(el, data))
            elif t == "image":
                img = decode_image(data.get(el["id"])) if el.get("field") else None
                if img is None and el.get("data"):
                    if el["id"] not in self._static:
                        self._static[el["id"]] = decode_image(el["data"])
                    img = self._static[el["id"]]
                self._draw_image(c, el, img)

    def _begin_page(self, c):
        c.saveState()
        c.translate(self.offset_x * mm, (self.page_h - self.offset_y - self.h * self.scale_y) * mm)
        c.scale(self.scale_x, self.scale_y)

    def _canvas(self, out, title):
        c = canvas.Canvas(out if isinstance(out, io.BytesIO) else str(out),
                          pagesize=(self.page_w * mm, self.page_h * mm))
        c.setTitle(title)
        return c

    def render(self, labels: list[tuple[dict, int]], out) -> int:
        c = self._canvas(out, self.t.name)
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

    def render_bytes(self, data: dict) -> bytes:
        buf = io.BytesIO()
        self.render([(data, 1)], buf)
        return buf.getvalue()

    def render_test(self, out) -> int:
        c = self._canvas(out, "Kalibrasyon")
        self._begin_page(c)
        c.setLineWidth(0.2 * mm)
        c.rect(1 * mm, self._y(self.h - 1), (self.w - 2) * mm, (self.h - 2) * mm, stroke=1, fill=0)
        cx, cy = self.w / 2, self.h / 2
        c.line((cx - 5) * mm, self._y(cy), (cx + 5) * mm, self._y(cy))
        c.line(cx * mm, self._y(cy - 5), cx * mm, self._y(cy + 5))
        c.setFont(self.regular, 5)
        for x in range(0, int(self.w) + 1, 5):
            tick = 3 if x % 10 == 0 else 1.5
            c.line(x * mm, self._y(1), x * mm, self._y(1 + tick))
            if x % 10 == 0 and 0 < x < self.w:
                c.drawCentredString(x * mm, self._y(1 + tick + 2), str(x))
        for y in range(0, int(self.h) + 1, 5):
            tick = 3 if y % 10 == 0 else 1.5
            c.line(1 * mm, self._y(y), (1 + tick) * mm, self._y(y))
            if y % 10 == 0 and 0 < y < self.h:
                c.drawString((1 + tick + 0.8) * mm, self._y(y + 0.6), str(y))
        info = [
            f"Etiket: {self.w:g} x {self.h:g} mm  |  Sayfa: {self.page_w:g} x {self.page_h:g} mm",
            f"Kaydırma X/Y: {self.offset_x:g} / {self.offset_y:g} mm",
            f"Ölçek X/Y: %{self.scale_x * 100:g} / %{self.scale_y * 100:g}",
        ]
        c.setFont(self.regular, 6.5)
        for i, line in enumerate(info):
            c.drawCentredString(cx * mm, self._y(cy + 9 + i * 3.2), line)
        c.restoreState()
        c.showPage()
        c.save()
        return 1
