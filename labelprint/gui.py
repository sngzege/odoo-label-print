import ctypes
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk
from types import SimpleNamespace

from PIL import ImageTk

from . import APP_NAME, __version__, credentials, updater
from .designer import Designer, style
from .discover import list_templates
from .odoo import OdooClient
from .orders import LabelLine
from .preview import pdf_to_image
from .printing import find_sumatra, list_printers, open_file, print_pdf
from .service import (active_template, build_pdf, ensure_templates, first_run, import_from_odoo, load_order,
                      renderer, resolve, safe_name, store, temp_path, template_dir_ok)
from .settings import Settings, user_dir
from .template import LabelTemplate, TemplateStore, split_paths


UI_FONT = "TkDefaultFont"


def _dpi_aware():
    if sys.platform.startswith("win"):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def apply_style(root) -> str:
    global UI_FONT
    theme = ""
    try:
        import sv_ttk
        sv_ttk.set_theme("light", root)
        theme = "sun-valley-light"
    except Exception:
        try:
            ttk.Style(root).theme_use("vista")
            theme = "vista"
        except tk.TclError:
            pass
    families = set(font.families(root))
    UI_FONT = next((f for f in ("Segoe UI Variable Text", "Segoe UI", "Noto Sans", "DejaVu Sans")
                    if f in families), font.nametofont("TkDefaultFont").actual("family"))
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont",
                 "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont"):
        try:
            font.nametofont(name).configure(family=UI_FONT, size=10)
        except tk.TclError:
            pass
    return theme


def run_bg(widget, fn, on_ok, on_err):
    box = {}

    def worker():
        try:
            box["ok"] = fn()
        except Exception as e:
            box["err"] = e

    th = threading.Thread(target=worker, daemon=True)
    th.start()

    def poll():
        if th.is_alive():
            try:
                widget.after(50, poll)
            except tk.TclError:
                pass
        elif "err" in box:
            on_err(box["err"])
        else:
            on_ok(box.get("ok"))

    widget.after(50, poll)


def _checkbox_images(master):
    images = []
    for checked in (False, True):
        img = tk.PhotoImage(master=master, width=16, height=16)
        img.put("#6b6b6b", to=(1, 1, 15, 15))
        img.put("#1a73e8" if checked else "#ffffff", to=(2, 2, 14, 14))
        if checked:
            for x, y in [(4, 7), (5, 8), (6, 9), (7, 8), (8, 7), (9, 6), (10, 5), (11, 4)]:
                img.put("#ffffff", to=(x, y, x + 1, y + 2))
        images.append(img)
    return images


def _dialog(master, title):
    win = tk.Toplevel(master)
    win.title(title)
    win.resizable(False, False)
    if master.winfo_viewable():
        win.transient(master)
    frm = ttk.Frame(win, padding=14)
    frm.pack(fill="both", expand=True)
    return win, frm


def _num(value: str, default: float) -> float:
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        return default


class LoginDialog:
    def __init__(self, master, st: Settings):
        self.st = st
        self.client = None
        self.win, frm = _dialog(master, f"{APP_NAME} - Odoo Girişi")
        url, user = st.get("odoo", "url"), st.get("odoo", "user")
        saved_pw = credentials.load(url, user)
        rows = [("url", "Odoo adresi", url, False), ("db", "Veritabanı", st.get("odoo", "db"), False),
                ("user", "Kullanıcı", user, False), ("password", "Şifre / API anahtarı", saved_pw, True)]
        self.vars = {}
        for i, (key, label, value, secret) in enumerate(rows):
            ttk.Label(frm, text=label).grid(row=i, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=value)
            ent = ttk.Entry(frm, textvariable=var, width=38, show="•" if secret else "")
            ent.grid(row=i, column=1, pady=3, padx=(8, 0))
            self.vars[key] = (var, ent)
        ttk.Label(frm, text="Veritabanı boş bırakılabilir (tek veritabanı varsa).", foreground="#777").grid(
            row=len(rows), column=1, sticky="w", padx=(8, 0))
        self.remember = tk.BooleanVar(value=bool(saved_pw))
        cb = ttk.Checkbutton(frm, text="Şifreyi hatırla", variable=self.remember)
        cb.grid(row=len(rows) + 1, column=1, sticky="w", padx=(8, 0), pady=(4, 0))
        if not credentials.available():
            cb.state(["disabled"])
        self.status = ttk.Label(frm, text="", foreground="#b00020", wraplength=380)
        self.status.grid(row=len(rows) + 2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=len(rows) + 3, column=0, columnspan=2, sticky="e", pady=(10, 0))
        self.btn_ok = ttk.Button(btns, text="Giriş", command=self.submit)
        self.btn_ok.pack(side="right")
        ttk.Button(btns, text="İptal", command=self.win.destroy).pack(side="right", padx=6)
        self.win.bind("<Return>", lambda e: self.submit())
        self.win.bind("<Escape>", lambda e: self.win.destroy())
        focus = "url" if not url else ("user" if not user else "password")
        self.vars[focus][1].focus_set()
        self.win.grab_set()

    def submit(self):
        url, db, user, pw = (self.vars[k][0].get().strip() for k in ("url", "db", "user", "password"))
        if not (url and user and pw):
            self.status.config(text="Adres, kullanıcı ve şifre gerekli.", foreground="#b00020")
            return
        self.btn_ok.state(["disabled"])
        self.status.config(text="Bağlanılıyor...", foreground="#555")
        client = OdooClient(url, db, user, pw, self.st.getint("odoo", "timeout") or 60)

        def ok(_):
            self.st.set("odoo", "url", client.url)
            self.st.set("odoo", "db", client.db)
            self.st.set("odoo", "user", user)
            self.st.save()
            if self.remember.get():
                credentials.save(client.url, user, pw)
            else:
                credentials.delete(client.url, user)
            self.client = client
            self.win.destroy()

        def err(e):
            self.btn_ok.state(["!disabled"])
            self.status.config(text=str(e), foreground="#b00020")

        run_bg(self.win, client.login, ok, err)




