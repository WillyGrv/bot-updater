"""
ScrapBot — version locale, pilotée par la même interface web que CompanyStatusBot
(app.py) et packagée dans la même app de bureau. Production uniquement (comme
admin_payplug/scrapbot.py, l'original) ; réutilise session.json et le même flux de
connexion (ensure_logged_in, confirmation manuelle dans la page) que bot.py — les
deux bots partagent donc la même session Production.
"""
import asyncio
import csv
import os
from datetime import datetime
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

import bot

SCRAP_TARGETS = {
    "company_ref": {
        "label":    "Company Ref",
        "selector": 'code[data-e2e="companyRef"]',
        "column":   "company_ref",
        "extract":  "text",
    },
    "raison_sociale": {
        "label":    "Raison Sociale",
        "selector": 'input[name="company_name"]',
        "column":   "raison_sociale",
        "extract":  "value",
    },
    "siret": {
        "label":    "SIRET",
        "selector": 'input[name="siret"]',
        "column":   "siret",
        "extract":  "value",
    },
    "nom_commercial": {
        "label":    "Nom Commercial",
        "selector": 'input[name="user_owner[brand_name]"]',
        "column":   "nom_commercial",
        "extract":  "value",
    },
    "user_owner_email": {
        "label":    "User Owner Email",
        "selector": 'p:has(span.label:text-is("Email :"))',
        "column":   "user_owner_email",
        "extract":  "label_text",
    },
    "contact_email": {
        "label":    "Contact Email",
        "selector": 'input[name="contact_email"]',
        "column":   "contact_email",
        "extract":  "value",
    },
    "vat_number": {
        "label":    "N° de TVA intracommunautaire",
        "selector": 'input[name="vat_number"]',
        "column":   "vat_number",
        "extract":  "value",
    },
    "adresse": {
        "label":    "Adresse (siège social)",
        "selector": 'input[name="personal_address"]',
        "column":   "adresse",
        "extract":  "value",
    },
    "code_postal": {
        "label":    "Code Postal",
        "selector": 'input[name="personal_post_code"]',
        "column":   "code_postal",
        "extract":  "value",
    },
    "ville": {
        "label":    "Ville",
        "selector": 'input[name="personal_city"]',
        "column":   "ville",
        "extract":  "value",
    },
    "pays": {
        "label":    "Pays",
        "selector": 'select[name="company_id_country"]',
        "column":   "pays",
        "extract":  "select_text",
    },
    "montant": {
        "label":    "Montant",
        "selector": '[data-e2e="pricing-subscription-amount"]',
        "column":   "montant",
        "extract":  "text",
    },
    "naf_code": {
        "label":    "Code NAF",
        "selector": 'input[name="kyc[naf_code]"]',
        "column":   "naf_code",
        "extract":  "value",
    },
    "mcc_code": {
        "label":    "Code MCC",
        "selector": 'input[name="mcc_code"]',
        "column":   "mcc_code",
        "extract":  "value",
    },
}


async def _extract_value(locator, extract: str) -> str:
    if extract == "value":
        return (await locator.input_value()).strip()
    elif extract == "label_text":
        return await locator.evaluate("el => el.innerText.replace(/^[^:]*:\\s*/, '').trim()")
    elif extract == "select_text":
        return await locator.evaluate("el => el.options[el.selectedIndex] ? el.options[el.selectedIndex].text.trim() : ''")
    else:
        return (await locator.inner_text()).strip()


async def _screenshot_failure(page, identifier: str, tag: str, log) -> None:
    os.makedirs("screenshots", exist_ok=True)
    try:
        path_png = f"screenshots/{tag}_{identifier}.png"
        await page.screenshot(path=path_png, full_page=True)
        log(f"  📸 Screenshot → {path_png}")
    except Exception as dbg_err:
        log(f"  ⚠ Capture debug échouée : {dbg_err}")


async def scrape_row(page, url: str, row_id: str, targets: list, log) -> dict:
    result = {"id": row_id, "url": url, "status": "", "message": ""}
    for t in targets:
        result[t["column"]] = ""

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)

        errors = []
        for t in targets:
            try:
                locator = page.locator(t["selector"]).first
                await locator.wait_for(state="visible", timeout=8000)
                value = await _extract_value(locator, t.get("extract"))
                result[t["column"]] = value
                log(f"  ✓ [{row_id}] {t['column']} → {value}")
            except PlaywrightTimeout:
                errors.append(f"{t['column']} introuvable")
                log(f"  ✗ [{row_id}] {t['column']} introuvable (timeout)")

        if not errors:
            result["status"] = "OK"
        elif len(errors) < len(targets):
            result["status"]  = "PARTIEL"
            result["message"] = " | ".join(errors)
        else:
            result["status"]  = "KO"
            result["message"] = " | ".join(errors)

    except PlaywrightTimeout as e:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:120]
        log(f"  ✗ [{row_id}] Timeout : {str(e)[:80]}")
        await _screenshot_failure(page, row_id, "timeout", log)
    except Exception as e:
        result["status"]  = "ERREUR"
        result["message"] = str(e)[:120]
        log(f"  ✗ [{row_id}] {str(e)[:80]}")
        await _screenshot_failure(page, row_id, "erreur", log)

    return result


async def run_job(target_keys: list, company_ids: list, credentials, confirm, log):
    """Point d'entrée utilisé par app.py. Production uniquement — réutilise
    session.json et la même confirmation manuelle que CompanyStatusBot (bot.py)."""
    targets = [SCRAP_TARGETS[k] for k in target_keys if k in SCRAP_TARGETS]
    if not targets:
        targets = [next(iter(SCRAP_TARGETS.values()))]

    os.makedirs("results", exist_ok=True)
    env_cfg = bot.ENVIRONMENTS["prod"]

    log(f"Environnement : {env_cfg['label']}")
    log(f"Données à extraire : {', '.join(t['label'] for t in targets)}")
    log(f"{len(company_ids)} compte(s) à traiter.")

    results = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page    = await context.new_page()

        try:
            await bot.ensure_logged_in(context, page, "prod", env_cfg, credentials, confirm, log)

            for company_id in company_ids:
                url = env_cfg["base_url"].format(id=company_id)
                log(f"\n→ Scraping {company_id}")
                result = await scrape_row(page, url, company_id, targets, log)
                results.append(result)
                await asyncio.sleep(1.0)

        except bot.JobCancelled as e:
            log(f"✗ Job annulé : {e}")
        finally:
            await context.close()
            await browser.close()

    fieldnames = ["id", "url"] + [t["column"] for t in targets] + ["status", "message"]
    log_file = f"results/results_scrapbot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    with open(log_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    ok      = sum(1 for r in results if r["status"] == "OK")
    partiel = sum(1 for r in results if r["status"] == "PARTIEL")
    err     = len(results) - ok - partiel
    log(f"\n─────────────────────────────")
    log(f"✓ Succès  : {ok}")
    if partiel:
        log(f"⚠ Partiels : {partiel}")
    log(f"✗ Erreurs : {err}")
    log(f"Log sauvegardé → {log_file}")

    return results, log_file
