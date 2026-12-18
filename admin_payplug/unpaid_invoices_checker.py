import asyncio
import csv
import json
import os
import unicodedata
import pandas as pd
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout
from datetime import datetime

# ─── CONFIGURATION ────────────────────────────────────────────────────────────
DATA_SOURCE = "input/channel_accounts.csv"
BASE_URL    = "https://admin.payplug.com/companies/{company_ref}/accounting"
LOG_FILE    = f"results/results_unpaid_invoices_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
TEST_MODE = False

SEL_TABLE      = "table.MuiTable-root"
SEL_HEADER     = "thead th"
SEL_ROWS       = "tbody.MuiTableBody-root tr.MuiTableRow-root"
SEL_CELL       = "td.MuiTableCell-body"
SEL_NEXT_BTN   = 'button[title="Next page"]'
# La page comporte 2 tableaux MUI ("Factures" et "Relevés mensuels") — on
# distingue celui qui nous intéresse par l'en-tête "Facture", absent de l'autre.
INVOICE_TABLE_HEADER = "facture"
UNPAID_KEYWORD = "a payer"  # "À payer", comparé sans accents / casse
# ──────────────────────────────────────────────────────────────────────────────


def load_session(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        session = json.load(f)
    for origin in session.get("origins", []):
        for item in origin.get("localStorage", []):
            if not isinstance(item.get("value"), str):
                item["value"] = json.dumps(item["value"])
    return session


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).strip().lower()


def _parse_amount(text: str) -> float:
    cleaned = text.replace("\xa0", "").replace(" ", "").replace(" ", "")
    cleaned = cleaned.replace("€", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


async def _screenshot_timeout(page, identifier: str) -> None:
    os.makedirs("screenshots", exist_ok=True)
    try:
        path_png = f"screenshots/timeout_{identifier}.png"
        await page.screenshot(path=path_png, full_page=True)
        print(f"  📸 Screenshot → {path_png}")
        print(f"  🌐 URL : {page.url}")
        html = await page.evaluate("() => document.body ? document.body.innerHTML.slice(0, 2000) : '(vide)'")
        with open(f"screenshots/timeout_{identifier}.html", "w", encoding="utf-8") as f:
            f.write(html)
        print(f"  📄 HTML → screenshots/timeout_{identifier}.html")
    except Exception as dbg_err:
        print(f"  ⚠ Capture debug échouée : {dbg_err}")


async def process_company(page, company_ref: str) -> dict:
    url    = BASE_URL.format(company_ref=company_ref)
    result = {"company_ref": company_ref, "url": url, "montant_impaye": "", "nb_factures_impayees": "0", "status": "", "message": ""}

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)

        try:
            await page.wait_for_selector(SEL_TABLE, timeout=8000)
            # Le tableau apparaît dans le DOM avant que ses données (XHR) soient
            # chargées — on laisse quelques secondes au contenu pour se stabiliser.
            await asyncio.sleep(3)
        except PlaywrightTimeout:
            result["status"]          = "AUCUNE_FACTURE"
            result["montant_impaye"]  = "0.00"
            print(f"  ⚠ [{company_ref}] Aucun tableau de facturation trouvé")
            return result

        # La page affiche 2 tableaux MUI côte à côte ("Factures" et "Relevés
        # mensuels") qui partagent les mêmes classes CSS : on isole celui des
        # Factures via son en-tête distinctif, pour ne jamais lire les lignes
        # (à 3 colonnes) de l'autre tableau.
        tables     = page.locator(SEL_TABLE)
        n_tables   = await tables.count()
        invoice_table = None
        for i in range(n_tables):
            headers = [h.strip() for h in await tables.nth(i).locator(SEL_HEADER).all_inner_texts()]
            if any(_normalize(h) == INVOICE_TABLE_HEADER for h in headers):
                invoice_table = tables.nth(i)
                break

        if invoice_table is None:
            result["status"]         = "AUCUNE_FACTURE"
            result["montant_impaye"] = "0.00"
            print(f"  ⚠ [{company_ref}] Tableau des factures introuvable (facturation Solvimon ?)")
            return result

        total = 0.0
        count = 0

        while True:
            rows = invoice_table.locator(SEL_ROWS)
            n    = await rows.count()
            for i in range(n):
                cells = await rows.nth(i).locator(SEL_CELL).all_inner_texts()
                if len(cells) < 4:
                    continue
                statut, montant = cells[1].strip(), cells[3].strip()
                if _normalize(statut) == UNPAID_KEYWORD:
                    total += _parse_amount(montant)
                    count += 1

            next_btn = invoice_table.locator(SEL_NEXT_BTN).first
            if await next_btn.count() == 0:
                break
            if await next_btn.get_attribute("disabled") is not None:
                break
            await next_btn.click()
            await asyncio.sleep(0.6)

        result["montant_impaye"]       = f"{total:.2f}"
        result["nb_factures_impayees"] = str(count)
        result["status"]               = "OK"
        print(f"  ✓ [{company_ref}] {count} facture(s) impayée(s) — total {total:.2f} €")

    except PlaywrightTimeout as e:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:120]
        print(f"  ✗ [{company_ref}] Timeout : {str(e)[:80]}")
        await _screenshot_timeout(page, company_ref)

    except Exception as e:
        result["status"]  = "ERREUR"
        result["message"] = str(e)[:120]
        print(f"  ✗ [{company_ref}] {str(e)[:80]}")

    return result


async def main():
    os.makedirs("results", exist_ok=True)

    print("Chargement du CSV...")
    df = pd.read_csv(DATA_SOURCE, dtype=str)
    df.columns = df.columns.str.strip().str.lower()

    if "company_ref" not in df.columns:
        print("⚠ Colonne 'company_ref' introuvable dans le CSV — arrêt.")
        return

    df           = df.dropna(subset=["company_ref"])
    company_refs = list(dict.fromkeys(ref.strip() for ref in df["company_ref"]))

    if TEST_MODE:
        company_refs = company_refs[:1]
        print(f"[MODE TEST] 1 seul company_ref traité.\n")
    else:
        print(f"[PROD] {len(company_refs)} company_ref(s) à traiter.\n")

    results = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=not TEST_MODE)
        context = await browser.new_context(storage_state=load_session("session.json"))
        page    = await context.new_page()

        for company_ref in company_refs:
            print(f"\n→ Traitement {company_ref}")
            result = await process_company(page, company_ref)
            results.append(result)
            await asyncio.sleep(1.0)

        await context.close()
        await browser.close()

    with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["company_ref", "url", "montant_impaye", "nb_factures_impayees", "status", "message"])
        writer.writeheader()
        writer.writerows(results)

    ok  = sum(1 for r in results if r["status"] == "OK")
    err = len(results) - ok
    print(f"\n─────────────────────────────")
    print(f"✓ Succès  : {ok}")
    print(f"✗ Erreurs : {err}")
    print(f"Log sauvegardé → {LOG_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
