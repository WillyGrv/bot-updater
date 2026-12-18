"""
Scraper les Subscriptions d'un Customer Solvimon (par company_ref)
───────────────────────────────────────────────────────────────────────────
Étape 1 du processus de "Void" de subscriptions : pour chaque company_ref du
CSV d'entrée, retrouve le Customer correspondant sur le portail Solvimon et
liste l'identifiant ("ppsu_xxxx") de chacune de ses subscriptions.

  1. Ouvre https://desk.solvimon.com/<plat_id>/customers (ou l'équivalent
     Sandbox) et saisit le company_ref dans la barre de recherche.
  2. Récupère le lien vers la fiche du premier customer trouvé dans le
     tableau de résultats et y navigue directement (sans clic, via le href).
  3. Sur la fiche customer, repère tous les liens vers une subscription
     (".../subscriptions/ppsu_xxxx") et en extrait les ID — une ligne de
     résultat par sub trouvée (plusieurs lignes si le customer a plusieurs
     subscriptions).

Environnement (choisi avant le lancement) :
  - Production : https://desk.solvimon.com/      — réutilise session.json.
  - Sandbox    : https://test.desk.solvimon.com/ — réutilise sandbox_session.json
                 (SSO Okta, voir sandbox_login.py — bot Solvimon Portail).

Session (vérifiée automatiquement au lancement, avant tout traitement) : si le
fichier de session de l'environnement choisi est absent ou a expiré, un
navigateur visible s'ouvre et attend une connexion manuelle (SSO Okta, y
compris la MFA) — confirmation explicite (terminal : touche Entrée ;
dashboard : bouton Oui/Non) avant de sauvegarder/actualiser la session et de
poursuivre automatiquement le reste du script.

⚠ Sélecteurs construits à partir d'un export HTML partiel fourni par
l'utilisateur (barre de recherche + tableau de résultats des customers) — la
section "Subscription" de la fiche customer elle-même n'a pas été fournie :
on repère donc toute sub via son URL (".../subscriptions/ppsu_..."), de façon
générique. Chaque étape prend un screenshot en cas d'échec pour faciliter
l'ajustement si la structure réelle diffère.

Lancement (terminal) :
    python scrape_subscriptions.py
Ou depuis le dashboard (bot "Solvimon Portail" → "Scraper les Subs à Void").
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
DATA_SOURCE   = "input/subscriptions_to_void.csv"
LOG_FILE      = f"results/results_scrape_subscriptions_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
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

SEL_SEARCH_INPUT = 'input[placeholder="Search for name, email..."]'
SEL_CUSTOMER_LINK = 'table.solvimon-table a.solvimon-table__row-link'
SUB_LINK_RE = re.compile(r"/subscriptions/(ppsu_[A-Za-z0-9]+)")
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


async def find_customer_url(page, env_cfg: dict, company_ref: str) -> str:
    """Cherche `company_ref` dans la liste des customers et retourne l'URL
    absolue de la fiche du premier résultat (chaîne vide si rien trouvé)."""
    customers_url = f"{env_cfg['desk_base']}/{env_cfg['plat_id']}/customers"
    await page.goto(customers_url, wait_until="domcontentloaded", timeout=20000)

    search = page.locator(SEL_SEARCH_INPUT).first
    await search.wait_for(state="visible", timeout=10000)
    await search.fill(company_ref)
    await asyncio.sleep(1.2)  # recherche côté client avec un léger debounce

    link = page.locator(SEL_CUSTOMER_LINK).first
    if await link.count() == 0:
        return ""

    href = await link.get_attribute("href")
    if not href:
        return ""
    return href if href.startswith("http") else f"{env_cfg['desk_base']}{href}"


async def scrape_subscription_ids(page) -> list[str]:
    """Repère tous les liens vers une subscription sur la fiche customer
    actuellement ouverte et en retourne les ID (ppsu_xxxx), dédupliqués en
    conservant l'ordre d'apparition."""
    await asyncio.sleep(1.5)  # laisse la section "Subscription" se charger (SPA)

    hrefs = await page.locator('a[href*="/subscriptions/"]').evaluate_all(
        "els => els.map(e => e.getAttribute('href'))"
    )
    sub_ids = []
    for href in hrefs:
        if not href:
            continue
        m = SUB_LINK_RE.search(href)
        if m and m.group(1) not in sub_ids:
            sub_ids.append(m.group(1))
    return sub_ids


async def process_company(page, env_cfg: dict, company_ref: str) -> list[dict]:
    base_result = {"company_ref": company_ref, "customer_url": "", "sub_id": "", "sub_url": "", "status": "", "message": ""}

    try:
        customer_url = await find_customer_url(page, env_cfg, company_ref)
        low = page.url.lower()
        if "okta" in low or "/sso" in low or "/login" in low:
            result = dict(base_result)
            result["status"]  = "ERREUR_SESSION"
            result["message"] = f"Session Solvimon expirée ({env_cfg['label']}) — relance la session correspondante (bot Solvimon Portail)."
            return [result]

        if not customer_url:
            result = dict(base_result)
            result["status"]  = "CUSTOMER_INTROUVABLE"
            result["message"] = f"Aucun customer trouvé pour « {company_ref} »."
            print(f"  ✗ [{company_ref}] Customer introuvable")
            await _screenshot(page, company_ref, "customer_not_found")
            return [result]

        await page.goto(customer_url, wait_until="domcontentloaded", timeout=20000)
        sub_ids = await scrape_subscription_ids(page)

        if not sub_ids:
            result = dict(base_result)
            result["customer_url"] = customer_url
            result["status"]       = "AUCUNE_SUB"
            result["message"]      = "Fiche customer trouvée mais aucune subscription repérée."
            print(f"  ⚠ [{company_ref}] Customer trouvé — aucune subscription repérée")
            await _screenshot(page, company_ref, "no_subscription")
            return [result]

        results = []
        for sub_id in sub_ids:
            result = dict(base_result)
            result["customer_url"] = customer_url
            result["sub_id"]       = sub_id
            result["sub_url"]      = f"{env_cfg['desk_base']}/{env_cfg['plat_id']}/subscriptions/{sub_id}"
            result["status"]       = "OK"
            result["message"]      = f"{len(sub_ids)} sub(s) trouvée(s)" if len(sub_ids) > 1 else "1 sub trouvée"
            results.append(result)
        print(f"  ✓ [{company_ref}] {', '.join(sub_ids)}")
        return results

    except PlaywrightTimeout as e:
        result = dict(base_result)
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{company_ref}] Timeout : {str(e)[:100]}")
        await _screenshot(page, company_ref, "timeout")
        return [result]

    except Exception as e:
        result = dict(base_result)
        result["status"]  = "ERREUR"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{company_ref}] {str(e)[:100]} — URL actuelle : {page.url}")
        await _screenshot(page, company_ref, "erreur")
        return [result]


async def main():
    os.makedirs("results", exist_ok=True)

    environment = get_environment()
    env_cfg     = ENVIRONMENTS[environment]
    print(f"  Environnement : {env_cfg['label']}\n")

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
    # uniquement pour un test à 1 ligne, comme les autres scripts de ce bot.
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
            results.extend(await process_company(page, env_cfg, company_ref))
            await asyncio.sleep(DELAY_BETWEEN)

        await context.close()
        await browser.close()

    fieldnames = ["company_ref", "customer_url", "sub_id", "sub_url", "status", "message"]
    with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    ok  = sum(1 for r in results if r["status"] == "OK")
    err = len(results) - ok
    print("\n─────────────────────────────")
    print(f"✓ Sub(s) trouvée(s) : {ok}")
    print(f"✗ Erreurs/vides     : {err}")
    print(f"Log sauvegardé → {LOG_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
