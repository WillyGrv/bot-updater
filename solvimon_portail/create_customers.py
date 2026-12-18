"""
Créer des Customers Solvimon à partir de fiches Admin PayPlug.

Pour chaque ID du CSV, scrape la fiche admin.payplug.com (comme ScrapBot) puis
remplit/soumet le formulaire "Add customer" du portail Solvimon
(https://desk.solvimon.com/.../customers/add) avec les informations récupérées.

Nécessite deux sessions déjà sauvegardées :
  - admin_payplug/session.json   (bot "Admin PayPlug" → Session)
  - session.json (ce dossier)    (bot "Solvimon Portail" → Session, SSO Okta)

Mapping champs admin → Solvimon :
  Raison Sociale (+ Nom Commercial entre parenthèses si différent) → Legal entity name
  Company Ref                                                      → Reference
  Pays (siège social)                                              → Country
  User Owner Email                                                 → Billing email address
  Adresse (siège social)                                           → Address line 1
  Ville                                                             → City
  Code Postal                                                      → Postal code
  N° de TVA intracommunautaire                                     → Tax ID
  SIRET                                                             → Company registration number
"""
import asyncio
import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

# ─── CONFIGURATION ────────────────────────────────────────────────────────────
DATA_SOURCE       = "input/data.csv"
ADMIN_SESSION     = Path(__file__).parent.parent / "admin_payplug" / "session.json"
SOLVIMON_SESSION  = "session.json"
LOG_FILE          = f"results/results_create_customers_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
TEST_MODE = False
DELAY_BETWEEN     = 1.5

ADMIN_URL        = "https://admin.payplug.com/admin/companies/{id}"
ADD_URL          = "https://desk.solvimon.com/plat_twDC0G0uTyzZ8qDdkT1J/customers/add"
SOLVIMON_DESK_BASE = "https://desk.solvimon.com/"

SCRAP_TARGETS = {
    "company_ref":      {"selector": 'code[data-e2e="companyRef"]',              "extract": "text"},
    "raison_sociale":   {"selector": 'input[name="company_name"]',               "extract": "value"},
    "nom_commercial":   {"selector": 'input[name="user_owner[brand_name]"]',     "extract": "value"},
    "user_owner_email": {"selector": 'p:has(span.label:text-is("Email :"))',     "extract": "label_text"},
    "vat_number":       {"selector": 'input[name="vat_number"]',                 "extract": "value"},
    "siret":            {"selector": 'input[name="siret"]',                      "extract": "value"},
    "adresse":          {"selector": 'input[name="personal_address"]',           "extract": "value"},
    "code_postal":      {"selector": 'input[name="personal_post_code"]',         "extract": "value"},
    "ville":            {"selector": 'input[name="personal_city"]',              "extract": "value"},
    "pays_code":        {"selector": 'select[name="company_id_country"]',        "extract": "select_value"},
    "pays_texte":       {"selector": 'select[name="company_id_country"]',        "extract": "select_text"},
}

REQUIRED_SCRAPED_FIELDS = ["company_ref", "raison_sociale"]
# ──────────────────────────────────────────────────────────────────────────────


def ask_dry_run() -> bool:
    """Dashboard/pipe : une ligne 'yes'/'no'. Terminal : prompt o/N."""
    if sys.stdin.isatty():
        raw = input("  Mode DRY_RUN — brouillon sans activation ? (o/N) : ").strip().lower()
    else:
        try:
            raw = input().strip().lower()
        except EOFError:
            raw = ""
    return raw in ("o", "oui", "y", "yes", "1", "true")


def load_session(path) -> dict:
    with open(path, encoding="utf-8") as f:
        session = json.load(f)
    for origin in session.get("origins", []):
        for item in origin.get("localStorage", []):
            if not isinstance(item.get("value"), str):
                item["value"] = json.dumps(item["value"])
    return session


SEL_SSO_BUTTON = 'a[href="/sso"]'


async def ensure_solvimon_session() -> None:
    """Vérifie que la session Solvimon (SSO Okta, SOLVIMON_SESSION) est toujours
    active en visitant SOLVIMON_DESK_BASE. Si elle a expiré (ou n'existe pas
    encore), ouvre un navigateur visible dédié et attend une connexion manuelle
    (mot de passe Okta + MFA) avant de continuer — confirmation explicite
    (terminal : touche Entrée ; dashboard : bouton Oui/Non via le marqueur
    ###CONFIRM_REQUIRED###), puis sauvegarde/actualise SOLVIMON_SESSION. Ce
    navigateur de vérification est fermé avant que le reste du script ne lance
    le sien."""
    saved_state = load_session(SOLVIMON_SESSION) if os.path.exists(SOLVIMON_SESSION) else None

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(storage_state=saved_state) if saved_state else await browser.new_context()
        page    = await context.new_page()

        valid = False
        if saved_state:
            print(f"Session Solvimon existante trouvée ({SOLVIMON_SESSION}) — vérification...")
            try:
                await page.goto(SOLVIMON_DESK_BASE, wait_until="domcontentloaded", timeout=15000)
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
            await page.goto(SOLVIMON_DESK_BASE, wait_until="domcontentloaded", timeout=15000)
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

        await context.storage_state(path=SOLVIMON_SESSION)
        print(f"✓ Session Solvimon sauvegardée/actualisée → {SOLVIMON_SESSION}\n")
        await browser.close()


