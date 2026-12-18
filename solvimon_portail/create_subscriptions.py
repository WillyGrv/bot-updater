"""
Créer une Subscription Solvimon pour un ou plusieurs customers.

Étape 1 : ouvre la fiche Solvimon du customer, clique sur "Add new subscription",
renseigne la Start Date (J+1) et le pricing "ADVANCE-IC++", puis clique sur
"Create schedules".

Étape 2 : sur la page qui s'ouvre ensuite (bloc "Opération"), personnalise le
pourcentage de certaines lignes de pricing (ex: "Ecommerce Acquisition -
capture") via leur panel "Customize pricing" — uniquement pour les lignes dont
une valeur cible a été fournie au lancement (PRICING_ROWS ci-dessous ; la liste
est amenée à s'allonger).

⚠ Au-delà de l'étape 2, la suite du process (s'il y en a une) sera ajoutée une
fois ses éléments fournis. Navigateur visible, screenshot à chaque étape clé.

Source des customers (comme pour FeatureFlagBot / Solvimon API) :
  - les résultats récents de "Créer les Customers" (colonne customer_id, status
    OK ou OK_DRAFT), ou
  - customers.csv (manuel, colonnes : id, customer_id).
"""
import asyncio
import csv
import json
import os
import sys
from datetime import datetime, timedelta
from glob import glob

import pandas as pd
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

# ─── CONFIGURATION ────────────────────────────────────────────────────────────
DATA_SOURCE  = "customers.csv"
SESSION_FILE = "session.json"
LOG_FILE     = f"results/results_create_subscriptions_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

CUSTOMER_URL = "https://desk.solvimon.com/plat_twDC0G0uTyzZ8qDdkT1J/customers/{id}"
SOLVIMON_DESK_BASE = "https://desk.solvimon.com/"
PRICING_PLAN = "ADVANCE-IC++"
DELAY_BETWEEN = 1.0

# Lignes de pricing personnalisables (étape 2, bloc "Variable fees") — valeur
# cible demandée au lancement, une ligne non renseignée (vide) n'est pas touchée.
# Ajouter ici de nouvelles lignes à mesure qu'elles sont demandées.
PRICING_ROWS = {
    "ecommerce_acquisition_capture": {"row_label": "Ecommerce Acquisition - capture"},
    "proximity_acquisition_capture": {"row_label": "Proximity Acquisition - capture"},
}

# Groupes de frais fixes personnalisables (étape 2, bloc "Fixed fees") — un seul
# panel "Customize pricing" par groupe couvre toutes ses sous-rubriques (identifiées
# par le champ "Name" de chaque carte, pas par leur id dynamique). Une sous-rubrique
# non renseignée (vide) n'est pas touchée.
FIXED_FEE_GROUPS = {
    "ecommerce_processing": {
        "group_label": "Ecommerce Processing",
        "sub_rows": [
            "Ecommerce Processing - autorisation",
            "Ecommerce Processing - capture mark-up",
            "Ecommerce Processing - payment failed",
            "Ecommerce Processing - payment successful",
        ],
    },
    "proximity_processing": {
        "group_label": "Proximity Processing",
        "sub_rows": [
            "Proximity Processing - autorisation",
            "Proximity Processing - capture mark-up",
            "Proximity Processing - payment failed",
            "Proximity Processing - payment successful",
        ],
    },
}

# Lignes de frais fixes isolées (pas de groupe parent, ex: bloc "Refund & credit" —
# une seule sous-rubrique "Refund & Credit" directement sous Fixed fees) — valeur
# cible en €, demandée au lancement, vide = ne pas toucher.
FIXED_FEE_ROWS = {
    "refund_credit": {"row_label": "Refund & Credit"},
}

# Lignes de pricing "de base" (la ligne "Pricing" de chaque bloc Variable/Fixed
# fees, Not billed par défaut) — une par carte × type de bloc. Toujours un champ
# Percentage une fois basculées sur "Flat" (même pour Fixed fees). Ajouter ici une
# entrée à chaque nouvelle carte de pricing.
BASE_PRICING_ROWS = {
    "processing_variable": {"card_title": "Processing & Acquisition - Payment operations", "block_title": "Variable fees"},
    "processing_fixed":    {"card_title": "Processing & Acquisition - Payment operations", "block_title": "Fixed fees"},
    "refund_variable":     {"card_title": "Refund & credit - Payment operations",           "block_title": "Variable fees"},
    "refund_fixed":        {"card_title": "Refund & credit - Payment operations",           "block_title": "Fixed fees"},
}