def _tree_style(root, name: str, rowheight: int = 30):
    st = ttk.Style(root)

    def strip(layout):
        out = []
        for item, opts in layout:
            if item.endswith(".indicator"):
                continue
            opts = dict(opts)
            if "children" in opts:
                opts["children"] = strip(opts["children"])
            out.append((item, opts))
        return out

    try:
        st.layout(f"{name}.Item", strip(st.layout("Treeview.Item")))
    except tk.TclError:
        pass
    st.configure(name, rowheight=rowheight)
    return name


class PrintPage(ttk.Frame):
    COLS = [("picking", "Transfer", 120), ("code", "Ürün Kodu", 120), ("name", "Ürün", 260),
            ("lot", "Lot/Seri", 100), ("qty", "Miktar", 70), ("copies", "Adet", 60)]

    def __init__(self, master, app):
        super().__init__(master, padding=(16, 12))
        self.app = app
        self.st, self.client = app.st, app.client
        self.lines: list[LabelLine] = []
        self.data: list[dict] = []
        self.code = ""
        self.tpl: LabelTemplate | None = None
        self.photo = None
        self._after = None
        self.img_off, self.img_on = _checkbox_images(master)

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Sipariş / Sevkiyat No").pack(side="left")
        self.code_var = tk.StringVar()
        ent = ttk.Entry(top, textvariable=self.code_var, width=28)
        ent.pack(side="left", padx=8)
        ent.bind("<Return>", lambda e: self.fetch())
        ent.focus_set()
        self.btn_fetch = ttk.Button(top, text="Getir", command=self.fetch)
        self.btn_fetch.pack(side="left")
        ttk.Button(top, text="Düzenle", command=app.show_settings).pack(side="right")
        self.info = ttk.Label(self, text="", font=(UI_FONT, 11, "bold"))
        self.info.pack(fill="x", pady=(10, 6))

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)
        left = ttk.Frame(paned)
        right = ttk.Frame(paned, padding=(12, 0, 0, 0))
        paned.add(left, weight=3)
        paned.add(right, weight=2)
        self.after(80, lambda: paned.sashpos(0, int(paned.winfo_width() * 0.56)) if paned.winfo_width() > 1 else None)

        self.tree = ttk.Treeview(left, columns=[c[0] for c in self.COLS], show="tree headings",
                                 selectmode="browse", style=_tree_style(master, "Labels.Treeview"))
        self.tree.heading("#0", text="✓", command=self.toggle_all)
        self.tree.column("#0", width=44, minwidth=44, stretch=False, anchor="center")
        for key, title, width in self.COLS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="center" if key in ("qty", "copies") else "w",
                             stretch=key == "name")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<Double-1>", self.on_double)
        self.tree.bind("<Return>", lambda e: self.edit_copies(self.tree.focus()))
        self.tree.bind("<F2>", lambda e: self.edit_copies(self.tree.focus()))
        self.tree.bind("<KeyPress>", self.on_key)
        self.tree.bind("<space>", lambda e: self.toggle_focused())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.schedule_preview())

        head = ttk.Frame(right)
        head.pack(fill="x")
        ttk.Label(head, text="Şablon").pack(side="left")
        self.tpl_var = tk.StringVar()
        self.tpl_box = ttk.Combobox(head, textvariable=self.tpl_var, state="readonly")
        self.tpl_box.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.tpl_box.bind("<<ComboboxSelected>>", lambda e: self.change_template())
        self.preview_box = tk.Frame(right, background="#e9ebee")
        self.preview_box.pack(fill="both", expand=True, pady=(8, 0))
        self.preview_lbl = tk.Label(self.preview_box, background="#e9ebee")
        self.preview_lbl.place(relx=0.5, rely=0.5, anchor="center")
        self.preview_box.bind("<Configure>", lambda e: self.schedule_preview())

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(12, 0))
        self.status = ttk.Label(bar, text="", foreground="#5f6368")
        self.status.pack(side="left")
        self.btn_print = ttk.Button(bar, text="Yazdır", style=style("Accent.TButton"),
                                    command=lambda: self.make("print"))
        self.btn_print.pack(side="right")
        self.btn_save = ttk.Button(bar, text="PDF İndir", command=lambda: self.make("save"))
        self.btn_save.pack(side="right", padx=8)
        self.reload_templates()

    def reload_templates(self):
        ts = ensure_templates(self.st)
        names = ts.names()
        self.tpl_box["values"] = names
        active = self.st.get("template", "active")
        self.tpl_var.set(active)
        old = self.tpl.to_dict() if self.tpl else None
        self.tpl = ts.load(active)
        if old != self.tpl.to_dict():
            self.resolve_data()
        self.schedule_preview()

    def change_template(self):
        self.st.set("template", "active", self.tpl_var.get())
        self.st.save()
        self.reload_templates()

    def busy(self, on: bool, msg: str = ""):
        for b in (self.btn_fetch, self.btn_save, self.btn_print):
            b.state(["disabled"] if on else ["!disabled"])
        self.winfo_toplevel().config(cursor="watch" if on else "")
        if msg:
            self.status.config(text=msg)

    def fetch(self):
        code = self.code_var.get().strip()
        if not code:
            return
        self.busy(True, f"{code} getiriliyor...")
        tpl = self.tpl

        def work():
            info, lines = load_order(self.client, self.st, code)
            errors = []
            return info, lines, resolve(self.client, tpl, lines, errors), errors

        def ok(res):
            info, lines, data, errors = res
            self.busy(False)
            self.show_field_errors(errors)
            self.code = info.sale_name or code
            self.lines, self.data = lines, data
            self.info.config(text="  |  ".join(p for p in (info.sale_name, info.partner) if p) or code)
            self.refresh()
            if lines:
                self.tree.selection_set("0")
                self.tree.focus("0")
            self.update_status()
            if not lines:
                self.status.config(text="Bu kayıtta etiketlenecek ürün bulunamadı.")

        def err(e):
            self.busy(False, "")
            messagebox.showerror(APP_NAME, str(e))

        run_bg(self, work, ok, err)

    def resolve_data(self):
        if not self.lines:
            self.data = []
            return
        tpl, lines = self.tpl, self.lines
        self.busy(True)

        errors = []

        def ok(data):
            self.busy(False)
            self.show_field_errors(errors)
            if tpl is self.tpl:
                self.data = data
                self.schedule_preview()
            self.update_status()

        def err(e):
            self.busy(False)
            self.data = [{} for _ in self.lines]
            messagebox.showerror(APP_NAME, str(e))

        run_bg(self, lambda: resolve(self.client, tpl, lines, errors), ok, err)

    def show_field_errors(self, errors):
        if errors:
            messagebox.showwarning(APP_NAME, f"'{self.tpl.name}' şablonunda hatalı alanlar var, etikette boş kalır:"
                                             "\n\n" + "\n".join(errors[:10]))

    def sample_for(self, tpl: LabelTemplate):
        if not self.lines or self.client is None:
            return None
        idx = self.current_index()
        return resolve(self.client, tpl, [self.lines[idx]])[0]

    def current_index(self) -> int:
        sel = self.tree.selection()
        if sel:
            return int(sel[0])
        return next((i for i, l in enumerate(self.lines) if l.selected), 0)

    def schedule_preview(self):
        if self._after:
            self.after_cancel(self._after)
        self._after = self.after(120, self.render_preview)

    def render_preview(self):
        self._after = None
        if not self.tpl:
            return
        w = max(120, self.preview_box.winfo_width() - 24)
        h = max(90, self.preview_box.winfo_height() - 24)
        idx = self.current_index()
        data = self.data[idx] if self.lines and idx < len(self.data) else {}
        try:
            pdf = renderer(self.st, self.tpl, {"use_template_size": "1"}).render_bytes(data)
            img = pdf_to_image(pdf, w, h)
        except Exception as e:
            self.preview_lbl.config(image="", text=str(e), wraplength=w)
            return
        self.photo = ImageTk.PhotoImage(img)
        self.preview_lbl.config(image=self.photo, text="")

    def update_status(self):
        sel = [l for l in self.lines if l.selected]
        self.status.config(text=f"{len(self.lines)} ürün, {len(sel)} seçili, "
                                f"{sum(l.copies for l in sel)} etiket" if self.lines else "")

    def _values(self, l):
        return (l.picking_name, l.product_code, l.product_name, l.lot_name, f"{l.qty:g} {l.uom}".strip(), l.copies)

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i, l in enumerate(self.lines):
            self.tree.insert("", "end", iid=str(i), image=self.img_on if l.selected else self.img_off,
                             values=self._values(l))

    def update_row(self, i: int):
        l = self.lines[i]
        self.tree.item(str(i), image=self.img_on if l.selected else self.img_off, values=self._values(l))
        self.update_status()

    def toggle_all(self):
        flag = not all(l.selected for l in self.lines)
        for l in self.lines:
            l.selected = flag
        self.refresh()
        self.update_status()

    def toggle_focused(self):
        iid = self.tree.focus()
        if iid:
            self.lines[int(iid)].selected = not self.lines[int(iid)].selected
            self.update_row(int(iid))

    def on_click(self, event):
        if self.tree.identify_region(event.x, event.y) in ("tree", "cell") and \
                self.tree.identify_column(event.x) == "#0":
            iid = self.tree.identify_row(event.y)
            if iid:
                self.lines[int(iid)].selected = not self.lines[int(iid)].selected
                self.update_row(int(iid))

    def on_double(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and self.tree.identify_column(event.x) != "#0":
            self.edit_copies(iid)

    def on_key(self, event):
        if event.char.isdigit() and self.tree.focus():
            self.edit_copies(self.tree.focus(), event.char)
            return "break"

    def edit_copies(self, iid, initial: str | None = None):
        if not iid:
            return
        col = f"#{len(self.COLS)}"
        self.tree.see(iid)
        bbox = self.tree.bbox(iid, col)
        if not bbox:
            return
        x, y, w, h = bbox
        var = tk.StringVar(value=initial if initial is not None else str(self.lines[int(iid)].copies))
        ent = ttk.Spinbox(self.tree, textvariable=var, from_=0, to=9999, increment=1, justify="center")
        ent.place(x=x - 30, y=y, width=w + 30, height=h)
        ent.focus_set()
        if initial is None:
            ent.select_range(0, "end")
        else:
            ent.icursor("end")

        done = []

        def commit(_=None):
            if done:
                return
            done.append(1)
            try:
                self.lines[int(iid)].copies = max(0, int(var.get()))
            except ValueError:
                pass
            ent.destroy()
            self.update_row(int(iid))

        ent.bind("<Return>", lambda e: (commit(), self.tree.focus_set(), "break")[-1])
        ent.bind("<FocusOut>", commit)
        ent.bind("<Escape>", lambda e: (ent.destroy(), self.tree.focus_set()))

    def make(self, mode: str):
        if not self.lines:
            return
        total = sum(l.copies for l in self.lines if l.selected)
        if total == 0:
            messagebox.showinfo(APP_NAME, "İşaretli ürün yok.")
            return
        if mode == "save":
            initial = self.st.get("label", "output_dir") or str(Path.home() / "Downloads")
            target = filedialog.asksaveasfilename(
                parent=self, title="PDF kaydet", defaultextension=".pdf",
                initialdir=initial if Path(initial).exists() else str(Path.home()),
                initialfile=f"{safe_name(self.code)}_etiket.pdf", filetypes=[("PDF", "*.pdf")])
            if not target:
                return
            out = Path(target)
            self.st.set("label", "output_dir", str(out.parent))
            self.st.save()
        else:
            out = temp_path(self.code)
        self.busy(True, f"{total} etiket hazırlanıyor...")
        data = self.data if len(self.data) == len(self.lines) else None

        def ok(res):
            pages, warnings = res
            self.busy(False)
            if warnings and not messagebox.askyesno(
                    APP_NAME, "\n\n".join(warnings) + "\n\nDevam edilsin mi?"):
                self.update_status()
                return
            if mode != "print":
                self.status.config(text=f"{pages} etiket kaydedildi: {out}")
                return
            self.busy(True, f"{pages} etiket yazıcıya gönderiliyor...")
            run_bg(self, lambda: print_pdf(out, self.st.get("print", "sumatra_path"), self.st.get("print", "printer")),
                   lambda target: (self.busy(False), self.status.config(text=f"{pages} etiket gönderildi: {target}")),
                   lambda e: (self.busy(False, ""), messagebox.showerror(APP_NAME, f"{e}\n\nPDF: {out}")))

        def err(e):
            self.busy(False, "")
            messagebox.showerror(APP_NAME, str(e))

        run_bg(self, lambda: build_pdf(self.client, self.st, self.tpl, self.lines, out, data), ok, err)


class SettingsPage(ttk.Frame):
    CAL = [("width_mm", "Kağıt genişliği (mm)"), ("height_mm", "Kağıt yüksekliği (mm)"),
           ("offset_x_mm", "Yatay kaydırma (mm, + sağa)"), ("offset_y_mm", "Dikey kaydırma (mm, + aşağı)"),
           ("scale_x_pct", "Yatay ölçek (%)"), ("scale_y_pct", "Dikey ölçek (%)")]
    CAL_DEFAULTS = {"width_mm": 100, "height_mm": 70, "offset_x_mm": 0, "offset_y_mm": 0,
                    "scale_x_pct": 100, "scale_y_pct": 100}

    def __init__(self, master, app):
        super().__init__(master, padding=(16, 12))
        self.app, self.st = app, app.st
        self.vars: dict[tuple[str, str], tk.Variable] = {}

        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Button(head, text="← Geri", command=self.back).pack(side="left")
        ttk.Label(head, text="Ayarlar", font=(UI_FONT, 14, "bold")).pack(side="left", padx=12)
        ttk.Button(head, text="Kaydet", style=style("Accent.TButton"), command=self.save).pack(side="right")
        self.saved_lbl = ttk.Label(head, text="", foreground="#188038")
        self.saved_lbl.pack(side="right", padx=10)

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, pady=(12, 0))
        nb.add(self._templates_tab(nb), text="Şablonlar")
        nb.add(self._calibration_tab(nb), text="Kağıt ve Kalibrasyon")
        nb.add(self._print_tab(nb), text="Yazdırma")
        nb.add(self._general_tab(nb), text="Genel")
        self.initial = self.values()

    def var(self, section, key, kind=tk.StringVar):
        v = kind(value=(self.st.get(section, key) == "1") if kind is tk.BooleanVar else self.st.get(section, key))
        self.vars[(section, key)] = v
        return v

    def values(self) -> dict:
        return {k: str(int(v.get())) if isinstance(v, tk.BooleanVar) else v.get().strip()
                for k, v in self.vars.items()}

    def _form(self, parent):
        frm = ttk.Frame(parent, padding=16)
        frm.columnconfigure(1, weight=0)
        return frm

    def _row(self, frm, r, label, widget):
        ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", pady=5, padx=(0, 16))
        widget.grid(row=r, column=1, sticky="w", pady=5)

    def _templates_tab(self, nb):
        frm = ttk.Frame(nb, padding=16)
        left = ttk.Frame(frm)
        left.pack(side="left", fill="both", expand=True)
        self.tlist = ttk.Treeview(left, columns=("size", "active"), show="tree headings", selectmode="browse",
                                  style=_tree_style(self, "Templates.Treeview", 28))
        self.tlist.heading("#0", text="Şablon")
        self.tlist.heading("size", text="Boyut")
        self.tlist.heading("active", text="")
        self.tlist.column("#0", width=280)
        self.tlist.column("size", width=110, anchor="center")
        self.tlist.column("active", width=80, anchor="center")
        self.tlist.pack(fill="both", expand=True)
        self.tlist.bind("<Double-1>", lambda e: self.edit_template())
        folder = ttk.Frame(left)
        folder.pack(fill="x", pady=(10, 0))
        ttk.Label(folder, text="Şablon klasörü").pack(side="left")
        fv = self.var("template", "folder")
        if not fv.get():
            fv.set(str(self.st.template_dir()))
        ttk.Entry(folder, textvariable=fv).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(folder, text="Gözat", command=self.browse_folder).pack(side="left")
        ttk.Button(folder, text="Varsayılan", command=lambda: fv.set(str(user_dir() / "templates"))).pack(
            side="left", padx=(6, 0))

        btns = ttk.Frame(frm, padding=(16, 0, 0, 0))
        btns.pack(side="right", fill="y")
        for text, cmd in [("Yeni", self.new_template), ("Düzenle", self.edit_template),
                          ("Kopyala", self.copy_template), ("Sil", self.delete_template), (None, None),
                          ("Etkin yap", self.activate_template), (None, None),
                          ("İçe aktar", self.import_template), ("Dışa aktar", self.export_template),
                          ("Odoo'dan al", self.odoo_template)]:
            if text is None:
                ttk.Separator(btns).pack(fill="x", pady=6)
            else:
                ttk.Button(btns, text=text, width=14, command=cmd).pack(fill="x", pady=3)
        self.fill_templates()
        return frm

    def fill_templates(self, select: str | None = None):
        ts = ensure_templates(self.st)
        active = self.st.get("template", "active")
        self.tlist.delete(*self.tlist.get_children())
        for name in ts.names():
            try:
                t = ts.load(name)
                size = f"{t.width_mm:g} x {t.height_mm:g} mm"
            except Exception:
                size = ""
            self.tlist.insert("", "end", iid=name, text=name, values=(size, "Etkin" if name == active else ""))
        target = select or active
        if self.tlist.exists(target):
            self.tlist.selection_set(target)
            self.tlist.see(target)

    def selected_template(self) -> str | None:
        sel = self.tlist.selection()
        return sel[0] if sel else None

    def open_designer(self, tpl: LabelTemplate, is_new=False):
        def saved(name):
            self.fill_templates(name)
            self.app.print_page.reload_templates()
        d = Designer(self.winfo_toplevel(), store(self.st), tpl, client=self.app.client,
                     sample=self.app.print_page.sample_for, on_saved=saved, is_new=is_new)
        d.win.focus_set()

    def new_template(self):
        ts = store(self.st)
        self.open_designer(LabelTemplate(ts.unique_name("Yeni Şablon"), 100, 70, []), is_new=True)

    def edit_template(self):
        name = self.selected_template()
        if name:
            self.open_designer(store(self.st).load(name))

    def copy_template(self):
        name = self.selected_template()
        if not name:
            return
        ts = store(self.st)
        tpl = ts.load(name).copy(ts.unique_name(f"{name} kopya"))
        ts.save(tpl)
        self.fill_templates(tpl.name)
        self.app.print_page.reload_templates()

    def delete_template(self):
        name = self.selected_template()
        if not name or not messagebox.askyesno(APP_NAME, f"'{name}' şablonu silinsin mi?", parent=self):
            return
        store(self.st).delete(name)
        self.fill_templates()
        self.app.print_page.reload_templates()

    def activate_template(self):
        name = self.selected_template()
        if name:
            self.st.set("template", "active", name)
            self.st.save()
            self.fill_templates(name)
            self.app.print_page.reload_templates()

    def import_template(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("Şablon", "*.json")])
        if not path:
            return
        try:
            import json
            ts = store(self.st)
            tpl = LabelTemplate.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
            tpl.name = ts.unique_name(tpl.name)
            ts.save(tpl)
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Şablon okunamadı: {e}", parent=self)
            return
        self.fill_templates(tpl.name)
        self.app.print_page.reload_templates()

    def export_template(self):
        name = self.selected_template()
        if not name:
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialfile=f"{safe_name(name)}.json",
                                            filetypes=[("Şablon", "*.json")])
        if path:
            store(self.st).export_file(name, Path(path))

    def odoo_template(self):
        self.winfo_toplevel().config(cursor="watch")

        def done_list(rows):
            self.winfo_toplevel().config(cursor="")
            if not rows:
                messagebox.showinfo(APP_NAME, "Odoo'da etiket şablonu bulunamadı.", parent=self)
                return
            tid = rows[0]["id"] if len(rows) == 1 else self.choose_odoo(rows)
            if tid is None:
                return
            self.winfo_toplevel().config(cursor="watch")
            run_bg(self, lambda: import_from_odoo(self.app.client, self.st, tid), done_import, fail)

        def done_import(name):
            self.winfo_toplevel().config(cursor="")
            self.fill_templates(name)
            self.app.print_page.reload_templates()

        def fail(e):
            self.winfo_toplevel().config(cursor="")
            messagebox.showerror(APP_NAME, str(e), parent=self)

        run_bg(self, lambda: list_templates(self.app.client), done_list, fail)

    def choose_odoo(self, rows):
        win = tk.Toplevel(self)
        win.title("Odoo şablonu")
        win.transient(self.winfo_toplevel())
        frm = ttk.Frame(win, padding=16)
        frm.pack(fill="both", expand=True)
        var = tk.StringVar(value=rows[0]["name"])
        ttk.Combobox(frm, textvariable=var, values=[r["name"] for r in rows], state="readonly", width=40).pack()
        result = {}
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="Al", style=style("Accent.TButton"),
                   command=lambda: (result.update(id=next(r["id"] for r in rows if r["name"] == var.get())),
                                    win.destroy())).pack(side="right")
        ttk.Button(btns, text="İptal", command=win.destroy).pack(side="right", padx=6)
        win.grab_set()
        self.wait_window(win)
        return result.get("id")

    def browse_folder(self):
        path = filedialog.askdirectory(parent=self)
        if not path:
            return
        target = TemplateStore(Path(path))
        current = store(self.st)
        if not target.names() and current.names() and messagebox.askyesno(
                APP_NAME, "Seçilen klasörde şablon yok. Mevcut şablonlar bu klasöre kopyalansın mı?", parent=self):
            for name in current.names():
                target.save(current.load(name))
        self.vars[("template", "folder")].set(path)

    def _calibration_tab(self, nb):
        frm = self._form(nb)
        use = self.var("calibration", "use_template_size", tk.BooleanVar)
        ttk.Checkbutton(frm, text="Kağıt boyutu şablon boyutuyla aynı", variable=use,
                        command=self._toggle_size).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.size_widgets = []
        for i, (key, label) in enumerate(self.CAL, start=1):
            v = self.var("calibration", key)
            sb = ttk.Spinbox(frm, textvariable=v, from_=-50, to=500, increment=0.5, width=10)
            self._row(frm, i, label, sb)
            if key in ("width_mm", "height_mm"):
                self.size_widgets.append(sb)
        row = ttk.Frame(frm)
        row.grid(row=len(self.CAL) + 1, column=0, columnspan=2, sticky="w", pady=(14, 0))
        ttk.Button(row, text="Test Önizle", command=lambda: self.test(False)).pack(side="left")
        ttk.Button(row, text="Test Yazdır", command=lambda: self.test(True)).pack(side="left", padx=6)
        ttk.Button(row, text="Varsayılan", command=self.reset_cal).pack(side="left")
        self._toggle_size()
        return frm

    def _toggle_size(self):
        on = self.vars[("calibration", "use_template_size")].get()
        for w in self.size_widgets:
            w.state(["disabled"] if on else ["!disabled"])

    def reset_cal(self):
        for k, v in self.CAL_DEFAULTS.items():
            self.vars[("calibration", k)].set(str(v))
        self.vars[("calibration", "use_template_size")].set(True)
        self._toggle_size()

    def cal_values(self) -> dict:
        out = {"use_template_size": "1" if self.vars[("calibration", "use_template_size")].get() else "0"}
        for key, _ in self.CAL:
            out[key] = _num(self.vars[("calibration", key)].get(), self.CAL_DEFAULTS[key])
        return out

    def test(self, send: bool):
        out = temp_path("kalibrasyon")
        try:
            renderer(self.st, active_template(self.st), self.cal_values()).render_test(out)
            if send:
                print_pdf(out, self.st.get("print", "sumatra_path"), self.vars[("print", "printer")].get())
            else:
                open_file(out)
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self)

    def _print_tab(self, nb):
        frm = self._form(nb)
        pv = self.var("print", "printer")
        self.printer_box = ttk.Combobox(frm, textvariable=pv, values=[""], width=40)
        self._row(frm, 0, "Yazıcı (boş: varsayılan)", self.printer_box)
        self._row(frm, 1, "Tarih biçimi", ttk.Combobox(frm, textvariable=self.var("label", "date_format"),
                                                       values=["%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"], width=14))
        exe = find_sumatra(self.st.get("print", "sumatra_path"))
        ttk.Label(frm, foreground="#5f6368", text="Doğrudan yazdırma: hazır" if exe else
                  "Doğrudan yazdırma bulunamadı, varsayılan PDF uygulaması kullanılır").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))
        run_bg(self, list_printers, lambda names: self.printer_box.configure(values=[""] + names), lambda e: None)
        return frm

    def _general_tab(self, nb):
        frm = self._form(nb)
        self._row(frm, 0, "Transfer türleri", ttk.Combobox(frm, textvariable=self.var("source", "picking_types"),
                                                          values=["outgoing", "all", "outgoing,internal"], width=20))
        self._row(frm, 1, "Varsayılan etiket adedi", ttk.Combobox(
            frm, textvariable=self.var("source", "default_copies"), values=["quantity", "1"], width=20))
        ttk.Button(frm, text="Güncellemeleri denetle", command=lambda: self.app.check_update(False)).grid(
            row=2, column=0, sticky="w", pady=(14, 0))
        ttk.Label(frm, text=f"{APP_NAME} {__version__}  |  {self.app.client.username} @ {self.app.client.db}",
                  foreground="#5f6368").grid(row=3, column=0, columnspan=2, sticky="w", pady=(14, 0))
        return frm

    def save(self):
        folder = self.vars[("template", "folder")].get().strip()
        if folder:
            try:
                TemplateStore(Path(folder))
            except OSError as e:
                messagebox.showerror(APP_NAME, f"Şablon klasörüne erişilemiyor: {folder}\n{e}", parent=self)
                return
        for (section, key), _ in self.vars.items():
            self.st.set(section, key, self.values()[(section, key)])
        for key, value in self.cal_values().items():
            self.st.set("calibration", key, value if key == "use_template_size" else f"{value:g}")
        if self.st.get("template", "folder") == str(user_dir() / "templates"):
            self.st.set("template", "folder", "")
        self.st.save()
        self.initial = self.values()
        self.saved_lbl.config(text="Kaydedildi")
        self.after(2500, lambda: self.saved_lbl.config(text=""))
        self.fill_templates()
        self.app.print_page.reload_templates()

    def back(self):
        if self.values() != self.initial:
            ans = messagebox.askyesnocancel(APP_NAME, "Değişiklikler kaydedilsin mi?", parent=self)
            if ans is None:
                return
            if ans:
                self.save()
        self.app.show_print()


