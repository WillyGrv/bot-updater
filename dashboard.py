from flask import Flask, render_template, jsonify, request
import subprocess
import sys
import os
import re
import csv
import json
import time
import threading
import uuid
import requests as req_lib
import urllib3
from pathlib import Path
from glob import glob
from datetime import datetime, timedelta

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app      = Flask(__name__, template_folder="templates")
BASE_DIR = Path(__file__).parent
PYTHON   = sys.executable

BOTS = [
    {
        "id":          "admin_payplug",
        "name":        "Admin PayPlug",
        "subtitle":    "Automatisation navigateur",
        "description": "Mise à jour de champs web en boucle via Chromium.",
        "color":       "primary",
        "icon":        "bi-browser-chrome",
        "scripts": [
            {
                "file":        "login.py",
                "name":        "Sauvegarder la session",
                "description": "Sauvegarde les cookies de session.",
                "warning":     "Connexion manuelle dans Chromium, sauf si des identifiants sont fournis ci-dessous.",
                "inputs":      [],
                "outputs":     ["session.json"],
                "params": [
                    {
                        "id":    "credentials",
                        "type":  "credentials",
                        "label": "Identifiants de connexion (optionnel)",
                    },
                ],
            },
            {
                "file":        "company_status_updater.py",
                "name":        "CompanyStatusBot",
                "section":     "secondaire",
                "subtitle":    "Mettre à jour le Company status d'un ou plusieurs comptes",
                "description": "Pour chaque ID du CSV, ouvre la fiche (Prod ou Sandbox), clique sur 'Éditer', sélectionne le Company status choisi et enregistre. En Sandbox, la session Okta est sauvegardée (sandbox_session.json) et réutilisée tant qu'elle reste active — sinon un navigateur s'ouvre et attend une confirmation explicite (bouton Oui/Non) une fois la connexion faite. session.json (Prod) n'est pas utilisé en Sandbox.",
                "inputs":      ["data.csv (colonne : id)", "session.json (utilisé uniquement en Production)"],
                "outputs":     ["results/results_company_status_XXXXXX.csv"],
                "interactive": True,
                "params": [
                    {
                        "id":      "environment",
                        "type":    "radio",
                        "label":   "Environnement",
                        "default": "prod",
                        "options": [
                            {"value": "prod",    "label": "Production — admin.payplug.com (session habituelle)"},
                            {"value": "sandbox", "label": "Sandbox — admin-qa.payplug.com (connexion SSO Okta demandée)"},
                        ],
                    },
                    {
                        "id":      "status",
                        "type":    "radio",
                        "label":   "Company status cible",
                        "default": "2",
                        "options": [
                            {"value": "2", "label": "Enregistré"},
                            {"value": "5", "label": "Bloqué"},
                            {"value": "6", "label": "Désactivé"},
                        ],
                    },
                    {
                        "id":      "credentials",
                        "type":    "credentials",
                        "label":   "Identifiants Sandbox (optionnel — email + mot de passe, sans Okta)",
                        "show_if": {"param": "environment", "value": "sandbox"},
                    },
                ],
            },
            {
                "file":        "sandbox_login.py",
                "name":        "Sauvegarder la session Sandbox",
                "section":     "secondaire",
                "subtitle":    "Se connecter une fois en Sandbox (Okta) et exporter sandbox_session.json",
                "description": "Connexion unique à admin-qa.payplug.com (SSO Okta, y compris la MFA, ou identifiants email + mot de passe si fournis), sans traiter de CSV — sert à générer/exporter sandbox_session.json, notamment pour l'importer dans la version web (company_status_web).",
                "warning":     "Connexion manuelle dans Chromium (SSO Okta, y compris la MFA), sauf si des identifiants sont fournis ci-dessous.",
                "inputs":      [],
                "outputs":     ["sandbox_session.json"],
                "interactive": True,
                "params": [
                    {
                        "id":    "credentials",
                        "type":  "credentials",
                        "label": "Identifiants Sandbox (optionnel — email + mot de passe, sans Okta)",
                    },
                ],
            },
            {
                "file":        "scrapbot.py",
                "name":        "ScrapBot",
                "section":     "principale",
                "subtitle":    "Scrapping information comptes Admin",
                "description": "Lit data.csv et extrait les données choisies (une ou plusieurs) sur chaque URL, dans un seul fichier de résultats.",
                "inputs":      ["data.csv (colonnes : id, url)", "session.json"],
                "outputs":     ["<prefix>_XXXXXX.csv (1 donnée) ou results_scrapbot_multi_XXXXXX.csv (plusieurs)"],
                "params": [
                    {
                        "id":      "target",
                        "type":    "checkbox_group",
                        "label":   "Données à scraper (une ou plusieurs)",
                        "options": [
                            {"value": "company_ref",      "label": "Company Ref",                  "group": "Identité"},
                            {"value": "raison_sociale",   "label": "Raison Sociale",                "group": "Identité"},
                            {"value": "nom_commercial",   "label": "Nom Commercial",                "group": "Identité"},
                            {"value": "siret",            "label": "SIRET",                         "group": "Identité"},
                            {"value": "vat_number",       "label": "N° TVA intracommunautaire",     "group": "Identité"},
                            {"value": "adresse",          "label": "Adresse (siège social)",        "group": "Coordonnées"},
                            {"value": "code_postal",      "label": "Code Postal",                   "group": "Coordonnées"},
                            {"value": "ville",            "label": "Ville",                         "group": "Coordonnées"},
                            {"value": "pays",             "label": "Pays",                          "group": "Coordonnées"},
                            {"value": "user_owner_email", "label": "User Owner Email",              "group": "Coordonnées"},
                            {"value": "contact_email",    "label": "Contact Email",                 "group": "Coordonnées"},
                            {"value": "kyc_status",       "label": "KYC Status",                    "group": "Statuts & codes"},
                            {"value": "naf_code",         "label": "Code NAF",                       "group": "Statuts & codes"},
                            {"value": "mcc_code",         "label": "Code MCC",                       "group": "Statuts & codes"},
                            {"value": "montant",          "label": "Montant",                       "group": "Financier"},
                            {"value": "organisation_id",  "label": "Organisation ID (realm_id)",    "group": "Informations techniques"},
                            {"value": "rib_titulaire",    "label": "Titulaire du compte (RIB)",     "group": "Coordonnées bancaires"},
                            {"value": "rib_iban",         "label": "IBAN (RIB)",                     "group": "Coordonnées bancaires"},
                            {"value": "rib_bic",          "label": "BIC (RIB)",                      "group": "Coordonnées bancaires"},
                        ],
                    },
                ],
            },
            {
                "file":        "feature_flag_updater.py",
                "name":        "FeatureFlagBot",
                "section":     "principale",
                "subtitle":    "Ajouter un feature flag aux comptes Admin",
                "description": "Crée le feature flag sur chaque compte — depuis un fichier company_refs ou l'Input - Company_ref.",
                "inputs":      ["company_refs_XXXXXX.csv ou channel_accounts.csv", "session.json"],
                "outputs":     ["results_feature_flags_XXXXXX.csv"],
                "params": [
                    {
                        "id":          "flag_name",
                        "type":        "text",
                        "label":       "Nom du feature flag",
                        "placeholder": "ex: new-checkout-v2",
                    },
                    {
                        "id":      "input_source",
                        "type":    "radio",
                        "label":   "Source des company_refs",
                        "default": "csv_file",
                        "options": [
                            {"value": "csv_file", "label": "Fichier company_refs (résultats ScrapBot)"},
                            {"value": "input",    "label": "Input - Company_ref (channel_accounts.csv)"},
                        ],
                    },
                    {
                        "id":      "company_refs_file",
                        "type":    "dynamic_select",
                        "label":   "Fichier company_refs à utiliser",
                        "api":     "/api/company_refs_files/admin_payplug",
                        "show_if": {"param": "input_source", "value": "csv_file"},
                    },
                ],
            },
            {
                "file":        "admin_field_updater.py",
                "name":        "UpdaterBot",
                "section":     "principale",
                "subtitle":    "Mettre à jour des informations sur les fiches admin",
                "description": "Construit sa propre table (ID + champs à mettre à jour) via l'import CSV manuel de la pop-up de lancement — ne lit plus data.csv. Les champs ci-dessous sont 'fixes' (même valeur pour toutes les lignes) ; les champs scrapables (Raison Sociale, SIRET, Adresse, etc.) sont 'dynamiques' : 1 valeur par ID, via le tableau importé juste en dessous.",
                "inputs":      ["Table CSV importée manuellement (colonne 'id' + 1 colonne par champ dynamique coché)", "session.json"],
                "outputs":     ["results_XXXXXX.csv"],
                "params": [
                    {
                        "id":     "fields",
                        "type":   "field_selector",
                        "label":  "Champs fixes à modifier (même valeur pour toutes les lignes)",
                        "fields": [
                            {
                                "id":          "commentaire",
                                "label":       "Commentaire",
                                "field_type":  "comment",
                                "value_mode":  "fixed",
                                "placeholder": "ex: Compte validé le 21/05/2026",
                            },
                            {
                                "id":          "master_company_id",
                                "label":       "Compte Master",
                                "field_type":  "text",
                                "value_mode":  "fixed",
                                "placeholder": "ex: 12345",
                            },
                            {
                                "id":         "type",
                                "label":      "Type",
                                "field_type": "select",
                                "value_mode": "fixed",
                                "options": [
                                    {"value": "-50", "label": "Test (en prod)"},
                                    {"value": "0",   "label": "Default"},
                                    {"value": "50",  "label": "Marchand GM"},
                                ],
                            },
                            {
                                "id":         "account_manager",
                                "label":      "Account Manager",
                                "field_type": "select",
                                "value_mode": "fixed",
                                "options": [
                                    {"value": "",      "label": "Aucun"},
                                    {"value": "-1",    "label": "Pas d'account manager"},
                                    {"value": "110",   "label": "Audrey Alia"},
                                    {"value": "160",   "label": "Audrey Galy"},
                                    {"value": "18",    "label": "Antoine Grimaud"},
                                    {"value": "10388", "label": "Anaïs Nesse"},
                                    {"value": "10594", "label": "Antoine Rousseau"},
                                    {"value": "10323", "label": "Antoine Raynaud"},
                                    {"value": "20651", "label": "Arthur Robert_payplug"},
                                    {"value": "161",   "label": "Alessandro Ursini"},
                                    {"value": "10255", "label": "Chiara Chaignaud"},
                                    {"value": "20768", "label": "Camille Coin"},
                                    {"value": "10280", "label": "Christelle Mentor"},
                                    {"value": "20692", "label": "Clément Willk-Fabia"},
                                    {"value": "30",    "label": "Eric Cohen"},
                                    {"value": "10553", "label": "Erwan Dronne"},
                                    {"value": "35",    "label": "François Bureau"},
                                    {"value": "10589", "label": "Fannie Lauze"},
                                    {"value": "100",   "label": "Federica Narbone"},
                                    {"value": "10550", "label": "Gaetan Coatleven"},
                                    {"value": "20721", "label": "Gautier Toulemonde"},
                                    {"value": "10199", "label": "Irène de Giorgio"},
                                    {"value": "10324", "label": "Ilyes Djebnoune"},
                                    {"value": "10225", "label": "Juliette Manyères"},
                                    {"value": "10595", "label": "Jonathan Mayamona"},
                                    {"value": "10226", "label": "Kenza Guerinat"},
                                    {"value": "124",   "label": "Ludovica Durelli"},
                                    {"value": "10244", "label": "Marie Bruguera"},
                                    {"value": "127",   "label": "Martina Foggiano"},
                                    {"value": "20631", "label": "Matthew Houtart"},
                                    {"value": "20738", "label": "Mathilde Motard"},
                                    {"value": "10327", "label": "Michelangelo Palumbo"},
                                    {"value": "67",    "label": "Marie-Rebecca El Hachem"},
                                    {"value": "10486", "label": "Nathan Duc"},
                                    {"value": "20771", "label": "Nicolas Graff"},
                                    {"value": "10556", "label": "Oceane Schenker"},
                                    {"value": "10590", "label": "Pedro Rodrigues"},
                                    {"value": "10434", "label": "Romane Jarillon"},
                                    {"value": "20661", "label": "Romain Pastureau"},
                                    {"value": "10309", "label": "Ronan Ponce"},
                                    {"value": "20698", "label": "Sylvia Summaria"},
                                    {"value": "10592", "label": "Ulysse Hottier"},
                                    {"value": "125",   "label": "Xavier Lespine"},
                                ],
                            },
                        ],
                    },
                    {
                        "id":     "csv_table",
                        "type":   "csv_table_import",
                        "label":  "Champs dynamiques (1 valeur par ID) — import CSV manuel",
                        "fields": [
                            {"id": "raison_sociale", "label": "Raison Sociale",                "validate": {"type": "text"}},
                            {"id": "nom_commercial", "label": "Nom Commercial",                "validate": {"type": "text"}},
                            {"id": "siret",          "label": "SIRET",                         "validate": {"type": "regex", "pattern": "^\\d{14}$",                 "message": "14 chiffres"}},
                            {"id": "vat_number",     "label": "N° TVA intracommunautaire",     "validate": {"type": "regex", "pattern": "^[A-Za-z]{2}[A-Za-z0-9]{2,13}$", "message": "ex: FR12345678901"}},
                            {"id": "adresse",        "label": "Adresse (siège social)",        "validate": {"type": "text"}},
                            {"id": "code_postal",    "label": "Code Postal",                   "validate": {"type": "regex", "pattern": "^[0-9A-Za-z\\- ]{2,10}$",  "message": "2 à 10 caractères"}},
                            {"id": "ville",          "label": "Ville",                         "validate": {"type": "text"}},
                            {"id": "pays",           "label": "Pays",                          "validate": {"type": "text"}},
                            {"id": "contact_email",  "label": "Contact Email",                 "validate": {"type": "email"}},
                            {"id": "naf_code",       "label": "Code NAF",                      "validate": {"type": "regex", "pattern": "^[0-9]{4}[A-Za-z]$",       "message": "ex: 6201Z (4 chiffres + 1 lettre)"}},
                            {"id": "mcc_code",       "label": "Code MCC",                      "validate": {"type": "regex", "pattern": "^\\d{4}$",                 "message": "4 chiffres"}},
                        ],
                    },
                ],
            },
            {
                "file":        "feature_adder.py",
                "name":        "NewFeatureBot",
                "section":     "secondaire",
                "subtitle":    "Cocher des nouvelles fonctionnalités sur les fiches admin",
                "description": "Coche les fonctionnalités sélectionnées pour chaque company_ref du CSV, puis valide.",
                "inputs":      ["channel_accounts.csv (colonnes : id, company_ref)", "session.json"],
                "outputs":     ["results/results_features_XXXXXX.csv"],
                "params": [
                    {
                        "id":    "features",
                        "type":  "checkbox_group",
                        "label": "Fonctionnalités à activer",
                        "options": [
                            {"value": "usePayplugJs",                             "label": "Use payplug js"},
                            {"value": "canChangeOffer",                           "label": "Can change offer"},
                            {"value": "cannotChoosePremiumOffer",                 "label": "Cannot choose premium offer"},
                            {"value": "requireTermsValidationForPaymentRequests", "label": "Require terms validation for payment requests"},
                            {"value": "canUseIntegratedPayments",                 "label": "Can use integrated payments"},
                            {"value": "maintainerCannotBuyPos",                   "label": "Maintainer cannot buy pos"},
                            {"value": "rolloutPos",                               "label": "Can access instore payment features"},
                            {"value": "displayReportCreator",                     "label": "Display report creator"},
                            {"value": "displayDisputesReport",                    "label": "Display disputes report"},
                            {"value": "displayFraudulentTransactionsReport",      "label": "Display fraudulent transactions report"},
                            {"value": "cannotAddNewPaymentTerminal",              "label": "Cannot add new payment terminal"},
                            {"value": "displayThirdPartyAcquiring",               "label": "Display third party acquiring"},
                        ],
                    },
                ],
            },
            {
                "file":        "advance_config_bot.py",
                "name":        "AdvanceConfigBot",
                "section":     "advance",
                "subtitle":    "Module + feature flag + offre Platinium à zéro",
                "description": "Pour chaque ID, exécute les actions choisies : active 'Display report creator', crée le feature flag, et/ou crée une offre Platinium avec tous les frais à zéro.",
                "inputs":      ["data.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_advance_config_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "dry_run",
                        "type":    "radio",
                        "label":   "Mode DRY_RUN (simulation, sans clic de validation finale)",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — exécution réelle"},
                            {"value": "yes", "label": "Oui — DRY_RUN"},
                        ],
                    },
                    {
                        "id":    "actions",
                        "type":  "checkbox_group",
                        "label": "Actions à exécuter (une ou plusieurs)",
                        "options": [
                            {"value": "module",        "label": "Module à activer (Display report creator)"},
                            {"value": "feature_flags", "label": "Feature flag à ajouter"},
                            {"value": "offer",         "label": "Offre à zéro (Platinium)"},
                        ],
                    },
                ],
            },
            {
                "file":        "custom_pricing_bot.py",
                "name":        "CustomPricingBot",
                "section":     "advance",
                "subtitle":    "Offre Platinium avec des frais personnalisés champ par champ",
                "description": "Pour chaque ID, crée une offre Platinium (même écran que AdvanceConfigBot) en appliquant la grille tarifaire saisie ci-dessous — tout champ laissé vide reste à 0. Un template CSV est exportable/importable pour préremplir la grille.",
                "inputs":      ["data.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_custom_pricing_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "dry_run",
                        "type":    "radio",
                        "label":   "Mode DRY_RUN (simulation, sans clic de validation finale)",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — exécution réelle"},
                            {"value": "yes", "label": "Oui — DRY_RUN"},
                        ],
                    },
                    {
                        "id":     "pricing",
                        "type":   "pricing_grid",
                        "label":  "Grille tarifaire de l'offre (laisse à 0 tout champ non utilisé)",
                        "sections": [
                            {
                                "title": "Offre en ligne",
                                "rows": [
                                    {"label": "Frais cartes particuliers domestiques", "percent": "offer.fees.classic.domesticPercentConsumer",    "fixed": "offer.fees.classic.domesticFixedConsumer"},
                                    {"label": "Frais cartes particuliers EU",          "percent": "offer.fees.classic.eurozonePercentConsumer",    "fixed": "offer.fees.classic.eurozoneFixedConsumer"},
                                    {"label": "Frais cartes business — domestiques",   "percent": "offer.fees.classic.domesticPercentBusiness",    "fixed": "offer.fees.classic.domesticFixedBusiness"},
                                    {"label": "Frais cartes business — EU",            "percent": "offer.fees.classic.eurozonePercentBusiness",    "fixed": "offer.fees.classic.eurozoneFixedBusiness"},
                                    {"label": "Frais cartes monde (hors EU)",          "percent": "offer.fees.classic.offEurozonePercentConsumer", "fixed": "offer.fees.classic.offEurozoneFixedConsumer"},
                                    {"label": "Frais cartes American Express",         "percent": "offer.fees.americanExpress.percent",            "fixed": "offer.fees.americanExpress.fixed"},
                                    {"label": "Frais cartes Bancontact",               "percent": "offer.fees.bancontact.percent",                 "fixed": "offer.fees.bancontact.fixed"},
                                    {"label": "Frais cartes Bizum",                    "percent": "offer.fees.bizum.percent",                      "fixed": "offer.fees.bizum.fixed"},
                                    {"label": "Frais cartes Giropay",                  "percent": "offer.fees.giropay.percent",                    "fixed": "offer.fees.giropay.fixed"},
                                    {"label": "Frais cartes iDeal",                    "percent": "offer.fees.ideal.percent",                      "fixed": "offer.fees.ideal.fixed"},
                                    {"label": "Frais cartes MyBank",                   "percent": "offer.fees.mybank.percent",                     "fixed": "offer.fees.mybank.fixed"},
                                    {"label": "Frais cartes Satispay",                 "percent": "offer.fees.satispay.percent",                   "fixed": "offer.fees.satispay.fixed"},
                                    {"label": "Frais cartes Scalapay",                 "percent": "offer.fees.scalapay.percent",                   "fixed": "offer.fees.scalapay.fixed"},
                                    {"label": "Frais cartes Sofort",                   "percent": "offer.fees.sofort.percent",                     "fixed": "offer.fees.sofort.fixed"},
                                    {"label": "Frais cartes Wero",                     "percent": "offer.fees.wero.percent",                       "fixed": "offer.fees.wero.fixed"},
                                    {"label": "Paiement 3x/4x — avec frais",           "percent": "offer.fees.oney.withFeesPercent",               "fixed": "offer.fees.oney.withFeesFixed"},
                                    {"label": "Paiement 3x — sans frais",              "percent": "offer.fees.oney.x3WithoutFeesPercent",          "fixed": "offer.fees.oney.x3WithoutFeesFixed"},
                                    {"label": "Paiement 4x — sans frais",              "percent": "offer.fees.oney.x4WithoutFeesPercent",          "fixed": "offer.fees.oney.x4WithoutFeesFixed"},
                                ],
                                "dual_plain": {
                                    "fields": [
                                        {"id": "offer.contract.monthlySubscriptionAmount", "label": "Forfait mensuel",   "suffix": "€",     "placeholder": "0"},
                                        {"id": "offer.contract.subscriptionFreeTrialDays", "label": "Jours de gratuité", "suffix": "jours", "placeholder": "0"},
                                    ],
                                },
                            },
                            {
                                "title": "Offre en Magasin",
                                "rows": [
                                    {"label": "Frais cartes particuliers domestiques", "percent": "offer.fees.pos.domesticPercentConsumer",    "fixed": "offer.fees.pos.domesticFixedConsumer"},
                                    {"label": "Frais cartes particuliers EU",          "percent": "offer.fees.pos.eurozonePercentConsumer",    "fixed": "offer.fees.pos.eurozoneFixedConsumer"},
                                    {"label": "Frais cartes business — domestiques",   "percent": "offer.fees.pos.domesticPercentBusiness",    "fixed": "offer.fees.pos.domesticFixedBusiness"},
                                    {"label": "Frais cartes business — EU",            "percent": "offer.fees.pos.eurozonePercentBusiness",    "fixed": "offer.fees.pos.eurozoneFixedBusiness"},
                                    {"label": "Frais cartes monde (hors EU)",          "percent": "offer.fees.pos.offEurozonePercentConsumer", "fixed": "offer.fees.pos.offEurozoneFixedConsumer"},
                                ],
                                "single_plain": {
                                    "id": "offer.contract.monthlySubscriptionAmountPos", "label": "Forfait mensuel (POS)", "suffix": "€", "placeholder": "0",
                                },
                            },
                        ],
                    },
                ],
            },
            {
                "file":        "apple_pay_bot.py",
                "name":        "ApplePayBot",
                "section":     "secondaire",
                "subtitle":    "Déclarer un domaine Apple Pay sur chaque fiche",
                "description": "Pour chaque ID, ouvre l'onboarding Apple Pay, déclare le domaine saisi et vérifie qu'il est bien approuvé.",
                "inputs":      ["data.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_apple_pay_XXXXXX.csv"],
                "params": [
                    {
                        "id":          "domain",
                        "type":        "text",
                        "label":       "Domaine à déclarer",
                        "placeholder": "ex: secure.payplug.com",
                    },
                    {
                        "id":      "dry_run",
                        "type":    "radio",
                        "label":   "Mode DRY_RUN (simulation, sans clic Envoyer)",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — exécution réelle"},
                            {"value": "yes", "label": "Oui — DRY_RUN"},
                        ],
                    },
                ],
            },
            {
                "file":        "channel_creator.py",
                "name":        "MIDPFCreatorBot",
                "section":     "advance",
                "subtitle":    "Ajouter un channel MID Payfac Low Risk aux fiches admin",
                "description": "Crée un channel MID Payfac Ecom Low Risk pour chaque company_ref.",
                "inputs":      ["channel_accounts.csv (colonnes : id, company_ref)", "session.json"],
                "outputs":     ["results_channel_XXXXXX.csv"],
                "params":      [],
            },
            {
                "file":        "channel_scrapper_bot.py",
                "name":        "ChannelScrapperBot",
                "section":     "secondaire",
                "subtitle":    "Récupérer la date de création du channel DALENYS",
                "description": "Pour chaque company_ref, ouvre la section 'DALENYS' de la liste des channels et en extrait la date de création.",
                "inputs":      ["channel_accounts.csv (colonnes : id, company_ref)", "session.json"],
                "outputs":     ["results/results_channel_scrapper_XXXXXX.csv"],
                "params":      [],
            },
            {
                "file":        "realm_user_adder.py",
                "name":        "RealmUserAddBot",
                "section":     "secondaire",
                "subtitle":    "Invite chaque email du CSV comme utilisateur sur le royaume",
                "description": "Invite chaque email du CSV comme utilisateur sur le royaume (change-owner → inviter un nouvel utilisateur).",
                "inputs":      ["input/realm_users.csv (colonne : email)", "session.json"],
                "outputs":     ["results/results_realm_users_XXXXXX.csv"],
                "params": [
                    {
                        "id":          "realm_id",
                        "type":        "text",
                        "label":       "Realm ID",
                        "placeholder": "ex: realm_xxxxxxxxxxxx",
                    },
                ],
            },
            {
                "file":        "realm_owner_setter.py",
                "name":        "RealmOwnerUpdateBot",
                "section":     "secondaire",
                "subtitle":    "Pour chaque ligne du CSV, retrouve la company_ref dans le royaume, ouvre 'Changer propriétaire' et sélectionne l'email comme nouveau propriétaire",
                "description": "Pour chaque ligne du CSV, retrouve la company_ref dans le royaume, ouvre 'Changer propriétaire' et sélectionne l'email comme nouveau propriétaire.",
                "inputs":      ["input/realm_owners.csv (colonnes : company_ref, email)", "session.json"],
                "outputs":     ["results/results_realm_owners_XXXXXX.csv"],
                "params": [
                    {
                        "id":          "realm_id",
                        "type":        "text",
                        "label":       "Realm ID",
                        "placeholder": "ex: realm_xxxxxxxxxxxx",
                    },
                ],
            },
            {
                "file":        "bank_transfer_whitelister.py",
                "name":        "WhiteListTransferBot",
                "section":     "secondaire",
                "subtitle":    "Whitelister les virements d'une fiche marchand",
                "description": "Pour chaque ID du CSV, ouvre la fiche transfer, sélectionne 'whitelisted' et applique la date saisie.",
                "inputs":      ["input/bank_transfer_ids.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_whitelist_XXXXXX.csv"],
                "params": [
                    {
                        "id":          "date",
                        "type":        "text",
                        "label":       "Date Whitelist (AAAA-MM-JJ)",
                        "placeholder": "ex: 2026-12-31",
                    },
                ],
            },
            {
                "file":        "solvimon_virement_checker.py",
                "name":        "Solvimon Virement",
                "section":     "advance",
                "subtitle":    "Vérifier la facturation Solvimon + le statut Business Day, et activer ce dernier si besoin",
                "description": "Pour chaque ligne du CSV, deux actions indépendantes au choix : Check (présence du bloc Solvimon + statut des virements) et/ou Activation Business day (si le statut est 'Non activé', sélectionne le délai de règlement choisi puis active). Activation définitive — jamais déclenchée par défaut.",
                "inputs":      ["input/data.csv (colonne : id — url optionnelle, construite depuis l'id si absente)", "session.json"],
                "outputs":     ["results/solvimon_virement_XXXXXX.csv"],
                "params": [
                    {
                        "id":    "actions",
                        "type":  "checkbox_group",
                        "label": "Actions à exécuter (une ou plusieurs — défaut si rien coché : Check seul)",
                        "options": [
                            {"value": "check",    "label": "Check (Solvimon + statut virement)"},
                            {"value": "activate", "label": "Activation Business day (définitif)"},
                        ],
                    },
                    {
                        "id":      "settlement_delay",
                        "type":    "radio",
                        "label":   "Délai de règlement (appliqué uniquement si Activation sélectionnée)",
                        "default": "keep",
                        "options": [
                            {"value": "keep", "label": "Ne pas changer"},
                            {"value": "j1",   "label": "J+1"},
                            {"value": "j2",   "label": "J+2"},
                            {"value": "j3",   "label": "J+3"},
                            {"value": "j4",   "label": "J+4"},
                            {"value": "j5",   "label": "J+5"},
                            {"value": "j6",   "label": "J+6"},
                            {"value": "j7",   "label": "J+7"},
                        ],
                    },
                ],
            },
            {
                "file":        "payment_history_checker.py",
                "name":        "CheckPaymentIDBot",
                "section":     "secondaire",
                "subtitle":    "Scrapper l'information de l'ID de paiement (\"pay_...\") sur un ensemble d'ID de paiement cockpit",
                "description": "Pour chaque ID du CSV, recherche la transaction dans l'historique et lit le N° de transaction depuis la popup Détail.",
                "inputs":      ["input/bank_transfer_ids.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_payment_history_XXXXXX.csv"],
                "params":      [],
            },
            {
                "file":        "unpaid_invoices_checker.py",
                "name":        "CheckUnpaidInvoicesBot",
                "section":     "secondaire",
                "subtitle":    "Cumuler le montant des factures impayées sur la fiche comptabilité",
                "description": "Pour chaque company_ref du CSV, ouvre la page Comptabilité et fait le cumul des montants dont le statut est 'À payer' (toutes les pages prises en compte).",
                "inputs":      ["input/channel_accounts.csv (colonne : company_ref)", "session.json"],
                "outputs":     ["results/results_unpaid_invoices_XXXXXX.csv"],
                "params":      [],
            },
        ],
        "session_check":   {"url": "https://admin.payplug.com/admin/companies", "login_patterns": ["login"], "body_patterns": ['name="password"', 'name="email"']},
        "results_globs":   ["results/results_*.csv", "results/company_refs_*.csv", "results/raison_sociale_*.csv", "results/siret_*.csv", "results/nom_commercial_*.csv", "results/user_owner_email_*.csv", "results/contact_email_*.csv", "results/vat_number_*.csv", "results/adresse_*.csv", "results/code_postal_*.csv", "results/ville_*.csv", "results/pays_*.csv", "results/montant_*.csv", "results/naf_code_*.csv", "results/mcc_code_*.csv", "results/kyc_status_*.csv", "results/organisation_id_*.csv", "results/results_scrapbot_multi_*.csv", "results/results_channel_*.csv", "results/results_features_*.csv", "results/results_realm_users_*.csv", "results/results_realm_owners_*.csv", "results/solvimon_virement_*.csv", "results/results_payment_history_*.csv", "results/results_advance_config_*.csv", "results/results_custom_pricing_*.csv", "results/results_unpaid_invoices_*.csv", "results/rib_titulaire_*.csv", "results/rib_iban_*.csv", "results/rib_bic_*.csv"],
        "editable_csvs":   [
            {"file": "input/data.csv",                 "label": "Data.csv",                 "format": "id, url",            "color": "#3b82f6"},
            {"file": "input/channel_accounts.csv",     "label": "Channel accounts.csv",     "format": "id, company_ref",    "color": "#a855f7"},
            {"file": "input/realm_users.csv",          "label": "Realm users.csv",          "format": "email",              "color": "#14b8a6"},
            {"file": "input/realm_owners.csv",         "label": "Realm owners.csv",         "format": "company_ref, email", "color": "#f97316"},
            {"file": "input/bank_transfer_ids.csv",    "label": "Bank transfer IDs.csv",    "format": "id",                 "color": "#f43f5e"},
        ],
        "test_mode_script": "admin_field_updater.py",
    },
    {
        "id":          "solvimon_api",
        "name":        "Solvimon API",
        "subtitle":    "Subscriptions en masse",
        "description": "Duplication de subscriptions en masse via l'API Solvimon.",
        "color":       "success",
        "icon":        "bi-lightning-charge-fill",
        "scripts": [
            {
                "file":        "create_customers.py",
                "name":        "1 — Créer les Customers",
                "description": "Scrape les fiches admin (raison sociale, company_ref, adresse, TVA…) puis crée le customer dans Solvimon via POST /customers.",
                "inputs":      ["input/admin_ids.csv (colonne : id)", "admin_payplug/session.json"],
                "outputs":     ["results/results_create_customers_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "env",
                        "type":    "radio",
                        "label":   "Environnement",
                        "options": [
                            {"value": "prod",    "label": "Production — payplug.solvimon.com"},
                            {"value": "sandbox", "label": "Sandbox — test.api.solvimon.com"},
                        ],
                        "default": "prod",
                    },
                    {
                        "id":      "dry_run",
                        "type":    "radio",
                        "label":   "Mode DRY_RUN (simulation, sans appel API d'écriture)",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — exécution réelle"},
                            {"value": "yes", "label": "Oui — DRY_RUN"},
                        ],
                    },
                ],
            },
            {
                "file":        "inspect_subscription.py",
                "name":        "2 — Vérifier la Subscription",
                "description": "Vérifie que la subscription source existe avant de lancer la duplication.",
                "inputs":      [],
                "outputs":     [],
                "params": [
                    {
                        "id":      "env",
                        "type":    "radio",
                        "label":   "Environnement",
                        "options": [
                            {"value": "prod",    "label": "Production — payplug.solvimon.com"},
                            {"value": "sandbox", "label": "Sandbox — test.api.solvimon.com"},
                        ],
                        "default": "prod",
                    },
                    {
                        "id":          "sub_id",
                        "type":        "text",
                        "label":       "Subscription ID source",
                        "placeholder": "ex: sub_xxxxxxxxxxxxxxxx",
                    },
                ],
            },
            {
                "file":        "solvimon_bulk_subscriptions.py",
                "name":        "3 — Créer les Subscriptions",
                "description": "POST /copy (référence = id-customer_id-timestamp) → PATCH customer_id + ACTIVE pour chaque ligne du CSV.",
                "inputs":      ["customers.csv (colonnes : id, customer_id) OU un fichier de résultats 'Créer les Customers'"],
                "outputs":     ["results/results_solvimon_XXXXXX.csv"],
                "interactive": True,
                "params": [
                    {
                        "id":      "env",
                        "type":    "radio",
                        "label":   "Environnement",
                        "options": [
                            {"value": "prod",    "label": "Production — payplug.solvimon.com"},
                            {"value": "sandbox", "label": "Sandbox — test.api.solvimon.com"},
                        ],
                        "default": "prod",
                    },
                    {
                        "id":          "sub_id",
                        "type":        "text",
                        "label":       "Subscription ID source",
                        "placeholder": "ex: sub_xxxxxxxxxxxxxxxx",
                    },
                    {
                        "id":      "dry_run",
                        "type":    "radio",
                        "label":   "Mode DRY_RUN (simulation, sans copie ni activation réelle)",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — exécution réelle"},
                            {"value": "yes", "label": "Oui — DRY_RUN"},
                        ],
                    },
                    {
                        "id":      "input_source",
                        "type":    "radio",
                        "label":   "Source des customers",
                        "default": "csv_file",
                        "options": [
                            {"value": "csv_file",                "label": "customers.csv (manuel)"},
                            {"value": "create_customers_output", "label": "Résultats récents — Créer les Customers"},
                        ],
                    },
                    {
                        "id":      "create_customers_file",
                        "type":    "dynamic_select",
                        "label":   "Fichier de résultats à utiliser",
                        "api":     "/api/create_customers_files/solvimon_api",
                        "show_if": {"param": "input_source", "value": "create_customers_output"},
                    },
                ],
            },
        ],
        "results_globs":    ["results/results_solvimon_*.csv", "results/results_create_customers_*.csv"],
        "editable_csvs":    [
            {"file": "customers.csv",       "label": "Customers.csv",  "format": "id, customer_id", "color": "#10b981"},
            {"file": "input/admin_ids.csv", "label": "Admin IDs.csv",  "format": "id",          "color": "#6366f1"},
        ],
        "test_mode_script": "solvimon_bulk_subscriptions.py",
    },
    {
        "id":          "cockpit_payplug",
        "name":        "Cockpit PayPlug",
        "subtitle":    "Automatisation Cockpit",
        "description": "Scripts d'automatisation du Cockpit interne : email recovery, mise à jour MID.",
        "color":       "danger",
        "icon":        "bi-shield-lock-fill",
        "scripts": [
            {
                "file":        "login.py",
                "name":        "Sauvegarder la session Cockpit",
                "description": "Sauvegarde les cookies de session Cockpit.",
                "warning":     "Connexion manuelle dans Chromium, sauf si des identifiants sont fournis ci-dessous.",
                "inputs":      [],
                "outputs":     ["session.json"],
                "params": [
                    {
                        "id":    "credentials",
                        "type":  "credentials",
                        "label": "Identifiants de connexion (optionnel)",
                    },
                ],
            },
            {
                "file":        "cockpit_mid_updater.py",
                "name":        "MID Check/Update",
                "description": "Pour chaque ID du CSV, vérifie le SIRET ou met à jour le seuil smartAccepteurCreditThreshold.",
                "inputs":      ["input/data.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_mid_siret_XXXXXX.csv", "results/results_mid_updater_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "action",
                        "type":    "radio_with_sub",
                        "label":   "Action",
                        "default": "check_siret",
                        "options": [
                            {
                                "value": "check_siret",
                                "label": "SIRET",
                                "desc":  "Vérifie le SIRET de chaque MID",
                            },
                            {
                                "value":       "__sub__",
                                "label":       "Seuil Smart",
                                "desc":        "Analyse ou met à jour le seuil Smart Accepteur Credit",
                                "sub_options": [
                                    {"value": "analyse", "label": "Lecture seule"},
                                    {"value": "1",       "label": "1"},
                                    {"value": "20",      "label": "20"},
                                    {"value": "400",     "label": "400"},
                                ],
                            },
                        ],
                    },
                ],
            },
            {
                "file":        "cockpit_identifier.py",
                "name":        "Lancer le bot",
                "description": "Pour chaque ID du CSV, soumet l'email de récupération.",
                "inputs":      ["input/data.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_cockpit_XXXXXX.csv"],
                "params": [
                    {
                        "id":          "email",
                        "type":        "text",
                        "label":       "Email de récupération",
                        "placeholder": "ex: user@example.com",
                    },
                ],
            },
            {
                "file":        "check_additional_fees_bot.py",
                "name":        "CheckAdditionalFeesBot",
                "description": "Pour chaque ligne du CSV, vérifie ou met à jour les fees de la section Billing Agreement — au niveau client si ID_Client est renseigné, au niveau UDV si ID_UDV est renseigné (indépendamment l'un de l'autre, en un seul lancement ; un ID_Client répété n'est traité qu'une fois). Le fichier de sortie précise le niveau (client/udv) et le Trade name sur chaque ligne.",
                "inputs":      ["input/check_fees.csv (colonnes : ID_Client, ID_UDV)", "session.json"],
                "outputs":     ["results/results_additional_fees_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "action",
                        "type":    "radio_with_sub",
                        "label":   "Action",
                        "default": "check",
                        "options": [
                            {
                                "value": "check",
                                "label": "Check",
                                "desc":  "Liste les fees actifs/inactifs — lecture seule",
                            },
                            {
                                "value":       "__sub__",
                                "label":       "Update",
                                "desc":        "Coche ou décoche tous les fees puis sauvegarde",
                                "sub_options": [
                                    {"value": "uncheck_all", "label": "Tout décocher"},
                                    {"value": "check_all",   "label": "Tout cocher"},
                                ],
                            },
                        ],
                    },
                ],
            },
            {
                "file":        "financial_advance_bot.py",
                "name":        "FinancialAdvanceBot",
                "description": "Pour chaque UDV, crée un Financial Account (udv, tradeName, name depuis le CSV — le reste des champs config/financier/banque est fixe). ID_UDV au format CXXXXXX (ex: C001914) → converti en FXXXXXX (7 caractères exactement).",
                "inputs":      ["input/financial.csv (colonnes : ID_UDV [CXXXXXX], Nom compte)", "session.json"],
                "outputs":     ["results/results_financial_advance_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "dry_run",
                        "type":    "radio",
                        "label":   "Mode DRY_RUN (simulation, sans clic sur Save changes)",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — exécution réelle"},
                            {"value": "yes", "label": "Oui — DRY_RUN"},
                        ],
                    },
                ],
            },
            {
                "file":        "check_financial_bot.py",
                "name":        "CheckFinancialBot",
                "description": "Pour chaque ID du CSV, ouvre la section Financial configuration d'une fiche UDV et relève le Financial Account sélectionné ainsi que le statut 'Migrated (CBS)'.",
                "inputs":      ["input/data.csv (colonne : id)", "session.json"],
                "outputs":     ["results/results_check_financial_XXXXXX.csv"],
                "params":      [],
            },
        ],
        "session_check":    {
            "url":            "https://internal-payment.gcp.dlns.io/intranet/admin/udvs/edit?id=1",
            "login_patterns": [],
            "body_patterns":  ["could not verify your identity"],
        },
        "results_globs":    ["results/results_cockpit_*.csv", "results/results_mid_updater_*.csv", "results/results_mid_siret_*.csv", "results/results_additional_fees_*.csv", "results/results_financial_advance_*.csv", "results/results_check_financial_*.csv"],
        "editable_csvs":    [
            {"file": "input/data.csv",       "label": "Data.csv",       "format": "id",                  "color": "#ef4444"},
            {"file": "input/financial.csv",  "label": "Financial.csv",  "format": "ID_UDV (CXXXXXX), Nom compte", "color": "#8b5cf6"},
            {"file": "input/check_fees.csv", "label": "Check Fees.csv", "format": "ID_Client, ID_UDV",    "color": "#06b6d4"},
        ],
        "test_mode_script": "cockpit_identifier.py",
    },
    {
        "id":          "portal_payplug",
        "name":        "Portail PayPlug",
        "subtitle":    "Administration du portail",
        "description": "Scripts d'administration du portail PayPlug : session, génération de clés API.",
        "color":       "warning",
        "icon":        "bi-key-fill",
        "scripts": [
            {
                "file":        "login.py",
                "name":        "Sauvegarder la session PayPlug",
                "description": "Sauvegarde les cookies de session PayPlug.",
                "warning":     "Connexion manuelle dans Chromium, sauf si des identifiants sont fournis ci-dessous.",
                "inputs":      [],
                "outputs":     ["session.json"],
                "params": [
                    {
                        "id":    "credentials",
                        "type":  "credentials",
                        "label": "Identifiants de connexion (optionnel)",
                    },
                ],
            },
            {
                "file":        "keygen.py",
                "name":        "Générer les Clés API",
                "description": "Switch compte → génère clé OAuth2 → JWT → company_ref.",
                "warning":     "Mode Live : reconnexion manuelle systématique dans Chromium — confirme une fois connecté via le bouton Oui/Non.",
                "inputs":      ["keygen_accounts.csv (company_ref, account_name, key_name)", "session.json"],
                "outputs":     ["results/results_payplug_XXXXXX.csv"],
                "interactive": True,
                "params": [
                    {
                        "id":      "key_type",
                        "type":    "radio",
                        "label":   "Type de clé",
                        "options": [
                            {"value": "1", "label": "OAuth2 — Client ID + Secret"},
                            {"value": "2", "label": "API Key — clé unique"},
                        ],
                        "default": "1",
                    },
                    {
                        "id":      "environment",
                        "type":    "radio",
                        "label":   "Environnement",
                        "options": [
                            {"value": "1", "label": "Test"},
                            {"value": "2", "label": "Live"},
                        ],
                        "default": "1",
                    },
                ],
            },
            {
                "file":        "notification_updater.py",
                "name":        "Activer/Désactiver les notifications",
                "description": "Switch compte → active ou désactive les notifications email sélectionnées.",
                "warning":     "Mode Live : reconnexion manuelle systématique dans Chromium — confirme une fois connecté via le bouton Oui/Non.",
                "inputs":      ["input/bank_transfer_accounts.csv (company_ref, account_name)", "session.json"],
                "outputs":     ["results/results_notifications_XXXXXX.csv"],
                "interactive": True,
                "params": [
                    {
                        "id":      "action",
                        "type":    "radio",
                        "label":   "Action",
                        "options": [
                            {"value": "activate",   "label": "Activer"},
                            {"value": "deactivate", "label": "Désactiver"},
                        ],
                        "default": "activate",
                    },
                    {
                        "id":    "notifications",
                        "type":  "checkbox_group",
                        "label": "Notifications",
                        "options": [
                            {"value": "notifications-customer-email-payment-confirmations",        "label": "Confirmations de paiement"},
                            {"value": "notifications-customer-email-refund-confirmations",         "label": "Confirmations de remboursement"},
                            {"value": "notifications-merchant-email-successful-payments",          "label": "Paiements réussis"},
                            {"value": "notifications-merchant-email-transfers-requested",          "label": "Demandes de virement"},
                            {"value": "notifications-merchant-email-chargebacks",                  "label": "Oppositions de paiements"},
                            {"value": "notifications-merchant-email-server-notification-failures", "label": "Échecs de notifications serveurs"},
                        ],
                    },
                ],
            },
            {
                "file":        "bank_transfer_checker.py",
                "name":        "Vérifier / Activer les Virements",
                "description": "Vérifie l'état des virements automatiques et les active si inactifs.",
                "warning":     "Mode Live : reconnexion manuelle systématique dans Chromium — confirme une fois connecté via le bouton Oui/Non.",
                "inputs":      ["bank_transfer_accounts.csv (company_ref, account_name)", "session.json"],
                "outputs":     ["results/results_bank_transfer_XXXXXX.csv"],
                "interactive": True,
                "params":      [],
            },
        ],
        "session_check":    {"url": "https://portal.payplug.com/api/v1/user", "login_patterns": ["login", "401"], "body_patterns": ['type="password"']},
        "results_globs":    ["results/results_payplug_*.csv", "results/results_bank_transfer_*.csv", "results/results_notifications_*.csv"],
        "editable_csvs":    [
            {"file": "input/keygen_accounts.csv",        "label": "Keygen accounts.csv",        "format": "company_ref, account_name, key_name", "color": "#f59e0b"},
            {"file": "input/bank_transfer_accounts.csv", "label": "Bank transfer accounts.csv", "format": "company_ref, account_name",           "color": "#ec4899"},
        ],
        "test_mode_script": "keygen.py",
    },
    {
        "id":          "solvimon_portail",
        "name":        "Solvimon Portail",
        "subtitle":    "Portail client (desk.solvimon.com)",
        "description": "Automatisation du portail client Solvimon — connexion SSO Okta pour l'instant, actions à venir par-dessus.",
        "color":       "info",
        "icon":        "bi-building-lock",
        # Deux sessions distinctes nécessaires : Admin PayPlug (pour le scraping des
        # fiches) et Solvimon Portail (pour la création des customers). Chacune garde
        # sa propre session.json et reste active tant qu'elle reste valide — pas besoin
        # de redémarrer l'autre à chaque fois.
        "sessions": [
            {"bot_id": "admin_payplug",    "label": "Admin PayPlug"},
            {"bot_id": "solvimon_portail", "label": "Solvimon"},
        ],
        "scripts": [
            {
                "file":        "login.py",
                "name":        "Sauvegarder la session",
                "description": "Connexion unique au portail via SSO Okta (y compris la MFA) — sauvegarde la session dans session.json, réutilisée tant qu'elle reste active.",
                "warning":     "Connexion manuelle dans Chromium : le script clique automatiquement sur « Sign in with SSO » et pré-remplit l'e-mail si fourni, mais le mot de passe Okta et la MFA se complètent à la main.",
                "inputs":      [],
                "outputs":     ["session.json"],
                "interactive": True,
                "params": [
                    {
                        "id":          "email",
                        "type":        "text",
                        "label":       "E-mail (pré-rempli automatiquement sur l'écran Okta — optionnel)",
                        "placeholder": "ex: prenom.nom@payplug.com",
                    },
                ],
            },
            {
                "file":        "sandbox_login.py",
                "name":        "Sauvegarder la session Sandbox",
                "section":     "secondaire",
                "subtitle":    "Se connecter une fois en Sandbox (Okta) sur test.desk.solvimon.com",
                "description": "Connexion unique à test.desk.solvimon.com (SSO Okta, y compris la MFA) — sauvegarde la session dans sandbox_session.json, réutilisée tant qu'elle reste active.",
                "warning":     "Connexion manuelle dans Chromium : le script clique automatiquement sur « Sign in with SSO » et pré-remplit l'e-mail si fourni, mais le mot de passe Okta et la MFA se complètent à la main.",
                "inputs":      [],
                "outputs":     ["sandbox_session.json"],
                "interactive": True,
                "params": [
                    {
                        "id":          "email",
                        "type":        "text",
                        "label":       "E-mail (pré-rempli automatiquement sur l'écran Okta — optionnel)",
                        "placeholder": "ex: prenom.nom@payplug.com",
                    },
                ],
            },
            {
                "file":        "create_customers.py",
                "name":        "Créer les Customers",
                "section":     "principale",
                "subtitle":    "Scrape une fiche admin puis crée le Customer dans Solvimon",
                "description": "Pour chaque ID du CSV : scrape la fiche admin.payplug.com (Raison Sociale, Nom Commercial, Company Ref, User Owner Email, Adresse, SIRET, TVA, Pays — mêmes champs que ScrapBot) puis remplit et soumet le formulaire « Add customer » du portail Solvimon avec ces informations.",
                "warning":     "Nécessite les deux sessions déjà sauvegardées : Admin PayPlug (admin_payplug/session.json) et Solvimon Portail (session.json, SSO Okta).",
                "inputs":      ["input/data.csv (colonne : id)", "admin_payplug/session.json", "session.json (Solvimon — SSO Okta)"],
                "outputs":     ["results/results_create_customers_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "dry_run",
                        "type":    "radio",
                        "label":   "Mode DRY_RUN (brouillon « Save as draft », sans activation réelle)",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — création réelle (activation)"},
                            {"value": "yes", "label": "Oui — brouillon uniquement"},
                        ],
                    },
                ],
            },
            {
                "file":        "create_subscriptions.py",
                "name":        "Créer les Subscriptions",
                "section":     "principale",
                "subtitle":    "Initialise une subscription Advance IC++ et personnalise son pricing",
                "description": "Pour chaque customer_id : ouvre sa fiche Solvimon, clique sur « Add new subscription », renseigne la Start Date (J+1) et le pricing « ADVANCE-IC++ », clique sur « Create schedules », puis personnalise le pricing variable (%) et les frais fixes (€) renseignés ci-dessous, via leurs panels « Customize pricing » respectifs — laisser vide pour ne pas y toucher. D'autres lignes personnalisables pourront être ajoutées plus tard.",
                "warning":     "Nécessite la session Solvimon active (bot Solvimon Portail → Session, SSO Okta).",
                "inputs":      ["Résultats récents de 'Créer les Customers' OU customers.csv (colonnes : id, customer_id)", "session.json (Solvimon — SSO Okta)"],
                "outputs":     ["results/results_create_subscriptions_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "input_source",
                        "type":    "radio",
                        "label":   "Source des customers",
                        "default": "create_customers_output",
                        "options": [
                            {"value": "create_customers_output", "label": "Résultats récents — Créer les Customers"},
                            {"value": "csv_file",                "label": "customers.csv (manuel)"},
                        ],
                    },
                    {
                        "id":      "create_customers_file",
                        "type":    "dynamic_select",
                        "label":   "Fichier de résultats à utiliser",
                        "api":     "/api/create_customers_files/solvimon_portail",
                        "show_if": {"param": "input_source", "value": "create_customers_output"},
                    },
                    {
                        "id":    "fee_table",
                        "type":  "fee_table",
                        "label": "Pricing à personnaliser (laisser vide pour ne pas toucher)",
                        "sections": [
                            {
                                "title": "Processing & Acquisition",
                                "rows": [
                                    {"label": "Variable fees", "group": True},
                                    {"field": "bp_processing_variable",        "label": "Pricing",                                    "unit": "%", "indent": 1},
                                    {"field": "ecommerce_acquisition_capture", "label": "Ecommerce Acquisition - capture",            "unit": "%", "indent": 1},
                                    {"field": "proximity_acquisition_capture", "label": "Proximity Acquisition - capture",            "unit": "%", "indent": 1},
                                    {"label": "Fixed fees", "group": True},
                                    {"field": "bp_processing_fixed",           "label": "Pricing",                                    "unit": "%", "indent": 1},
                                    {"label": "Ecommerce Processing", "group": True, "indent": 1},
                                    {"field": "ff_ecommerce_autorisation",       "label": "Ecommerce Processing - autorisation",        "unit": "€", "indent": 2},
                                    {"field": "ff_ecommerce_capture_markup",     "label": "Ecommerce Processing - capture mark-up",     "unit": "€", "indent": 2},
                                    {"field": "ff_ecommerce_payment_failed",     "label": "Ecommerce Processing - payment failed",      "unit": "€", "indent": 2},
                                    {"field": "ff_ecommerce_payment_successful", "label": "Ecommerce Processing - payment successful",  "unit": "€", "indent": 2},
                                    {"label": "Proximity Processing", "group": True, "indent": 1},
                                    {"field": "ff_proximity_autorisation",       "label": "Proximity Processing - autorisation",        "unit": "€", "indent": 2},
                                    {"field": "ff_proximity_capture_markup",     "label": "Proximity Processing - capture mark-up",     "unit": "€", "indent": 2},
                                    {"field": "ff_proximity_payment_failed",     "label": "Proximity Processing - payment failed",      "unit": "€", "indent": 2},
                                    {"field": "ff_proximity_payment_successful", "label": "Proximity Processing - payment successful",  "unit": "€", "indent": 2},
                                ],
                            },
                            {
                                "title": "Refund & credit",
                                "rows": [
                                    {"label": "Variable fees", "group": True},
                                    {"field": "bp_refund_variable", "label": "Pricing",         "unit": "%", "indent": 1},
                                    {"label": "Fixed fees", "group": True},
                                    {"field": "bp_refund_fixed",    "label": "Pricing",         "unit": "%", "indent": 1},
                                    {"field": "ff_refund_credit",   "label": "Refund & Credit", "unit": "€", "indent": 1},
                                ],
                            },
                        ],
                    },
                ],
            },
            {
                "file":        "scrape_subscriptions.py",
                "name":        "Scraper les Subs à Void",
                "section":     "principale",
                "subtitle":    "Retrouve les subscriptions (ppsu_xxxx) de chaque customer par company_ref",
                "description": "Pour chaque company_ref du CSV : recherche le customer dans la liste Solvimon, ouvre sa fiche puis repère l'ID (ppsu_xxxx) de chacune de ses subscriptions — une ligne de résultat par sub trouvée. Première étape du processus de « Void » (identifier les subs avant de les void).",
                "warning":     "Nécessite la session Solvimon active pour l'environnement choisi (bot Solvimon Portail → Session, ou Sauvegarder la session Sandbox).",
                "inputs":      ["input/subscriptions_to_void.csv (colonne : company_ref)", "session.json (Prod) ou sandbox_session.json (Sandbox)"],
                "outputs":     ["results/results_scrape_subscriptions_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "environment",
                        "type":    "radio",
                        "label":   "Environnement",
                        "default": "prod",
                        "options": [
                            {"value": "prod",    "label": "Production — desk.solvimon.com"},
                            {"value": "sandbox", "label": "Sandbox — test.desk.solvimon.com"},
                        ],
                    },
                ],
            },
            {
                "file":        "void_subscription.py",
                "name":        "Void des Subs",
                "section":     "principale",
                "subtitle":    "Change le statut d'une ou plusieurs subscriptions sur Void",
                "description": "Pour chaque sub_id (ppsu_xxxx) : ouvre sa fiche, clique sur le menu d'actions (•••) → « Void » (section Change Status), puis confirme « Change status to Void ». Les sub_id peuvent provenir des résultats récents de « Scraper les Subs à Void » ou d'un CSV manuel.",
                "warning":     "Action IRRÉVERSIBLE (void les factures open/on-hold/draft liées) — par défaut le script tourne en simulation (vérifie juste que l'option 'Void' est disponible) ; il faut explicitement activer la confirmation ci-dessous pour voider réellement. Nécessite la session Solvimon active pour l'environnement choisi.",
                "inputs":      ["Résultats récents de 'Scraper les Subs à Void' OU input/sub_ids_to_void.csv (colonne : sub_id)", "session.json (Prod) ou sandbox_session.json (Sandbox)"],
                "outputs":     ["results/results_void_subscription_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "environment",
                        "type":    "radio",
                        "label":   "Environnement",
                        "default": "prod",
                        "options": [
                            {"value": "prod",    "label": "Production — desk.solvimon.com"},
                            {"value": "sandbox", "label": "Sandbox — test.desk.solvimon.com"},
                        ],
                    },
                    {
                        "id":      "confirm_void",
                        "type":    "radio",
                        "label":   "Confirmation",
                        "default": "no",
                        "options": [
                            {"value": "no",  "label": "Non — simulation seulement (vérifie l'option 'Void', aucune action réelle)"},
                            {"value": "yes", "label": "Oui — voider réellement ces subscriptions (irréversible)"},
                        ],
                    },
                    {
                        "id":      "input_source",
                        "type":    "radio",
                        "label":   "Source des sub_id",
                        "default": "scrape_output",
                        "options": [
                            {"value": "scrape_output", "label": "Résultats récents — Scraper les Subs à Void"},
                            {"value": "csv_file",      "label": "sub_ids_to_void.csv (manuel)"},
                        ],
                    },
                    {
                        "id":      "scrape_file",
                        "type":    "dynamic_select",
                        "label":   "Fichier de résultats à utiliser",
                        "api":     "/api/scrape_subscriptions_files/solvimon_portail",
                        "show_if": {"param": "input_source", "value": "scrape_output"},
                    },
                ],
            },
            {
                "file":        "duplicate_subscription.py",
                "name":        "Dupliquer une Sub",
                "section":     "principale",
                "subtitle":    "Duplique une subscription de référence vers plusieurs clients",
                "description": "Pour chaque company_ref du CSV : ouvre la subscription de référence (ppsu_xxxx), clique sur le menu d'actions → « Duplicate » et confirme (crée un brouillon, copie exacte — schedules, discounts, commitments, overwrites inclus), réassigne le Customer du brouillon au company_ref en cours via « Edit subscription details », puis clique « Activate subscription ».",
                "warning":     "Nécessite la session Solvimon active pour l'environnement choisi (bot Solvimon Portail → Session, ou Sauvegarder la session Sandbox).",
                "inputs":      ["input/duplicate_subs.csv (colonne : company_ref)", "session.json (Prod) ou sandbox_session.json (Sandbox)"],
                "outputs":     ["results/results_duplicate_subscription_XXXXXX.csv"],
                "params": [
                    {
                        "id":      "environment",
                        "type":    "radio",
                        "label":   "Environnement",
                        "default": "prod",
                        "options": [
                            {"value": "prod",    "label": "Production — desk.solvimon.com"},
                            {"value": "sandbox", "label": "Sandbox — test.desk.solvimon.com"},
                        ],
                    },
                    {
                        "id":          "sub_id",
                        "type":        "text",
                        "label":       "Sub de référence à dupliquer",
                        "placeholder": "ex: ppsu_NwDwkt0vC0cFCtCHQf17",
                    },
                    {
                        "id":          "start_date",
                        "type":        "text",
                        "label":       "Nouvelle Start Date (optionnel — laisser vide pour ne pas modifier)",
                        "placeholder": "JJ/MM/AAAA, ex: 01/12/2026",
                    },
                    {
                        "id":      "activate",
                        "type":    "radio",
                        "label":   "Activer la subscription à la fin",
                        "default": "yes",
                        "options": [
                            {"value": "yes", "label": "Oui — activer (comportement normal)"},
                            {"value": "no",  "label": "Non — s'arrêter après la modification de la date (brouillon, auto-save)"},
                        ],
                    },
                ],
            },
        ],
        "session_check":    {"url": "https://desk.solvimon.com/", "login_patterns": ["/sso", "okta", "login"], "body_patterns": ["sign in with sso"]},
        "results_globs":    ["results/results_create_customers_*.csv", "results/results_create_subscriptions_*.csv", "results/results_duplicate_subscription_*.csv", "results/results_scrape_subscriptions_*.csv", "results/results_void_subscription_*.csv"],
        "editable_csvs":    [
            {"file": "input/data.csv",                     "label": "Data.csv (IDs admin)",          "format": "id",            "color": "#a78bfa"},
            {"file": "customers.csv",                       "label": "Customers.csv (subscriptions)", "format": "id, customer_id", "color": "#10b981"},
            {"file": "input/duplicate_subs.csv",            "label": "Duplicate subs.csv (clients)",  "format": "company_ref",   "color": "#06b6d4"},
            {"file": "input/subscriptions_to_void.csv",     "label": "Subscriptions to void.csv",     "format": "company_ref",   "color": "#f43f5e"},
            {"file": "input/sub_ids_to_void.csv",           "label": "Sub ids to void.csv",           "format": "sub_id",        "color": "#dc2626"},
        ],
        "test_mode_script": "create_customers.py",
    },
]