# Associe chaque identifiant de champ (ceux utilisés côté dashboard, table
# "fee_table") à sa destination : une ligne de PRICING_ROWS, une sous-rubrique
# d'un groupe de FIXED_FEE_GROUPS, une ligne de FIXED_FEE_ROWS, ou une ligne de
# BASE_PRICING_ROWS. Ajouter ici une entrée à chaque nouvelle ligne personnalisable.
FEE_FIELD_MAP = {
    "ecommerce_acquisition_capture":   ("pricing_row", "ecommerce_acquisition_capture"),
    "proximity_acquisition_capture":   ("pricing_row", "proximity_acquisition_capture"),
    "ff_ecommerce_autorisation":       ("fixed_group", "ecommerce_processing", "Ecommerce Processing - autorisation"),
    "ff_ecommerce_capture_markup":     ("fixed_group", "ecommerce_processing", "Ecommerce Processing - capture mark-up"),
    "ff_ecommerce_payment_failed":     ("fixed_group", "ecommerce_processing", "Ecommerce Processing - payment failed"),
    "ff_ecommerce_payment_successful": ("fixed_group", "ecommerce_processing", "Ecommerce Processing - payment successful"),
    "ff_proximity_autorisation":       ("fixed_group", "proximity_processing", "Proximity Processing - autorisation"),
    "ff_proximity_capture_markup":     ("fixed_group", "proximity_processing", "Proximity Processing - capture mark-up"),
    "ff_proximity_payment_failed":     ("fixed_group", "proximity_processing", "Proximity Processing - payment failed"),
    "ff_proximity_payment_successful": ("fixed_group", "proximity_processing", "Proximity Processing - payment successful"),
    "ff_refund_credit":                ("fixed_row", "refund_credit"),
    "bp_processing_variable":          ("base_pricing", "processing_variable"),
    "bp_processing_fixed":             ("base_pricing", "processing_fixed"),
    "bp_refund_variable":              ("base_pricing", "refund_variable"),
    "bp_refund_fixed":                 ("base_pricing", "refund_fixed"),
}
# ──────────────────────────────────────────────────────────────────────────────


def get_create_customers_files() -> list:
    return sorted(glob("results/results_create_customers_*.csv"), reverse=True)


def ask_source() -> tuple:
    """Dashboard/pipe : ligne 1 = source_mode, ligne 2 = source_file.
    Terminal : prompts interactifs."""
    if sys.stdin.isatty():
        print("─────────────────────────────────────────────")
        print("  Source des customers :")
        print("    [0] Résultats récents — Créer les Customers")
        print("    [1] customers.csv (manuel)")
        choice = input("  Choix [0] : ").strip()
        if choice == "1":
            source_mode, source_file = "csv_file", ""
        else:
            files = get_create_customers_files()
            if files:
                print("\n  Fichiers disponibles :")
                for i, f in enumerate(files):
                    marker = " ← dernier" if i == 0 else ""
                    print(f"    [{i}] {f}{marker}")
                num = input("\n  Numéro du fichier [Entrée = dernier] : ").strip()
                source_file = files[int(num)] if num.isdigit() and int(num) < len(files) else files[0]
            else:
                print("  ⚠ Aucun fichier trouvé — retour sur customers.csv.")
                source_file = ""
            source_mode = "create_customers_output"
        print("─────────────────────────────────────────────\n")
        return source_mode, source_file

    try:
        source_mode = input().strip() or "create_customers_output"
        source_file = input().strip()
    except EOFError:
        source_mode, source_file = "create_customers_output", ""

    if source_mode == "create_customers_output" and not source_file:
        files = get_create_customers_files()
        source_file = files[0] if files else ""
    # Le <select> du dashboard renvoie un nom de fichier nu (sans "results/").
    if source_mode == "create_customers_output" and source_file and "/" not in source_file:
        source_file = f"results/{source_file}"

    return source_mode, source_file


