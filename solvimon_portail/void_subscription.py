"""
Void des Subscriptions Solvimon (Change Status → Void)
───────────────────────────────────────────────────────────────────────────
Étape 2 du processus de "Void" : pour chaque sub_id (ppsu_xxxx), ouvre sa
fiche Solvimon et change son statut en "Void" via le menu d'actions.

  1. Ouvre https://desk.solvimon.com/<plat_id>/subscriptions/<SUB_ID> (ou
     l'équivalent Sandbox).
  2. Clique sur le menu d'actions (icône ••• en haut de la fiche), puis sur
     « Void » dans la section « Change Status ».
  3. Confirme dans la pop-up « Change status from Active to Void » (bouton
     « Change status to Void »).
  4. Passe au sub_id suivant.

Action IRRÉVERSIBLE (void des factures open/on-hold/draft liées) : par
défaut le script tourne en mode SIMULATION (ouvre chaque fiche et vérifie que
le bouton « Void » est bien disponible, sans rien changer) — il faut
explicitement activer la confirmation pour voider réellement les
subscriptions.

Input : liste de sub_id, soit reprise des résultats récents du bot
« Scraper les Subs à Void » (colonne sub_id, lignes status=OK uniquement),
soit un CSV manuel (input/sub_ids_to_void.csv, colonne sub_id).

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

Lancement (terminal) :
    python void_subscription.py
Ou depuis le dashboard (bot "Solvimon Portail" → "Void des Subs").
"""
import asyncio
import csv
import json
import os
import sys
from datetime import datetime
from glob import glob

import pandas as pd
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

# ─── CONFIGURATION ────────────────────────────────────────────────────────────
DATA_SOURCE   = "input/sub_ids_to_void.csv"
LOG_FILE      = f"results/results_void_subscription_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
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

SEL_CONTEXT_MENU  = '[data-testid="context-menu"]'
SEL_VOID_MENU_ITEM = '[data-testid="change-status-VOID"]'
SEL_CONFIRM_BTN    = '[data-testid="submit-status-change"]'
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


def get_confirm_void() -> bool:
    """Priorité : paramètre dashboard (stdin, 'yes'/'no'), sinon prompt manuel.
    Défaut : False (simulation) — l'action réelle doit être explicitement
    demandée, comme pour les autres actions définitives de ce projet."""
    if sys.stdin.isatty():
        print("─────────────────────────────────────────────")
        print("⚠ Action IRRÉVERSIBLE : le void annule les factures open/on-hold/draft liées.")
        raw = input("  Voider réellement ces subscriptions ? (o/N — vide = simulation) : ").strip().lower()
        print("─────────────────────────────────────────────\n")
        return raw in ("o", "oui", "y", "yes")
    try:
        raw = input().strip().lower()
    except EOFError:
        raw = ""
    return raw in ("yes", "y", "oui", "o")


def get_scrape_files() -> list:
    return sorted(glob("results/results_scrape_subscriptions_*.csv"), reverse=True)


def ask_source() -> tuple:
    """Dashboard/pipe : ligne 1 = source_mode, ligne 2 = source_file.
    Terminal : prompts interactifs."""
    if sys.stdin.isatty():
        print("─────────────────────────────────────────────")
        print("  Source des sub_id :")
        print("    [0] Résultats récents — Scraper les Subs à Void")
        print("    [1] sub_ids_to_void.csv (manuel)")
        choice = input("  Choix [0] : ").strip()
        if choice == "1":
            return "csv_file", ""
        files = get_scrape_files()
        if files:
            print("\n  Fichiers disponibles :")
            for i, f in enumerate(files):
                marker = " ← dernier" if i == 0 else ""
                print(f"    [{i}] {f}{marker}")
            num = input("\n  Numéro du fichier [Entrée = dernier] : ").strip()
            source_file = files[int(num)] if num.isdigit() and int(num) < len(files) else files[0]
        else:
            print("  ⚠ Aucun fichier trouvé — retour sur sub_ids_to_void.csv.")
            source_file = ""
        print("─────────────────────────────────────────────\n")
        return "scrape_output", source_file

    try:
        source_mode = input().strip() or "scrape_output"
        source_file = input().strip()
    except EOFError:
        source_mode, source_file = "scrape_output", ""

    if source_mode == "scrape_output" and not source_file:
        files = get_scrape_files()
        source_file = files[0] if files else ""
    # Le <select> du dashboard renvoie un nom de fichier nu (sans "results/").
    if source_mode == "scrape_output" and source_file and "/" not in source_file:
        source_file = f"results/{source_file}"

    return source_mode, source_file