# ── Suivi d'usage (KPI) ──────────────────────────────────────────────────────
# Source unique : logs/runs.jsonl (append-only, hors git). Un évènement
# "start"/"end" par run réellement lancé depuis ce dashboard (voir run_script
# plus bas), complété une seule fois au démarrage par un évènement "backfill"
# par fichier de résultat historique déjà présent sur disque — seulement pour
# les scripts qui écrivent un CSV horodaté. Les scripts qui ne font que
# sauvegarder une session (login.py, sandbox_login.py, inspect_subscription.py)
# n'ont aucune trace avant la mise en place de ce suivi : 0 historique, comptés
# seulement à partir de maintenant.
LOGS_DIR = BASE_DIR / "logs"
RUNS_LOG = LOGS_DIR / "runs.jsonl"

# (bot_id, script) → préfixes littéraux des fichiers de résultats qu'il écrit
# (results/<préfixe><YYYYMMDD>_<HHMMSS>.csv) — sert uniquement au backfill de
# l'historique ; les nouveaux runs sont comptés directement via /api/run.
SCRIPT_RESULT_PREFIXES = {
    ("admin_payplug", "company_status_updater.py"): ["results_company_status_"],
    ("admin_payplug", "scrapbot.py"): [
        "company_refs_", "raison_sociale_", "siret_", "nom_commercial_",
        "user_owner_email_", "contact_email_", "vat_number_", "adresse_",
        "code_postal_", "ville_", "pays_", "montant_", "naf_code_", "mcc_code_", "kyc_status_",
        "organisation_id_",
        "rib_titulaire_", "rib_iban_", "rib_bic_",
        "results_scrapbot_multi_",
    ],
    ("admin_payplug", "feature_flag_updater.py"):      ["results_feature_flags_"],
    ("admin_payplug", "admin_field_updater.py"):       ["results_"],
    ("admin_payplug", "feature_adder.py"):             ["results_features_"],
    ("admin_payplug", "advance_config_bot.py"):        ["results_advance_config_"],
    ("admin_payplug", "custom_pricing_bot.py"):        ["results_custom_pricing_"],
    ("admin_payplug", "apple_pay_bot.py"):             ["results_apple_pay_"],
    ("admin_payplug", "channel_creator.py"):           ["results_channel_"],
    ("admin_payplug", "channel_scrapper_bot.py"):      ["results_channel_scrapper_"],
    ("admin_payplug", "realm_user_adder.py"):          ["results_realm_users_"],
    ("admin_payplug", "realm_owner_setter.py"):        ["results_realm_owners_"],
    ("admin_payplug", "bank_transfer_whitelister.py"): ["results_whitelist_"],
    ("admin_payplug", "solvimon_virement_checker.py"): ["solvimon_virement_"],
    ("admin_payplug", "payment_history_checker.py"):   ["results_payment_history_"],
    ("admin_payplug", "unpaid_invoices_checker.py"):   ["results_unpaid_invoices_"],
    ("solvimon_api", "create_customers.py"):            ["results_create_customers_"],
    ("solvimon_api", "solvimon_bulk_subscriptions.py"): ["results_solvimon_"],
    ("cockpit_payplug", "cockpit_mid_updater.py"):       ["results_mid_siret_", "results_mid_updater_"],
    ("cockpit_payplug", "cockpit_identifier.py"):        ["results_cockpit_"],
    ("cockpit_payplug", "check_additional_fees_bot.py"): ["results_additional_fees_"],
    ("cockpit_payplug", "financial_advance_bot.py"):     ["results_financial_advance_"],
    ("cockpit_payplug", "check_financial_bot.py"):       ["results_check_financial_"],
    ("portal_payplug", "keygen.py"):               ["results_payplug_"],
    ("portal_payplug", "notification_updater.py"): ["results_notifications_"],
    ("portal_payplug", "bank_transfer_checker.py"): ["results_bank_transfer_"],
    ("solvimon_portail", "scrape_subscriptions.py"):    ["results_scrape_subscriptions_"],
    ("solvimon_portail", "create_customers.py"):       ["results_create_customers_"],
    ("solvimon_portail", "create_subscriptions.py"):   ["results_create_subscriptions_"],
    ("solvimon_portail", "duplicate_subscription.py"): ["results_duplicate_subscription_"],
    ("solvimon_portail", "void_subscription.py"):      ["results_void_subscription_"],
}

