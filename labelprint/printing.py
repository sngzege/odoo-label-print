import os
import subprocess
import sys
from pathlib import Path


def open_file(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def print_pdf(path: Path, sumatra_path: str = "", printer: str = "") -> str:
    """Sends the PDF to a printer. Returns a short description of the method used."""
    if sumatra_path and Path(sumatra_path).exists():
        cmd = [sumatra_path]
        cmd += ["-print-to", printer] if printer else ["-print-to-default"]
        cmd += ["-print-settings", "noscale", "-silent", str(path)]
        subprocess.run(cmd, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return f"SumatraPDF -> {printer or 'varsayılan yazıcı'}"
    if sys.platform.startswith("win"):
        os.startfile(str(path), "print")  # noqa: S606
        return "Varsayılan PDF uygulaması -> varsayılan yazıcı"
    cmd = ["lp"] + (["-d", printer] if printer else []) + [str(path)]
    subprocess.run(cmd, check=True)
    return f"lp -> {printer or 'varsayılan yazıcı'}"
