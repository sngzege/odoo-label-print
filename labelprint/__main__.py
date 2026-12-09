import argparse
import base64
import getpass
import sys
from datetime import date
from pathlib import Path

from .odoo import OdooClient, OdooError
from .settings import Settings

SAMPLE = {
    "product.default_code": "P-0001", "product.name": "Sample Product 50L", "picking.name": "WH/OUT/00001",
    "picking.group_id": "S00001", "sale.client_order_ref": "PO-0001", "product.barcode": "P-0001",
    "lot.name": "LOT-0001",
}


def _client(st: Settings, args) -> OdooClient:
    url = args.url or st.get("odoo", "url")
    db = args.db or st.get("odoo", "db")
    user = args.user or st.get("odoo", "user") or input("Kullanıcı: ")
    pw = getpass.getpass(f"{user} şifresi: ")
    client = OdooClient(url, db, user, pw, st.getint("odoo", "timeout") or 60)
    client.login()
    return client


def cmd_discover(st, args):
    from .discover import list_templates, scan_template
    from .service import import_from_odoo
    client = _client(st, args)
    templates = list_templates(client)
    for t in templates:
        print(f"{t['id']:>5}  {t['name']}")
    tpl = next((t for t in templates if str(t["id"]) == str(args.template) or t["name"] == args.template), None)
    if tpl is None and len(templates) == 1:
        tpl = templates[0]
    if tpl is None:
        print("Şablon seçmek için: discover --template <id>")
        return
    scan = scan_template(client, tpl["id"])
    for s in scan.sections:
        print(f"{s.sequence:<5}{s.name[:44]:<46}{s.path:<45}{s.key or s.image_file}")
    if args.apply:
        name = import_from_odoo(client, st, tpl["id"])
        print(f"Şablon oluşturuldu: {name}")


def cmd_print(st, args):
    from .printing import print_pdf
    from .service import active_template, build_pdf, load_order, store, temp_path
    client = _client(st, args)
    tpl = store(st).load(args.template) if args.template else active_template(st)
    info, lines = load_order(client, st, args.code)
    for l in lines:
        if args.one:
            l.copies = 1
        print(f"{l.picking_name:<18}{l.product_code:<18}{l.lot_name:<14}{l.qty:>8g}  x{l.copies}  {l.product_name}")
    out = Path(args.out) if args.out else temp_path(info.sale_name or args.code)
    pages, missing = build_pdf(client, st, tpl, lines, out)
    print(f"{pages} etiket -> {out}")
    if missing:
        print("Görseli olmayan ürünler: " + ", ".join(missing))
    if args.send:
        print(print_pdf(out, st.get("print", "sumatra_path"), st.get("print", "printer")))


def cmd_demo(st, args):
    from .service import renderer
    from .template import default_template, split_paths
    tpl = default_template()
    data = {}
    for el in tpl.elements:
        paths = split_paths(el.get("field", ""))
        if not paths:
            continue
        if paths[0] == "today":
            data[el["id"]] = date.today()
        elif el["type"] == "image" and args.image:
            data[el["id"]] = base64.b64encode(Path(args.image).read_bytes()).decode()
        else:
            data[el["id"]] = SAMPLE.get(paths[0], "")
    r = renderer(st, tpl)
    pages = r.render_test(args.out) if args.calibration else r.render([(data, 1)], args.out)
    print(f"{pages} sayfa -> {args.out}")
    if args.send:
        from .printing import print_pdf
        target = print_pdf(Path(args.out), st.get("print", "sumatra_path"), args.printer or st.get("print", "printer"))
        Path(args.out).with_suffix(".printed").write_text(target, encoding="utf-8")


def cmd_uicheck(st, args):
    from .gui import ui_check
    ui_check(args.out)


def main(argv=None):
    p = argparse.ArgumentParser(prog="odoo-label-print")
    sub = p.add_subparsers(dest="cmd")

    def conn(sp):
        sp.add_argument("--url")
        sp.add_argument("--db")
        sp.add_argument("--user")

    sp = sub.add_parser("discover", help="Odoo etiket şablonunu tarar")
    conn(sp)
    sp.add_argument("--template", help="Şablon id veya adı")
    sp.add_argument("--apply", action="store_true", help="Şablon olarak kaydet")
    sp.set_defaults(func=cmd_discover)

    sp = sub.add_parser("print", help="Sipariş veya transfer için etiket PDF'i oluşturur")
    conn(sp)
    sp.add_argument("code")
    sp.add_argument("--out")
    sp.add_argument("--one", action="store_true", help="Her satır için 1 etiket")
    sp.add_argument("--template", help="Şablon adı")
    sp.add_argument("--send", action="store_true", help="Yazıcıya gönder")
    sp.set_defaults(func=cmd_print)

    sp = sub.add_parser("demo", help="Örnek veriyle PDF oluşturur")
    sp.add_argument("--out", default="demo.pdf")
    sp.add_argument("--image")
    sp.add_argument("--calibration", action="store_true", help="Kalibrasyon etiketi")
    sp.add_argument("--send", action="store_true", help="Yazıcıya gönder")
    sp.add_argument("--printer")
    sp.set_defaults(func=cmd_demo)

    sp = sub.add_parser("uicheck")
    sp.add_argument("--out", default="uicheck.png")
    sp.set_defaults(func=cmd_uicheck)

    args = p.parse_args(argv)
    st = Settings()
    if not args.cmd:
        from .gui import main as gui_main
        gui_main(st)
        return 0
    try:
        args.func(st, args)
    except OdooError as e:
        print(f"Hata: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