def load_sub_ids(source_mode: str, source_file: str) -> list:
    if source_mode == "scrape_output":
        if not source_file or not os.path.exists(source_file):
            print(f"⚠ Fichier introuvable : {source_file}")
            return []
        sub_ids, total, skipped = [], 0, 0
        with open(source_file, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                total += 1
                sub_id = (row.get("sub_id") or "").strip()
                if row.get("status") == "OK" and sub_id:
                    if sub_id not in sub_ids:
                        sub_ids.append(sub_id)
                else:
                    skipped += 1
        if not sub_ids and total:
            print(f"⚠ {total} ligne(s) dans {source_file}, aucune exploitable (status OK + sub_id non vide requis, {skipped} ignorée(s)).")
        return sub_ids

    if not os.path.exists(DATA_SOURCE):
        print(f"⚠ Fichier introuvable : {DATA_SOURCE}")
        return []
    df = pd.read_csv(DATA_SOURCE, dtype=str)
    df.columns = df.columns.str.strip().str.lower()
    if "sub_id" not in df.columns:
        print("⚠ Colonne 'sub_id' requise dans sub_ids_to_void.csv — arrêt.")
        return []
    df = df.dropna(subset=["sub_id"])
    return list(dict.fromkeys(s.strip() for s in df["sub_id"]))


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


async def void_subscription(page, env_cfg: dict, sub_id: str, confirm_void: bool) -> dict:
    result = {"sub_id": sub_id, "sub_url": "", "status": "", "message": ""}
    sub_url = f"{env_cfg['desk_base']}/{env_cfg['plat_id']}/subscriptions/{sub_id}"
    result["sub_url"] = sub_url

    await page.goto(sub_url, wait_until="domcontentloaded", timeout=20000)
    low = page.url.lower()
    if "okta" in low or "/sso" in low or "/login" in low:
        result["status"]  = "ERREUR_SESSION"
        result["message"] = f"Session Solvimon expirée ({env_cfg['label']}) — relance la session correspondante (bot Solvimon Portail)."
        return result

    try:
        await page.locator(SEL_CONTEXT_MENU).first.click(timeout=10000)
        await asyncio.sleep(0.3)
        void_item = page.locator(SEL_VOID_MENU_ITEM).first
        await void_item.wait_for(state="visible", timeout=5000)
    except PlaywrightTimeout:
        result["status"]  = "ERREUR"
        result["message"] = "Menu d'actions ou option 'Void' introuvable — sub_id invalide, déjà voidée, ou page différente."
        await _screenshot(page, sub_id, "no_void_option")
        return result

    if not confirm_void:
        result["status"]  = "SIMULATION_OK"
        result["message"] = "Option 'Void' disponible — aucune action réelle (simulation)."
        print(f"  ✓ [{sub_id}] Simulation — option 'Void' disponible")
        # Ferme le menu sans rien déclencher (clic ailleurs sur la page).
        await page.keyboard.press("Escape")
        return result

    try:
        await void_item.click(timeout=5000)

        confirm_btn = page.locator(SEL_CONFIRM_BTN)
        await confirm_btn.wait_for(state="visible", timeout=8000)
        await confirm_btn.click(timeout=5000)
        await asyncio.sleep(1)

        result["status"]  = "OK"
        result["message"] = "Subscription voidée"
        print(f"  ✓ [{sub_id}] Voidée")
        return result

    except PlaywrightTimeout as e:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{sub_id}] {str(e)[:100]}")
        await _screenshot(page, sub_id, "void_timeout")
        return result


async def main():
    os.makedirs("results", exist_ok=True)

    environment = get_environment()
    env_cfg     = ENVIRONMENTS[environment]
    print(f"  Environnement : {env_cfg['label']}\n")

    confirm_void = get_confirm_void()
    print(f"  Mode : {'VOID RÉEL (irréversible)' if confirm_void else 'Simulation (aucune action réelle)'}\n")

    source_mode, source_file = ask_source()

    session_file = env_cfg["session_file"]
    await ensure_session(env_cfg["desk_base"], session_file)

    sub_ids = load_sub_ids(source_mode, source_file)
    if not sub_ids:
        print("⚠ Aucun sub_id à traiter — arrêt.")
        return

    print(f"{len(sub_ids)} sub_id(s) à traiter.\n")

    # Headless en fonctionnement normal (plus rapide, pas de fenêtre) — visible
    # uniquement pour un test à 1 ligne, comme les autres scripts de ce bot.
    headless = len(sub_ids) != 1
    if not headless:
        print("[TEST — 1 ligne] Navigateur visible.\n")

    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(storage_state=load_session(session_file))
        page    = await context.new_page()

        for sub_id in sub_ids:
            print(f"\n→ {sub_id}")
            result = await void_subscription(page, env_cfg, sub_id, confirm_void)
            results.append(result)
            await asyncio.sleep(DELAY_BETWEEN)

        await context.close()
        await browser.close()

    fieldnames = ["sub_id", "sub_url", "status", "message"]
    with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    ok  = sum(1 for r in results if r["status"] in ("OK", "SIMULATION_OK"))
    err = len(results) - ok
    print("\n─────────────────────────────")
    print(f"✓ OK      : {ok}")
    print(f"✗ Erreurs : {err}")
    print(f"Log sauvegardé → {LOG_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
