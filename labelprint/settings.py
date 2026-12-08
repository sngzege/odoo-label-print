import configparser
import os
import sys
from pathlib import Path

from . import APP_ID


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def user_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    path = Path(base) / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


DEFAULTS = {
    "odoo": {"url": "", "db": "", "user": "", "timeout": "60"},
    "template": {"active": "", "folder": "", "initialized": "0"},
    "source": {"picking_types": "outgoing", "default_copies": "quantity"},
    "label": {"date_format": "%d-%m-%Y", "output_dir": ""},
    "calibration": {
        "use_template_size": "1",
        "width_mm": "100",
        "height_mm": "70",
        "offset_x_mm": "0",
        "offset_y_mm": "0",
        "scale_x_pct": "100",
        "scale_y_pct": "100",
    },
    "print": {"sumatra_path": "", "printer": ""},
}


class Settings:
    def __init__(self, path: Path | None = None, base: Path | None = None):
        self.path = Path(path) if path else user_dir() / "settings.ini"
        self.cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";", "#"))
        self.cp.read_dict(DEFAULTS)
        base = base if base is not None else app_dir() / "config.ini"
        if base and Path(base).exists():
            self.cp.read(base, encoding="utf-8")
        if self.path.exists():
            self.cp.read(self.path, encoding="utf-8")

    def get(self, section: str, key: str) -> str:
        return self.cp.get(section, key, fallback="").strip()

    def getint(self, section: str, key: str) -> int:
        try:
            return int(float(self.get(section, key) or 0))
        except ValueError:
            return 0

    def getfloat(self, section: str, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(section, key).replace(",", "."))
        except ValueError:
            return default

    def set(self, section: str, key: str, value) -> None:
        if not self.cp.has_section(section):
            self.cp.add_section(section)
        self.cp.set(section, key, "" if value is None else str(value))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            self.cp.write(f)

    def template_dir(self) -> Path:
        raw = self.get("template", "folder")
        return Path(raw) if raw else user_dir() / "templates"

    def calibration(self) -> dict:
        return {
            "use_template_size": self.get("calibration", "use_template_size") or "1",
            "width_mm": self.getfloat("calibration", "width_mm", 100.0) or 100.0,
            "height_mm": self.getfloat("calibration", "height_mm", 70.0) or 70.0,
            "offset_x_mm": self.getfloat("calibration", "offset_x_mm", 0.0),
            "offset_y_mm": self.getfloat("calibration", "offset_y_mm", 0.0),
            "scale_x_pct": self.getfloat("calibration", "scale_x_pct", 100.0) or 100.0,
            "scale_y_pct": self.getfloat("calibration", "scale_y_pct", 100.0) or 100.0,
        }