def ask_fee_overrides() -> tuple:
    """Dashboard/pipe : une seule ligne JSON {field_id: "valeur"} (table compacte
    "fee_table" du dashboard). Terminal : prompts interactifs, un par ligne de
    PRICING_ROWS / FIXED_FEE_GROUPS / FIXED_FEE_ROWS / BASE_PRICING_ROWS. Vide =
    ne pas toucher. Retourne (pricing_overrides, fixed_fee_overrides,
    fixed_fee_row_overrides, base_pricing_overrides), dans le format attendu par
    init_subscription."""
    raw: dict = {}

    if sys.stdin.isatty():
        print("─────────────────────────────────────────────")
        print("  Pricing à personnaliser (laisser vide pour ne pas toucher) :")
        print("  Variable fees :")
        for key, cfg in PRICING_ROWS.items():
            val = input(f"    {cfg['row_label']} (%) : ").strip()
            if val:
                raw[key] = val
        for group_key, group_cfg in FIXED_FEE_GROUPS.items():
            print(f"  {group_cfg['group_label']} :")
            for field_id, dest in FEE_FIELD_MAP.items():
                if dest[0] == "fixed_group" and dest[1] == group_key:
                    val = input(f"    {dest[2]} (€) : ").strip()
                    if val:
                        raw[field_id] = val
        for key, cfg in FIXED_FEE_ROWS.items():
            val = input(f"  {cfg['row_label']} (€) : ").strip()
            if val:
                raw[f"ff_{key}"] = val
        for field_id, cfg in BASE_PRICING_ROWS.items():
            val = input(f"  {cfg['card_title']} / {cfg['block_title']} / Pricing (%) : ").strip()
            if val:
                raw[f"bp_{field_id}"] = val
        print("─────────────────────────────────────────────\n")
    else:
        try:
            line = input().strip()
        except EOFError:
            line = ""
        try:
            raw = {k: v for k, v in json.loads(line or "{}").items() if str(v).strip()}
        except Exception:
            raw = {}

    pricing_overrides: dict = {}
    fixed_fee_overrides: dict = {}
    fixed_fee_row_overrides: dict = {}
    base_pricing_overrides: dict = {}

    for field_id, value in raw.items():
        dest = FEE_FIELD_MAP.get(field_id)
        if not dest:
            print(f"  ⚠ Champ de pricing inconnu : « {field_id} » — ignoré.")
            continue
        value = str(value).strip()
        try:
            float(value.replace(",", "."))
        except ValueError:
            print(f"  ⚠ Valeur de pricing invalide pour « {field_id} » : « {value} » — ignorée.")
            continue

        if dest[0] == "pricing_row":
            pricing_overrides[dest[1]] = value
        elif dest[0] == "fixed_group":
            fixed_fee_overrides.setdefault(dest[1], {})[dest[2]] = value
        elif dest[0] == "fixed_row":
            fixed_fee_row_overrides[dest[1]] = value
        elif dest[0] == "base_pricing":
            base_pricing_overrides[dest[1]] = value

    return pricing_overrides, fixed_fee_overrides, fixed_fee_row_overrides, base_pricing_overrides


