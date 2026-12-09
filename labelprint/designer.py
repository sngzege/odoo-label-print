import base64
import copy
import io
import json
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

from PIL import Image, ImageTk

from . import APP_NAME
from . import symbols
from .orders import ROOT_MODELS, FieldResolver
from .render import PT_MM, barcode_layout, decode_image
from .symbols import SYMBOLOGIES
from .template import (ELEMENT_TYPES, ROOT_LABELS, SPECIAL_FIELDS, LabelTemplate, TemplateStore, new_element,
                       split_paths)

PAD = 24
HANDLE = 4
PALETTE = [("text", "Metin"), ("field", "Değişken"), ("barcode", "Barkod"), ("qr", "QR Kod"),
           ("image", "Görsel"), ("rect", "Kutu"), ("line", "Çizgi")]
ALIGN = {"left": "Sola", "center": "Ortala", "right": "Sağa"}
VALIGN = {"top": "Üst", "middle": "Orta", "bottom": "Alt"}
FIELD_TYPES = {"char", "text", "integer", "float", "monetary", "date", "datetime", "selection",
               "many2one", "boolean", "html"}
SAMPLE_BARCODE = {"code128": "1234567890", "ean13": "869000000000", "qr": "1234567890"}


def style(name: str, fallback: str = "TButton") -> str:
    try:
        ttk.Style().layout(name)
        return name
    except tk.TclError:
        return fallback


def title_font():
    return (tkfont.nametofont("TkDefaultFont").actual("family"), 11, "bold")


def _num(v, default=0.0):
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return default


class FieldPicker:
    def __init__(self, master, client, images: bool = False):
        self.client = client
        self.images = images
        self.result = None
        self.models = {}
        self.win = tk.Toplevel(master)
        self.win.title("Odoo Alanı Seç")
        self.win.geometry("560x520")
        self.win.transient(master)
        frm = ttk.Frame(self.win, padding=10)
        frm.pack(fill="both", expand=True)
        self.q = tk.StringVar()
        ent = ttk.Entry(frm, textvariable=self.q)
        ent.pack(fill="x")
        ent.focus_set()
        self.q.trace_add("write", lambda *a: self.populate())
        self.tree = ttk.Treeview(frm, columns=("tech", "type"), show="tree headings")
        self.tree.heading("#0", text="Alan")
        self.tree.heading("tech", text="Teknik ad")
        self.tree.heading("type", text="Tür")
        self.tree.column("#0", width=240)
        self.tree.column("tech", width=170)
        self.tree.column("type", width=80)
        self.tree.pack(fill="both", expand=True, pady=8)
        self.tree.bind("<<TreeviewOpen>>", self.on_open)
        self.tree.bind("<Double-1>", lambda e: self.choose())
        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="Seç", style=style("Accent.TButton"), command=self.choose).pack(side="right")
        ttk.Button(btns, text="İptal", command=self.win.destroy).pack(side="right", padx=6)
        self.roots = dict(ROOT_MODELS)
        if client is not None:
            try:
                self.roots["lot"] = client.fields("stock.move.line").get("lot_id", {}).get(
                    "relation", "stock.production.lot")
            except Exception:
                self.roots["lot"] = "stock.production.lot"
        self.populate()
        self.win.grab_set()

    def _fields(self, model):
        if self.client is None:
            return {}
        try:
            return self.client.fields(model)
        except Exception:
            return {}

    def _insert_fields(self, parent, model, query=""):
        allowed = FIELD_TYPES | ({"binary"} if self.images else set())
        items = sorted(self._fields(model).items(), key=lambda kv: (kv[1].get("string") or kv[0]).lower())
        for name, meta in items:
            if meta.get("type") not in allowed:
                continue
            label = meta.get("string") or name
            if query and query not in label.lower() and query not in name.lower():
                continue
            iid = f"{parent}.{name}"
            self.tree.insert(parent, "end", iid=iid, text=label, values=(name, meta.get("type")))
            if meta.get("type") == "many2one" and meta.get("relation"):
                self.models[iid] = meta["relation"]
                self.tree.insert(iid, "end", iid=f"{iid}.__", text="…")

    def populate(self):
        query = self.q.get().strip().lower()
        self.tree.delete(*self.tree.get_children())
        self.models = {}
        for root, label in ROOT_LABELS.items():
            self.tree.insert("", "end", iid=root, text=label, values=(self.roots.get(root, ""), ""),
                             open=bool(query))
            self.models[root] = self.roots.get(root)
            if query:
                self._insert_fields(root, self.models[root], query)
            else:
                self.tree.insert(root, "end", iid=f"{root}.__", text="…")
        self.tree.insert("", "end", iid="__special", text="Diğer", open=True, values=("", ""))
        for path, label in SPECIAL_FIELDS.items():
            if not query or query in label.lower() or query in path:
                self.tree.insert("__special", "end", iid=f"__special:{path}", text=label, values=(path, ""))

    def on_open(self, _event):
        iid = self.tree.focus()
        dummy = f"{iid}.__"
        if self.tree.exists(dummy):
            self.tree.delete(dummy)
            self.win.config(cursor="watch")
            self.win.update_idletasks()
            self._insert_fields(iid, self.models.get(iid))
            self.win.config(cursor="")

    def choose(self):
        iid = self.tree.focus()
        if not iid or iid.endswith(".__") or iid in ROOT_LABELS or iid == "__special":
            return
        self.result = iid.split(":", 1)[1] if iid.startswith("__special:") else iid
        self.win.destroy()


