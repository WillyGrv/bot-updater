"""
Sauvegarder la session Sandbox Solvimon Portail
─────────────────────────────────────────────────
Se connecte une seule fois à https://test.desk.solvimon.com/ via le SSO Okta (y
compris la MFA) et sauvegarde la session dans sandbox_session.json — même principe
que login.py (session Production), pour l'environnement Sandbox.

Connexion exclusivement SSO Okta sur ce portail (pas d'email + mot de passe direct) :
ce script clique automatiquement sur « Sign in with SSO » et pré-remplit l'e-mail si
fourni, mais le mot de passe Okta et la validation MFA se complètent à la main dans
la fenêtre Chromium, puis sont confirmés explicitement (bouton Oui/Non) avant la
sauvegarde.

Lancement (terminal) :
    python sandbox_login.py
Ou depuis le dashboard (bot "Solvimon Portail" → "Sauvegarder la session Sandbox").
"""
import asyncio
import os
import sys
from playwright.async_api import async_playwright

DESK_URL     = "https://test.desk.solvimon.com/"
SESSION_FILE = "sandbox_session.json"

SEL_SSO_BUTTON = 'a[href="/sso"]'
SEL_OKTA_EMAIL = 'input[name="username"]'


def read_email() -> str:
    """Lit l'e-mail optionnel sur stdin (mode dashboard). "" si absent/TTY."""
    if sys.stdin.isatty():
        return ""
    try:
        return sys.stdin.readline().strip()
    except Exception:
        return ""


async def save_session():
    email = read_email()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page    = await context.new_page()

        try:
            await page.goto(DESK_URL, wait_until="domcontentloaded", timeout=15000)
        except Exception:
            pass

        print("─────────────────────────────────────────")
        print("Connexion SSO Okta requise (Sandbox).")
        print("─────────────────────────────────────────")

        try:
            await page.locator(SEL_SSO_BUTTON).first.click(timeout=10000)
            print("✓ Clic sur « Sign in with SSO »")
        except Exception as e:
            print(f"⚠ Clic automatique sur le bouton SSO impossible ({str(e)[:100]}) — clique dessus toi-même.")

        if email:
            try:
                await page.fill(SEL_OKTA_EMAIL, email, timeout=10000)
                await page.keyboard.press("Enter")
                print(f"✓ E-mail pré-rempli automatiquement ({email})")
            except Exception as e:
                print(f"⚠ Pré-remplissage de l'e-mail impossible ({str(e)[:100]}) — saisis-le toi-même.")

        print("─────────────────────────────────────────")
        print("Connecte-toi manuellement dans le navigateur : mot de passe Okta puis validation MFA.")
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

        await browser.close()


if __name__ == "__main__":
    asyncio.run(save_session())