def load_customer_rows(source_mode: str, source_file: str) -> list:
    if source_mode == "create_customers_output":
        if not source_file or not os.path.exists(source_file):
            print(f"⚠ Fichier introuvable : {source_file}")
            return []
        rows = []
        total = 0
        skipped_status: dict = {}
        with open(source_file, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                total += 1
                if row.get("status") in ("OK", "OK_DRAFT") and row.get("customer_id"):
                    rows.append({"id": row.get("company_id", ""), "customer_id": row["customer_id"]})
                else:
                    key = row.get("status", "") or "(status vide)"
                    if not row.get("customer_id"):
                        key += " — customer_id vide"
                    skipped_status[key] = skipped_status.get(key, 0) + 1
        if not rows and total:
            detail = ", ".join(f"{count}× {status}" for status, count in skipped_status.items())
            print(f"⚠ {total} ligne(s) dans {source_file}, aucune exploitable (status OK/OK_DRAFT + customer_id non vide requis) — {detail}")
        return rows

    if not os.path.exists(DATA_SOURCE):
        print(f"⚠ Fichier introuvable : {DATA_SOURCE}")
        return []
    df = pd.read_csv(DATA_SOURCE, dtype=str)
    df.columns = df.columns.str.strip().str.lower()
    if "customer_id" not in df.columns:
        print("⚠ Colonne 'customer_id' requise dans customers.csv — arrêt.")
        return []
    df = df.dropna(subset=["customer_id"])
    if "id" not in df.columns:
        df["id"] = ""
    return df.to_dict("records")


def load_session(path) -> dict:
    with open(path, encoding="utf-8") as f:
        session = json.load(f)
    for origin in session.get("origins", []):
        for item in origin.get("localStorage", []):
            if not isinstance(item.get("value"), str):
                item["value"] = json.dumps(item["value"])
    return session


SEL_SSO_BUTTON = 'a[href="/sso"]'


async def ensure_session() -> None:
    """Vérifie que la session Solvimon (SSO Okta, SESSION_FILE) est toujours
    active en visitant SOLVIMON_DESK_BASE. Si elle a expiré (ou n'existe pas
    encore), ouvre un navigateur visible dédié et attend une connexion manuelle
    (mot de passe Okta + MFA) avant de continuer — confirmation explicite
    (terminal : touche Entrée ; dashboard : bouton Oui/Non via le marqueur
    ###CONFIRM_REQUIRED###), puis sauvegarde/actualise SESSION_FILE. Ce
    navigateur de vérification est fermé avant que le reste du script ne lance
    le sien (toujours visible, cf. headless=False plus bas)."""
    saved_state = load_session(SESSION_FILE) if os.path.exists(SESSION_FILE) else None

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(storage_state=saved_state) if saved_state else await browser.new_context()
        page    = await context.new_page()

        valid = False
        if saved_state:
            print(f"Session Solvimon existante trouvée ({SESSION_FILE}) — vérification...")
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

        await context.storage_state(path=SESSION_FILE)
        print(f"✓ Session Solvimon sauvegardée/actualisée → {SESSION_FILE}\n")
        await browser.close()


async def _screenshot(page, identifier: str, tag: str) -> None:
    os.makedirs("screenshots", exist_ok=True)
    try:
        path_png = f"screenshots/{tag}_{identifier}.png"
        await page.screenshot(path=path_png, full_page=True, timeout=15000)
        print(f"  📸 Screenshot → {path_png}")
    except Exception as e:
        print(f"  ⚠ Capture debug échouée : {e}")


async def fill_start_date(page) -> str:
    target = (datetime.now() + timedelta(days=1)).strftime("%d/%m/%Y")
    inp = page.locator('input[placeholder="DD/MM/YYYY"]').first
    await inp.click(timeout=5000)
    await inp.fill(target, timeout=5000)
    await page.keyboard.press("Tab")
    await asyncio.sleep(0.3)
    actual = (await inp.input_value()).strip()
    if actual != target:
        print(f"  ⚠ Start Date : attendu « {target} », valeur actuelle « {actual} » — "
              "le datepicker ne l'a peut-être pas acceptée telle quelle, vérifie le screenshot.")
    else:
        print(f"  ✓ Start Date renseignée : {target}")
    return actual


async def fill_pricing(page, plan_name: str) -> bool:
    inp = page.locator('input[aria-autocomplete="list"][placeholder="Search"]').first
    try:
        await inp.click(timeout=5000)
        await inp.fill(plan_name, timeout=5000)
        await asyncio.sleep(1)
        option = page.locator('[role="option"]', has_text=plan_name).first
        await option.wait_for(state="visible", timeout=6000)
        await option.click()
        await asyncio.sleep(0.3)
        print(f"  ✓ Pricing sélectionné : {plan_name}")
        return True
    except PlaywrightTimeout:
        print(f"  ⚠ Pricing « {plan_name} » introuvable dans la liste proposée.")
        return False


def _is_zero(value) -> bool:
    try:
        return abs(float(str(value).replace(",", "."))) < 1e-9
    except (TypeError, ValueError):
        return False


async def set_pricing_type(page, scope, target: str) -> bool:
    """Bascule le combobox 'Pricing type' (scope = card ou form contenant le
    champ) sur `target` ('Flat' ou 'Not billed') si ce n'est pas déjà le cas.
    Ne fait rien (et retourne True) si déjà sur la bonne valeur."""
    try:
        label  = scope.locator("label").filter(has_text="Pricing type").first
        for_id = await label.get_attribute("for", timeout=3000)
        if not for_id:
            return False
        inp     = page.locator(f"#{for_id}")
        current = (await inp.input_value()).strip()
        if current.lower() == target.lower():
            return True

        await inp.click(timeout=5000)
        await inp.fill(target, timeout=5000)
        await asyncio.sleep(0.8)
        option = page.locator('[role="option"]', has_text=target).first
        await option.wait_for(state="visible", timeout=5000)
        await option.click()
        await asyncio.sleep(0.3)
        return True
    except PlaywrightTimeout:
        return False


async def customize_pricing_row(page, row_label: str, field_label: str, value: str) -> bool:
    """Ouvre le panel 'Customize pricing' de la ligne `row_label` (ligne isolée,
    pas de groupe parent) et renseigne le champ `field_label` ('Percentage' pour
    les Variable fees, 'Price' pour un Fixed fee isolé comme 'Refund & Credit')
    avec `value`, puis sauvegarde. Pour un Fixed fee à 0, bascule le 'Pricing
    type' sur 'Not billed' au lieu de saisir 0 dans Price."""
    try:
        row = page.locator('.conditions-with-context-menu').filter(has_text=row_label).first
        await row.locator('[data-testid="context-menu"]').first.click(timeout=8000)
        await page.locator('button:has-text("Customize pricing")').first.click(timeout=5000)

        form = page.locator('form#update-pricing-form')
        await form.wait_for(state="visible", timeout=10000)

        zero_price = field_label == "Price" and _is_zero(value)

        if zero_price:
            if not await set_pricing_type(page, form, "Not billed"):
                print(f"    ✗ {row_label} : impossible de basculer le Pricing type sur « Not billed ».")
                return False
        else:
            if field_label == "Price":
                await set_pricing_type(page, form, "Flat")

            label  = form.locator("label").filter(has_text=field_label).first
            for_id = await label.get_attribute("for", timeout=5000)
            if not for_id:
                raise PlaywrightTimeout(f"pas d'attribut for sur le label « {field_label} »")
            inp = page.locator(f"#{for_id}")
            await inp.click(click_count=3, timeout=5000)
            await inp.press("Control+a")
            await inp.fill(str(value), timeout=5000)
            await page.keyboard.press("Tab")
            await asyncio.sleep(0.3)

        await page.locator('button[form="update-pricing-form"]:has-text("Save changes")').first.click(timeout=8000)
        await asyncio.sleep(1)
        try:
            await form.wait_for(state="hidden", timeout=8000)
        except PlaywrightTimeout:
            print(f"    ⚠ Panel « Customize price rule » ({row_label}) toujours visible après Save — à vérifier.")

        if zero_price:
            print(f"    ✓ {row_label} → Not billed")
        else:
            unit = "%" if field_label == "Percentage" else "€"
            print(f"    ✓ {row_label} → {value}{unit}")
        return True

    except PlaywrightTimeout as e:
        print(f"    ✗ {row_label} : {str(e)[:120]}")
        return False


async def customize_fixed_fees_group(page, group_label: str, sub_overrides: dict) -> dict:
    """Ouvre le panel 'Customize pricing' du GROUPE `group_label` (bloc Opération
    → Fixed fees) — un seul panel couvre toutes ses sous-rubriques. Chaque carte
    du panel est identifiée par la valeur de son champ 'Name' (pas par son id
    dynamique), et seules celles présentes dans `sub_overrides` sont modifiées.
    Retourne {"ok": bool, "matched": [...], "missing": [...]}."""
    outcome = {"ok": False, "matched": [], "missing": []}

    try:
        label_el  = page.get_by_text(group_label, exact=True).first
        container = label_el.locator('xpath=ancestor::div[contains(@class, "conditions-with-context-menu")][1]')
        await container.locator('[data-testid="context-menu"]').first.click(timeout=8000)
        await page.locator('button:has-text("Customize pricing")').first.click(timeout=5000)

        panel = page.locator('.panel-scroller')
        await panel.wait_for(state="visible", timeout=10000)

        cards = panel.locator('[data-testid="card"]')
        count = await cards.count()
        matched = set()

        for i in range(count):
            card = cards.nth(i)
            price_input = card.locator('input[name="flat-pricing"]')
            if await price_input.count() == 0:
                continue  # carte sans prix (ex: le groupe parent lui-même)

            name_label = card.locator("label").filter(has_text="Name").first
            try:
                for_id = await name_label.get_attribute("for", timeout=3000)
                if not for_id:
                    continue
                sub_label = (await page.locator(f"#{for_id}").input_value()).strip()
            except PlaywrightTimeout:
                continue

            if sub_label not in sub_overrides:
                continue

            target_value = sub_overrides[sub_label]

            if _is_zero(target_value):
                if not await set_pricing_type(page, card, "Not billed"):
                    print(f"    ✗ {sub_label} : impossible de basculer le Pricing type sur « Not billed ».")
                    continue
                matched.add(sub_label)
                print(f"    ✓ {sub_label} → Not billed")
                continue

            await set_pricing_type(page, card, "Flat")
            await price_input.first.click(click_count=3, timeout=5000)
            await price_input.first.press("Control+a")
            await price_input.first.fill(str(target_value), timeout=5000)
            await page.keyboard.press("Tab")
            await asyncio.sleep(0.3)
            matched.add(sub_label)
            print(f"    ✓ {sub_label} → €{target_value}")

        missing = set(sub_overrides) - matched
        for m in sorted(missing):
            print(f"    ⚠ Sous-rubrique introuvable dans le panel « {group_label} » : {m}")

        await page.locator('button[form="update-pricing-form"]:has-text("Save changes")').first.click(timeout=8000)
        await asyncio.sleep(1)
        try:
            await panel.wait_for(state="hidden", timeout=8000)
        except PlaywrightTimeout:
            print(f"    ⚠ Panel « Customize price rule » ({group_label}) toujours visible après Save — à vérifier.")

        outcome["matched"] = sorted(matched)
        outcome["missing"] = sorted(missing)
        outcome["ok"]      = bool(matched) and not missing
        return outcome

    except PlaywrightTimeout as e:
        print(f"    ✗ {group_label} : {str(e)[:120]}")
        outcome["missing"] = sorted(sub_overrides.keys())
        return outcome


async def customize_base_pricing_row(page, card_title: str, block_title: str, value: str) -> bool:
    """Ouvre le panel de la ligne de base 'Pricing' (Not billed par défaut) du
    bloc `block_title` ('Variable fees' ou 'Fixed fees') de la carte `card_title`
    (ex: 'Processing & Acquisition - Payment operations'). Toujours un champ
    Percentage une fois basculé sur 'Flat' — bascule sur 'Not billed' si value == 0."""
    label = f"{card_title} / {block_title} / Pricing"
    try:
        card_el  = page.get_by_text(card_title, exact=True).first
        card     = card_el.locator('xpath=ancestor::div[@data-testid="card"][1]')
        block_el = card.get_by_text(block_title, exact=True).first
        block    = block_el.locator('xpath=ancestor::div[contains(@class, "pricing-item-block")][1]')
        row_el   = block.get_by_text("Pricing", exact=True).first
        container = row_el.locator('xpath=ancestor::div[contains(@class, "conditions-with-context-menu")][1]')

        await container.locator('[data-testid="context-menu"]').first.click(timeout=8000)
        await page.locator('button:has-text("Customize pricing")').first.click(timeout=5000)

        form = page.locator('form#update-pricing-form')
        await form.wait_for(state="visible", timeout=10000)

        if _is_zero(value):
            if not await set_pricing_type(page, form, "Not billed"):
                print(f"    ✗ {label} : impossible de basculer le Pricing type sur « Not billed ».")
                return False
        else:
            await set_pricing_type(page, form, "Flat")
            pct_label = form.locator("label").filter(has_text="Percentage").first
            for_id    = await pct_label.get_attribute("for", timeout=5000)
            if not for_id:
                raise PlaywrightTimeout("pas d'attribut for sur le label « Percentage »")
            inp = page.locator(f"#{for_id}")
            await inp.click(click_count=3, timeout=5000)
            await inp.press("Control+a")
            await inp.fill(str(value), timeout=5000)
            await page.keyboard.press("Tab")
            await asyncio.sleep(0.3)

        await page.locator('button[form="update-pricing-form"]:has-text("Save changes")').first.click(timeout=8000)
        await asyncio.sleep(1)
        try:
            await form.wait_for(state="hidden", timeout=8000)
        except PlaywrightTimeout:
            print(f"    ⚠ Panel « Customize price rule » ({label}) toujours visible après Save — à vérifier.")

        shown = "Not billed" if _is_zero(value) else f"{value}%"
        print(f"    ✓ {label} → {shown}")
        return True

    except PlaywrightTimeout as e:
        print(f"    ✗ {label} : {str(e)[:120]}")
        return False


async def init_subscription(page, customer_id: str, pricing_overrides: dict, fixed_fee_overrides: dict, fixed_fee_row_overrides: dict, base_pricing_overrides: dict) -> dict:
    result = {"customer_id": customer_id, "status": "", "message": "", "next_url": ""}

    try:
        await page.goto(CUSTOMER_URL.format(id=customer_id), wait_until="domcontentloaded", timeout=20000)
        low = page.url.lower()
        if "okta" in low or "/sso" in low or "/login" in low:
            result["status"]  = "ERREUR_SESSION"
            result["message"] = "Session Solvimon expirée — relance 'Sauvegarder la session' (bot Solvimon Portail)."
            return result

        try:
            await page.locator('button:has-text("Add new subscription")').first.click(timeout=10000)
        except PlaywrightTimeout:
            result["status"]  = "ERREUR"
            result["message"] = "Bouton 'Add new subscription' introuvable — customer_id invalide ou page différente."
            await _screenshot(page, customer_id, "no_add_button")
            return result

        await asyncio.sleep(0.5)
        actual_date = await fill_start_date(page)
        pricing_ok  = await fill_pricing(page, PRICING_PLAN)
        if not pricing_ok:
            result["status"]  = "ERREUR"
            result["message"] = f"Pricing '{PRICING_PLAN}' introuvable."
            await _screenshot(page, customer_id, "pricing_not_found")
            return result

        await asyncio.sleep(0.3)
        before_url = page.url
        await page.locator('button[form="SUBSCRIPTION_INIT_FORM"]').first.click(timeout=8000)

        try:
            await page.wait_for_function("(prev) => location.href !== prev", arg=before_url, timeout=15000)
        except PlaywrightTimeout:
            pass
        await asyncio.sleep(1)

        result["next_url"] = page.url
        if page.url == before_url:
            result["status"]  = "ERREUR"
            result["message"] = "Pas de changement de page après 'Create schedules' — vérifie le screenshot."
            await _screenshot(page, customer_id, "create_schedules_stuck")
            return result

        await _screenshot(page, customer_id, "step1_done")
        print(f"  ✓ [{customer_id}] Étape 1 terminée → {result['next_url']}")

        if not pricing_overrides and not fixed_fee_overrides and not fixed_fee_row_overrides and not base_pricing_overrides:
            result["status"]  = "ETAPE_1_OK"
            result["message"] = f"Start Date={actual_date} — aucun pricing à personnaliser demandé"
            return result

        summary_parts = []
        any_failed = False

        if base_pricing_overrides:
            print(f"  → Personnalisation du pricing de base ({len(base_pricing_overrides)} ligne(s))")
            for key, value in base_pricing_overrides.items():
                cfg = BASE_PRICING_ROWS[key]
                label = f"{cfg['card_title'].split(' - ')[0]} / {cfg['block_title']} / Pricing"
                ok = await customize_base_pricing_row(page, cfg["card_title"], cfg["block_title"], value)
                shown = "Not billed" if _is_zero(value) else f"{value}%"
                summary_parts.append(f"{label}={shown}" if ok else f"{label}=ÉCHEC")
                any_failed = any_failed or not ok
                await asyncio.sleep(0.5)

        if pricing_overrides:
            print(f"  → Personnalisation du pricing variable ({len(pricing_overrides)} ligne(s))")
            for key, value in pricing_overrides.items():
                row_label = PRICING_ROWS[key]["row_label"]
                ok = await customize_pricing_row(page, row_label, "Percentage", value)
                summary_parts.append(f"{row_label}={value}%" if ok else f"{row_label}=ÉCHEC")
                any_failed = any_failed or not ok
                await asyncio.sleep(0.5)

        if fixed_fee_row_overrides:
            print(f"  → Personnalisation des frais fixes isolés ({len(fixed_fee_row_overrides)} ligne(s))")
            for key, value in fixed_fee_row_overrides.items():
                row_label = FIXED_FEE_ROWS[key]["row_label"]
                ok = await customize_pricing_row(page, row_label, "Price", value)
                shown = "Not billed" if _is_zero(value) else f"€{value}"
                summary_parts.append(f"{row_label}={shown}" if ok else f"{row_label}=ÉCHEC")
                any_failed = any_failed or not ok
                await asyncio.sleep(0.5)

        if fixed_fee_overrides:
            print(f"  → Personnalisation des frais fixes ({len(fixed_fee_overrides)} groupe(s))")
            for group_key, sub_overrides in fixed_fee_overrides.items():
                group_label = FIXED_FEE_GROUPS[group_key]["group_label"]
                outcome = await customize_fixed_fees_group(page, group_label, sub_overrides)
                for sub_label in outcome["matched"]:
                    shown = "Not billed" if _is_zero(sub_overrides[sub_label]) else f"€{sub_overrides[sub_label]}"
                    summary_parts.append(f"{sub_label}={shown}")
                for sub_label in outcome["missing"]:
                    summary_parts.append(f"{sub_label}=ÉCHEC")
                any_failed = any_failed or not outcome["ok"]
                await asyncio.sleep(0.5)

        summary = "; ".join(summary_parts)
        if any_failed:
            await _screenshot(page, customer_id, "pricing_partial")
            result["status"]  = "PARTIEL"
        else:
            result["status"]  = "OK"
        result["message"] = f"Start Date={actual_date} — Pricing : {summary}"
        print(f"  {'⚠' if any_failed else '✓'} [{customer_id}] Pricing — {summary}")

    except PlaywrightTimeout as e:
        result["status"]  = "ERREUR_TIMEOUT"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{customer_id}] Timeout : {str(e)[:100]} — URL actuelle : {page.url}")
        await _screenshot(page, customer_id, "timeout")

    except Exception as e:
        result["status"]  = "ERREUR"
        result["message"] = str(e)[:150]
        print(f"  ✗ [{customer_id}] {str(e)[:100]} — URL actuelle : {page.url}")
        await _screenshot(page, customer_id, "erreur")

    return result


