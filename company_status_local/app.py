"""
Interface web locale pour CompanyStatusBot ET ScrapBot — alternative plus lisible
au terminal (company_status_updater.py / admin_payplug/scrapbot.py). Deux bots
disponibles, choisis via le champ "bot" du formulaire. Même logique (bot.py /
scrapbot.py), mêmes fichiers de session (session.json / sandbox_session.json), le
navigateur Chromium s'ouvre toujours en visible sur CETTE machine (SSO Okta / MFA
fonctionnent normalement).

Lancement :
    python app.py
Puis ouvrir http://127.0.0.1:5050 dans le navigateur.
"""
import asyncio
import os
import threading
import uuid
from flask import Flask, jsonify, render_template, request, send_file

import bot
import scrapbot

app = Flask(__name__)
JOBS = {}

DATA_SOURCE = "input/data.csv"


class Confirm:
    """Pont entre le thread du job (asyncio) et les requêtes Flask : .ask() attend
    (sans bloquer le thread Flask) que l'utilisateur clique Confirmer/Annuler côté
    interface, qui appelle .answer()."""

    def __init__(self):
        self._event = threading.Event()
        self._result = False

    async def ask(self, question: str) -> bool:
        self._event.clear()
        while not self._event.is_set():
            await asyncio.sleep(0.3)
        return self._result

    def answer(self, accepted: bool) -> None:
        self._result = accepted
        self._event.set()


def make_log(job: dict):
    def log(msg: str) -> None:
        if msg == "###AWAITING_CONFIRMATION###":
            job["status"] = "awaiting_confirmation"
            return
        job["logs"].append(msg)
    return log


def run_job_thread(job_id: str, bot_choice: str, environment: str, status_value: str,
                    target_keys: list, company_ids: list, credentials) -> None:
    job = JOBS[job_id]
    log = make_log(job)
    confirm = Confirm()
    job["confirm"] = confirm

    try:
        if bot_choice == "scrapbot":
            results, log_file = asyncio.run(
                scrapbot.run_job(target_keys, company_ids, credentials, confirm, log)
            )
            ok_key = "status"
        else:
            results, log_file = asyncio.run(
                bot.run_job(environment, status_value, company_ids, credentials, confirm, log)
            )
            ok_key = "result"

        job["status"]      = "done"
        job["result_file"] = log_file
        job["counts"] = {
            "ok":    sum(1 for r in results if r[ok_key] == "OK"),
            "total": len(results),
        }
    except Exception as e:
        job["status"] = "error"
        job["logs"].append(f"✗ Erreur fatale : {e}")


@app.route("/")
def index():
    default_ids = ""
    if os.path.exists(DATA_SOURCE):
        try:
            with open(DATA_SOURCE, encoding="utf-8") as f:
                lines = [l.strip() for l in f.readlines()]
            lines = [l for l in lines if l and l.lower() != "id"]
            default_ids = "\n".join(lines)
        except Exception:
            pass
    return render_template(
        "index.html",
        environments=bot.ENVIRONMENTS,
        status_options=bot.STATUS_OPTIONS,
        scrap_targets=scrapbot.SCRAP_TARGETS,
        default_ids=default_ids,
    )


@app.route("/run", methods=["POST"])
def run():
    data = request.get_json(force=True)

    bot_choice = data.get("bot") if data.get("bot") in ("company_status", "scrapbot") else "company_status"
    environment = data.get("environment") if data.get("environment") in bot.ENVIRONMENTS else "prod"
    status_value = data.get("status") if data.get("status") in bot.STATUS_OPTIONS else next(iter(bot.STATUS_OPTIONS))
    target_keys = [k for k in (data.get("targets") or []) if k in scrapbot.SCRAP_TARGETS]

    raw_ids = data.get("ids") or ""
    company_ids = [line.strip() for line in raw_ids.splitlines() if line.strip()]
    if not company_ids:
        return jsonify({"error": "Aucun ID fourni."}), 400

    login = (data.get("login") or "").strip()
    password = (data.get("password") or "").strip()
    credentials = (login, password) if login and password else None

    job_id = uuid.uuid4().hex
    JOBS[job_id] = {"status": "running", "logs": [], "result_file": None, "counts": None}

    thread = threading.Thread(
        target=run_job_thread,
        args=(job_id, bot_choice, environment, status_value, target_keys, company_ids, credentials),
        daemon=True,
    )
    thread.start()

    return jsonify({"job_id": job_id})


@app.route("/status/<job_id>")
def status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "job inconnu"}), 404
    return jsonify({
        "status": job["status"],
        "log": "\n".join(job["logs"]),
        "counts": job["counts"],
        "has_result": bool(job["result_file"]),
    })


@app.route("/confirm/<job_id>", methods=["POST"])
def confirm(job_id):
    job = JOBS.get(job_id)
    if not job or job["status"] != "awaiting_confirmation" or "confirm" not in job:
        return jsonify({"error": "rien à confirmer"}), 400

    accepted = bool(request.get_json(force=True).get("accept"))
    job["status"] = "running"
    job["confirm"].answer(accepted)
    return jsonify({"ok": True})


@app.route("/download/<job_id>")
def download(job_id):
    job = JOBS.get(job_id)
    if not job or not job["result_file"]:
        return jsonify({"error": "pas de résultat"}), 404
    # chemin absolu : send_file résout un chemin relatif via root_path (celui du
    # module figé par PyInstaller), pas via le dossier courant (~/CompanyStatusBot).
    return send_file(os.path.abspath(job["result_file"]), as_attachment=True)


if __name__ == "__main__":
    print("─────────────────────────────────────────")
    print("CompanyStatusBot — interface web locale")
    print("Ouvre http://127.0.0.1:5050 dans ton navigateur")
    print("─────────────────────────────────────────")
    app.run(host="127.0.0.1", port=5050, debug=False)