async def _screenshot(page, identifier: str, tag: str) -> None:
    os.makedirs("screenshots", exist_ok=True)
    try:
        path_png = f"screenshots/{tag}_{identifier}.png"
        await page.screenshot(path=path_png, full_page=True, timeout=15000)
        print(f"  📸 Screenshot → {path_png}")
    except Exception as e:
        print(f"  ⚠ Capture debug échouée : {e}")


async def _extract_value(locator, extract: str) -> str:
    if extract == "value":
        return (await locator.input_value()).strip()
    elif extract == "label_text":
        return await locator.evaluate("el => el.innerText.replace(/^[^:]*:\\s*/, '').trim()")
    elif extract == "select_value":
        return await locator.evaluate("el => el.value || ''")
    elif extract == "select_text":
        return await locator.evaluate("el => el.options[el.selectedIndex] ? el.options[el.selectedIndex].text.trim() : ''")
    else:
        return (await locator.inner_text()).strip()


async def scrape_company(page, company_id: str) -> dict:
    scraped = {"company_id": company_id}
    await page.goto(ADMIN_URL.format(id=company_id), wait_until="domcontentloaded", timeout=20000)
    await page.wait_for_selector('input[name="company_name"]', timeout=15000)

    for key, t in SCRAP_TARGETS.items():
        try:
            locator = page.locator(t["selector"]).first
            await locator.wait_for(state="visible", timeout=8000)
            scraped[key] = await _extract_value(locator, t["extract"])
        except PlaywrightTimeout:
            scraped[key] = ""
    return scraped


def _build_legal_name(raison_sociale: str, nom_commercial: str) -> str:
    """Même convention que solvimon_api/create_customers.py : ajoute le Nom
    Commercial entre parenthèses s'il diffère de la Raison Sociale."""
    if not nom_commercial or nom_commercial.strip().lower() == (raison_sociale or "").strip().lower():
        return raison_sociale
    return f"{raison_sociale} ({nom_commercial})"


def validate_scraped(scraped: dict) -> list:
    return [f for f in REQUIRED_SCRAPED_FIELDS if not scraped.get(f)]


async def fill_text(page, name_attr: str, value: str) -> None:
    if not value:
        return
    try:
        await page.locator(f'input[name="{name_attr}"]').first.fill(value, timeout=5000)
    except PlaywrightTimeout:
        print(f"  ⚠ Champ « {name_attr} » introuvable — valeur non renseignée.")


async def fill_by_label(page, label_text: str, value: str) -> None:
    """Champ au name/id dynamique (ex: Reference) : on cible via le 'for' du label."""
    if not value:
        return
    try:
        label  = page.locator("label").filter(has_text=label_text).first
        for_id = await label.get_attribute("for", timeout=5000)
        if not for_id:
            raise PlaywrightTimeout(f"pas d'attribut for sur le label « {label_text} »")
        inp = page.locator(f"#{for_id}")
        await inp.click(click_count=3, timeout=5000)
        await inp.press("Control+a")
        await inp.fill(value, timeout=5000)
    except PlaywrightTimeout:
        print(f"  ⚠ Champ « {label_text} » introuvable — valeur non renseignée.")


async def fill_country(page, code: str, name_fallback: str) -> None:
    if not code and not name_fallback:
        return
    inp = page.locator('input[name="org-address-country"]')
    try:
        await inp.click(timeout=5000)
    except PlaywrightTimeout:
        print("  ⚠ Champ Country introuvable.")
        return

    if code:
        try:
            await inp.fill(code, timeout=5000)
            await asyncio.sleep(1)
            option = page.locator(f'[data-testid="checkbox-item-{code.upper()}"]')
            await option.wait_for(state="visible", timeout=5000)
            await option.click()
            await asyncio.sleep(0.5)
            return
        except PlaywrightTimeout:
            print(f"  ⚠ Pays : code « {code} » non reconnu par Solvimon — nouvel essai par nom ({name_fallback or '—'}).")

    if name_fallback:
        try:
            await inp.fill(name_fallback, timeout=5000)
            await asyncio.sleep(1)
            option = page.locator('[role="option"]').first
            await option.wait_for(state="visible", timeout=5000)
            await option.click()
            await asyncio.sleep(0.5)
            return
        except PlaywrightTimeout:
            pass

    print(f"  ⚠ Pays non renseigné automatiquement (code={code or '—'}, nom={name_fallback or '—'}) — à compléter manuellement si besoin.")