async def main():
    os.makedirs("results", exist_ok=True)

    source_mode, source_file = ask_source()
    print(f"  Source : {source_mode}" + (f" ({source_file})" if source_file else "") + "\n")

    pricing_overrides, fixed_fee_overrides, fixed_fee_row_overrides, base_pricing_overrides = ask_fee_overrides()
    if pricing_overrides or fixed_fee_overrides or fixed_fee_row_overrides or base_pricing_overrides:
        parts = [f"{BASE_PRICING_ROWS[k]['card_title'].split(' - ')[0]}/{BASE_PRICING_ROWS[k]['block_title']}/Pricing={v}%" for k, v in base_pricing_overrides.items()]
        parts += [f"{PRICING_ROWS[k]['row_label']}={v}%" for k, v in pricing_overrides.items()]
        parts += [f"{sub}={v}€" for subs in fixed_fee_overrides.values() for sub, v in subs.items()]
        parts += [f"{FIXED_FEE_ROWS[k]['row_label']}={v}€" for k, v in fixed_fee_row_overrides.items()]
        print("  Pricing à personnaliser : " + ", ".join(parts) + "\n")
    else:
        print("ℹ Aucun pricing à personnaliser — étape 1 uniquement (jusqu'au clic sur 'Create schedules').\n")

    if not os.path.exists(SESSION_FILE):
        print(f"✗ Session Solvimon introuvable ({SESSION_FILE}) — lance d'abord 'Session' (bot Solvimon Portail).")
        sys.exit(1)

    rows = load_customer_rows(source_mode, source_file)
    if not rows:
        print("⚠ Aucune ligne valide à traiter — arrêt.")
        return

    print(f"{len(rows)} customer(s) à traiter.\n")

    results = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(storage_state=load_session(SESSION_FILE))
        page    = await context.new_page()

        for row in rows:
            customer_id = str(row.get("customer_id", "")).strip()
            if not customer_id:
                continue
            print(f"\n→ Customer {customer_id}")
            result = await init_subscription(page, customer_id, pricing_overrides, fixed_fee_overrides, fixed_fee_row_overrides, base_pricing_overrides)
            result["id"] = row.get("id", "")
            results.append(result)
            await asyncio.sleep(DELAY_BETWEEN)

        await context.close()
        await browser.close()

    fieldnames = ["id", "customer_id", "status", "message", "next_url"]
    with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    ok  = sum(1 for r in results if r["status"] in ("OK", "ETAPE_1_OK"))
    err = len(results) - ok
    print(f"\n─────────────────────────────")
    print(f"✓ OK      : {ok}")
    print(f"✗ Erreurs : {err}")
    print(f"Log sauvegardé → {LOG_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
