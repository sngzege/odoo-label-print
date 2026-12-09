import json
from datetime import date

import pytest

from labelprint import symbols, updater
from labelprint.discover import list_templates, scan_template
from labelprint.odoo import OdooError, normalize_url
from labelprint.orders import FieldResolver, collect_lines, find_order
from labelprint.render import TemplateRenderer, barcode_layout
from labelprint import printing
from labelprint.service import build_pdf, check_template, ensure_templates, print_warnings, resolve
from labelprint.settings import Settings
from labelprint.template import (LabelTemplate, TemplateStore, default_template, new_element, split_paths,
                                 template_from_scan)
from tests.fake_odoo import FakeClient


@pytest.fixture
def st(tmp_path):
    s = Settings(path=tmp_path / "settings.ini", base=tmp_path / "none.ini")
    s.set("template", "folder", str(tmp_path / "templates"))
    return s


def _lines(c):
    return collect_lines(c, find_order(c, "S00001", ["outgoing"]))


def _by_key(tpl, data):
    return {el["key"]: data.get(el["id"]) for el in tpl.elements if el.get("key")}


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


def test_bad_field_path():
    c = FakeClient()
    with pytest.raises(OdooError, match="x_missing"):
        FieldResolver(c).resolve(_lines(c), {"k": ["product.x_missing"]})
    fr = FieldResolver(c, strict=False)
    data = fr.resolve(_lines(c), {"k": ["product.x_missing", "product.default_code"]})
    assert data[0]["k"] == "P-0001" and len(fr.errors) == 1
    assert fr.check("picking.group_id.name") is None
    assert "İlişkisel" in fr.check("product.name.x")
    assert "Geçersiz" in fr.check("foo.bar")


def test_bad_path_does_not_stop_printing(tmp_path, st):
    c = FakeClient()
    tpl = default_template()
    next(el for el in tpl.elements if el.get("key") == "customer_ref")["field"] = "product.x_wrong"
    pages, warnings = build_pdf(c, st, tpl, _lines(c), tmp_path / "x.pdf")
    assert pages == 5 and any("x_wrong" in w for w in warnings)
    assert "x_wrong" in list(check_template(c, tpl).values())[0]


def test_resolve_default_template():
    c = FakeClient()
    tpl = default_template()
    lines = _lines(c)
    data = resolve(c, tpl, lines)
    codes = [l.product_code for l in lines]
    a = _by_key(tpl, data[codes.index("P-0001")])
    b = _by_key(tpl, data[codes.index("P-0002")])
    assert a["reference"] == "P-0001" and a["barcode"] == "P-0001" and b["barcode"] == "8690000000001"
    assert a["po"] == "S00001" and a["order_ref"] == "PO-0001" and a["transfer_ref"] == "WH/OUT/00001"
    assert a["lot"] == "LOT-1" and a["image"]
    today_el = next(el for el in tpl.elements if el.get("field") == "today")
    assert data[0][today_el["id"]] == date.today()


def test_special_fields():
    c = FakeClient()
    tpl = LabelTemplate("t", 50, 30, [new_element("field", 0, 0, field="line.qty"),
                                      new_element("field", 0, 6, field="line.uom")])
    data = resolve(c, tpl, _lines(c))
    assert [data[0][el["id"]] for el in tpl.elements] == ["2", "Units"]


def test_scan_to_template():
    c = FakeClient()
    assert list_templates(c)[0]["name"] == "Label 100x70"
    scan = scan_template(c, 5)
    assert scan.fields["customer_ref"] == "product.x_customer_code"
    assert scan.fields["order_ref"] == "picking.x_order_no"
    assert scan.fields["barcode"] == "product.barcode, product.default_code"
    assert len(scan.logos) == 2
    tpl = template_from_scan(scan)
    els = {el.get("key"): el for el in tpl.elements}
    assert els["logo_right"]["data"] == scan.logos[0] and els["logo_left"]["data"] == scan.logos[1]
    a = _by_key(tpl, resolve(c, tpl, _lines(c))[0])
    assert a["customer_ref"] == "C-1" and a["order_ref"] == "ORD-77"


def test_build_pdf(tmp_path, st):
    c = FakeClient()
    tpl = default_template()
    lines = _lines(c)
    pages, warnings = build_pdf(c, st, tpl, lines, tmp_path / "x.pdf")
    assert pages == 5 and warnings == ["Görseli olmayan ürünler: P-0002"]
    for l in lines:
        l.selected = l.product_code == "P-0001"
    pages, _ = build_pdf(c, st, tpl, lines, tmp_path / "y.pdf")
    assert pages == 2


def test_store(tmp_path):
    ts = TemplateStore(tmp_path / "t")
    tpl = default_template("Şablon A")
    ts.save(tpl)
    assert ts.names() == ["Şablon A"] and (tmp_path / "t" / "Sablon_A.json").exists()
    loaded = ts.load("Şablon A")
    assert loaded.to_dict() == tpl.to_dict()
    loaded.name = "B"
    ts.save(loaded, "Şablon A")
    assert ts.names() == ["B"]
    assert ts.unique_name("B") == "B (2)"
    ts.export_file("B", tmp_path / "b.json")
    ts.delete("B")
    assert ts.names() == []
    assert ts.import_file(tmp_path / "b.json").name == "B"


def test_from_dict_tolerant():
    d = {"name": "x", "width_mm": 50, "height_mm": 30,
         "elements": [{"type": "unknown"}, {"type": "text", "x": 1, "y": 1, "w": 5, "h": 5}]}
    t = LabelTemplate.from_dict(json.loads(json.dumps(d)))
    assert len(t.elements) == 1 and t.elements[0]["font_size"] == 8 and t.elements[0]["id"]