class App:
    def __init__(self, root, st: Settings, client, check_updates: bool = True):
        self.root, self.st, self.client = root, st, client
        self.print_page = PrintPage(root, self)
        self.settings_page = None
        self.print_page.pack(fill="both", expand=True)
        if st.get("template", "folder") and not template_dir_ok(st):
            root.after(500, lambda: messagebox.showwarning(
                APP_NAME, f"Şablon klasörüne erişilemiyor:\n{st.get('template', 'folder')}\n\n"
                          f"Yerel klasör kullanılıyor: {user_dir() / 'templates'}"))
        if check_updates:
            root.after(1500, lambda: self.check_update(True))

    def show_settings(self):
        self.print_page.pack_forget()
        self.settings_page = SettingsPage(self.root, self)
        self.settings_page.pack(fill="both", expand=True)

    def show_print(self):
        if self.settings_page:
            self.settings_page.destroy()
            self.settings_page = None
        self.print_page.pack(fill="both", expand=True)
        self.print_page.reload_templates()

    def check_update(self, silent: bool):
        if not updater.is_installed():
            if not silent:
                messagebox.showinfo(APP_NAME, "Güncelleme yalnızca kurulu sürümde kullanılabilir.")
            return

        def ok(rel):
            if not updater.is_newer(rel["version"], __version__):
                if not silent:
                    messagebox.showinfo(APP_NAME, f"Güncel sürüm kullanılıyor ({__version__}).")
                return
            if messagebox.askyesno(APP_NAME, f"Yeni sürüm: {rel['version']} (kurulu: {__version__}).\n"
                                             "Şimdi güncellensin mi?"):
                run_bg(self.root, lambda: updater.download(rel["asset_url"], rel["asset_name"]),
                       self._install, lambda e: messagebox.showerror(APP_NAME, str(e)))

        def err(e):
            if not silent:
                messagebox.showerror(APP_NAME, str(e))

        run_bg(self.root, updater.latest_release, ok, err)

    def _install(self, path):
        updater.run_installer(path)
        self.root.destroy()


