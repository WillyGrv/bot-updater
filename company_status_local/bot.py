"""
CompanyStatusBot — logique partagée par l'interface web (app.py) et le script
terminal (company_status_updater.py). Mêmes règles, mêmes fichiers de session
(session.json / sandbox_session.json), juste pilotées par des paramètres directs
au lieu du terminal/stdin, avec un callback `log(...)` pour remonter la progression
à l'interface web et un objet `confirm` pour la confirmation manuelle de connexion.
"""
import asyncio
import csv
import json
import os
from datetime import datetime
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

ENVIRONMENTS = {
    "prod": {
        "label":     "Production — admin.payplug.com",
        "base_url":  "https://admin.payplug.com/admin/companies/{id}",
        "login_url": "https://admin.payplug.com/admin/login",
    },
    "sandbox": {
        "label":     "Sandbox — admin-qa.payplug.com",
        "base_url":  "https://admin-qa.payplug.com/admin/companies/{id}",
        "login_url": "https://admin-qa.payplug.com/admin/login",
    },
}

# Exclut volontairement value=4 (Vérifié) et value=8 (Auto-bloqué), marqués
# "You're not allowed to set this status" sur la page admin.
STATUS_OPTIONS = {
    "2": "Enregistré",
    "5": "Bloqué",
    "6": "Désactivé",
}

EDIT_BUTTON       = "#change"
SAVE_BUTTON       = "input[type='submit'].main-submit"
SEL_STATUS_SELECT = "select#status"

SESSION_FILE         = "session.json"
SANDBOX_SESSION_FILE = "sandbox_session.json"
SANDBOX_APP_DOMAIN   = "staging-internal-payment.payplug.com"

SEL_LOGIN_EMAIL    = 'input[name="email"]'
SEL_LOGIN_PASSWORD = 'input[name="password"]'
SEL_LOGIN_SUBMIT   = 'input[type="submit"][name="admin_login"]'


class JobCancelled(Exception):
    pass


