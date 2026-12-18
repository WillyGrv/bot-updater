"""
Sauvegarder la session Sandbox
───────────────────────────────
Se connecte une seule fois à https://admin-qa.payplug.com/admin/login (SSO Okta, y
compris la MFA — ou identifiants email + mot de passe si fournis, sans Okta) et
sauvegarde la session dans sandbox_session.json, SANS lancer de traitement de CSV.

C'est le même fichier que company_status_updater.py utilise et met à jour
automatiquement — ce script sert juste à le (re)générer à la demande, notamment pour
l'exporter et l'importer tel quel dans la version web (company_status_web/), qui ne
peut pas gérer le SSO Okta / la MFA elle-même (pas de navigateur visible).

Lancement (terminal) :
    python sandbox_login.py
Ou depuis le dashboard (bouton "Sauvegarder la session Sandbox" du bot Admin PayPlug).
"""
import asyncio
import json
import os
import sys
from playwright.async_api import async_playwright

LOGIN_URL    = "https://admin-qa.payplug.com/admin/login"
SESSION_FILE = "sandbox_session.json"

SEL_LOGIN_EMAIL    = 'input[name="email"]'
SEL_LOGIN_PASSWORD = 'input[name="password"]'
SEL_LOGIN_SUBMIT   = 'input[type="submit"][name="admin_login"]'


def read_credentials():
    """Lit {"login", "password", "name"} sur stdin (mode dashboard). None si absent/incomplet."""
    if sys.stdin.isatty():
        return None
    try:
        raw = sys.stdin.readline().strip()
    except Exception:
        return None
    if not raw:
        return None
    try:
        creds = json.loads(raw)
    except Exception:
        return None
    login    = (creds.get("login") or "").strip()
    password = (creds.get("password") or "").strip()
    return (login, password) if login and password else None


async def try_auto_login(page, login: str, password: str) -> bool:
    print("─────────────────────────────────────────")
    print("Identifiants fournis — tentative de connexion email + mot de passe (sans Okta)...")
    print("─────────────────────────────────────────")
    try:
        await page.fill(SEL_LOGIN_EMAIL, login, timeout=8000)
        await page.fill(SEL_LOGIN_PASSWORD, password, timeout=8000)
        await page.locator(SEL_LOGIN_SUBMIT).first.click(timeout=8000)
        await page.wait_for_url(lambda url: "login" not in url.lower(), timeout=20000)
        print("✓ Connexion automatique réussie")
        return True
    except Exception as e:
        print(f"⚠ Connexion automatique impossible ({str(e)[:100]}) — bascule en connexion manuelle")
        return False


async def save_sandbox_session():
    credentials = read_credentials()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page    = await context.new_page()

        try:
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=15000)
        except Exception:
            pass

        connected = False
        if credentials:
            login, password = credentials
            connected = await try_auto_login(page, login, password)

        if not connected:
            print("─────────────────────────────────────────")
            print(f"Connecte-toi manuellement sur {LOGIN_URL} — via le SSO Okta (y compris la MFA) "
                  "ou en saisissant email + mot de passe directement dans le formulaire.")
            print("─────────────────────────────────────────")
            print("###CONFIRM_REQUIRED###")
            try:
                typed = input("  Connexion effectuée, sauvegarder la session ? (o/N) : ").strip().lower()
            except EOFError:
                typed = ""
            if typed not in ("o", "oui", "y", "yes"):
                print("⚠ Annulé — session non sauvegardée.")
                await browser.close()
                sys.exit(1)

        await context.storage_state(path=SESSION_FILE)
        print(f"✓ Session sauvegardée dans {SESSION_FILE}")
        print(f"  → Chemin complet : {os.path.abspath(SESSION_FILE)}")
        print("  → Pour la version web (company_status_web), upload ce fichier dans le champ")
        print("    'sandbox_session.json' du formulaire, section Sandbox.")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(save_sandbox_session())
