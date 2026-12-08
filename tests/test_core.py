import pytest
from reportlab.lib.units import mm

from labelprint import updater
from labelprint.discover import list_templates, scan_template
from labelprint.odoo import OdooError, normalize_url
from labelprint.orders import FieldResolver, collect_lines, find_order
from labelprint.render import LabelRenderer
from labelprint.service import apply_scan, build_pdf
from labelprint.settings import Settings
from tests.fake_odoo import FakeClient


@pytest.fixture
def st(tmp_path):
    return Settings(path=tmp_path / "settings.ini", base=tmp_path / "none.ini")


def _lines(c):
    return collect_lines(c, find_order(c, "S00001", ["outgoing"]))


def test_find_and_collect():
    c = FakeClient()
    info = find_order(c, "s00001", ["outgoing"])
    assert info.sale_id == 1 and info.picking_ids == [10]
    by_code = {l.product_code: l for l in _lines(c)}
    assert by_code["P-0001"].lot_name == "LOT-1" and by_code["P-0001"].copies == 2
    assert by_code["P-0002"].qty == 3 and by_code["P-0002"].lot_id is None


def test_find_by_picking_and_missing():
    c = FakeClient()
    assert find_order(c, "WH/OUT/00001", []).sale_id == 1
    with pytest.raises(OdooError):
        find_order(c, "XYZ", [])


def test_resolver_defaults(st):
    c = FakeClient()
    data = {d["reference"]: d for d in FieldResolver(c).resolve(_lines(c), st.field_paths())}
    a, b = data["P-0001"], data["P-0002"]
    assert a["barcode"] == "P-0001" and b["barcode"] == "8690000000001"
    assert a["po"] == "S00001" and a["order_ref"] == "PO-0001"
    assert a["transfer_ref"] == "WH/OUT/00001" and a["lot"] == "LOT-1" and a["image"]


def test_bad_field_path():
    c = FakeClient()
    with pytest.raises(OdooError, match="x_missing"):
        FieldResolver(c).resolve(_lines(c), {"customer_ref": ["product.x_missing"]})


def test_scan_template(tmp_path, st):
    c = FakeClient()
    assert list_templates(c)[0]["name"] == "Label 100x70"
    scan = scan_template(c, 5, tmp_path / "assets")
    assert scan.fields == {
        "image": "product.image_256, product.image_1920",
        "reference": "product.default_code",
        "customer_ref": "product.x_customer_code",
        "description": "product.name",
        "transfer_ref": "picking.name",
        "po": "picking.group_id",
        "order_ref": "picking.x_order_no",
        "barcode": "product.barcode, product.default_code",
    }
    assert scan.logos == ["logo_1.png", "logo_2.png"]
    assert (tmp_path / "assets" / "logo_1.png").exists()

    apply_scan(st, scan)
    assert st.get("label", "logo_right") == "assets/logo_1.png"
    data = FieldResolver(c).resolve(_lines(c), st.field_paths())
    a = next(d for d in data if d["reference"] == "P-0001")
    assert a["customer_ref"] == "C-1" and a["order_ref"] == "ORD-77"


def test_build_pdf(tmp_path, st):
    c = FakeClient()
    out = tmp_path / "x.pdf"
    pages, missing = build_pdf(c, st, _lines(c), out)
    assert pages == 5 and missing == ["P-0002"]
    assert out.stat().st_size > 1000


def test_build_pdf_selected_only(tmp_path, st):
    c = FakeClient()
    lines = _lines(c)
    for l in lines:
        l.selected = l.product_code == "P-0001"
    pages, _ = build_pdf(c, st, lines, tmp_path / "x.pdf")
    assert pages == 2


def test_calibration_page_and_transform(tmp_path):
    r = LabelRenderer(calibration={"width_mm": 102, "height_mm": 72, "offset_x_mm": 1.5,
                                   "offset_y_mm": -2, "scale_x_pct": 98, "scale_y_pct": 100})
    assert (r.page_w, r.page_h) == (102, 72)
    out = tmp_path / "c.pdf"
    assert r.render_test(out) == 1
    raw = out.read_bytes()
    assert f"{102 * mm:.4g}".encode()[:5] in raw


def test_settings_roundtrip(st):
    st.set("calibration", "offset_x_mm", "-1,5")
    st.save()
    again = Settings(path=st.path, base=st.path.parent / "none.ini")
    assert again.calibration()["offset_x_mm"] == -1.5
    assert again.calibration()["height_mm"] == 70


def test_misc():
    assert normalize_url("odoo.example.com/web#id=1") == "https://odoo.example.com"
    assert updater.is_newer("v1.0.1", "1.0.0") and not updater.is_newer("1.0.0", "1.0.0")
