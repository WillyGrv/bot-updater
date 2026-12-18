"""
Lanceur "app de bureau" pour CompanyStatusBot.

Empaqueté avec PyInstaller (voir build_app.sh), ce module remplace l'usage
`python app.py` + navigateur : il démarre le serveur Flask local en arrière-plan
puis ouvre une fenêtre native (pywebview) dessus. Plus besoin de Terminal ni de
navigateur pour l'utilisateur final — double-clic sur CompanyStatusBot.app.

Le Chromium piloté par Playwright (pour l'automatisation elle-même) reste
visible dans sa propre fenêtre séparée, comme en usage normal (SSO/MFA
fonctionnent toujours puisqu'il n'est pas headless).

Fichiers de travail (session, input/data.csv, results/, screenshots/) : stockés
dans ~/CompanyStatusBot/ au lieu du dossier courant, pour que tout persiste au
même endroit quel que soit le lieu depuis lequel l'app est lancée.
"""
import os
import socket
import sys
import threading


def _resource_path(relative: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _prepare_work_dir() -> str:
    work_dir = os.path.join(os.path.expanduser("~"), "CompanyStatusBot")
    os.makedirs(os.path.join(work_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(work_dir, "results"), exist_ok=True)
    data_csv = os.path.join(work_dir, "input", "data.csv")
    if not os.path.exists(data_csv):
        with open(data_csv, "w", encoding="utf-8") as f:
            f.write("id\n")
    return work_dir


if getattr(sys, "frozen", False):
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = _resource_path("pw-browsers")

os.chdir(_prepare_work_dir())
sys.path.insert(0, _resource_path("."))

import app as flask_app_module  # noqa: E402  (après chdir + sys.path, volontaire)
import webview  # noqa: E402

# Flask calcule son dossier de templates à partir de __file__ du module `app`,
# ce qui ne pointe pas vers le bon endroit une fois empaqueté : on le force.
import jinja2  # noqa: E402

flask_app_module.app.jinja_loader = jinja2.FileSystemLoader(_resource_path("templates"))


def _run_server(port: int) -> None:
    flask_app_module.app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)


def main() -> None:
    port = _free_port()
    thread = threading.Thread(target=_run_server, args=(port,), daemon=True)
    thread.start()

    webview.create_window(
        "CompanyStatusBot",
        f"http://127.0.0.1:{port}",
        width=900,
        height=850,
    )
    webview.start()


if __name__ == "__main__":
    main()