async def create_customer(page, scraped: dict, legal_name: str, dry_run: bool) -> dict:
    result = {
        "company_id":  scraped["company_id"],
        "company_ref": scraped.get("company_ref", ""),
        "legal_name":  legal_name,
        "customer_id": "",
        "status":      "",
        "message":     "",
    }

    try:
        await page.goto(ADD_URL, wait_until="domcontentloaded", timeout=20000)
        low = page.url.lower()
        if "okta" in low or "/sso" in low or "/login" in low:
            result["status"]  = "ERREUR_SESSION"
            result["message"] = "Session Solvimon expirée — relance 'Sauvegarder la session' (bot Solvimon Portail)."
            return result

        await page.wait_for_selector('input[name="org-legal-name"]', timeout=15000)

        await fill_text(page, "org-legal-name", legal_name)
        await fill_country(page, scraped.get("pays_code", ""), scraped.get("pays_texte", ""))
        await fill_text(page, "org-email", scraped.get("user_owner_email", ""))
        await fill_text(page, "org-address-line-1", scraped.get("adresse", ""))
        await fill_text(page, "org-address-city", scraped.get("ville", ""))
        await fill_text(page, "org-address-postal-code", scraped.get("code_postal", ""))
        await fill_text(page, "org-tax-id", scraped.get("vat_number", ""))
        await fill_text(page, "org-registration-number", scraped.get("siret", ""))

        # Reference en dernier : la saisie du Legal entity name déclenche une
        # auto-génération de la Reference par Solvimon — si on la remplit avant,
        # elle est aussitôt écrasée. On attend que cette auto-génération soit
        # terminée avant de la remplacer par le company_ref scrapé.
        await asyncio.sleep(1.5)
        await fill_by_label(page, "Reference", scraped.get("company_ref", ""))
        await asyncio.sleep(0.5)

        # On intercepte directement la réponse de l'API (POST /v1/customers) plutôt
        # que de déduire le résultat de l'URL ou du DOM : c'est la source de vérité
        # (id du customer créé, ou message d'erreur structuré en cas de 400), et ça
        # évite d'attendre un "networkidle" qui peut traîner indéfiniment après une
        # erreur (le SPA garde des requêtes de fond actives).
        try:
            async with page.expect_response(
                lambda r: r.request.method == "POST" and r.url.rstrip("/").endswith("/v1/customers"),
                timeout=15000,
            ) as response_info:
                if TEST_MODE or dry_run:
                    await page.locator('[data-testid="submit-draft-customer-button"]').first.click(timeout=8000)
                else:
                    await page.locator('[data-testid="submit-customer-button"]').first.click(timeout=8000)
        except PlaywrightTimeout:
            result["status"]  = "ERREUR_TIMEOUT"
            result["message"] = "Pas de réponse de l'API Solvimon (POST /v1/customers) dans le délai."
            print(f"  ✗ [{scraped['company_id']}] Timeout : pas de réponse API — URL actuelle : {page.url}")
            await _screenshot(page, scraped["company_id"], "timeout")
            return result

        response = await response_info.value
        try:
            body = await response.json()
        except Exception:
            body = {}

        if response.ok:
            customer_id = body.get("id", "")
            if not customer_id:
                result["status"]  = "ERREUR"
                result["message"] = f"Réponse API OK (HTTP {response.status}) mais sans 'id' exploitable dans le body — vérifie le screenshot."
                print(f"  ⚠ [{scraped['company_id']}] Réponse OK mais 'id' manquant dans le body — vérifie le screenshot.")
                await _screenshot(page, scraped["company_id"], "missing_id")
            else:
                result["customer_id"] = customer_id
                result["status"]      = "OK" if not (TEST_MODE or dry_run) else "OK_DRAFT"
                result["message"]     = f"status={body.get('status', '')}"
                print(f"  ✓ [{scraped['company_id']}] Customer Solvimon → {customer_id} ({body.get('status', '')})")
        else:
            field   = body.get("field", "")
            message = body.get("message") or f"HTTP {response.status}"
            if field == "reference" and "already in use" in message.lower():
                result["status"]  = "ERREUR_REFERENCE_DUPLIQUEE"
                result["message"] = f"Reference « {scraped.get('company_ref', '')} » déjà utilisée dans Solvimon — à vérifier manuellement (customer probablement déjà créé)."
                print(f"  ⚠ [{scraped['company_id']}] Reference déjà utilisée ({scraped.get('company_ref', '')}) — on passe au suivant.")
            else:
                result["status"]  = f"ERREUR_HTTP_{response.status}"
                result["message"] = message[:200]
                print(f"  ✗ [{scraped['company_id']}] Solvimon HTTP {response.status} : {message[:120]}")
                await _screenshot(page, scraped["company_id"], "form_error")

    except PlaywrightTimeout as e:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{scraped['company_id']}] Timeout : {str(e)[:100]} — URL actuelle : {page.url}")
        await _screenshot(page, scraped["company_id"], "timeout")

    except Exception as e:
        result["status"]  = "ERREUR"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{scraped['company_id']}] {str(e)[:100]} — URL actuelle : {page.url}")
        await _screenshot(page, scraped["company_id"], "erreur")

    return result


