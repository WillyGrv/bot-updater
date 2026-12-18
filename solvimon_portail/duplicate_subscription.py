"""
Dupliquer une Subscription Solvimon vers plusieurs clients
───────────────────────────────────────────────────────────
Pour une subscription de référence ("ppsu_xxxx", donnée au lancement), duplique
son offre (schedules, discounts, commitments, overwrites inclus) une fois par
company_ref du CSV d'entrée, réassigne chaque copie au customer correspondant,
puis l'active :

  1. Ouvre https://desk.solvimon.com/<plat_id>/subscriptions/<SUB_ID> (ou
     l'équivalent Sandbox).
  2. Clique sur le menu d'actions (icône ••• en haut de la fiche) → « Duplicate »,
     puis confirme dans la pop-up — crée un brouillon, copie exacte de la
     référence. Le nouvel id est récupéré en interceptant directement la réponse
     de l'API (POST .../pricing-plan-subscriptions/<id>/copy), pas en déduisant
     une redirection éventuelle du SPA.
  3. Navigue explicitement vers le brouillon créé, clique « Edit subscription
     details », remplace le champ Customer par le company_ref de la ligne en
     cours, choisit le résultat proposé dans la liste, puis enregistre.
  4. Clique « Activate subscription ».
  5. Passe à la ligne suivante.

Environnement (choisi avant le lancement) :
  - Production : https://desk.solvimon.com/      — réutilise session.json.
  - Sandbox    : https://test.desk.solvimon.com/ — réutilise sandbox_session.json
                 (SSO Okta, voir sandbox_login.py — bot Solvimon Portail).

Session (vérifiée automatiquement au lancement, avant tout traitement) : si le
fichier de session de l'environnement choisi est absent ou a expiré, un
navigateur visible s'ouvre et attend une connexion manuelle (SSO Okta, y compris
la MFA) — confirmation explicite (terminal : touche Entrée ; dashboard : bouton
Oui/Non) avant de sauvegarder/actualiser la session et de poursuivre
automatiquement le reste du script.

⚠ Sélecteurs construits à partir d'un unique export HTML fourni par l'utilisateur
(pas d'accès direct au portail Solvimon pour tester en conditions réelles) —
chaque étape prend un screenshot en cas d'échec pour faciliter l'ajustement.

Lancement (terminal) :
    python duplicate_subscription.py
Ou depuis le dashboard (bot "Solvimon Portail" → "Dupliquer une Sub").
"""
import asyncio
import csv
import json
import os
import re
import sys
from datetime import datetime

import pandas as pd
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

# ─── CONFIGURATION ────────────────────────────────────────────────────────────
DATA_SOURCE   = "input/duplicate_subs.csv"
LOG_FILE      = f"results/results_duplicate_subscription_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
DELAY_BETWEEN = 1.5

ENVIRONMENTS = {
    "prod": {
        "label":        "Production — desk.solvimon.com",
        "desk_base":    "https://desk.solvimon.com",
        "plat_id":      "plat_twDC0G0uTyzZ8qDdkT1J",
        "session_file": "session.json",
    },
    "sandbox": {
        "label":        "Sandbox — test.desk.solvimon.com",
        "desk_base":    "https://test.desk.solvimon.com",
        "plat_id":      "plat_zwDNy50ui0QToUCMAs1x",
        "session_file": "sandbox_session.json",
    },
}

COPY_API_RE = re.compile(r"/v1/pricing-plan-subscriptions/[^/]+/copy$")
# ──────────────────────────────────────────────────────────────────────────────


def get_environment() -> str:
    """Priorité : paramètre dashboard (stdin), sinon prompt manuel. Défaut : prod."""
    if sys.stdin.isatty():
        print("─────────────────────────────────────────────")
        print("ENVIRONNEMENT")
        print("─────────────────────────────────────────────")
        print("  [1] Production (desk.solvimon.com)")
        print("  [2] Sandbox (test.desk.solvimon.com)")
        raw = input("  Choix (défaut: 1) : ").strip()
        print("─────────────────────────────────────────────\n")
        return "sandbox" if raw == "2" else "prod"

    try:
        raw = input().strip().lower()
    except EOFError:
        raw = ""
    return raw if raw in ENVIRONMENTS else "prod"


