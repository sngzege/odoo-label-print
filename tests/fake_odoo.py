import base64
import copy
import io

from PIL import Image


def png(color=(200, 200, 200), size=(40, 60)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


M2O = "many2one"

BASE_DB = {
    "sale.order": {1: {"name": "S00001", "partner_id": [7, "Customer A"], "client_order_ref": "PO-0001"}},
    "stock.picking": {
        10: {"name": "WH/OUT/00001", "sale_id": [1, "S00001"], "partner_id": [7, "Customer A"],
             "group_id": [3, "S00001"], "state": "assigned", "picking_type_code": "outgoing",
             "x_order_no": "ORD-77"},
    },
    "stock.move.line": {
        100: {"product_id": [50, "Product A"], "lot_id": [80, "LOT-1"], "qty_done": 0,
              "product_uom_qty": 2.0, "product_uom_id": [1, "Units"], "picking_id": [10, "WH/OUT/00001"],
              "move_id": [200, "m"]},
    },
    "stock.move": {
        200: {"product_id": [50, "Product A"], "product_uom_qty": 2.0, "product_uom": [1, "Units"],
              "picking_id": [10, "WH/OUT/00001"], "state": "assigned"},
        201: {"product_id": [51, "Product B"], "product_uom_qty": 3.0, "product_uom": [1, "Units"],
              "picking_id": [10, "WH/OUT/00001"], "state": "confirmed"},
    },
    "product.product": {
        50: {"default_code": "P-0001", "name": "Product A", "barcode": False, "x_customer_code": "C-1",
             "image_256": png(), "image_1920": False},
        51: {"default_code": "P-0002", "name": "Product B", "barcode": "8690000000001", "x_customer_code": False,
             "image_256": False, "image_1920": False},
    },
    "stock.production.lot": {80: {"name": "LOT-1"}},
    "procurement.group": {3: {"name": "S00001"}},
    "print.product.label.template": {5: {"name": "Label 100x70"}},
    "ir.model.fields": {
        1: {"name": "product_id", "model": "print.product.label.line", "relation": "product.product", "ttype": M2O},
        2: {"name": "picking_id", "model": "print.product.label.line", "relation": "stock.picking", "ttype": M2O},
        3: {"name": "image_256", "model": "product.product", "relation": False, "ttype": "binary"},
        4: {"name": "default_code", "model": "product.product", "relation": False, "ttype": "char"},
        5: {"name": "x_customer_code", "model": "product.product", "relation": False, "ttype": "char"},
        6: {"name": "name", "model": "product.product", "relation": False, "ttype": "char"},
        7: {"name": "name", "model": "stock.picking", "relation": False, "ttype": "char"},
        8: {"name": "group_id", "model": "stock.picking", "relation": "procurement.group", "ttype": M2O},
        9: {"name": "x_order_no", "model": "stock.picking", "relation": False, "ttype": "char"},
        10: {"name": "barcode", "model": "product.product", "relation": False, "ttype": "char"},
        11: {"name": "production_id", "model": "print.product.label.line", "relation": "mrp.production",
             "ttype": M2O},
        12: {"name": "lot_producing_id", "model": "mrp.production", "relation": "stock.production.lot",
             "ttype": M2O},
    },
}


def _sec(seq, name, f=False, rf=False, widget=False, image=False, type_="field"):
    return {"template_id": [5, "Label"], "sequence": seq, "name": name, "type": type_,
            "field_id": f, "related_field_id": rf, "widget": widget, "image": image}


BASE_DB["print.product.label.section"] = {
    20: _sec(1, "Image", image=png((255, 0, 0)), type_="image"),
    21: _sec(2, "Image", image=png((0, 0, 255)), type_="image"),
    22: _sec(3, "Text: Product Label", type_="text"),
    23: _sec(4, "Product Image 256", [1, "Product"], [3, "Image 256"], widget="image"),
    24: _sec(5, "Product Internal Reference", [1, "Product"], [4, "Ref"]),
    25: _sec(6, "Product Customer Code", [1, "Product"], [5, "Cust"]),
    26: _sec(7, "Product Name", [1, "Product"], [6, "Name"]),
    27: _sec(8, "Picking Reference", [2, "Picking"], [7, "Ref"]),
    28: _sec(9, "Picking Group", [2, "Picking"], [8, "Group"]),
    29: _sec(10, "Picking Order No", [2, "Picking"], [9, "Order"]),
    30: _sec(11, "Product Barcode (widget: barcode)", [1, "Product"], [10, "Barcode"], widget="barcode"),
    31: _sec(12, "Product Barcode", [1, "Product"], [10, "Barcode"]),
    32: _sec(13, "Production Lot", [11, "Production"], [12, "Lot"]),
}

FIELDS = {
    "sale.order": {"name": {"type": "char"}, "client_order_ref": {"type": "char"}},
    "stock.picking": {"name": {"type": "char"}, "group_id": {"type": M2O, "relation": "procurement.group"},
                      "sale_id": {"type": M2O, "relation": "sale.order"}, "x_order_no": {"type": "char"}},
    "stock.move.line": {"lot_id": {"type": M2O, "relation": "stock.production.lot"}},
    "product.product": {"default_code": {"type": "char"}, "name": {"type": "char"},
                        "barcode": {"type": "char"}, "image_256": {"type": "binary"},
                        "image_1920": {"type": "binary"}, "x_customer_code": {"type": "char"}},
    "stock.production.lot": {"name": {"type": "char"}},
    "procurement.group": {"name": {"type": "char"}},
    "print.product.label.section": {
        "template_id": {"type": M2O, "relation": "print.product.label.template"},
        "sequence": {"type": "integer"}, "name": {"type": "char"}, "type": {"type": "selection"},
        "field_id": {"type": M2O, "relation": "ir.model.fields"},
        "related_field_id": {"type": M2O, "relation": "ir.model.fields"},
        "widget": {"type": "selection"}, "image": {"type": "binary"},
    },
}


def _match(rec, domain):
    for f, op, val in domain:
        v = rec.get(f)
        if isinstance(v, list) and v:
            v = v[0]
        if op == "=" and v != val:
            return False
        if op == "=ilike" and str(v or "").lower() != str(val).lower():
            return False
        if op == "!=" and v == val:
            return False
        if op == "in" and v not in val:
            return False
    return True


class FakeClient:
    db = "test"
    username = "user"

    def __init__(self):
        self.db_data = copy.deepcopy(BASE_DB)

    def search_read(self, model, domain, fields, limit=None, order=None):
        rows = [{"id": i, **r} for i, r in self.db_data.get(model, {}).items() if _match(r, domain)]
        if fields:
            rows = [{"id": r["id"], **{f: r.get(f, False) for f in fields}} for r in rows]
        return rows[:limit] if limit else rows

    def read(self, model, ids, fields):
        return [{"id": i, **{f: self.db_data[model][i].get(f, False) for f in fields}} for i in ids]

    def call(self, model, method, *args, **kw):
        if method == "search":
            return [r["id"] for r in self.search_read(model, args[0], [])]
        raise NotImplementedError(method)

    def fields(self, model):
        return FIELDS.get(model, {})
