import re
import tempfile
from datetime import date, datetime
from pathlib import Path

from .discover import list_templates, scan_template
from .odoo import OdooClient
from .orders import FieldResolver, LabelLine, collect_lines, find_order
from .render import TemplateRenderer
from .settings import Settings
from .template import SPECIAL_FIELDS, LabelTemplate, TemplateStore, default_template, template_from_scan


def picking_types(st: Settings) -> list[str]:
    raw = st.get("source", "picking_types").lower()
    if raw in ("", "all"):
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def load_order(client: OdooClient, st: Settings, code: str):
    info = find_order(client, code, picking_types(st))
    lines = collect_lines(client, info, st.get("source", "default_copies") or "quantity")
    return info, lines


def store(st: Settings) -> TemplateStore:
    return TemplateStore(st.template_dir())


def ensure_templates(st: Settings) -> TemplateStore:
    ts = store(st)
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


def resolve(client: OdooClient, tpl: LabelTemplate, lines: list[LabelLine]) -> list[dict]:
    paths = tpl.field_paths()
    odoo_paths = {k: [p for p in v if p not in SPECIAL_FIELDS] for k, v in paths.items()}
    odoo_paths = {k: v for k, v in odoo_paths.items() if v}
    data = FieldResolver(client).resolve(lines, odoo_paths) if odoo_paths and lines else [{} for _ in lines]
    for line, d in zip(lines, data):
        for key, alternatives in paths.items():
            if d.get(key):
                continue
            for p in alternatives:
                if p in SPECIAL_FIELDS and _special(p, line):
                    d[key] = _special(p, line)
                    break
    return data


def missing_images(tpl: LabelTemplate, lines: list[LabelLine], data: list[dict]) -> list[str]:
    ids = [el["id"] for el in tpl.elements if el["type"] == "image" and el.get("field") and not el.get("data")]
    if not ids:
        return []
    return sorted({l.product_code or l.product_name for l, d in zip(lines, data) if not any(d.get(i) for i in ids)})


def renderer(st: Settings, tpl: LabelTemplate, calibration: dict | None = None) -> TemplateRenderer:
    return TemplateRenderer(tpl, calibration or st.calibration(), st.get("label", "date_format") or "%d-%m-%Y")


def safe_name(code: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", code).strip("_") or "etiket"


def temp_path(code: str) -> Path:
    folder = Path(tempfile.gettempdir()) / "OdooLabelPrint"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{safe_name(code)}_{datetime.now():%Y%m%d_%H%M%S}.pdf"


def build_pdf(client, st: Settings, tpl: LabelTemplate, lines: list[LabelLine], out, data=None):
    data = data if data is not None else resolve(client, tpl, lines)
    pairs = [(l, d) for l, d in zip(lines, data) if l.selected and l.copies > 0]
    if not pairs:
        return 0, []
    pages = renderer(st, tpl).render([(d, l.copies) for l, d in pairs], out)
    return pages, missing_images(tpl, [l for l, _ in pairs], [d for _, d in pairs])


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
