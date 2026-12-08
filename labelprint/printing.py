import os
import subprocess
import sys
from pathlib import Path

from .settings import app_dir

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def open_file(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def find_sumatra(custom: str = "") -> Path | None:
    candidates = [Path(custom)] if custom else []
    candidates.append(app_dir() / "SumatraPDF" / "SumatraPDF.exe")
    return next((p for p in candidates if p.is_file()), None)


def sumatra_command(exe: Path, pdf: Path, printer: str = "") -> list[str]:
    cmd = [str(exe)]
    cmd += ["-print-to", printer] if printer else ["-print-to-default"]
    return cmd + ["-print-settings", "noscale", "-silent", str(pdf)]


def list_printers() -> list[str]:
    if not sys.platform.startswith("win"):
        return []
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Printer | Select-Object -ExpandProperty Name"],
            capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
        return [line.strip() for line in out.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def print_pdf(path: Path, sumatra_path: str = "", printer: str = "") -> str:
    exe = find_sumatra(sumatra_path)
    if exe:
        res = subprocess.run(sumatra_command(exe, path, printer), capture_output=True, timeout=180,
                             creationflags=NO_WINDOW)
        if res.returncode != 0:
            raise RuntimeError(f"Yazdırılamadı ({printer or 'varsayılan yazıcı'}).")
        return printer or "varsayılan yazıcı"
    if sys.platform.startswith("win"):
        os.startfile(str(path), "print")
        return "varsayılan yazıcı"
    subprocess.run(["lp"] + (["-d", printer] if printer else []) + [str(path)], check=True)
    return printer or "varsayılan yazıcı"
