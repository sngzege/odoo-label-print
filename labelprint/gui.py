import ctypes
import math
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk
from types import SimpleNamespace

from . import APP_NAME, __version__, credentials, updater
from .discover import list_templates, scan_template
from .odoo import OdooClient
from .printing import open_file, print_pdf
from .service import apply_scan, build_pdf, load_order, renderer, safe_name, temp_path
from .orders import LabelLine
from .settings import FIELD_KEYS, FIELD_LABELS, Settings, user_dir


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


class TemplateDialog:
    def __init__(self, master, st: Settings, client: OdooClient, auto: bool = False):
        self.st, self.client = st, client
        self.saved = False
        self.scan = None
        self.win, frm = _dialog(master, "Şablon Eşleştirme")

        top = ttk.Frame(frm)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(top, text="Odoo etiket şablonu").pack(side="left")
        self.tpl_var = tk.StringVar()
        self.tpl_box = ttk.Combobox(top, textvariable=self.tpl_var, state="readonly", width=40)
        self.tpl_box.pack(side="left", padx=6)
        self.btn_scan = ttk.Button(top, text="Tara", command=self.do_scan)
        self.btn_scan.pack(side="left")

        ttk.Separator(frm).grid(row=1, column=0, columnspan=2, sticky="ew", pady=8)
        self.vars = {}
        for i, key in enumerate(FIELD_KEYS, start=2):
            ttk.Label(frm, text=FIELD_LABELS[key]).grid(row=i, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=st.get("fields", key))
            ttk.Entry(frm, textvariable=var, width=58).grid(row=i, column=1, sticky="w", padx=(8, 0), pady=2)
            self.vars[key] = var
        row = len(FIELD_KEYS) + 2
        self.logo_lbl = ttk.Label(frm, text=self._logo_text())
        self.logo_lbl.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.status = ttk.Label(frm, text="", foreground="#555", wraplength=520)
        self.status.grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        btns = ttk.Frame(frm)
        btns.grid(row=row + 2, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Kaydet", command=self.save).pack(side="right")
        ttk.Button(btns, text="İptal", command=self.win.destroy).pack(side="right", padx=6)
        self.win.grab_set()
        self.templates = []
        self.load_templates(auto)

    def _logo_text(self, logos=None):
        if logos is None:
            logos = [p for p in (self.st.get("label", "logo_right"), self.st.get("label", "logo_left")) if p]
        return f"Başlık logoları: {len(logos)} adet" if logos else "Başlık logoları: yok"

    def load_templates(self, auto):
        self.status.config(text="Şablonlar okunuyor...")
        self.btn_scan.state(["disabled"])

        def ok(rows):
            self.templates = rows
            names = [r["name"] for r in rows]
            self.tpl_box["values"] = names
            current = self.st.get("template", "name")
            if current in names:
                self.tpl_box.set(current)
            elif len(names) == 1:
                self.tpl_box.set(names[0])
            self.btn_scan.state(["!disabled"])
            if not names:
                self.status.config(text="Odoo'da etiket şablonu yok. Varsayılan eşleştirme kullanılır.")
            elif auto and self.tpl_var.get():
                self.do_scan()
            else:
                self.status.config(text="")

        def err(e):
            self.status.config(text=str(e), foreground="#b00020")

        run_bg(self.win, lambda: list_templates(self.client), ok, err)

    def do_scan(self):
        tpl = next((t for t in self.templates if t["name"] == self.tpl_var.get()), None)
        if not tpl:
            return
        self.btn_scan.state(["disabled"])
        self.status.config(text="Şablon taranıyor...", foreground="#555")

        def ok(scan):
            self.btn_scan.state(["!disabled"])
            self.scan = scan
            for key, path in scan.fields.items():
                self.vars[key].set(path)
            self.logo_lbl.config(text=self._logo_text(scan.logos))
            self.status.config(text="")

        def err(e):
            self.btn_scan.state(["!disabled"])
            self.status.config(text=str(e), foreground="#b00020")

        run_bg(self.win, lambda: scan_template(self.client, tpl["id"], user_dir() / "assets"), ok, err)

    def save(self):
        if self.scan:
            apply_scan(self.st, self.scan)
        for key, var in self.vars.items():
            self.st.set("fields", key, var.get().strip())
        self.st.set("template", "scanned", "1")
        self.st.save()
        self.saved = True
        self.win.destroy()


class CalibrationDialog:
    FIELDS = [
        ("width_mm", "Etiket genişliği (mm)"),
        ("height_mm", "Etiket yüksekliği (mm)"),
        ("offset_x_mm", "Yatay kaydırma (mm, + sağa)"),
        ("offset_y_mm", "Dikey kaydırma (mm, + aşağı)"),
        ("scale_x_pct", "Yatay ölçek (%)"),
        ("scale_y_pct", "Dikey ölçek (%)"),
    ]
    DEFAULTS = {"width_mm": 100, "height_mm": 70, "offset_x_mm": 0, "offset_y_mm": 0,
                "scale_x_pct": 100, "scale_y_pct": 100}

    def __init__(self, master, st: Settings):
        self.st = st
        self.win, frm = _dialog(master, "Kalibrasyon")
        cal = st.calibration()
        self.vars = {}
        for i, (key, label) in enumerate(self.FIELDS):
            ttk.Label(frm, text=label).grid(row=i, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=f"{cal[key]:g}")
            ttk.Spinbox(frm, textvariable=var, from_=-50, to=500, increment=0.5, width=10).grid(
                row=i, column=1, sticky="w", padx=(8, 0), pady=3)
            self.vars[key] = var
        n = len(self.FIELDS)
        ttk.Label(frm, foreground="#777", wraplength=360, justify="left", text=(
            "Test etiketini yazdırın. Çerçeve her kenardan 1 mm içeride olmalıdır. "
            "Baskı sağa kaymışsa yatay kaydırmayı eksi, aşağı kaymışsa dikey kaydırmayı eksi yönde girin.")
        ).grid(row=n, column=0, columnspan=2, sticky="w", pady=(8, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=n + 1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(btns, text="Varsayılan", command=self.reset).pack(side="left")
        ttk.Button(btns, text="Test Önizle", command=lambda: self.test(False)).pack(side="left", padx=4)
        ttk.Button(btns, text="Test Yazdır", command=lambda: self.test(True)).pack(side="left")
        ttk.Button(btns, text="Kaydet", command=self.save).pack(side="right")
        ttk.Button(btns, text="İptal", command=self.win.destroy).pack(side="right", padx=6)
        self.win.grab_set()

    def values(self) -> dict:
        return {k: _num(v.get(), self.DEFAULTS[k]) for k, v in self.vars.items()}

    def reset(self):
        for k, v in self.DEFAULTS.items():
            self.vars[k].set(str(v))

    def test(self, send: bool):
        out = temp_path("kalibrasyon")
        try:
            renderer(self.st, self.values()).render_test(out)
            if send:
                print_pdf(out, self.st.get("print", "sumatra_path"), self.st.get("print", "printer"))
            else:
                open_file(out)
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self.win)

    def save(self):
        vals = self.values()
        if vals["width_mm"] <= 0 or vals["height_mm"] <= 0 or vals["scale_x_pct"] <= 0 or vals["scale_y_pct"] <= 0:
            messagebox.showerror(APP_NAME, "Boyut ve ölçek sıfırdan büyük olmalıdır.", parent=self.win)
            return
        for k, v in vals.items():
            self.st.set("calibration", k, f"{v:g}")
        self.st.save()
        self.win.destroy()


class GeneralDialog:
    def __init__(self, master, st: Settings):
        self.st = st
        self.win, frm = _dialog(master, "Genel Ayarlar")
        self.vars = {}

        def row(i, label, section, key, widget="entry", values=None):
            ttk.Label(frm, text=label).grid(row=i, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=st.get(section, key))
            if widget == "combo":
                w = ttk.Combobox(frm, textvariable=var, values=values, width=34)
            else:
                w = ttk.Entry(frm, textvariable=var, width=36)
            w.grid(row=i, column=1, sticky="w", padx=(8, 0), pady=3)
            self.vars[(section, key)] = var
            return w

        row(0, "Transfer türleri", "source", "picking_types", "combo", ["outgoing", "all", "outgoing,internal"])
        row(1, "Varsayılan etiket adedi", "source", "default_copies", "combo", ["quantity", "1"])
        row(2, "Etiket başlığı", "label", "title")
        row(3, "Tarih biçimi", "label", "date_format", "combo", ["%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"])
        row(4, "Yazıcı adı (boş: varsayılan)", "print", "printer")
        row(5, "SumatraPDF yolu (isteğe bağlı)", "print", "sumatra_path")
        ttk.Button(frm, text="Gözat", command=self.browse).grid(row=5, column=2, padx=(4, 0))
        ttk.Label(frm, foreground="#777", wraplength=420, justify="left", text=(
            "quantity: ürün miktarı kadar etiket, 1: her satır için bir etiket. "
            "SumatraPDF tanımlıysa ölçeklendirme olmadan yazdırılır.")).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=7, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Kaydet", command=self.save).pack(side="right")
        ttk.Button(btns, text="İptal", command=self.win.destroy).pack(side="right", padx=6)
        self.win.grab_set()

    def browse(self):
        path = filedialog.askopenfilename(parent=self.win, filetypes=[("SumatraPDF", "*.exe")])
        if path:
            self.vars[("print", "sumatra_path")].set(path)

    def save(self):
        for (section, key), var in self.vars.items():
            self.st.set(section, key, var.get().strip())
        self.st.save()
        self.win.destroy()


class MainWindow(ttk.Frame):
    COLS = [("picking", "Transfer", 130), ("code", "Ürün Kodu", 130), ("name", "Ürün", 300),
            ("lot", "Lot/Seri", 110), ("qty", "Miktar", 80), ("copies", "Etiket Adedi", 95)]

    def __init__(self, root, st: Settings, client: OdooClient, check_updates: bool = True):
        super().__init__(root, padding=10)
        self.root, self.st, self.client = root, st, client
        self.lines = []
        self.code = ""
        self.img_off, self.img_on = _checkbox_images(root)
        self.pack(fill="both", expand=True)
        self._menu()

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Sipariş / Transfer No:").pack(side="left")
        self.code_var = tk.StringVar()
        ent = ttk.Entry(top, textvariable=self.code_var, width=28)
        ent.pack(side="left", padx=6)
        ent.bind("<Return>", lambda e: self.fetch())
        ent.focus_set()
        self.btn_fetch = ttk.Button(top, text="Getir", command=self.fetch)
        self.btn_fetch.pack(side="left")
        ttk.Label(top, text=f"{client.username} @ {client.db}", foreground="#666").pack(side="right")

        self.info = ttk.Label(self, text="", font=(UI_FONT, 11, "bold"))
        self.info.pack(fill="x", pady=(8, 4))

        tree_frame = ttk.Frame(self)
        tree_frame.pack(fill="both", expand=True)
        self._tree_style()
        self.tree = ttk.Treeview(tree_frame, columns=[c[0] for c in self.COLS], show="tree headings",
                                 selectmode="extended", style="Labels.Treeview")
        self.tree.heading("#0", text="✓", command=self.toggle_all)
        self.tree.column("#0", width=44, minwidth=44, stretch=False, anchor="center")
        for key, title, width in self.COLS:
            self.tree.heading(key, text=title)
            anchor = "center" if key in ("qty", "copies") else "w"
            self.tree.column(key, width=width, anchor=anchor, stretch=key == "name")
        sb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<Double-1>", self.on_double)
        self.tree.bind("<space>", lambda e: self.toggle_selected())

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(8, 0))
        ttk.Button(bar, text="Tümünü Seç", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(bar, text="Seçimi Kaldır", command=lambda: self.set_all(False)).pack(side="left", padx=4)
        ttk.Button(bar, text="Adet = 1", command=self.copies_one).pack(side="left")
        ttk.Button(bar, text="Adet = Miktar", command=self.copies_qty).pack(side="left", padx=4)
        self.btn_print = ttk.Button(bar, text="Yazdır", command=lambda: self.make("print"))
        self.btn_print.pack(side="right")
        self.btn_save = ttk.Button(bar, text="PDF İndir", command=lambda: self.make("save"))
        self.btn_save.pack(side="right", padx=4)
        self.btn_preview = ttk.Button(bar, text="Önizle", command=lambda: self.make("preview"))
        self.btn_preview.pack(side="right")

        self.status = ttk.Label(self, text="Hazır.", foreground="#555")
        self.status.pack(fill="x", pady=(6, 0))
        if check_updates:
            root.after(1500, lambda: self.check_update(silent=True))

    def _tree_style(self):
        style = ttk.Style(self.root)

        def strip(layout):
            out = []
            for name, opts in layout:
                if name.endswith(".indicator"):
                    continue
                opts = dict(opts)
                if "children" in opts:
                    opts["children"] = strip(opts["children"])
                out.append((name, opts))
            return out

        try:
            style.layout("Labels.Treeview.Item", strip(style.layout("Treeview.Item")))
        except tk.TclError:
            pass
        style.configure("Labels.Treeview", rowheight=30)

    def _menu(self):
        menubar = tk.Menu(self.root)
        m = tk.Menu(menubar, tearoff=0)
        m.add_command(label="Şablon Eşleştirme...", command=self.open_template)
        m.add_command(label="Kalibrasyon...", command=lambda: self._wait(CalibrationDialog(self.root, self.st).win))
        m.add_command(label="Genel Ayarlar...", command=lambda: self._wait(GeneralDialog(self.root, self.st).win))
        m.add_separator()
        m.add_command(label="Güncellemeleri Denetle", command=lambda: self.check_update(silent=False))
        m.add_command(label="Hakkında", command=lambda: messagebox.showinfo(
            APP_NAME, f"{APP_NAME} {__version__}\nAyar klasörü: {user_dir()}"))
        menubar.add_cascade(label="Ayarlar", menu=m)
        self.root.config(menu=menubar)

    def _wait(self, win):
        self.root.wait_window(win)

    def open_template(self, auto=False):
        self._wait(TemplateDialog(self.root, self.st, self.client, auto=auto).win)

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
                self.status.config(text="Güncelleme indiriliyor...")
                run_bg(self.root, lambda: updater.download(rel["asset_url"], rel["asset_name"]),
                       self._install, lambda e: messagebox.showerror(APP_NAME, str(e)))

        def err(e):
            if not silent:
                messagebox.showerror(APP_NAME, str(e))

        run_bg(self.root, updater.latest_release, ok, err)

    def _install(self, path):
        updater.run_installer(path)
        self.root.destroy()

    def busy(self, on: bool, msg: str = ""):
        for b in (self.btn_fetch, self.btn_preview, self.btn_save, self.btn_print):
            b.state(["disabled"] if on else ["!disabled"])
        self.root.config(cursor="watch" if on else "")
        if msg:
            self.status.config(text=msg)

    def fetch(self):
        code = self.code_var.get().strip()
        if not code:
            return
        self.busy(True, f"{code} getiriliyor...")

        def ok(res):
            info, lines = res
            self.busy(False)
            self.code = info.sale_name or code
            self.lines = lines
            self.info.config(text="  |  ".join(p for p in (info.sale_name, info.partner) if p) or code)
            self.refresh()
            self.update_status()
            if not lines:
                self.status.config(text="Bu kayıtta etiketlenecek ürün bulunamadı.")

        def err(e):
            self.busy(False, "Hata.")
            messagebox.showerror(APP_NAME, str(e))

        run_bg(self.root, lambda: load_order(self.client, self.st, code), ok, err)

    def update_status(self):
        sel = [l for l in self.lines if l.selected]
        self.status.config(text=f"{len(self.lines)} ürün, {len(sel)} seçili, "
                                f"{sum(l.copies for l in sel)} etiket basılacak.")

    def _row_values(self, l):
        return (l.picking_name, l.product_code, l.product_name, l.lot_name, f"{l.qty:g} {l.uom}".strip(), l.copies)

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i, l in enumerate(self.lines):
            self.tree.insert("", "end", iid=str(i), image=self.img_on if l.selected else self.img_off,
                             values=self._row_values(l))

    def update_row(self, i: int):
        l = self.lines[i]
        self.tree.item(str(i), image=self.img_on if l.selected else self.img_off, values=self._row_values(l))
        self.update_status()

    def set_all(self, flag: bool):
        for l in self.lines:
            l.selected = flag
        self.refresh()
        self.update_status()

    def toggle_all(self):
        self.set_all(not all(l.selected for l in self.lines))

    def copies_one(self):
        for l in self.lines:
            l.copies = 1
        self.refresh()
        self.update_status()

    def copies_qty(self):
        for l in self.lines:
            l.copies = max(1, int(math.ceil(l.qty - 1e-9))) if l.qty > 0 else 1
        self.refresh()
        self.update_status()

    def toggle_selected(self):
        for iid in self.tree.selection():
            self.lines[int(iid)].selected = not self.lines[int(iid)].selected
            self.update_row(int(iid))

    def on_click(self, event):
        if self.tree.identify_region(event.x, event.y) not in ("tree", "cell"):
            return
        if self.tree.identify_column(event.x) == "#0":
            iid = self.tree.identify_row(event.y)
            if iid:
                self.lines[int(iid)].selected = not self.lines[int(iid)].selected
                self.update_row(int(iid))
                return "break"

    def on_double(self, event):
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if not iid or col != f"#{len(self.COLS)}":
            return
        bbox = self.tree.bbox(iid, col)
        if not bbox:
            return
        x, y, w, h = bbox
        var = tk.StringVar(value=str(self.lines[int(iid)].copies))
        ent = ttk.Entry(self.tree, textvariable=var, justify="center")
        ent.place(x=x, y=y, width=w, height=h)
        ent.focus_set()
        ent.select_range(0, "end")

        def commit(_=None):
            try:
                self.lines[int(iid)].copies = max(0, int(var.get()))
            except ValueError:
                pass
            ent.destroy()
            self.update_row(int(iid))

        ent.bind("<Return>", commit)
        ent.bind("<FocusOut>", commit)
        ent.bind("<Escape>", lambda e: ent.destroy())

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
                parent=self.root, title="PDF kaydet", defaultextension=".pdf",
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

        def ok(res):
            pages, missing = res
            self.busy(False)
            if missing and not messagebox.askyesno(
                    APP_NAME, "Şu ürünlerin Odoo'da görseli yok:\n\n" + "\n".join(missing[:15]) +
                    ("\n..." if len(missing) > 15 else "") + "\n\nDevam edilsin mi?"):
                self.status.config(text="İptal edildi.")
                return
            try:
                if mode == "print":
                    how = print_pdf(out, self.st.get("print", "sumatra_path"), self.st.get("print", "printer"))
                    self.status.config(text=f"{pages} etiket yazdırmaya gönderildi ({how}).")
                elif mode == "save":
                    self.status.config(text=f"{pages} etiket kaydedildi: {out}")
                else:
                    open_file(out)
                    self.status.config(text=f"{pages} etiket önizleniyor.")
            except Exception as e:
                messagebox.showerror(APP_NAME, f"{e}\n\nPDF: {out}")

        def err(e):
            self.busy(False, "Hata.")
            messagebox.showerror(APP_NAME, str(e))

        run_bg(self.root, lambda: build_pdf(self.client, self.st, self.lines, out), ok, err)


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
    win = MainWindow(root, st, dlg.client)
    if st.get("template", "scanned") != "1":
        root.after(200, lambda: win.open_template(auto=True))
    root.mainloop()


def _root():
    _dpi_aware()
    root = tk.Tk()
    root.title(f"{APP_NAME} {__version__}")
    root.geometry("1040x600")
    root.minsize(800, 440)
    apply_style(root)
    return root


def ui_check(out: str) -> None:
    root = _root()
    theme = apply_style(root)
    Path(out).with_suffix(".txt").write_text(f"{theme}\n{UI_FONT}\n", encoding="utf-8")
    st = Settings(path=Path(tempfile.gettempdir()) / "olp_uicheck.ini")
    win = MainWindow(root, st, SimpleNamespace(username="demo", db="demo"), check_updates=False)
    win.code_var.set("S00001")
    win.info.config(text="S00001  |  Örnek Müşteri Şirketi")
    win.lines = [
        LabelLine(1, "P-0001", "Çelik gövde ışıklı pano 50L", 2, "Adet", 1, "WH/OUT/00001", None, "", 1, 2),
        LabelLine(2, "P-0002", "Güneşlik bağlantı sacı", 3, "Adet", 1, "WH/OUT/00001", 3, "LOT-ĞÜŞİÖÇ", 1, 1, False),
    ]
    win.refresh()
    win.update_status()

    def shot():
        dlg = CalibrationDialog(root, st)
        dlg.win.geometry(f"+{root.winfo_rootx() + 520}+{root.winfo_rooty() + 120}")
        root.update()
        root.after(1200, lambda: grab(dlg))

    def grab(dlg):
        try:
            from PIL import ImageGrab
            x, y = root.winfo_rootx(), root.winfo_rooty()
            ImageGrab.grab(bbox=(x - 10, y - 40, x + root.winfo_width() + 10, y + root.winfo_height() + 10)).save(out)
        finally:
            dlg.win.destroy()
            root.destroy()

    root.after(1500, shot)
    root.mainloop()