def _root():
    _dpi_aware()
    root = tk.Tk()
    root.title(f"{APP_NAME} {__version__}")
    root.geometry("1180x660")
    root.minsize(900, 500)
    apply_style(root)
    return root


def main(st: Settings | None = None):
    st = st or Settings()
    root = _root()
    root.withdraw()
    dlg = LoginDialog(root, st)
    root.wait_window(dlg.win)
    if not dlg.client:
        root.destroy()
        return
    root.deiconify()
    app = App(root, st, dlg.client)
    if st.get("template", "initialized") != "1":
        run_bg(root, lambda: first_run(dlg.client, st),
               lambda name: app.print_page.reload_templates(), lambda e: None)
    root.mainloop()


UI_SAMPLE = {
    "product.default_code": "P-0001", "product.name": "Çelik gövde ışıklı pano 50L",
    "picking.name": "WH/OUT/00001", "picking.group_id": "S00001", "sale.client_order_ref": "PO-ĞÜŞİÖÇ",
    "product.barcode": "P-0001", "lot.name": "LOT-0001",
}


def ui_check(out: str) -> None:
    from datetime import date
    root = _root()
    theme = apply_style(root)
    Path(out).with_suffix(".txt").write_text(f"{theme}\n{UI_FONT}\n", encoding="utf-8")
    tmp = Path(tempfile.mkdtemp())
    st = Settings(path=tmp / "settings.ini", base=tmp / "none.ini")
    st.set("template", "folder", str(tmp / "templates"))
    client = SimpleNamespace(username="demo", db="demo")
    app = App(root, st, client, check_updates=False)
    page = app.print_page
    page.code_var.set("S00001")
    page.info.config(text="S00001  |  Örnek Müşteri Şirketi")
    page.lines = [
        LabelLine(1, "P-0001", "Çelik gövde ışıklı pano 50L", 2, "Adet", 1, "WH/OUT/00001", 3, "LOT-0001", 1, 2),
        LabelLine(2, "P-0002", "Güneşlik bağlantı sacı", 3, "Adet", 1, "WH/OUT/00001", None, "", 1, 1, False),
    ]
    data = {}
    for el in page.tpl.elements:
        paths = split_paths(el.get("field", ""))
        if paths:
            data[el["id"]] = date.today() if paths[0] == "today" else UI_SAMPLE.get(paths[0], "")
    page.data = [data, data]
    page.refresh()
    page.tree.selection_set("0")
    page.update_status()

    def grab(name, widget):
        from PIL import ImageGrab
        widget.update()
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + widget.winfo_width(), y + widget.winfo_height())).save(name)

    def step2():
        try:
            page.render_preview()
            status = "preview=ok" if page.photo else f"preview=fail {page.preview_lbl.cget('text')}"
            status += f"\nsumatra={'yes' if find_sumatra() else 'no'}"
            with open(Path(out).with_suffix(".txt"), "a", encoding="utf-8") as f:
                f.write(status + "\n")
            grab(out, root)
            d = Designer(root, store(st), page.tpl, client=None)
            d.select(d.tpl.elements[10]["id"])
            root.after(1500, lambda: step3(d))
        except Exception:
            root.destroy()
            raise

    def step3(d):
        try:
            grab(str(Path(out).with_name(Path(out).stem + "_tasarim.png")), d.win)
        finally:
            root.destroy()

    root.after(2000, step2)
    root.mainloop()
