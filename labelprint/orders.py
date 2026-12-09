import math
from dataclasses import dataclass, field

from .odoo import OdooClient, OdooError


@dataclass
class OrderInfo:
    code: str
    sale_id: int | None = None
    sale_name: str = ""
    partner: str = ""
    picking_ids: list[int] = field(default_factory=list)


@dataclass
class LabelLine:
    product_id: int
    product_code: str
    product_name: str
    qty: float
    uom: str = ""
    picking_id: int | None = None
    picking_name: str = ""
    lot_id: int | None = None
    lot_name: str = ""
    sale_id: int | None = None
    copies: int = 1
    selected: bool = True


ROOT_MODELS = {
    "product": "product.product",
    "picking": "stock.picking",
    "sale": "sale.order",
}


def _m2o_id(v):
    return v[0] if v else None


def _m2o_name(v):
    return v[1] if v else ""


def find_order(client: OdooClient, code: str, picking_types: list[str]) -> OrderInfo:
    code = code.strip()
    if not code:
        raise OdooError("Sipariş veya transfer numarası girilmedi.")

    info = OrderInfo(code=code)
    sale = client.search_read("sale.order", [("name", "=ilike", code)], ["name", "partner_id"], limit=1)
    if not sale:
        sale = client.search_read(
            "sale.order", [("client_order_ref", "=ilike", code)], ["name", "partner_id"], limit=1
        )
    if sale:
        info.sale_id = sale[0]["id"]
        info.sale_name = sale[0]["name"]
        info.partner = _m2o_name(sale[0]["partner_id"])
        domain = [("sale_id", "=", info.sale_id), ("state", "!=", "cancel")]
        if picking_types:
            domain.append(("picking_type_code", "in", picking_types))
        info.picking_ids = client.call("stock.picking", "search", domain, order="id")
        return info

    picking = client.search_read(
        "stock.picking", [("name", "=ilike", code)], ["name", "sale_id", "partner_id"], limit=1
    )
    if picking:
        info.picking_ids = [picking[0]["id"]]
        info.sale_id = _m2o_id(picking[0].get("sale_id"))
        info.sale_name = _m2o_name(picking[0].get("sale_id"))
        info.partner = _m2o_name(picking[0]["partner_id"])
        return info

    raise OdooError(f"'{code}' numaralı satış siparişi veya transfer bulunamadı.")


def collect_lines(client: OdooClient, info: OrderInfo, default_copies: str = "quantity") -> list[LabelLine]:
    lines: dict[tuple, LabelLine] = {}

    def add(product, qty, uom, picking=None, lot=None):
        key = (_m2o_id(picking), _m2o_id(product), _m2o_id(lot))
        if key in lines:
            lines[key].qty += qty
            return
        lines[key] = LabelLine(
            product_id=_m2o_id(product),
            product_code="",
            product_name=_m2o_name(product),
            qty=qty,
            uom=_m2o_name(uom),
            picking_id=_m2o_id(picking),
            picking_name=_m2o_name(picking),
            lot_id=_m2o_id(lot),
            lot_name=_m2o_name(lot),
            sale_id=info.sale_id,
        )

    if info.picking_ids:
        mls = client.search_read(
            "stock.move.line",
            [("picking_id", "in", info.picking_ids)],
            ["product_id", "lot_id", "qty_done", "product_uom_qty", "product_uom_id", "picking_id", "move_id"],
            order="picking_id, id",
        )
        moves_with_ml = set()
        for ml in mls:
            qty = ml.get("qty_done") or ml.get("product_uom_qty") or 0
            add(ml["product_id"], qty, ml["product_uom_id"], ml["picking_id"], ml["lot_id"])
            if ml.get("move_id"):
                moves_with_ml.add(ml["move_id"][0])
        moves = client.search_read(
            "stock.move",
            [("picking_id", "in", info.picking_ids), ("state", "!=", "cancel")],
            ["product_id", "product_uom_qty", "product_uom", "picking_id"],
            order="picking_id, id",
        )
        for mv in moves:
            if mv["id"] not in moves_with_ml:
                add(mv["product_id"], mv["product_uom_qty"], mv["product_uom"], mv["picking_id"])
    elif info.sale_id:
        sols = client.search_read(
            "sale.order.line",
            [("order_id", "=", info.sale_id), ("display_type", "=", False), ("product_id", "!=", False)],
            ["product_id", "product_uom_qty", "product_uom"],
            order="sequence, id",
        )
        for sol in sols:
            add(sol["product_id"], sol["product_uom_qty"], sol["product_uom"])

    result = [l for l in lines.values() if l.product_id]
    if result:
        prods = client.read("product.product", list({l.product_id for l in result}), ["default_code", "name"])
        pmap = {p["id"]: p for p in prods}
        for l in result:
            p = pmap.get(l.product_id, {})
            l.product_code = p.get("default_code") or ""
            l.product_name = p.get("name") or l.product_name
            if default_copies == "quantity":
                l.copies = max(1, int(math.ceil(l.qty - 1e-9))) if l.qty > 0 else 1
            else:
                l.copies = 1
    return result