def get_sub_id() -> str:
    """Priorité : paramètre dashboard (stdin), sinon prompt manuel."""
    if sys.stdin.isatty():
        return input("  Sub de référence à dupliquer (ppsu_xxxx) : ").strip()
    try:
        return input().strip()
    except EOFError:
        return ""


def get_start_date() -> str:
    """Priorité : paramètre dashboard (stdin), sinon prompt manuel. Vide = ne pas
    toucher au champ Start Date (valeur copiée depuis la sub de référence)."""
    if sys.stdin.isatty():
        return input("  Nouvelle Start Date (JJ/MM/AAAA, vide = ne pas modifier) : ").strip()
    try:
        return input().strip()
    except EOFError:
        return ""


def get_activate() -> bool:
    """Priorité : paramètre dashboard (stdin, 'yes'/'no'), sinon prompt manuel.
    Défaut : True (active la subscription, comportement historique)."""
    if sys.stdin.isatty():
        raw = input("  Activer la subscription à la fin ? (O/n) : ").strip().lower()
        return raw not in ("n", "non", "no")
    try:
        raw = input().strip().lower()
    except EOFError:
        raw = ""
    return raw not in ("no", "non", "n", "0", "false")


def load_session(path) -> dict:
    with open(path, encoding="utf-8") as f:
        session = json.load(f)
    for origin in session.get("origins", []):
        for item in origin.get("localStorage", []):
            if not isinstance(item.get("value"), str):
                item["value"] = json.dumps(item["value"])
    return session


SEL_SSO_BUTTON = 'a[href="/sso"]'


async def ensure_session(desk_base: str, session_file: str) -> None:
    """Vérifie que la session Solvimon (SSO Okta) sauvegardée dans `session_file`
    est toujours active en visitant `desk_base`. Si elle a expiré (ou n'existe pas
    encore), ouvre un navigateur visible dédié et attend une connexion manuelle
    (mot de passe Okta + MFA) avant de continuer — confirmation explicite
    (terminal : touche Entrée ; dashboard : bouton Oui/Non via le marqueur
    ###CONFIRM_REQUIRED###), puis sauvegarde/actualise `session_file`. Ce
    navigateur de vérification est fermé avant que le reste du script ne lance
    le sien (headless ou non selon le volume de lignes à traiter)."""
    saved_state = load_session(session_file) if os.path.exists(session_file) else None

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(storage_state=saved_state) if saved_state else await browser.new_context()
        page    = await context.new_page()

        valid = False
        if saved_state:
            print(f"Session Solvimon existante trouvée ({session_file}) — vérification...")
            try:
                await page.goto(desk_base, wait_until="domcontentloaded", timeout=15000)
                await asyncio.sleep(1)
            except Exception:
                pass
            low = page.url.lower()
            valid = "okta" not in low and "/sso" not in low and "/login" not in low
            print("✓ Session Solvimon toujours active — connexion ignorée.\n" if valid
                  else "⚠ Session Solvimon expirée ou invalide — nouvelle connexion requise.\n")

        if valid:
            await browser.close()
            return

        print("─────────────────────────────────────────")
        print("Connexion SSO Okta requise (Solvimon).")
        print("─────────────────────────────────────────")
        try:
            await page.goto(desk_base, wait_until="domcontentloaded", timeout=15000)
        except Exception:
            pass
        try:
            await page.locator(SEL_SSO_BUTTON).first.click(timeout=10000)
            print("✓ Clic sur « Sign in with SSO »")
        except Exception as e:
            print(f"⚠ Clic automatique sur le bouton SSO impossible ({str(e)[:100]}) — clique dessus toi-même.")

        print("Connecte-toi manuellement dans le navigateur : mot de passe Okta puis validation MFA.")
        print("###CONFIRM_REQUIRED###")
        try:
            typed = input("  Connexion effectuée, continuer ? (o/N) : ").strip().lower()
        except EOFError:
            typed = ""
        if typed not in ("o", "oui", "y", "yes"):
            print("⚠ Connexion non confirmée — arrêt.")
            await browser.close()
            sys.exit(1)

        await context.storage_state(path=session_file)
        print(f"✓ Session Solvimon sauvegardée/actualisée → {session_file}\n")
        await browser.close()