class Designer:
    def __init__(self, master, store: TemplateStore, template: LabelTemplate, client=None,
                 sample=None, on_saved=None, is_new=False):
        self.store, self.client, self.sample, self.on_saved = store, client, sample, on_saved
        self.tpl = template.copy()
        self.original_name = None if is_new else template.name
        self.selected = None
        self.tool = tk.StringVar(value="select")
        self.zoom = 6.0
        self.drag = None
        self.undo_stack = []
        self.dirty = is_new
        self.images = {}
        self.fonts = {}
        self.palette_drag = None
        self._building = False
        self._resolver = None
        self._check_after = None

        self.win = tk.Toplevel(master)
        self.win.title(f"Şablon Tasarımı - {self.tpl.name}")
        self.win.geometry("1320x820")
        self.win.minsize(1000, 640)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._toolbar()
        body = ttk.Frame(self.win)
        body.pack(fill="both", expand=True)
        self._palette(body)
        self.props = ttk.Frame(body, padding=(12, 8), width=300)
        self.props.pack(side="right", fill="y")
        self.props.pack_propagate(False)
        cf = ttk.Frame(body)
        cf.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(cf, background="#e9ebee", highlightthickness=0)
        xs = ttk.Scrollbar(cf, orient="horizontal", command=self.canvas.xview)
        ys = ttk.Scrollbar(cf, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_motion)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.win.bind("<Delete>", self.delete_selected)
        self.win.bind("<Control-z>", self.undo)
        self.win.bind("<Control-d>", self.duplicate)
        self.win.bind("<Control-s>", lambda e: self.save())
        self.win.bind("<Escape>", lambda e: self.select(None))
        for key, dx, dy in [("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)]:
            self.win.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self.nudge(e, dx, dy))
            self.win.bind(f"<Shift-{key}>", lambda e, dx=dx, dy=dy: self.nudge(e, dx * 5, dy * 5))
        self.build_props()
        self.redraw()

    def _toolbar(self):
        bar = ttk.Frame(self.win, padding=(12, 10))
        bar.pack(fill="x")
        ttk.Label(bar, text="Şablon adı").pack(side="left")
        self.name_var = tk.StringVar(value=self.tpl.name)
        ttk.Entry(bar, textvariable=self.name_var, width=28).pack(side="left", padx=(6, 16))
        ttk.Label(bar, text="Genişlik").pack(side="left")
        self.w_var = tk.StringVar(value=f"{self.tpl.width_mm:g}")
        ttk.Spinbox(bar, textvariable=self.w_var, from_=10, to=300, increment=1, width=6).pack(side="left", padx=4)
        ttk.Label(bar, text="Yükseklik").pack(side="left", padx=(8, 0))
        self.h_var = tk.StringVar(value=f"{self.tpl.height_mm:g}")
        ttk.Spinbox(bar, textvariable=self.h_var, from_=10, to=300, increment=1, width=6).pack(side="left", padx=4)
        ttk.Label(bar, text="mm").pack(side="left")
        self.w_var.trace_add("write", lambda *a: self.resize_paper())
        self.h_var.trace_add("write", lambda *a: self.resize_paper())
        self.name_var.trace_add("write", lambda *a: self.mark_dirty())
        ttk.Label(bar, text="Yakınlaştırma").pack(side="left", padx=(16, 4))
        self.zoom_var = tk.StringVar(value="%150")
        zb = ttk.Combobox(bar, textvariable=self.zoom_var, values=["%100", "%150", "%200", "%250", "%300"],
                          width=6, state="readonly")
        zb.pack(side="left")
        zb.bind("<<ComboboxSelected>>", lambda e: self.set_zoom())
        self.snap = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Izgaraya hizala", variable=self.snap).pack(side="left", padx=16)
        ttk.Button(bar, text="Kaydet", style=style("Accent.TButton"), command=self.save).pack(side="right")
        ttk.Button(bar, text="Önizle", command=self.preview).pack(side="right", padx=6)
        ttk.Button(bar, text="Geri Al", command=self.undo).pack(side="right")
        self.set_zoom()

    def _palette(self, body):
        pal = ttk.Frame(body, padding=(10, 8))
        pal.pack(side="left", fill="y")
        ttk.Radiobutton(pal, text="Seç", value="select", variable=self.tool, style=style("Toggle.TButton", "TRadiobutton"),
                        width=12).pack(fill="x", pady=2)
        ttk.Separator(pal).pack(fill="x", pady=6)
        for key, label in PALETTE:
            b = ttk.Radiobutton(pal, text=label, value=key, variable=self.tool, style=style("Toggle.TButton", "TRadiobutton"), width=12)
            b.pack(fill="x", pady=2)
            b.bind("<ButtonPress-1>", lambda e, k=key: self._palette_press(k), add="+")
            b.bind("<B1-Motion>", self._palette_motion, add="+")
            b.bind("<ButtonRelease-1>", self._palette_release, add="+")

    def set_zoom(self):
        self.zoom = 4.0 * int(self.zoom_var.get().strip("%")) / 100
        if hasattr(self, "canvas"):
            self.images.clear()
            self.fonts.clear()
            self.redraw()

    def px(self, mm_value):
        return PAD + mm_value * self.zoom

    def mm(self, px_value):
        return (px_value - PAD) / self.zoom

    def snapv(self, v):
        return round(v * 2) / 2 if self.snap.get() else round(v, 2)

    def event_mm(self, event):
        return self.mm(self.canvas.canvasx(event.x)), self.mm(self.canvas.canvasy(event.y))

    def font(self, size_pt, bold):
        px = max(4, round(size_pt * PT_MM * self.zoom))
        key = (px, bold)
        if key not in self.fonts:
            self.fonts[key] = tkfont.Font(family="Arial", size=-px, weight="bold" if bold else "normal")
        return self.fonts[key]

    def preview_value(self, el):
        if el["type"] == "text":
            return el.get("text", "")
        paths = split_paths(el.get("field", ""))
        if el["type"] == "field":
            label = SPECIAL_FIELDS.get(paths[0], paths[0]) if paths else "alan seçilmedi"
            return f"{el.get('prefix', '')}[{label}]"
        if el["type"] == "barcode":
            return el.get("text") or SAMPLE_BARCODE.get(el.get("symbology", "code128"), "1234567890")
        return ""

    def draw_text(self, el, text, tags):
        x, y, w, h = el["x"], el["y"], el["w"], el["h"]
        size, bold = float(el.get("font_size") or 8), bool(el.get("bold"))
        f = self.font(size, bold)
        align = el.get("align", "left")
        maxw = max(4, (w - 1.2) * self.zoom)
        if not el.get("wrap"):
            while text and f.measure(text) > maxw and size > 3:
                size -= 0.5
                f = self.font(size, bold)
        anchor_x = {"left": x + 0.6, "center": x + w / 2, "right": x + w - 0.6}[align]
        valign = el.get("valign", "middle")
        ay = {"top": y + 0.6, "middle": y + h / 2, "bottom": y + h - 0.6}[valign]
        anchor = {"top": "n", "middle": "", "bottom": "s"}[valign] + {"left": "w", "center": "", "right": "e"}[align]
        self.canvas.create_text(self.px(anchor_x), self.px(ay), text=text, font=f, anchor=anchor or "center",
                                width=maxw if el.get("wrap") else 0,
                                justify={"left": "left", "center": "center", "right": "right"}[align], tags=tags)

    def draw_element(self, el):
        t = el["type"]
        tags = ("element", f"el:{el['id']}")
        x1, y1 = self.px(el["x"]), self.px(el["y"])
        x2, y2 = self.px(el["x"] + el["w"]), self.px(el["y"] + el["h"])
        lw = max(1, round(float(el.get("line_width") or 0.25) * self.zoom))
        if t == "rect":
            self.canvas.create_rectangle(x1, y1, x2, y2, outline="black", width=lw,
                                         fill="black" if el.get("fill") else "", tags=tags)
        elif t == "line":
            self.canvas.create_line(x1, y1, x2, y2, fill="black", width=lw, tags=tags)
        elif t in ("text", "field"):
            if t == "field":
                self.canvas.create_rectangle(x1, y1, x2, y2, fill="#e8f0fe", outline="#8ab4f8", dash=(3, 2),
                                             tags=tags)
            else:
                self.canvas.create_rectangle(x1, y1, x2, y2, outline="#c8ccd2", dash=(2, 3), tags=tags)
            if el.get("border"):
                self.canvas.create_rectangle(x1, y1, x2, y2, outline="black", tags=tags)
            self.draw_text(el, self.preview_value(el), tags)
        elif t == "barcode":
            self.canvas.create_rectangle(x1, y1, x2, y2, outline="#c8ccd2", dash=(2, 3), tags=tags)
            value = self.preview_value(el)
            try:
                rects, text = barcode_layout(el, value)
            except Exception:
                rects, text = barcode_layout(dict(el, symbology="code128"), "1234567890")
            for rx, ry, rw, rh in rects:
                self.canvas.create_rectangle(self.px(rx), self.px(ry), self.px(rx + rw), self.px(ry + rh),
                                             fill="black", width=0, tags=tags)
            if text:
                label, top, th = text
                self.draw_text(dict(el, y=top, h=th, align="center", valign="middle", wrap=False, bold=False),
                               label, tags)
        elif t == "image":
            img = decode_image(el.get("data")) if el.get("data") else None
            if img is not None:
                w, h = max(1, int(x2 - x1)), max(1, int(y2 - y1))
                key = (el["id"], w, h, len(el.get("data", "")))
                if key not in self.images:
                    im = img.copy()
                    im.thumbnail((w, h))
                    self.images[key] = ImageTk.PhotoImage(im)
                self.canvas.create_rectangle(x1, y1, x2, y2, outline="#c8ccd2", dash=(2, 3), tags=tags)
                self.canvas.create_image((x1 + x2) / 2, (y1 + y2) / 2, image=self.images[key], tags=tags)
            else:
                self.canvas.create_rectangle(x1, y1, x2, y2, fill="#f1f3f4", outline="#9aa0a6", dash=(3, 2),
                                             tags=tags)
                paths = split_paths(el.get("field", ""))
                label = f"Görsel\n[{paths[0]}]" if paths else "Görsel"
                self.canvas.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=label, fill="#5f6368",
                                        font=self.font(6, False), justify="center", tags=tags)

    def redraw(self):
        c = self.canvas
        c.delete("all")
        W, H = self.tpl.width_mm, self.tpl.height_mm
        c.create_rectangle(self.px(0) + 3, self.px(0) + 3, self.px(W) + 3, self.px(H) + 3, fill="#c4c7cc", width=0)
        c.create_rectangle(self.px(0), self.px(0), self.px(W), self.px(H), fill="white", outline="#9aa0a6")
        step = 5
        for gx in range(step, int(W), step):
            c.create_line(self.px(gx), self.px(0), self.px(gx), self.px(H), fill="#f1f3f4")
        for gy in range(step, int(H), step):
            c.create_line(self.px(0), self.px(gy), self.px(W), self.px(gy), fill="#f1f3f4")
        for el in self.tpl.elements:
            self.draw_element(el)
        self.draw_handles()
        c.configure(scrollregion=(0, 0, self.px(W) + PAD, self.px(H) + PAD))

    def handle_points(self, el):
        x1, y1 = self.px(el["x"]), self.px(el["y"])
        x2, y2 = self.px(el["x"] + el["w"]), self.px(el["y"] + el["h"])
        if el["type"] == "line":
            return {"p1": (x1, y1), "p2": (x2, y2)}
        xm, ym = (x1 + x2) / 2, (y1 + y2) / 2
        return {"nw": (x1, y1), "n": (xm, y1), "ne": (x2, y1), "e": (x2, ym),
                "se": (x2, y2), "s": (xm, y2), "sw": (x1, y2), "w": (x1, ym)}

    def draw_handles(self):
        el = self.get_selected()
        if not el:
            return
        if el["type"] != "line":
            self.canvas.create_rectangle(self.px(el["x"]), self.px(el["y"]), self.px(el["x"] + el["w"]),
                                         self.px(el["y"] + el["h"]), outline="#1a73e8", width=1)
        for pos, (hx, hy) in self.handle_points(el).items():
            self.canvas.create_rectangle(hx - HANDLE, hy - HANDLE, hx + HANDLE, hy + HANDLE, fill="white",
                                         outline="#1a73e8", width=1, tags=("handle", f"h:{pos}"))

    def get_selected(self):
        return next((e for e in self.tpl.elements if e["id"] == self.selected), None)

    def select(self, el_id):
        self.selected = el_id
        self.build_props()
        self.redraw()

    def snapshot(self):
        self.undo_stack.append(json.dumps(self.tpl.to_dict()))
        self.undo_stack = self.undo_stack[-60:]

    def mark_dirty(self):
        self.dirty = True

    def undo(self, *_):
        if not self.undo_stack:
            return
        d = json.loads(self.undo_stack.pop())
        self.tpl.elements = LabelTemplate.from_dict(d).elements
        if not self.get_selected():
            self.selected = None
        self.dirty = True
        self.build_props()
        self.redraw()

    def hit(self, mx, my):
        tol = 1.2
        for el in reversed(self.tpl.elements):
            if el["type"] == "line":
                x1, y1, x2, y2 = el["x"], el["y"], el["x"] + el["w"], el["y"] + el["h"]
                dx, dy = x2 - x1, y2 - y1
                L = dx * dx + dy * dy
                t = 0 if L == 0 else max(0, min(1, ((mx - x1) * dx + (my - y1) * dy) / L))
                if ((x1 + t * dx - mx) ** 2 + (y1 + t * dy - my) ** 2) ** 0.5 <= tol:
                    return el
            else:
                x1, x2 = sorted((el["x"], el["x"] + el["w"]))
                y1, y2 = sorted((el["y"], el["y"] + el["h"]))
                if x1 - 0.3 <= mx <= x2 + 0.3 and y1 - 0.3 <= my <= y2 + 0.3:
                    if el["type"] == "rect" and not el.get("fill") and x1 + tol < mx < x2 - tol and \
                            y1 + tol < my < y2 - tol:
                        continue
                    return el
        return None

    def add_element(self, etype, x, y, w=None, h=None):
        self.snapshot()
        props = {}
        if etype == "qr":
            etype, props = "barcode", {"symbology": "qr", "show_text": False}
        el = new_element(etype, 0, 0, w, h, **props)
        el["x"] = self.snapv(max(0, min(x, self.tpl.width_mm - max(el["w"], 1))))
        el["y"] = self.snapv(max(0, min(y, self.tpl.height_mm - max(el["h"], 1))))
        self.tpl.elements.append(el)
        self.dirty = True
        self.tool.set("select")
        self.select(el["id"])
        return el

    def on_press(self, event):
        self.canvas.focus_set()
        mx, my = self.event_mm(event)
        tool = self.tool.get()
        if tool != "select":
            self.drag = {"mode": "create", "type": tool, "x0": mx, "y0": my}
            return
        cx, cy = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        for item in self.canvas.find_overlapping(cx - 2, cy - 2, cx + 2, cy + 2):
            tags = self.canvas.gettags(item)
            pos = next((t[2:] for t in tags if t.startswith("h:")), None)
            if pos:
                el = self.get_selected()
                self.drag = {"mode": "resize", "pos": pos, "orig": copy.deepcopy(el), "x0": mx, "y0": my,
                             "moved": False}
                return
        el = self.hit(mx, my)
        if el:
            if el["id"] != self.selected:
                self.select(el["id"])
            self.drag = {"mode": "move", "orig": copy.deepcopy(el), "x0": mx, "y0": my, "moved": False}
        else:
            self.drag = None
            self.select(None)

    def on_motion(self, event):
        if not self.drag:
            return
        mx, my = self.event_mm(event)
        d = self.drag
        if d["mode"] == "create":
            self.canvas.delete("rubber")
            self.canvas.create_rectangle(self.px(d["x0"]), self.px(d["y0"]), self.px(mx), self.px(my),
                                         outline="#1a73e8", dash=(4, 2), tags="rubber")
            return
        el = self.get_selected()
        if not el:
            return
        if not d["moved"]:
            self.snapshot()
            d["moved"] = True
        o, dx, dy = d["orig"], mx - d["x0"], my - d["y0"]
        if d["mode"] == "move":
            el["x"], el["y"] = self.snapv(o["x"] + dx), self.snapv(o["y"] + dy)
        else:
            pos = d["pos"]
            if el["type"] == "line":
                if pos == "p1":
                    nx, ny = self.snapv(o["x"] + dx), self.snapv(o["y"] + dy)
                    el["w"], el["h"] = o["x"] + o["w"] - nx, o["y"] + o["h"] - ny
                    el["x"], el["y"] = nx, ny
                else:
                    el["w"] = self.snapv(o["x"] + o["w"] + dx) - o["x"]
                    el["h"] = self.snapv(o["y"] + o["h"] + dy) - o["y"]
                if not (event.state & 0x0001):
                    if abs(el["w"]) >= abs(el["h"]):
                        el["h"] = 0
                    else:
                        el["w"] = 0
            else:
                x1, y1, x2, y2 = o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"]
                if "w" in pos:
                    x1 = min(self.snapv(o["x"] + dx), x2 - 1)
                if "e" in pos:
                    x2 = max(self.snapv(x2 + dx), x1 + 1)
                if "n" in pos:
                    y1 = min(self.snapv(o["y"] + dy), y2 - 1)
                if "s" in pos:
                    y2 = max(self.snapv(y2 + dy), y1 + 1)
                el["x"], el["y"], el["w"], el["h"] = x1, y1, x2 - x1, y2 - y1
        self.dirty = True
        self.redraw()

    def on_release(self, event):
        d, self.drag = self.drag, None
        if not d:
            return
        if d["mode"] == "create":
            self.canvas.delete("rubber")
            mx, my = self.event_mm(event)
            x1, x2 = sorted((d["x0"], mx))
            y1, y2 = sorted((d["y0"], my))
            if d["type"] == "line":
                w, h = mx - d["x0"], my - d["y0"]
                if abs(w) < 1 and abs(h) < 1:
                    self.add_element("line", d["x0"], d["y0"])
                else:
                    if abs(w) >= abs(h):
                        h = 0
                    else:
                        w = 0
                    self.add_element("line", d["x0"], d["y0"], self.snapv(w), self.snapv(h))
            elif x2 - x1 < 2 or y2 - y1 < 2:
                self.add_element(d["type"], d["x0"], d["y0"])
            else:
                self.add_element(d["type"], x1, y1, self.snapv(x2 - x1), self.snapv(y2 - y1))
        elif d.get("moved"):
            self.build_props()

    def _palette_press(self, key):
        self.palette_drag = {"type": key, "moved": False}

    def _palette_motion(self, event):
        if self.palette_drag:
            self.palette_drag["moved"] = True
            self.win.config(cursor="plus")

    def _palette_release(self, event):
        d, self.palette_drag = self.palette_drag, None
        self.win.config(cursor="")
        if not d or not d["moved"]:
            return
        rx, ry = event.x_root - self.canvas.winfo_rootx(), event.y_root - self.canvas.winfo_rooty()
        if 0 <= rx <= self.canvas.winfo_width() and 0 <= ry <= self.canvas.winfo_height():
            self.add_element(d["type"], self.mm(self.canvas.canvasx(rx)), self.mm(self.canvas.canvasy(ry)))
            return "break"

    def nudge(self, event, dx, dy):
        if isinstance(event.widget, (ttk.Entry, tk.Entry, ttk.Spinbox, ttk.Combobox)):
            return
        el = self.get_selected()
        if not el:
            return
        self.snapshot()
        step = 0.5 if self.snap.get() else 0.1
        el["x"] = round(el["x"] + dx * step, 2)
        el["y"] = round(el["y"] + dy * step, 2)
        self.dirty = True
        self.build_props()
        self.redraw()
        return "break"

    def delete_selected(self, *_):
        focus = self.win.focus_get()
        if isinstance(focus, (ttk.Entry, tk.Entry, ttk.Spinbox)):
            return
        el = self.get_selected()
        if el:
            self.snapshot()
            self.tpl.elements.remove(el)
            self.dirty = True
            self.select(None)

    def duplicate(self, *_):
        el = self.get_selected()
        if el:
            self.snapshot()
            new = copy.deepcopy(el)
            new["id"] = new_element(el["type"], 0, 0)["id"]
            new["x"] += 2
            new["y"] += 2
            new.pop("key", None)
            self.tpl.elements.append(new)
            self.dirty = True
            self.select(new["id"])

    def reorder(self, front: bool):
        el = self.get_selected()
        if el:
            self.snapshot()
            self.tpl.elements.remove(el)
            if front:
                self.tpl.elements.append(el)
            else:
                self.tpl.elements.insert(0, el)
            self.dirty = True
            self.redraw()

    def resize_paper(self):
        w, h = _num(self.w_var.get(), 0), _num(self.h_var.get(), 0)
        if w >= 10 and h >= 10 and (w, h) != (self.tpl.width_mm, self.tpl.height_mm):
            self.tpl.width_mm, self.tpl.height_mm = w, h
            self.dirty = True
            self.redraw()

    def build_props(self):
        self._building = True
        for child in self.props.winfo_children():
            child.destroy()
        el = self.get_selected()
        p = self.props
        if not el:
            ttk.Label(p, text="Öğe seçilmedi", font=title_font()).pack(anchor="w")
            ttk.Label(p, text=f"{len(self.tpl.elements)} öğe", foreground="#5f6368").pack(anchor="w", pady=(4, 0))
            self._building = False
            return
        title = ELEMENT_TYPES[el["type"]]
        if el["type"] == "barcode" and el.get("symbology") == "qr":
            title = "QR Kod"
        ttk.Label(p, text=title, font=title_font()).pack(anchor="w", pady=(0, 8))
        grid = ttk.Frame(p)
        grid.pack(fill="x")
        self._row = 0
        self._grid = grid
        line = el["type"] == "line"
        self.num(el, "x", "X (mm)")
        self.num(el, "y", "Y (mm)")
        self.num(el, "w", "Uzunluk X" if line else "Genişlik")
        self.num(el, "h", "Uzunluk Y" if line else "Yükseklik")
        t = el["type"]
        if t == "text":
            self.entry(el, "text", "Metin")
        if t in ("field", "barcode", "image"):
            self.field_entry(el, images=t == "image")
        if t == "field":
            self.entry(el, "prefix", "Ön ek")
        if t == "barcode":
            if el.get("symbology") != "qr":
                self.choice(el, "symbology", "Tür", {k: v for k, v in SYMBOLOGIES.items() if k != "qr"})
            self.entry(el, "text", "Sabit değer")
            warn = ttk.Label(self._grid, text="", foreground="#c5221f", wraplength=250)
            warn.grid(row=self._row, column=0, columnspan=2, sticky="w")
            self._row += 1

            def bc_check():
                if warn.winfo_exists():
                    warn.config(text=symbols.check(el.get("text", ""), el.get("symbology", "code128")) or "")
                    self.win.after(500, bc_check)
            bc_check()
            if el.get("symbology") != "qr":
                self.check(el, "show_text", "Yazıyı göster")
                self.num(el, "font_size", "Yazı boyutu", 0.5)
        if t in ("text", "field"):
            self.num(el, "font_size", "Yazı boyutu", 0.5)
            self.check(el, "bold", "Kalın")
            self.choice(el, "align", "Yatay", ALIGN)
            self.choice(el, "valign", "Dikey", VALIGN)
            self.check(el, "wrap", "Satır kaydır")
            self.check(el, "border", "Çerçeve")
        if t in ("rect", "line"):
            self.num(el, "line_width", "Çizgi kalınlığı", 0.05)
        if t == "rect":
            self.check(el, "fill", "Dolgu")
        if t == "image":
            row = ttk.Frame(p)
            row.pack(fill="x", pady=(8, 0))
            ttk.Button(row, text="Dosyadan yükle", command=lambda: self.load_image(el)).pack(side="left")
            ttk.Button(row, text="Temizle", command=lambda: self.set_prop(el, "data", "", rebuild=True)).pack(
                side="left", padx=6)
        ttk.Separator(p).pack(fill="x", pady=12)
        row = ttk.Frame(p)
        row.pack(fill="x")
        ttk.Button(row, text="Öne getir", command=lambda: self.reorder(True)).pack(side="left")
        ttk.Button(row, text="Arkaya gönder", command=lambda: self.reorder(False)).pack(side="left", padx=6)
        row = ttk.Frame(p)
        row.pack(fill="x", pady=6)
        ttk.Button(row, text="Çoğalt", command=self.duplicate).pack(side="left")
        ttk.Button(row, text="Sil", command=lambda: (self.win.focus_set(), self.delete_selected())).pack(
            side="left", padx=6)
        self._building = False

    def _label(self, text):
        ttk.Label(self._grid, text=text).grid(row=self._row, column=0, sticky="w", pady=3, padx=(0, 8))

    def set_prop(self, el, key, value, rebuild=False):
        if self._building or el.get(key) == value:
            return
        self.snapshot()
        el[key] = value
        self.dirty = True
        if rebuild:
            self.build_props()
        self.redraw()

    def num(self, el, key, label, step=0.5):
        self._label(label)
        var = tk.StringVar(value=f"{float(el.get(key) or 0):g}")
        sb = ttk.Spinbox(self._grid, textvariable=var, from_=-500, to=500, increment=step, width=10)
        sb.grid(row=self._row, column=1, sticky="ew", pady=3)

        def apply(*_):
            v = _num(var.get(), None)
            if v is not None:
                if key in ("w", "h") and el["type"] != "line":
                    v = max(0.5, v)
                if key == "font_size":
                    v = max(3, v)
                self.set_prop(el, key, round(v, 2))
        var.trace_add("write", apply)
        self._row += 1

    def entry(self, el, key, label):
        self._label(label)
        var = tk.StringVar(value=el.get(key, ""))
        ttk.Entry(self._grid, textvariable=var, width=22).grid(row=self._row, column=1, sticky="ew", pady=3)
        var.trace_add("write", lambda *a: self.set_prop(el, key, var.get()))
        self._row += 1

    def resolver(self):
        if self._resolver is None and self.client is not None:
            try:
                self._resolver = FieldResolver(self.client)
            except Exception:
                return None
        return self._resolver

    def path_error(self, raw: str) -> str:
        fr = self.resolver()
        if fr is None:
            return ""
        for p in split_paths(raw):
            if p in SPECIAL_FIELDS:
                continue
            try:
                err = fr.check(p)
            except Exception as e:
                return str(e)
            if err:
                return err
        return ""

    def field_entry(self, el, images=False):
        self._label("Odoo alanı")
        row = ttk.Frame(self._grid)
        row.grid(row=self._row, column=1, sticky="ew", pady=3)
        var = tk.StringVar(value=el.get("field", ""))
        ttk.Entry(row, textvariable=var, width=16).pack(side="left", fill="x", expand=True)
        msg = ttk.Label(self._grid, text="", foreground="#c5221f", wraplength=250)
        msg.grid(row=self._row + 1, column=0, columnspan=2, sticky="w")

        def check():
            self._check_after = None
            if msg.winfo_exists():
                msg.config(text=self.path_error(var.get()))

        def changed(*_):
            self.set_prop(el, "field", var.get())
            if self._check_after:
                self.win.after_cancel(self._check_after)
            self._check_after = self.win.after(400, check)
        var.trace_add("write", changed)
        self.win.after(10, check)

        def pick():
            fp = FieldPicker(self.win, self.client, images=images)
            self.win.wait_window(fp.win)
            if fp.result:
                var.set(fp.result)
        ttk.Button(row, text="Seç", width=5, command=pick).pack(side="left", padx=(4, 0))
        self._row += 2

    def check(self, el, key, label):
        var = tk.BooleanVar(value=bool(el.get(key)))
        ttk.Checkbutton(self._grid, text=label, variable=var).grid(row=self._row, column=0, columnspan=2,
                                                                     sticky="w", pady=3)
        var.trace_add("write", lambda *a: self.set_prop(el, key, var.get(), rebuild=key == "show_text"))
        self._row += 1

    def choice(self, el, key, label, options: dict):
        self._label(label)
        var = tk.StringVar(value=options.get(el.get(key), next(iter(options.values()))))
        cb = ttk.Combobox(self._grid, textvariable=var, values=list(options.values()), state="readonly", width=12)
        cb.grid(row=self._row, column=1, sticky="ew", pady=3)
        rev = {v: k for k, v in options.items()}
        cb.bind("<<ComboboxSelected>>", lambda e: self.set_prop(el, key, rev[var.get()]))
        self._row += 1

    def load_image(self, el):
        path = filedialog.askopenfilename(parent=self.win, filetypes=[("Görsel", "*.png *.jpg *.jpeg *.bmp *.gif")])
        if not path:
            return
        try:
            img = Image.open(path)
            img.thumbnail((800, 800))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA")
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self.win)
            return
        self.images.clear()
        self.set_prop(el, "data", base64.b64encode(buf.getvalue()).decode(), rebuild=True)

    def sample_data(self):
        if self.sample:
            try:
                data = self.sample(self.tpl)
                if data is not None:
                    return data
            except Exception as e:
                messagebox.showwarning(APP_NAME, f"Örnek veri alınamadı: {e}", parent=self.win)
        data = {}
        for el in self.tpl.elements:
            paths = split_paths(el.get("field", ""))
            if not paths:
                continue
            if el["type"] == "field":
                data[el["id"]] = f"[{SPECIAL_FIELDS.get(paths[0], paths[0])}]"
            elif el["type"] == "barcode":
                data[el["id"]] = SAMPLE_BARCODE.get(el.get("symbology", "code128"))
        return data

    def preview(self):
        from .preview import pdf_to_image
        from .render import TemplateRenderer
        data = self.sample_data()
        bad = []
        for el in self.tpl.elements:
            if el["type"] == "barcode":
                value = str((data.get(el["id"]) if el.get("field") else "") or el.get("text", ""))
                err = symbols.check(value, el.get("symbology", "code128"))
                if err:
                    bad.append(f"{value}: {err}")
        if bad:
            messagebox.showwarning(APP_NAME, "Barkod yerine yazı basılacak:\n\n" + "\n".join(bad),
                                   parent=self.win)
        try:
            pdf = TemplateRenderer(self.tpl).render_bytes(data)
            img = pdf_to_image(pdf, 900, 640)
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self.win)
            return
        top = tk.Toplevel(self.win)
        top.title("Önizleme")
        top.transient(self.win)
        photo = ImageTk.PhotoImage(img)
        lbl = ttk.Label(top, image=photo, padding=16)
        lbl.image = photo
        lbl.pack()

    def validate(self) -> str | None:
        name = self.name_var.get().strip()
        if not name:
            return "Şablon adı girilmelidir."
        if name != self.original_name and self.store.exists(name):
            if not messagebox.askyesno(APP_NAME, f"'{name}' adlı şablon var. Üzerine yazılsın mı?", parent=self.win):
                return ""
        return None

    def save(self):
        err = self.validate()
        if err is not None:
            if err:
                messagebox.showerror(APP_NAME, err, parent=self.win)
            return False
        from .service import check_template
        try:
            issues = check_template(self.client, self.tpl)
        except Exception:
            issues = {}
        if issues and not messagebox.askyesno(
                APP_NAME, "Şablonda hatalı öğeler var:\n\n" + "\n".join(sorted(set(issues.values()))[:10]) +
                "\n\nHatalı alanlar etikette boş kalır. Yine de kaydedilsin mi?", parent=self.win):
            return False
        self.tpl.name = self.name_var.get().strip()
        self.store.save(self.tpl, self.original_name)
        self.original_name = self.tpl.name
        self.dirty = False
        self.win.title(f"Şablon Tasarımı - {self.tpl.name}")
        if self.on_saved:
            self.on_saved(self.tpl.name)
        return True

    def close(self):
        if self.dirty:
            ans = messagebox.askyesnocancel(APP_NAME, "Değişiklikler kaydedilsin mi?", parent=self.win)
            if ans is None or (ans and not self.save()):
                return
        self.win.destroy()