def test_ensure_templates(st):
    ts = ensure_templates(st)
    assert ts.names() and st.get("template", "active") == ts.names()[0]


def test_symbols():
    assert symbols.ean13_digits("869000000000") == "8690000000005"
    assert symbols.ean13_digits("8690000000004") is None
    runs, total = symbols.ean13_bars("8690000000005")
    assert total == 95 and runs[0] == (0, 1)
    runs, total = symbols.code128_bars("P-0001")
    assert total > 40 and runs
    assert len(symbols.qr_matrix("P-0001")) == 21
    el = new_element("barcode", 0, 0, 40, 12)
    rects, text = barcode_layout(el, "P-0001")
    assert rects and text[0] == "P-0001"
    assert all(0 <= r[0] and r[0] + r[2] <= 40.01 for r in rects)
    qr = new_element("barcode", 0, 0, 20, 10, symbology="qr")
    rects, text = barcode_layout(qr, "X")
    assert text is None and max(r[1] + r[3] for r in rects) <= 10.01


def test_renderer_sizes(tmp_path):
    tpl = LabelTemplate("t", 60, 40, [new_element("rect", 1, 1, 58, 38)])
    r = TemplateRenderer(tpl, {"use_template_size": "1", "width_mm": 100, "height_mm": 70})
    assert (r.page_w, r.page_h) == (60, 40)
    r = TemplateRenderer(tpl, {"use_template_size": "0", "width_mm": 62, "height_mm": 42, "offset_x_mm": 1})
    assert (r.page_w, r.page_h) == (62, 42)
    assert r.render_test(tmp_path / "c.pdf") == 1
    assert r.render_bytes({}).startswith(b"%PDF")


def test_settings_roundtrip(st):
    st.set("calibration", "offset_x_mm", "-1,5")
    st.save()
    again = Settings(path=st.path, base=st.path.parent / "none.ini")
    assert again.calibration()["offset_x_mm"] == -1.5 and again.calibration()["height_mm"] == 70


def test_misc():
    assert split_paths("a.b, c.d|e.f") == ["a.b", "c.d", "e.f"]
    assert normalize_url("odoo.example.com/web#id=1") == "https://odoo.example.com"
    assert updater.is_newer("v1.0.1", "1.0.0") and not updater.is_newer("1.0.0", "1.0.0")


def test_barcode_checks():
    assert symbols.check("P-0001", "code128") is None
    assert symbols.check("Ürün", "code128")
    assert symbols.check("123", "ean13") and symbols.check("869000000000", "ean13") is None
    tpl = LabelTemplate("t", 50, 30, [new_element("barcode", 0, 0, field="product.name", symbology="ean13")])
    c = FakeClient()
    lines = _lines(c)
    warnings = print_warnings(tpl, lines, resolve(c, tpl, lines))
    assert len(warnings) == 1 and "EAN-13" in warnings[0]
    tpl.elements[0].update(field="", text="Ş-1", symbology="code128")
    assert check_template(None, tpl)


def test_migrate_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from labelprint.settings import user_dir
    (user_dir() / "assets").mkdir(parents=True, exist_ok=True)
    from tests.fake_odoo import png
    import base64
    (user_dir() / "assets" / "logo_1.png").write_bytes(base64.b64decode(png()))
    ini = tmp_path / "settings.ini"
    ini.write_text("[template]\nname = Eski Etiket\nscanned = 1\n[fields]\ncustomer_ref = product.x_customer_code\n"
                   "order_ref = picking.x_order_no|sale.client_order_ref\n[label]\nlogo_right = assets/logo_1.png\n"
                   "title = Etiket\n", encoding="utf-8")
    st = Settings(path=ini, base=tmp_path / "none.ini")
    ts = ensure_templates(st)
    assert ts.names() == ["Eski Etiket"] and st.get("template", "active") == "Eski Etiket"
    els = {el.get("key"): el for el in ts.load("Eski Etiket").elements}
    assert els["customer_ref"]["field"] == "product.x_customer_code"
    assert els["order_ref"]["field"] == "picking.x_order_no, sale.client_order_ref"
    assert els["logo_right"]["data"] and els["title"]["text"] == "Etiket"
    assert st.get("template", "initialized") == "1"
    ensure_templates(Settings(path=ini, base=tmp_path / "none.ini"))
    assert ts.names() == ["Eski Etiket"]


def test_printing_command(tmp_path, monkeypatch):
    exe = tmp_path / "SumatraPDF" / "SumatraPDF.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    monkeypatch.setattr(printing, "app_dir", lambda: tmp_path)
    assert printing.find_sumatra() == exe
    assert printing.find_sumatra(str(tmp_path / "none.exe")) == exe
    cmd = printing.sumatra_command(exe, tmp_path / "a.pdf", "Zebra")
    assert cmd[1:3] == ["-print-to", "Zebra"] and "noscale" in cmd
    assert printing.sumatra_command(exe, tmp_path / "a.pdf")[1] == "-print-to-default"


def test_migrate_skips_unscanned(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    ini = tmp_path / "settings.ini"
    ini.write_text("[template]\nscanned = 0\n[fields]\nreference = product.default_code\n", encoding="utf-8")
    st = Settings(path=ini, base=tmp_path / "none.ini")
    ts = ensure_templates(st)
    assert ts.names() == ["Ürün Etiketi 100x70"] and st.get("template", "initialized") != "1"
