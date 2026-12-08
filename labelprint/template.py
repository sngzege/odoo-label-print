import copy
import json
import re
import uuid
from pathlib import Path

ELEMENT_TYPES = {
    "text": "Metin",
    "field": "Değişken",
    "barcode": "Barkod",
    "image": "Görsel",
    "rect": "Kutu",
    "line": "Çizgi",
}

SPECIAL_FIELDS = {
    "today": "Yazdırma tarihi",
    "line.qty": "Miktar",
    "line.uom": "Birim",
}

ROOT_LABELS = {
    "product": "Ürün",
    "picking": "Transfer",
    "sale": "Satış Siparişi",
    "lot": "Lot/Seri",
}

DEFAULTS = {
    "text": {"text": "Metin", "font_size": 8, "bold": False, "align": "left", "valign": "middle",
             "wrap": False, "border": False},
    "field": {"field": "", "prefix": "", "font_size": 8, "bold": False, "align": "left", "valign": "middle",
              "wrap": False, "border": False},
    "barcode": {"field": "", "text": "", "symbology": "code128", "show_text": True, "font_size": 7},
    "image": {"field": "", "data": ""},
    "rect": {"line_width": 0.25, "fill": False},
    "line": {"line_width": 0.25},
}

DEFAULT_SIZE = {"text": (30, 6), "field": (40, 6), "barcode": (45, 14), "image": (20, 20),
                "rect": (30, 15), "line": (30, 0)}


def new_element(etype: str, x: float, y: float, w: float | None = None, h: float | None = None, **props) -> dict:
    dw, dh = DEFAULT_SIZE[etype]
    if etype == "barcode" and props.get("symbology") == "qr":
        dw, dh = 18, 18
    el = {"id": uuid.uuid4().hex[:8], "type": etype, "x": x, "y": y,
          "w": dw if w is None else w, "h": dh if h is None else h}
    el.update(copy.deepcopy(DEFAULTS[etype]))
    el.update(props)
    return el


def split_paths(raw: str) -> list[str]:
    return [p.strip() for p in re.split(r"[,|]", raw or "") if p.strip()]


class LabelTemplate:
    def __init__(self, name: str, width_mm: float = 100.0, height_mm: float = 70.0, elements=None):
        self.name = name
        self.width_mm = float(width_mm)
        self.height_mm = float(height_mm)
        self.elements: list[dict] = elements or []

    def to_dict(self) -> dict:
        return {"name": self.name, "width_mm": self.width_mm, "height_mm": self.height_mm,
                "elements": self.elements, "format": 1}

    @classmethod
    def from_dict(cls, d: dict) -> "LabelTemplate":
        elements = []
        for el in d.get("elements", []):
            if el.get("type") not in ELEMENT_TYPES:
                continue
            full = copy.deepcopy(DEFAULTS[el["type"]])
            full.update(el)
            full.setdefault("id", uuid.uuid4().hex[:8])
            elements.append(full)
        return cls(d.get("name") or "Şablon", d.get("width_mm", 100), d.get("height_mm", 70), elements)

    def copy(self, name: str | None = None) -> "LabelTemplate":
        t = LabelTemplate.from_dict(copy.deepcopy(self.to_dict()))
        if name:
            t.name = name
        return t

    def field_paths(self) -> dict[str, list[str]]:
        out = {}
        for el in self.elements:
            if el["type"] in ("field", "barcode", "image") and el.get("field"):
                out[el["id"]] = split_paths(el["field"])
        return out


def slug(name: str) -> str:
    table = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", name.translate(table)).strip("_")
    return s or "sablon"


class TemplateStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def _path(self, name: str) -> Path:
        return self.folder / f"{slug(name)}.json"

    def names(self) -> list[str]:
        out = []
        for p in sorted(self.folder.glob("*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")).get("name") or p.stem)
            except (OSError, ValueError):
                continue
        return sorted(out, key=str.lower)

    def load(self, name: str) -> LabelTemplate:
        for p in self.folder.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("name") == name:
                return LabelTemplate.from_dict(d)
        raise KeyError(name)

    def exists(self, name: str) -> bool:
        return name in self.names()

    def save(self, tpl: LabelTemplate, old_name: str | None = None) -> None:
        if old_name and old_name != tpl.name:
            self.delete(old_name)
        self._path(tpl.name).write_text(json.dumps(tpl.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    def delete(self, name: str) -> None:
        for p in self.folder.glob("*.json"):
            try:
                if json.loads(p.read_text(encoding="utf-8")).get("name") == name:
                    p.unlink()
            except (OSError, ValueError):
                continue

    def import_file(self, path: Path) -> LabelTemplate:
        tpl = LabelTemplate.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        self.save(tpl)
        return tpl

    def export_file(self, name: str, path: Path) -> None:
        Path(path).write_text(json.dumps(self.load(name).to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    def unique_name(self, base: str) -> str:
        names, name, i = set(self.names()), base, 2
        while name in names:
            name = f"{base} ({i})"
            i += 1
        return name


def default_template(name: str = "Ürün Etiketi 100x70") -> LabelTemplate:
    e = new_element
    tx, tw, vx, vw = 30.4, 68.6, 47.4, 50.0
    els = [
        e("text", 2.5, 1.5, 40, 9, text="Product Label", font_size=9, bold=True, key="title"),
        e("image", 70.5, 3.25, 26, 5.5, key="logo_right"),
        e("image", 58.5, 3.25, 9, 5.5, key="logo_left"),
        e("image", 2, 11.5, 27.4, 31, field="product.image_256, product.image_1920", key="image"),
        e("rect", tx, 10.5, tw, 40),
        e("line", tx, 17.5, tw, 0),
        e("line", tx, 23.5, tw, 0),
        e("line", tx, 36.5, tw, 0),
        e("line", tx, 43.5, tw, 0),
        e("text", 31.6, 10.5, 15.5, 7, text="Reference:", font_size=6.5, bold=True),
        e("field", vx, 10.5, vw, 7, field="product.default_code", font_size=7.5, key="reference"),
        e("text", 31.6, 17.5, 15.5, 6, text="Customer Ref:", font_size=5.5, bold=True),
        e("field", vx, 17.5, vw, 6, field="", font_size=6.5, key="customer_ref"),
        e("text", 31.6, 23.5, 15.5, 5.5, text="Description:", font_size=5.5, bold=True),
        e("field", vx, 23.5, vw, 13, field="product.name", font_size=6.5, wrap=True, valign="top",
          key="description"),
        e("text", 31.6, 36.5, 15.5, 7, text="Transfer Ref:", font_size=5.5, bold=True),
        e("field", vx, 36.5, vw, 7, field="picking.name", font_size=6.5, key="transfer_ref"),
        e("rect", 1, 43.5, 29.4, 7),
        e("text", 2.2, 43.5, 6, 7, text="PO:", font_size=7, bold=True),
        e("field", 8, 43.5, 21.4, 7, field="picking.group_id", font_size=6.5, key="po"),
        e("text", 31.6, 43.5, 15.5, 7, text="Order Ref:", font_size=5.5, bold=True),
        e("field", vx, 43.5, vw, 7, field="sale.client_order_ref", font_size=6.5, key="order_ref"),
        e("barcode", 3, 51.7, 45, 13.4, field="product.barcode, product.default_code", key="barcode"),
        e("text", 53, 51.5, 12, 6, text="Date:", font_size=7),
        e("field", 65, 51.5, 32, 6, field="today", font_size=7, align="right"),
        e("field", 53, 57.5, 44, 5, field="lot.name", prefix="Lot/Seri: ", font_size=6.5, align="right",
          key="lot"),
    ]
    return LabelTemplate(name, 100, 70, els)


def template_from_scan(scan, name: str | None = None) -> LabelTemplate:
    tpl = default_template(name or scan.template_name)
    logos = list(scan.logos)
    for el in tpl.elements:
        key = el.get("key")
        if key in scan.fields:
            el["field"] = scan.fields[key]
        elif key == "logo_right" and logos:
            el["data"] = logos[0]
        elif key == "logo_left" and len(logos) > 1:
            el["data"] = logos[1]
    return tpl