_TS_RE = re.compile(r"^(?P<prefix>.*?)(?P<ts>\d{8}_\d{6})\.csv$")


def _log_run_event(bot_id: str, script: str, job_id: str, event: str, **extra) -> None:
    try:
        LOGS_DIR.mkdir(exist_ok=True)
        row = {"ts": datetime.now().isoformat(timespec="seconds"),
               "bot_id": bot_id, "script": script, "job_id": job_id, "event": event}
        row.update(extra)
        with open(RUNS_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass  # le tracking ne doit jamais faire planter un run


def backfill_usage_history() -> None:
    """Rejoue les résultats déjà présents sur disque dans runs.jsonl — une seule
    fois par fichier (idempotent, via le champ "file")."""
    already = set()
    if RUNS_LOG.exists():
        try:
            with open(RUNS_LOG, encoding="utf-8") as f:
                for line in f:
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if row.get("event") == "backfill" and row.get("file"):
                        already.add(row["file"])
        except Exception:
            return

    new_rows = []
    for (bot_id, script), prefixes in SCRIPT_RESULT_PREFIXES.items():
        results_dir = BASE_DIR / bot_id / "results"
        if not results_dir.is_dir():
            continue
        for path in results_dir.glob("*.csv"):
            rel = f"{bot_id}/results/{path.name}"
            if rel in already:
                continue
            m = _TS_RE.match(path.name)
            if not m or m.group("prefix") not in prefixes:
                continue
            try:
                ts = datetime.strptime(m.group("ts"), "%Y%m%d_%H%M%S")
            except ValueError:
                continue
            new_rows.append({
                "ts": ts.isoformat(timespec="seconds"),
                "bot_id": bot_id, "script": script, "job_id": None,
                "event": "backfill", "file": rel,
            })

    if not new_rows:
        return
    try:
        LOGS_DIR.mkdir(exist_ok=True)
        with open(RUNS_LOG, "a", encoding="utf-8") as f:
            for row in sorted(new_rows, key=lambda r: r["ts"]):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


MANUAL_ESTIMATES_FILE = LOGS_DIR / "manual_estimates.json"


def _load_manual_estimates() -> dict:
    try:
        with open(MANUAL_ESTIMATES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_manual_estimates(data: dict) -> None:
    LOGS_DIR.mkdir(exist_ok=True)
    with open(MANUAL_ESTIMATES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


backfill_usage_history()

running_jobs: dict = {}


@app.route("/")
def index():
    return render_template("index.html", bots=BOTS)


@app.route("/api/run", methods=["POST"])
def run_script():
    data     = request.json
    bot_id   = data.get("bot_id")
    script   = data.get("script")
    job_id   = str(uuid.uuid4())[:8]
    bot_path = BASE_DIR / bot_id

    bot         = next((b for b in BOTS if b["id"] == bot_id), None)
    script_def  = next((s for s in bot["scripts"] if s["file"] == script), None) if bot else None
    interactive = bool(script_def and script_def.get("interactive"))

    stdin_input = data.get("stdin_input", "")
    running_jobs[job_id] = {"lines": [], "done": False, "rc": None, "proc": None}

    _log_run_event(bot_id, script, job_id, "start")
    started_at = time.time()

    def worker():
        try:
            proc = subprocess.Popen(
                [PYTHON, script],
                cwd=str(bot_path),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"},
            )
            running_jobs[job_id]["proc"] = proc
            if stdin_input:
                proc.stdin.write(stdin_input)
                proc.stdin.flush()
            # Pour un script "interactive", le pipe stdin reste ouvert : le script peut
            # attendre une réponse en cours de run (voir /api/input/<job_id>).
            if not interactive:
                proc.stdin.close()
            for line in proc.stdout:
                running_jobs[job_id]["lines"].append(line.rstrip())
            proc.wait()
            running_jobs[job_id]["rc"] = proc.returncode
        except Exception as e:
            running_jobs[job_id]["lines"].append(f"[ERREUR DASHBOARD] {e}")
        finally:
            running_jobs[job_id]["done"] = True
            proc = running_jobs[job_id].get("proc")
            try:
                if proc and proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            _log_run_event(
                bot_id, script, job_id, "end",
                rc=running_jobs[job_id].get("rc"),
                duration_s=round(time.time() - started_at, 1),
            )

    threading.Thread(target=worker, daemon=True).start()
    return jsonify({"job_id": job_id})


@app.route("/api/input/<job_id>", methods=["POST"])
def send_input(job_id):
    job = running_jobs.get(job_id)
    if not job or not job.get("proc"):
        return jsonify({"ok": False, "error": "job introuvable"}), 404
    if job.get("done"):
        return jsonify({"ok": False, "error": "job déjà terminé"}), 400

    proc = job["proc"]
    if proc.stdin is None or proc.stdin.closed:
        return jsonify({"ok": False, "error": "stdin fermé"}), 400

    value = (request.json or {}).get("value", "")
    try:
        proc.stdin.write(str(value) + "\n")
        proc.stdin.flush()
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    return jsonify({"ok": True})


@app.route("/api/output/<job_id>")
def get_output(job_id):
    job = running_jobs.get(job_id, {})
    return jsonify({
        "lines": job.get("lines", []),
        "done":  job.get("done", False),
        "rc":    job.get("rc"),
    })


@app.route("/api/testmode/<bot_id>")
def get_testmode(bot_id):
    bot = next((b for b in BOTS if b["id"] == bot_id), None)
    if not bot or not bot.get("test_mode_script"):
        return jsonify({"test_mode": None})
    path    = BASE_DIR / bot_id / bot["test_mode_script"]
    content = path.read_text(encoding="utf-8")
    match   = re.search(r'TEST_MODE\s*=\s*(True|False)', content)
    return jsonify({"test_mode": match.group(1) == "True" if match else None})


@app.route("/api/testmode/<bot_id>", methods=["POST"])
def set_testmode(bot_id):
    bot = next((b for b in BOTS if b["id"] == bot_id), None)
    if not bot or not bot.get("test_mode_script"):
        return jsonify({"ok": False})
    value    = request.json.get("test_mode", True)
    bot_path = BASE_DIR / bot_id
    # Met à jour TEST_MODE dans tous les scripts Python du bot
    for py_file in bot_path.glob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        if re.search(r'TEST_MODE\s*=\s*(True|False)', content):
            new = re.sub(r'TEST_MODE\s*=\s*(True|False)', f'TEST_MODE = {str(value)}', content)
            py_file.write_text(new, encoding="utf-8")
    return jsonify({"ok": True})


@app.route("/api/csv/<bot_id>/<path:filename>")
def read_csv(bot_id, filename):
    path = BASE_DIR / bot_id / filename
    if not path.exists():
        return jsonify({"content": ""}), 200
    return jsonify({"content": path.read_text(encoding="utf-8")})


@app.route("/api/csv/<bot_id>/<path:filename>", methods=["POST"])
def write_csv(bot_id, filename):
    content = request.json.get("content", "")
    path    = BASE_DIR / bot_id / filename
    path.write_text(content, encoding="utf-8")
    return jsonify({"ok": True})


def _credentials_path(bot_id):
    return BASE_DIR / bot_id / "credentials.json"


def _load_credentials(bot_id):
    path = _credentials_path(bot_id)
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@app.route("/api/credentials/<bot_id>")
def get_credentials(bot_id):
    """Liste les identifiants enregistrés (nom + login + mot de passe — usage local uniquement)."""
    return jsonify(_load_credentials(bot_id))


@app.route("/api/credentials/<bot_id>", methods=["POST"])
def save_credentials(bot_id):
    data     = request.json or {}
    name     = (data.get("name") or "").strip()
    login    = (data.get("login") or "").strip()
    password = (data.get("password") or "").strip()
    if not name or not login or not password:
        return jsonify({"ok": False, "error": "Nom, identifiant et mot de passe requis"}), 400

    creds = _load_credentials(bot_id)
    creds[name] = {"login": login, "password": password}
    with open(_credentials_path(bot_id), "w", encoding="utf-8") as f:
        json.dump(creds, f, ensure_ascii=False, indent=2)
    return jsonify({"ok": True})


@app.route("/api/credentials/<bot_id>/<name>", methods=["DELETE"])
def delete_credentials(bot_id, name):
    creds = _load_credentials(bot_id)
    creds.pop(name, None)
    with open(_credentials_path(bot_id), "w", encoding="utf-8") as f:
        json.dump(creds, f, ensure_ascii=False, indent=2)
    return jsonify({"ok": True})


@app.route("/api/session-owner/<bot_id>")
def get_session_owner(bot_id):
    """Nom des identifiants associés à la session active (None si connexion manuelle)."""
    path = BASE_DIR / bot_id / "session_owner.json"
    if not path.exists():
        return jsonify({"name": None})
    with open(path, encoding="utf-8") as f:
        return jsonify(json.load(f))


@app.route("/api/session-check/<bot_id>")
def session_check(bot_id):
    bot = next((b for b in BOTS if b["id"] == bot_id), None)
    if not bot:
        return jsonify({"active": None})

    check_cfg = bot.get("session_check")
    if not check_cfg:
        return jsonify({"active": None})

    session_file = BASE_DIR / bot_id / "session.json"
    if not session_file.exists():
        return jsonify({"active": False, "reason": "session.json introuvable"})

    with open(session_file, encoding="utf-8") as f:
        storage = json.load(f)

    now = time.time()
    cookies = {}
    for cookie in storage.get("cookies", []):
        exp = cookie.get("expires", -1)
        if exp == -1 or exp > now:
            cookies[cookie["name"]] = cookie["value"]

    # Pas de cookies → session non vérifiable (ex : SPA avec tokens en sessionStorage)
    if not cookies:
        return jsonify({"active": None, "reason": "Pas de cookies dans la session"})

    url = check_cfg.get("url")
    if not url:
        return jsonify({"active": None, "reason": "Pas d'URL de vérification"})

    login_patterns = check_cfg.get("login_patterns", ["login"])
    body_patterns  = check_cfg.get("body_patterns",  ['type="password"'])

    try:
        r         = req_lib.get(url, cookies=cookies, timeout=8, allow_redirects=True, verify=False)
        final_url = r.url.lower()
        is_login  = (
            r.status_code in (401, 403) or
            any(p in final_url for p in login_patterns) or
            any(p in r.text    for p in body_patterns)
        )
        return jsonify({"active": not is_login})
    except Exception as e:
        return jsonify({"active": False, "reason": str(e)[:100]})


@app.route("/api/company_refs_files/<bot_id>")
def get_company_refs_files(bot_id):
    bot_path = BASE_DIR / bot_id
    files    = sorted(glob(str(bot_path / "results" / "company_refs_*.csv")), reverse=True)
    result   = []
    for f in files:
        try:
            with open(f, encoding="utf-8") as fp:
                count = sum(1 for _ in fp) - 1  # minus header
        except Exception:
            count = -1
        result.append({"name": Path(f).name, "count": max(count, 0)})
    return jsonify(result)


@app.route("/api/create_customers_files/<bot_id>")
def get_create_customers_files(bot_id):
    bot_path = BASE_DIR / bot_id
    files    = sorted(glob(str(bot_path / "results" / "results_create_customers_*.csv")), reverse=True)
    result   = []
    for f in files:
        try:
            with open(f, encoding="utf-8") as fp:
                count = sum(1 for _ in fp) - 1  # minus header
        except Exception:
            count = -1
        result.append({"name": Path(f).name, "count": max(count, 0)})
    return jsonify(result)


@app.route("/api/scrape_subscriptions_files/<bot_id>")
def get_scrape_subscriptions_files(bot_id):
    bot_path = BASE_DIR / bot_id
    files    = sorted(glob(str(bot_path / "results" / "results_scrape_subscriptions_*.csv")), reverse=True)
    result   = []
    for f in files:
        try:
            with open(f, encoding="utf-8") as fp:
                count = sum(1 for _ in fp) - 1  # minus header
        except Exception:
            count = -1
        result.append({"name": Path(f).name, "count": max(count, 0)})
    return jsonify(result)


@app.route("/api/results/<bot_id>")
def get_results(bot_id):
    bot = next((b for b in BOTS if b["id"] == bot_id), None)
    if not bot:
        return jsonify([])

    all_files = []
    for pattern in bot["results_globs"]:
        all_files.extend(glob(str(BASE_DIR / bot_id / pattern)))

    files = sorted(set(all_files), reverse=True)[:5]

    result = []
    for f in files:
        try:
            with open(f, encoding="utf-8") as fp:
                rows = list(csv.DictReader(fp))
            result.append({
                "name":    Path(f).name,
                "rows":    rows,
                "headers": list(rows[0].keys()) if rows else [],
            })
        except Exception:
            pass

    return jsonify(result)


@app.route("/api/usage")
def get_usage():
    """Agrège logs/runs.jsonl (évènements "start"/"end" des runs réels +
    "backfill" pour l'historique déjà présent sur disque) en KPI par script :
    nombre de runs, succès/erreurs, 1er/dernier run, temps manuel estimé si
    renseigné (voir /api/usage/estimate). Les scripts sans sortie fichier
    (login.py, etc.) apparaissent à 0 tant qu'ils n'ont pas encore tourné depuis
    la mise en place de ce suivi — il n'y a pas d'historique à reprendre pour eux."""
    estimates = _load_manual_estimates()
    stats: dict = {}
    weekly: dict = {}

    if RUNS_LOG.exists():
        with open(RUNS_LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                bot_id, script, event = row.get("bot_id"), row.get("script"), row.get("event")
                if not bot_id or not script:
                    continue
                entry = stats.setdefault(
                    (bot_id, script),
                    {"runs": 0, "success": 0, "error": 0, "first_ts": None, "last_ts": None},
                )
                if event in ("start", "backfill"):
                    entry["runs"] += 1
                    ts = row.get("ts")
                    if ts:
                        if not entry["first_ts"] or ts < entry["first_ts"]:
                            entry["first_ts"] = ts
                        if not entry["last_ts"] or ts > entry["last_ts"]:
                            entry["last_ts"] = ts
                        try:
                            wk = datetime.fromisoformat(ts).strftime("%G-W%V")
                            weekly[wk] = weekly.get(wk, 0) + 1
                        except Exception:
                            pass
                elif event == "end":
                    rc = row.get("rc")
                    if rc == 0:
                        entry["success"] += 1
                    elif rc is not None:
                        entry["error"] += 1

    result_bots  = []
    grand_total  = 0
    for bot in BOTS:
        scripts_out = []
        bot_total   = 0
        for s in bot.get("scripts", []):
            st = stats.get((bot["id"], s["file"]),
                            {"runs": 0, "success": 0, "error": 0, "first_ts": None, "last_ts": None})
            manual_minutes = estimates.get(f'{bot["id"]}::{s["file"]}')
            scripts_out.append({
                "file":           s["file"],
                "name":           s["name"],
                "runs":           st["runs"],
                "success":        st["success"],
                "error":          st["error"],
                "first_run":      st["first_ts"],
                "last_run":       st["last_ts"],
                "manual_minutes": manual_minutes,
                "minutes_saved":  (manual_minutes * st["runs"]) if manual_minutes else None,
            })
            bot_total += st["runs"]
        scripts_out.sort(key=lambda s: s["runs"], reverse=True)
        result_bots.append({
            "bot_id": bot["id"], "bot_name": bot["name"],
            "total_runs": bot_total, "scripts": scripts_out,
        })
        grand_total += bot_total

    weeks_sorted = sorted(weekly.items())[-12:]

    return jsonify({
        "grand_total": grand_total,
        "bots":        result_bots,
        "timeseries":  [{"week": w, "count": c} for w, c in weeks_sorted],
    })


@app.route("/api/usage/estimate", methods=["POST"])
def set_usage_estimate():
    """Enregistre une estimation (minutes/run) pour calculer un temps économisé —
    saisie manuelle par l'utilisateur, jamais devinée automatiquement."""
    data   = request.json or {}
    bot_id = data.get("bot_id")
    script = data.get("script")
    if not bot_id or not script:
        return jsonify({"ok": False, "error": "bot_id/script requis"}), 400

    estimates = _load_manual_estimates()
    key = f"{bot_id}::{script}"
    minutes = data.get("minutes")
    if minutes in (None, ""):
        estimates.pop(key, None)
    else:
        try:
            estimates[key] = float(minutes)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "minutes invalide"}), 400

    _save_manual_estimates(estimates)
    return jsonify({"ok": True})


if __name__ == "__main__":
    print("─────────────────────────────────────────")
    print("✓ Dashboard → http://localhost:5001")
    print("  Ctrl+C pour arrêter")
    print("─────────────────────────────────────────")
    app.run(debug=False, port=5001, threaded=True)