async def _screenshot(page, identifier: str, tag: str) -> None:
    os.makedirs("screenshots", exist_ok=True)
    try:
        path_png = f"screenshots/{tag}_{identifier}.png"
        await page.screenshot(path=path_png, full_page=True, timeout=15000)
        print(f"  📸 Screenshot → {path_png}")
    except Exception as e:
        print(f"  ⚠ Capture debug échouée : {e}")


async def select_autocomplete_option(page, timeout: int = 6000) -> bool:
    """Clique la première suggestion d'une liste d'autocomplete Solvimon — essaie
    d'abord le rôle standard 'option' (comme pour le pays/pricing ailleurs dans ce
    bot), puis, si ce composant ne l'expose pas, la carte cliquable observée sur le
    champ Customer (ligne avec nom + badge pays)."""
    option = page.locator('[role="option"]').first
    try:
        await option.wait_for(state="visible", timeout=timeout)
        await option.click()
        return True
    except PlaywrightTimeout:
        pass

    fallback = page.locator('div.cursor-pointer').filter(has_text=re.compile(r"\S")).first
    try:
        await fallback.wait_for(state="visible", timeout=2000)
        await fallback.click()
        return True
    except PlaywrightTimeout:
        return False


async def fill_start_date(page, date_str: str) -> bool:
    """Renseigne le champ Start Date (directement sur la fiche de la sub, datepicker
    au format jj/MM/aaaa) avec `date_str` (JJ/MM/AAAA), puis clique « Apply dates »
    dans la pop-up du datepicker qui s'ouvre — sans ce clic, la saisie dans le champ
    texte seul n'est pas enregistrée côté Solvimon."""
    inp = page.locator('input[placeholder="dd/MM/yyyy"]').first
    try:
        await inp.click(timeout=5000)
        await inp.fill(date_str, timeout=5000)
        await page.keyboard.press("Tab")
        await asyncio.sleep(0.3)

        apply_btn = page.locator('button:has-text("Apply dates")')
        try:
            await apply_btn.wait_for(state="visible", timeout=5000)
            await apply_btn.click(timeout=5000)
            await asyncio.sleep(0.5)
        except PlaywrightTimeout:
            print("    ✗ Bouton « Apply dates » introuvable — la date n'a probablement pas été enregistrée.")
            return False

        actual = (await inp.input_value()).strip()
        if actual != date_str:
            print(f"    ⚠ Start Date : attendu « {date_str} », valeur actuelle « {actual} » — vérifie le screenshot.")
        else:
            print(f"    ✓ Start Date renseignée et appliquée : {date_str}")
        return True
    except PlaywrightTimeout:
        print("    ✗ Champ Start Date introuvable.")
        return False


