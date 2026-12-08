import sys
import traceback


def _log_crash():
    from labelprint.settings import user_dir
    path = user_dir() / "error.log"
    with open(path, "a", encoding="utf-8") as f:
        f.write(traceback.format_exc() + "\n")
    return path


if __name__ == "__main__":
    try:
        from labelprint.__main__ import main
        code = main()
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        path = _log_crash()
        if sys.stderr:
            traceback.print_exc()
        try:
            import tkinter.messagebox as mb
            if len(sys.argv) == 1:
                mb.showerror("Odoo Label Print", f"Beklenmeyen hata. Ayrıntılar: {path}")
        except Exception:  # noqa: BLE001
            pass
        code = 1
    sys.exit(code)
