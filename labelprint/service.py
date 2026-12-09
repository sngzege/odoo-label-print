import base64
import re
import tempfile
from datetime import date, datetime
from pathlib import Path

from .discover import list_templates, scan_template
from .odoo import OdooClient
from .orders import FieldResolver, LabelLine, collect_lines, find_order
from . import symbols
from .render import TemplateRenderer
from .settings import Settings, user_dir
from .template import (SPECIAL_FIELDS, LabelTemplate, TemplateStore, default_template, split_paths,
                       template_from_scan)


def picking_types(st: Settings) -> list[str]:
    raw = st.get("source", "picking_types").lower()
    if raw in ("", "all"):
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def load_order(client: OdooClient, st: Settings, code: str):
    info = find_order(client, code, picking_types(st))
    lines = collect_lines(client, info, st.get("source", "default_copies") or "quantity")
    return info, lines


LEGACY_KEYS = ["reference", "customer_ref", "description", "transfer_ref", "po", "order_ref", "barcode", "lot",
               "image"]


def store(st: Settings) -> TemplateStore:
    try:
        return TemplateStore(st.template_dir())
    except OSError:
        return TemplateStore(user_dir() / "templates")


def template_dir_ok(st: Settings) -> bool:
    try:
        TemplateStore(st.template_dir())
        return True
    except OSError:
        return False


def migrate_legacy(st: Settings, ts: TemplateStore) -> str:
    if st.get("template", "migrated") == "1" or not st.cp.has_section("fields"):
        return ""
    legacy = {k: st.cp.get("fields", k, fallback="").strip() for k in LEGACY_KEYS}
    st.set("template", "migrated", "1")
    if st.get("template", "scanned") != "1" or not any(legacy.values()):
        st.save()
        return ""
    tpl = default_template(ts.unique_name(st.get("template", "name") or "Ürün Etiketi 100x70"))
    title = st.cp.get("label", "title", fallback="").strip()
    for el in tpl.elements:
        key = el.get("key")
        if key in legacy and legacy[key]:
            el["field"] = ", ".join(p.strip() for p in re.split(r"[,|]", legacy[key]) if p.strip())
        elif key in ("logo_right", "logo_left"):
            raw = st.cp.get("label", key, fallback="").strip()
            path = Path(raw) if raw and Path(raw).is_absolute() else user_dir() / raw
            if raw and path.is_file():
                el["data"] = base64.b64encode(path.read_bytes()).decode()
        elif key == "title" and title:
            el["text"] = title
    ts.save(tpl)
    st.set("template", "active", tpl.name)
    st.set("template", "initialized", "1")
    st.save()
    return tpl.name


def ensure_templates(st: Settings) -> TemplateStore:
    ts = store(st)
    migrate_legacy(st, ts)
    if not ts.names():
        ts.save(default_template())
    if st.get("template", "active") not in ts.names():
        st.set("template", "active", ts.names()[0])
        st.save()
    return ts


def active_template(st: Settings) -> LabelTemplate:
    ts = ensure_templates(st)
    return ts.load(st.get("template", "active"))


def _special(path: str, line: LabelLine):
    if path == "today":
        return date.today()
    if path == "line.qty":
        return f"{line.qty:g}"
    if path == "line.uom":
        return line.uom
    return ""


def resolve(client: OdooClient, tpl: LabelTemplate, lines: list[LabelLine], errors: list | None = None) -> list[dict]:
    paths = tpl.field_paths()
    odoo_paths = {k: [p for p in v if p not in SPECIAL_FIELDS] for k, v in paths.items()}
    odoo_paths = {k: v for k, v in odoo_paths.items() if v}
    if odoo_paths and lines:
        fr = FieldResolver(client, strict=False)
        data = fr.resolve(lines, odoo_paths)
        if errors is not None:
            errors.extend(e for e in fr.errors if e not in errors)
    else:
        data = [{} for _ in lines]
    for line, d in zip(lines, data):
        for key, alternatives in paths.items():
            if d.get(key):
                continue
            for p in alternatives:
                if p in SPECIAL_FIELDS and _special(p, line):
                    d[key] = _special(p, line)
                    break
    return data


def check_template(client, tpl: LabelTemplate) -> dict[str, str]:
    out = {}
    fr = FieldResolver(client) if client is not None else None
    for el in tpl.elements:
        if el["type"] == "barcode" and el.get("text"):
            err = symbols.check(el["text"], el.get("symbology", "code128"))
            if err:
                out[el["id"]] = f"{err}: {el['text']}"
        if fr and el.get("field"):
            for p in split_paths(el["field"]):
                if p not in SPECIAL_FIELDS:
                    err = fr.check(p)
                    if err:
                        out[el["id"]] = err
                        break
    return out


def print_warnings(tpl: LabelTemplate, lines: list[LabelLine], data: list[dict]) -> list[str]:
    warnings = []
    ids = [el["id"] for el in tpl.elements if el["type"] == "image" and el.get("field") and not el.get("data")]
    if ids:
        missing = sorted({l.product_code or l.product_name for l, d in zip(lines, data)
                          if not any(d.get(i) for i in ids)})
        if missing:
            warnings.append("Görseli olmayan ürünler: " + ", ".join(missing[:15]) + (" ..." if len(missing) > 15 else ""))
    bad = []
    for el in tpl.elements:
        if el["type"] != "barcode":
            continue
        for l, d in zip(lines, data):
            value = str((d.get(el["id"]) if el.get("field") else "") or el.get("text", ""))
            err = symbols.check(value, el.get("symbology", "code128"))
            if err:
                bad.append(f"{l.product_code or l.product_name} ({value}): {err}")
    if bad:
        warnings.append("Barkodu basılamayacak ürünler, yerine yazı basılır:\n" + "\n".join(sorted(set(bad))[:15]))
    return warnings


def renderer(st: Settings, tpl: LabelTemplate, calibration: dict | None = None) -> TemplateRenderer:
    return TemplateRenderer(tpl, calibration or st.calibration(), st.get("label", "date_format") or "%d-%m-%Y")


def safe_name(code: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", code).strip("_") or "etiket"


def temp_path(code: str) -> Path:
    folder = Path(tempfile.gettempdir()) / "OdooLabelPrint"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{safe_name(code)}_{datetime.now():%Y%m%d_%H%M%S}.pdf"


def build_pdf(client, st: Settings, tpl: LabelTemplate, lines: list[LabelLine], out, data=None):
    errors: list[str] = []
    data = data if data is not None else resolve(client, tpl, lines, errors)
    pairs = [(l, d) for l, d in zip(lines, data) if l.selected and l.copies > 0]
    if not pairs:
        return 0, errors
    pages = renderer(st, tpl).render([(d, l.copies) for l, d in pairs], out)
    return pages, errors + print_warnings(tpl, [l for l, _ in pairs], [d for _, d in pairs])


def import_from_odoo(client: OdooClient, st: Settings, template_id: int) -> str:
    scan = scan_template(client, template_id)
    ts = store(st)
    tpl = template_from_scan(scan, ts.unique_name(scan.template_name))
    ts.save(tpl)
    return tpl.name


def first_run(client: OdooClient, st: Settings) -> str:
    ensure_templates(st)
    if st.get("template", "initialized") == "1":
        return ""
    st.set("template", "initialized", "1")
    st.save()
    try:
        templates = list_templates(client)
        if len(templates) != 1:
            return ""
        name = import_from_odoo(client, st, templates[0]["id"])
    except Exception:
        return ""
    st.set("template", "active", name)
    st.save()
    return name
