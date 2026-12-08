import re
import tempfile
from datetime import datetime
from pathlib import Path

from .discover import ScanResult
from .odoo import OdooClient
from .orders import FieldResolver, LabelLine, collect_lines, find_order
from .render import LabelRenderer
from .settings import Settings


def picking_types(st: Settings) -> list[str]:
    raw = st.get("source", "picking_types").lower()
    if raw in ("", "all"):
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def load_order(client: OdooClient, st: Settings, code: str):
    info = find_order(client, code, picking_types(st))
    lines = collect_lines(client, info, st.get("source", "default_copies") or "quantity")
    return info, lines


def renderer(st: Settings, calibration: dict | None = None) -> LabelRenderer:
    return LabelRenderer(
        title=st.get("label", "title"),
        date_format=st.get("label", "date_format") or "%d-%m-%Y",
        logo_right=st.asset("logo_right"),
        logo_left=st.asset("logo_left"),
        calibration=calibration or st.calibration(),
    )


def safe_name(code: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", code).strip("_") or "etiket"


def temp_path(code: str) -> Path:
    folder = Path(tempfile.gettempdir()) / "OdooLabelPrint"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{safe_name(code)}_{datetime.now():%Y%m%d_%H%M%S}.pdf"


def build_pdf(client: OdooClient, st: Settings, lines: list[LabelLine], out: Path):
    """Seçili satırlar için PDF üretir. Dönüş: (sayfa sayısı, görseli olmayan ürünler)."""
    chosen = [l for l in lines if l.selected and l.copies > 0]
    if not chosen:
        return 0, []
    data = FieldResolver(client).resolve(chosen, st.field_paths())
    missing = sorted({l.product_code or l.product_name for l, d in zip(chosen, data) if not d.get("image")})
    pages = renderer(st).render([(d, l.copies) for l, d in zip(chosen, data)], out)
    return pages, missing


def apply_scan(st: Settings, scan: ScanResult) -> None:
    """Şablon taramasının sonucunu ayarlara yazar."""
    for key, path in scan.fields.items():
        st.set("fields", key, path)
    st.set("label", "logo_right", f"assets/{scan.logos[0]}" if scan.logos else "")
    st.set("label", "logo_left", f"assets/{scan.logos[1]}" if len(scan.logos) > 1 else "")
    st.set("template", "name", scan.template_name)
    st.set("template", "scanned", "1")