async def duplicate_subscription(page, env_cfg: dict, sub_id: str) -> dict:
    result = {"status": "", "message": "", "new_sub_id": "", "new_sub_url": ""}
    sub_url = f"{env_cfg['desk_base']}/{env_cfg['plat_id']}/subscriptions/{sub_id}"

    await page.goto(sub_url, wait_until="domcontentloaded", timeout=20000)
    low = page.url.lower()
    if "okta" in low or "/sso" in low or "/login" in low:
        result["status"]  = "ERREUR_SESSION"
        result["message"] = f"Session Solvimon expirée ({env_cfg['label']}) — relance la session correspondante (bot Solvimon Portail)."
        return result

    try:
        await page.locator('[data-testid="context-menu"]').first.click(timeout=10000)
        await asyncio.sleep(0.3)
        await page.locator('button:has-text("Duplicate")').first.click(timeout=5000)
    except PlaywrightTimeout:
        result["status"]  = "ERREUR"
        result["message"] = "Menu d'actions ou bouton 'Duplicate' introuvable — sub_id invalide ou page différente."
        await _screenshot(page, sub_id, "no_duplicate_button")
        return result

    try:
        confirm_btn = page.locator('[data-testid="confirm-modal-confirm-button"]')
        await confirm_btn.wait_for(state="visible", timeout=8000)
        async with page.expect_response(
            lambda r: r.request.method == "POST" and bool(COPY_API_RE.search(r.url)),
            timeout=15000,
        ) as response_info:
            await confirm_btn.click()
    except PlaywrightTimeout:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = "Pas de réponse de l'API Solvimon (POST .../copy) après confirmation — vérifie le screenshot."
        await _screenshot(page, sub_id, "copy_timeout")
        return result

    response = await response_info.value
    try:
        body = await response.json()
    except Exception:
        body = {}

    if not response.ok:
        result["status"]  = f"ERREUR_HTTP_{response.status}"
        result["message"] = (body.get("message") or f"HTTP {response.status}")[:200]
        print(f"  ✗ Duplicate — Solvimon HTTP {response.status} : {result['message'][:120]}")
        await _screenshot(page, sub_id, "copy_error")
        return result

    new_sub_id = body.get("id", "")
    if not new_sub_id:
        result["status"]  = "ERREUR"
        result["message"] = "Réponse API OK mais sans 'id' exploitable dans le body — vérifie le screenshot."
        await _screenshot(page, sub_id, "copy_missing_id")
        return result

    result["new_sub_id"]  = new_sub_id
    result["new_sub_url"] = f"{env_cfg['desk_base']}/{env_cfg['plat_id']}/subscriptions/{new_sub_id}"
    print(f"  ✓ Dupliqué → {new_sub_id}")

    await asyncio.sleep(1)
    # Navigation explicite vers le brouillon créé (id connu via l'API) plutôt que de
    # dépendre d'une éventuelle redirection automatique du SPA après la duplication.
    await page.goto(result["new_sub_url"], wait_until="domcontentloaded", timeout=20000)

    result["status"]  = "DUPLIQUE"
    result["message"] = "Duplication OK"
    return result


async def reassign_customer(page, new_sub_id: str, company_ref: str) -> dict:
    result = {"status": "", "message": ""}
    try:
        await page.locator('button:has-text("Edit subscription details")').first.click(timeout=10000)

        form = page.locator('form#edit-subscription-form')
        await form.wait_for(state="visible", timeout=10000)

        customer_input = form.locator('input[aria-autocomplete="list"]').first
        await customer_input.click(click_count=3, timeout=5000)
        await customer_input.press("Control+a")
        await customer_input.fill(company_ref, timeout=5000)
        await asyncio.sleep(1)

        if not await select_autocomplete_option(page):
            result["status"]  = "ERREUR"
            result["message"] = f"Customer introuvable pour le company_ref « {company_ref} »."
            await _screenshot(page, new_sub_id, "customer_not_found")
            return result

        await asyncio.sleep(0.3)
        await page.locator('button[form="edit-subscription-form"][type="submit"]').first.click(timeout=8000)
        await asyncio.sleep(1)
        try:
            await form.wait_for(state="hidden", timeout=8000)
        except PlaywrightTimeout:
            print("    ⚠ Pop-up 'Edit subscription details' toujours visible après enregistrement — à vérifier.")

        result["status"]  = "CUSTOMER_OK"
        result["message"] = f"Customer réassigné → {company_ref}"
        print(f"  ✓ Customer réassigné → {company_ref}")
        return result

    except PlaywrightTimeout as e:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:150]
        print(f"  ✗ Réassignation customer : {str(e)[:100]}")
        await _screenshot(page, new_sub_id, "edit_timeout")
        return result


async def activate_subscription(page, new_sub_id: str) -> dict:
    result = {"status": "", "message": ""}
    try:
        await page.locator('button:has-text("Activate subscription")').first.click(timeout=10000)

        # Pop-up de confirmation "Change status from Draft to Active" — bouton
        # dédié (data-testid différent de celui de la pop-up Duplicate).
        confirm_btn = page.locator('[data-testid="submit-status-change"]')
        await confirm_btn.wait_for(state="visible", timeout=8000)
        await confirm_btn.click(timeout=5000)

        await asyncio.sleep(1)
        result["status"]  = "OK"
        result["message"] = "Subscription activée"
        print("  ✓ Subscription activée")
        return result

    except PlaywrightTimeout as e:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:150]
        print(f"  ✗ Activation : {str(e)[:100]}")
        await _screenshot(page, new_sub_id, "activate_timeout")
        return result