async def main():
    os.makedirs("results", exist_ok=True)

    dry_run = ask_dry_run()
    print(f"  Mode : {'TEST (brouillon, 1 ligne)' if TEST_MODE else ('DRY_RUN (brouillon)' if dry_run else 'LIVE (activation réelle)')}\n")

    if not ADMIN_SESSION.exists():
        print(f"✗ Session Admin PayPlug introuvable ({ADMIN_SESSION}) — lance d'abord 'Session' sur le bot Admin PayPlug.")
        sys.exit(1)

    await ensure_solvimon_session()

    print("Chargement du CSV...")
    df = pd.read_csv(DATA_SOURCE, dtype=str)
    df.columns = df.columns.str.strip().str.lower()
    if "id" not in df.columns:
        print("⚠ Colonne 'id' introuvable dans le CSV — arrêt.")
        return
    df = df.dropna(subset=["id"])

    if TEST_MODE:
        df = df.head(1)
        print("[MODE TEST] 1 seule ligne — navigateur visible, « Save as draft ».\n")
    else:
        print(f"[PROD] {len(df)} ligne(s) à traiter.\n")

    results = []

    async with async_playwright() as p:
        browser       = await p.chromium.launch(headless=not TEST_MODE)
        admin_context = await browser.new_context(storage_state=load_session(ADMIN_SESSION))
        admin_page    = await admin_context.new_page()
        solvimon_context = await browser.new_context(storage_state=load_session(SOLVIMON_SESSION))
        solvimon_page     = await solvimon_context.new_page()

        for _, row in df.iterrows():
            company_id = str(row["id"]).strip()
            print(f"\n→ [{company_id}]")

            try:
                scraped = await scrape_company(admin_page, company_id)
            except PlaywrightTimeout as e:
                print(f"  ✗ Timeout scraping : {str(e)[:100]}")
                await _screenshot(admin_page, company_id, "scrape_timeout")
                results.append({
                    "company_id": company_id, "company_ref": "", "legal_name": "",
                    "customer_id": "", "status": "ERREUR_TIMEOUT_SCRAPING", "message": str(e)[:150],
                })
                continue
            except Exception as e:
                print(f"  ✗ Erreur scraping : {str(e)[:100]}")
                results.append({
                    "company_id": company_id, "company_ref": "", "legal_name": "",
                    "customer_id": "", "status": "ERREUR_SCRAPING", "message": str(e)[:150],
                })
                continue

            legal_name = _build_legal_name(scraped.get("raison_sociale", ""), scraped.get("nom_commercial", ""))
            print(f"  ✓ Scraping — {legal_name} ({scraped.get('company_ref', '')})")

            missing = validate_scraped(scraped)
            if missing:
                print(f"  ✗ Champ(s) requis manquant(s) après scraping : {', '.join(missing)} — création annulée.")
                results.append({
                    "company_id": company_id, "company_ref": scraped.get("company_ref", ""),
                    "legal_name": legal_name, "customer_id": "", "status": "ERREUR_VALIDATION",
                    "message": f"champ(s) manquant(s) : {', '.join(missing)}",
                })
                continue

            result = await create_customer(solvimon_page, scraped, legal_name, dry_run)
            results.append(result)
            await asyncio.sleep(DELAY_BETWEEN)

        await admin_context.close()
        await solvimon_context.close()
        await browser.close()

    fieldnames = ["company_id", "company_ref", "legal_name", "customer_id", "status", "message"]
    with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    ok  = sum(1 for r in results if r["status"] in ("OK", "OK_DRAFT"))
    err = len(results) - ok
    print(f"\n─────────────────────────────")
    print(f"✓ Succès  : {ok}")
    print(f"✗ Erreurs : {err}")
    print(f"Log sauvegardé → {LOG_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