def load_session(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        session = json.load(f)
    for origin in session.get("origins", []):
        for item in origin.get("localStorage", []):
            if not isinstance(item.get("value"), str):
                item["value"] = json.dumps(item["value"])
    return session


def load_sandbox_session():
    if not os.path.exists(SANDBOX_SESSION_FILE):
        return None
    try:
        return load_session(SANDBOX_SESSION_FILE)
    except Exception:
        return None


async def session_still_valid(page, login_url: str) -> bool:
    """Vérifie qu'une session chargée est encore active : si on retombe sur /login
    ou sur okta.com en visitant login_url, la session a expiré."""
    try:
        await page.goto(login_url, wait_until="domcontentloaded", timeout=15000)
        await asyncio.sleep(1)
    except Exception:
        return False
    low = page.url.lower()
    return "okta" not in low and "/login" not in low


async def try_auto_login(page, login: str, password: str, log) -> bool:
    log("Identifiants fournis — tentative de connexion email + mot de passe...")
    try:
        await page.fill(SEL_LOGIN_EMAIL, login, timeout=8000)
        await page.fill(SEL_LOGIN_PASSWORD, password, timeout=8000)
        await page.locator(SEL_LOGIN_SUBMIT).first.click(timeout=8000)
        await page.wait_for_url(lambda url: "login" not in url.lower(), timeout=20000)
        log("✓ Connexion automatique réussie")
        return True
    except Exception as e:
        log(f"⚠ Connexion automatique impossible ({str(e)[:100]}) — connexion manuelle requise")
        return False


async def wait_for_manual_confirmation(confirm, log, question: str) -> bool:
    """Attend que l'utilisateur clique sur Confirmer/Annuler dans l'interface web.
    `confirm` est un objet avec .ask(question) -> bloque puis renvoie True/False."""
    log(question)
    log("###AWAITING_CONFIRMATION###")
    accepted = await confirm.ask(question)
    if not accepted:
        log("⚠ Connexion non confirmée — arrêt sans rien faire.")
        raise JobCancelled("Connexion non confirmée")
    log("✓ Connexion confirmée — poursuite du traitement.")
    return accepted


async def ensure_logged_in(context, page, environment: str, env_cfg: dict, credentials, confirm, log):
    """Prépare une session valide pour l'environnement choisi, en réutilisant les
    fichiers de session existants quand c'est possible, sinon en déclenchant une
    connexion (auto si des identifiants sont fournis, sinon manuelle avec
    confirmation explicite dans l'interface)."""
    if environment == "prod":
        session_file, label = SESSION_FILE, "Production"
    else:
        session_file, label = SANDBOX_SESSION_FILE, "Sandbox"

    if os.path.exists(session_file):
        log(f"Session {label} existante trouvée ({session_file}) — vérification...")
        if await session_still_valid(page, env_cfg["login_url"]):
            log(f"✓ Session {label} toujours active — connexion ignorée.")
            return
        log(f"⚠ Session {label} expirée ou invalide — nouvelle connexion requise.")

    try:
        await page.goto(env_cfg["login_url"], wait_until="domcontentloaded", timeout=15000)
    except Exception:
        pass

    connected = False
    if credentials:
        login, password = credentials
        connected = await try_auto_login(page, login, password, log)

    if not connected:
        await wait_for_manual_confirmation(
            confirm, log,
            f"Connecte-toi dans la fenêtre Chromium ouverte sur {env_cfg['login_url']} "
            "(SSO Okta + MFA si Sandbox, ou email/mot de passe), puis clique sur "
            "« Je suis connecté » dans cette page.",
        )

    await context.storage_state(path=session_file)
    log(f"✓ Session {label} sauvegardée → {session_file} (réutilisée au prochain run tant qu'elle reste valide)")


async def _screenshot_failure(page, identifier: str, tag: str, log) -> None:
    os.makedirs("screenshots", exist_ok=True)
    try:
        path_png = f"screenshots/{tag}_{identifier}.png"
        await page.screenshot(path=path_png, full_page=True)
        log(f"  📸 Screenshot → {path_png}")
    except Exception as dbg_err:
        log(f"  ⚠ Capture debug échouée : {dbg_err}")


async def process_company(page, company_id: str, base_url: str, status_value: str, status_label: str, log) -> dict:
    result = {"id": company_id, "status_cible": status_label, "result": "", "message": ""}
    url = base_url.format(id=company_id)

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)

        await page.wait_for_selector(EDIT_BUTTON, timeout=10000)
        await page.click(EDIT_BUTTON)

        save_edit = f"{SAVE_BUTTON}:not([readonly])"
        await page.wait_for_selector(save_edit, timeout=10000)

        await page.wait_for_selector(SEL_STATUS_SELECT, timeout=10000)
        select = page.locator(SEL_STATUS_SELECT)
        await select.select_option(value=status_value)

        confirmed = await page.eval_on_selector(SEL_STATUS_SELECT, "el => el.value")
        if confirmed != status_value:
            await _screenshot_failure(page, company_id, "status_precheck", log)
            result["result"]  = "KO"
            result["message"] = f"valeur sélectionnée '{confirmed}' ≠ '{status_value}' avant envoi"
            return result

        await page.click(save_edit)
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
        await asyncio.sleep(1)

        final_value = await page.eval_on_selector(SEL_STATUS_SELECT, "el => el.value")
        if final_value != status_value:
            await _screenshot_failure(page, company_id, "status_postcheck", log)
            result["result"]  = "KO"
            result["message"] = f"statut après sauvegarde '{final_value}' ≠ '{status_value}' attendu"
            return result

        log(f"  ✓ [{company_id}] Company status → {status_label}")
        result["result"]  = "OK"
        result["message"] = "statut mis à jour"

    except PlaywrightTimeout as e:
        result["result"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:120]
        log(f"  ✗ [{company_id}] Timeout : {str(e)[:80]}")
        await _screenshot_failure(page, company_id, "timeout", log)

    except Exception as e:
        result["result"]  = "ERREUR"
        result["message"] = str(e)[:120]
        log(f"  ✗ [{company_id}] {str(e)[:80]}")
        await _screenshot_failure(page, company_id, "erreur", log)

    return result


async def run_job(environment: str, status_value: str, company_ids: list[str], credentials, confirm, log):
    """Point d'entrée utilisé par app.py. `confirm` fournit .ask(question) -> bool
    (await) pour la confirmation manuelle de connexion depuis l'interface web."""
    env_cfg      = ENVIRONMENTS[environment]
    status_label = STATUS_OPTIONS.get(status_value, status_value)
    os.makedirs("results", exist_ok=True)

    log(f"Environnement : {env_cfg['label']}")
    log(f"Statut cible : {status_label} (value={status_value})")
    log(f"{len(company_ids)} compte(s) à traiter.")

    results = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page    = await context.new_page()

        try:
            await ensure_logged_in(context, page, environment, env_cfg, credentials, confirm, log)

            for company_id in company_ids:
                log(f"\n→ Traitement {company_id}")
                result = await process_company(page, company_id, env_cfg["base_url"], status_value, status_label, log)
                results.append(result)
                await asyncio.sleep(1.0)

        except JobCancelled as e:
            log(f"✗ Job annulé : {e}")
        finally:
            await context.close()
            await browser.close()

    log_file = f"results/results_company_status_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    with open(log_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "status_cible", "result", "message"])
        writer.writeheader()
        writer.writerows(results)

    ok  = sum(1 for r in results if r["result"] == "OK")
    err = len(results) - ok
    log(f"\n─────────────────────────────")
    log(f"✓ Succès  : {ok}")
    log(f"✗ Erreurs : {err}")
    log(f"Log sauvegardé → {log_file}")

    return results, log_file