async def process_row(page, env_cfg: dict, sub_id: str, company_ref: str, start_date: str, activate: bool) -> dict:
    result = {
        "company_ref": company_ref, "source_sub_id": sub_id,
        "new_sub_id": "", "new_sub_url": "", "status": "", "message": "",
    }
    try:
        dup = await duplicate_subscription(page, env_cfg, sub_id)
        result["new_sub_id"]  = dup.get("new_sub_id", "")
        result["new_sub_url"] = dup.get("new_sub_url", "")
        if dup["status"] != "DUPLIQUE":
            result["status"], result["message"] = dup["status"], dup["message"]
            return result

        cust = await reassign_customer(page, dup["new_sub_id"], company_ref)
        if cust["status"] != "CUSTOMER_OK":
            result["status"], result["message"] = cust["status"], cust["message"]
            return result

        date_message = ""
        if start_date:
            # Champs Start/End directement sur la fiche de la sub — uniquement
            # accessibles une fois la pop-up 'Edit subscription details' refermée.
            date_ok = await fill_start_date(page, start_date)
            date_message = f"Start Date → {start_date}" if date_ok else "Start Date ÉCHEC"

        if not activate:
            result["status"]  = "BROUILLON"
            result["message"] = " — ".join(m for m in [cust["message"], date_message, "Activation non demandée (brouillon)"] if m)
            return result

        act = await activate_subscription(page, dup["new_sub_id"])
        result["status"]  = act["status"]
        result["message"] = " — ".join(m for m in [cust["message"], date_message, act["message"]] if m)
        return result

    except Exception as e:
        result["status"]  = "ERREUR"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{company_ref}] {str(e)[:100]} — URL actuelle : {page.url}")
        await _screenshot(page, company_ref, "erreur")
        return result


async def main():
    os.makedirs("results", exist_ok=True)

    environment = get_environment()
    env_cfg     = ENVIRONMENTS[environment]
    print(f"  Environnement : {env_cfg['label']}\n")

    sub_id = get_sub_id()
    if not sub_id:
        print("✗ Aucune sub de référence fournie — arrêt.")
        sys.exit(1)
    print(f"  Sub de référence : {sub_id}\n")

    start_date = get_start_date()
    print(f"  Start Date : {start_date}\n" if start_date else "  Start Date : inchangée (copiée de la référence)\n")

    activate = get_activate()
    print(f"  Activation : {'oui' if activate else 'non — arrêt après modification de la date (brouillon)'}\n")

    session_file = env_cfg["session_file"]
    await ensure_session(env_cfg["desk_base"], session_file)

    if not os.path.exists(DATA_SOURCE):
        print(f"⚠ Fichier introuvable : {DATA_SOURCE}")
        return
    df = pd.read_csv(DATA_SOURCE, dtype=str)
    df.columns = df.columns.str.strip().str.lower()
    if "company_ref" not in df.columns:
        print("⚠ Colonne 'company_ref' requise dans le CSV — arrêt.")
        return
    df = df.dropna(subset=["company_ref"])
    if df.empty:
        print("⚠ Aucune ligne valide à traiter — arrêt.")
        return

    print(f"{len(df)} company_ref(s) à traiter.\n")

    # Headless en fonctionnement normal (plus rapide, pas de fenêtre) — visible
    # uniquement pour un test à 1 ligne, comme create_customers.py dans ce bot.
    headless = len(df) != 1
    if not headless:
        print("[TEST — 1 ligne] Navigateur visible.\n")

    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(storage_state=load_session(session_file))
        page    = await context.new_page()

        for _, row in df.iterrows():
            company_ref = str(row["company_ref"]).strip()
            if not company_ref:
                continue
            print(f"\n→ {company_ref}")
            result = await process_row(page, env_cfg, sub_id, company_ref, start_date, activate)
            results.append(result)
            await asyncio.sleep(DELAY_BETWEEN)

        await context.close()
        await browser.close()

    fieldnames = ["company_ref", "source_sub_id", "new_sub_id", "new_sub_url", "status", "message"]
    with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    ok  = sum(1 for r in results if r["status"] in ("OK", "BROUILLON"))
    err = len(results) - ok
    print("\n─────────────────────────────")
    print(f"✓ OK      : {ok}")
    print(f"✗ Erreurs : {err}")
    print(f"Log sauvegardé → {LOG_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
