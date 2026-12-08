"""Odoo etiket şablonunu okuyarak alan eşleştirmesini ve logoları çıkarır."""
import base64
import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from .odoo import OdooClient, OdooError

TEMPLATE_MODEL = "print.product.label.template"
SECTION_MODEL = "print.product.label.section"
LINE_MODEL = "print.product.label.line"


@dataclass
class SectionInfo:
    sequence: int
    name: str
    path: str = ""
    key: str = ""
    image_file: str = ""


@dataclass
class ScanResult:
    template_id: int
    template_name: str
    fields: dict[str, str] = field(default_factory=dict)
    logos: list[str] = field(default_factory=list)
    sections: list[SectionInfo] = field(default_factory=list)


def list_templates(client: OdooClient) -> list[dict]:
    try:
        return client.search_read(TEMPLATE_MODEL, [], ["name"], order="name")
    except OdooError as e:
        raise OdooError(
            "Odoo'da etiket şablonu modülü (print.product.label.template) bulunamadı veya erişim yok.\n" + str(e)
        ) from e


def _root_for(model: str, lot_model: str) -> str | None:
    return {
        "product.product": "product",
        "stock.picking": "picking",
        "sale.order": "sale",
        lot_model: "lot",
    }.get(model or "")


def _classify(root: str, rest: list[str], last_ttype: str, is_image: bool, is_barcode: bool) -> str:
    last = rest[-1] if rest else ""
    if is_image or last_ttype == "binary":
        return "image" if root == "product" else ""
    if is_barcode:
        return "barcode"
    if root == "lot":
        return "lot"
    if root == "product":
        if last == "default_code":
            return "reference"
        if last in ("name", "display_name"):
            return "description"
        if last == "barcode":
            return ""
        return "customer_ref"
    if root == "picking":
        if rest == ["name"] or rest == ["display_name"]:
            return "transfer_ref"
        if rest[:1] == ["group_id"]:
            return "po"
        return "order_ref"
    if root == "sale":
        if last == "client_order_ref":
            return "order_ref"
        if rest == ["name"]:
            return "po"
        return "order_ref"
    return ""


def scan_template(client: OdooClient, template_id: int, asset_dir: Path) -> ScanResult:
    tpl = client.read(TEMPLATE_MODEL, [template_id], ["name"])
    if not tpl:
        raise OdooError(f"Şablon bulunamadı (id={template_id}).")
    result = ScanResult(template_id=template_id, template_name=tpl[0]["name"])

    sfields = client.fields(SECTION_MODEL)
    tpl_field = next((f for f, m in sfields.items()
                      if m["type"] == "many2one" and m.get("relation") == TEMPLATE_MODEL), "template_id")
    order = "sequence, id" if "sequence" in sfields else "id"
    sections = client.search_read(SECTION_MODEL, [(tpl_field, "=", template_id)], [], order=order)

    m2o_fields = [f for f, m in sfields.items() if m["type"] == "many2one" and m.get("relation") == "ir.model.fields"]
    bin_fields = [f for f, m in sfields.items() if m["type"] == "binary"]
    ids = {sec[f][0] for sec in sections for f in m2o_fields if sec.get(f)}
    imf = {r["id"]: r for r in client.read("ir.model.fields", list(ids), ["name", "model", "relation", "ttype"])}
    lot_model = client.fields("stock.move.line").get("lot_id", {}).get("relation", "stock.production.lot")

    asset_dir.mkdir(parents=True, exist_ok=True)
    for old in asset_dir.glob("logo_*.*"):
        old.unlink()

    for sec in sections:
        info = SectionInfo(sequence=sec.get("sequence") or 0, name=str(sec.get("name") or sec.get("display_name") or ""))
        result.sections.append(info)
        values = {str(v).lower() for v in sec.values() if isinstance(v, str) and len(v) < 40}
        links = [imf[sec[f][0]] for f in m2o_fields if sec.get(f) and sec[f][0] in imf]

        if not links:
            for f in bin_fields:
                if sec.get(f):
                    try:
                        raw = base64.b64decode(sec[f])
                        img = Image.open(io.BytesIO(raw))
                        fp = asset_dir / f"logo_{len(result.logos) + 1}.{(img.format or 'png').lower()}"
                        fp.write_bytes(raw)
                        result.logos.append(fp.name)
                        info.image_file = fp.name
                    except Exception:
                        pass
                    break
            continue

        chain, model = [], LINE_MODEL
        while True:
            nxt = next((l for l in links if l["model"] == model and l not in chain), None)
            if not nxt:
                break
            chain.append(nxt)
            model = nxt.get("relation") or ""
        if not chain:
            continue
        root = _root_for(chain[0].get("relation"), lot_model)
        rest = [l["name"] for l in chain[1:]]
        if root is None:
            info.path = "line." + ".".join(l["name"] for l in chain)
            continue
        if root == "picking" and rest[:1] == ["sale_id"] and len(rest) > 1:
            root, rest = "sale", rest[1:]
        if not rest:
            rest = ["name"] if root in ("lot", "picking") else ["display_name"]
        info.path = ".".join([root] + rest)
        last_ttype = chain[-1].get("ttype", "") if len(chain) > 1 else ""
        info.key = _classify(root, rest, last_ttype, "image" in values, "barcode" in values)

        if info.key and info.key not in result.fields:
            path = info.path
            if info.key == "image" and path.endswith(".image_256"):
                path += "|product.image_1920"
            if info.key == "barcode" and "default_code" not in path:
                path += "|product.default_code"
            result.fields[info.key] = path
    return result