def _fmt(value, ftype: str) -> str:
    if value is False or value is None:
        return ""
    if ftype in ("many2one",) and isinstance(value, (list, tuple)):
        return str(value[1]) if len(value) > 1 else ""
    if ftype in ("one2many", "many2many") and isinstance(value, list):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


class FieldResolver:
    def __init__(self, client: OdooClient, lot_model: str | None = None, strict: bool = True):
        self.client = client
        self.strict = strict
        self.errors: list[str] = []
        self.roots = dict(ROOT_MODELS)
        if lot_model is None:
            lot_model = client.fields("stock.move.line").get("lot_id", {}).get("relation", "stock.production.lot")
        self.roots["lot"] = lot_model

    def check(self, path: str) -> str | None:
        parts = path.split(".")
        if parts[0] not in self.roots or len(parts) < 2:
            return f"Geçersiz alan: {path} (başlangıç: {', '.join(self.roots)})"
        model = self.roots[parts[0]]
        for n, fname in enumerate(parts[1:], start=1):
            meta = self.client.fields(model).get(fname)
            if meta is None:
                return f"Alan bulunamadı: {path} ({model}.{fname})"
            if n < len(parts) - 1:
                if meta["type"] not in ("many2one", "one2many", "many2many"):
                    return f"İlişkisel alan değil: {path} ({model}.{fname})"
                model = meta["relation"]
        return None

    def _walk(self, model: str, ids: set[int], chain: list[str]) -> dict[int, str]:
        ids = {i for i in ids if i}
        if not ids:
            return {}
        fname = chain[0]
        meta = self.client.fields(model)[fname]
        rows = {r["id"]: r[fname] for r in self.client.read(model, list(ids), [fname])}
        if len(chain) == 1:
            return {i: _fmt(v, meta["type"]) for i, v in rows.items()}
        link = {i: v[0] for i, v in rows.items() if v}
        sub = self._walk(meta["relation"], set(link.values()), chain[1:])
        return {i: sub.get(link[i], "") for i in rows if i in link}

    def resolve(self, lines: list[LabelLine], field_paths: dict[str, list[str]]) -> list[dict]:
        data = [{} for _ in lines]
        root_ids = {
            "product": [l.product_id for l in lines],
            "picking": [l.picking_id for l in lines],
            "lot": [l.lot_id for l in lines],
            "sale": [l.sale_id for l in lines],
        }
        for key, alternatives in field_paths.items():
            for path in alternatives:
                err = self.check(path)
                if err:
                    if self.strict:
                        raise OdooError(err)
                    if err not in self.errors:
                        self.errors.append(err)
                    continue
                pending = [i for i, d in enumerate(data) if not d.get(key)]
                if not pending:
                    break
                parts = path.split(".")
                ids = {root_ids[parts[0]][i] for i in pending}
                values = self._walk(self.roots[parts[0]], ids, parts[1:])
                for i in pending:
                    rid = root_ids[parts[0]][i]
                    if rid and values.get(rid):
                        data[i][key] = values[rid]
            for d in data:
                d.setdefault(key, "")
        return data
