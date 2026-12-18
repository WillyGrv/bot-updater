# CompanyStatusBot — version locale autonome

Ce dossier contient tout ce qu'il faut pour faire tourner **uniquement** ce script,
sur une autre machine, sans le reste du dashboard ni les autres bots. Le navigateur
s'ouvre en local sur CETTE machine, donc le SSO Okta (Sandbox) fonctionne normalement,
MFA comprise — pas de limitation ici, contrairement à la version web.

## Option A — l'app toute prête (recommandé, pas de Terminal)

`build_app.sh` génère `dist/CompanyStatusBot.app` : une vraie app macOS double-cliquable
qui embarque Python, Flask et le Chromium de Playwright — rien à installer sur la machine
qui la reçoit.

```bash
./build_app.sh
```

Résultat dans `dist/CompanyStatusBot.app` (~550 Mo, à cause de Chromium embarqué). Pour
l'envoyer à quelqu'un : `(cd dist && zip -r -y ../CompanyStatusBot.zip CompanyStatusBot.app)`
puis partage le zip (il n'a besoin de rien installer).

Au premier lancement sur une machine (y compris la tienne si l'app n'a jamais été ouverte),
macOS bloque l'app car elle n'est pas signée par un compte développeur Apple (~99$/an —
on ne l'a pas). Deux cas selon la version de macOS :

- **Message avec un bouton "Ouvrir quand même"** (clic droit sur l'app → Ouvrir) : clique
  dessus, une seule fois, ensuite l'app s'ouvre normalement par double-clic.
- **Message "Élément non ouvert" avec seulement "Placer dans la corbeille" / "Terminé"**
  (macOS Sequoia et plus récent — le clic droit → Ouvrir ne suffit plus) : clique sur
  **Terminé** (surtout pas la corbeille), puis va dans **Réglages Système → Confidentialité
  et sécurité**, descends jusqu'à la section Sécurité — un message *"« CompanyStatusBot » a
  été bloqué..."* y est affiché avec un bouton **Ouvrir quand même** (mot de passe Mac
  demandé). Relance ensuite l'app, une dernière confirmation "Ouvrir" apparaît, puis c'est
  bon définitivement.
- **Alternative plus rapide (Terminal)**, qui marche sur toutes les versions de macOS et
  évite ces allers-retours : avant même d'ouvrir l'app, retire l'attribut de quarantaine
  posé par le téléchargement/zip :
  ```bash
  xattr -cr /chemin/vers/CompanyStatusBot.app
  ```
  L'app s'ouvre alors directement au double-clic, sans aucun message.

Au lancement, une fenêtre s'ouvre avec le même formulaire que l'interface web — remplis-le
et clique **Lancer**, un Chromium visible s'ouvre à côté pour l'automatisation (SSO/MFA
fonctionnent normalement). Les fichiers (`session.json`, `input/data.csv`, `results/`,
`screenshots/`) sont stockés dans `~/CompanyStatusBot/` sur la machine qui exécute l'app
(pas dans ce dossier de dev) — modifie `~/CompanyStatusBot/input/data.csv` pour changer la
liste d'IDs par défaut.

À relancer après toute modification de `app.py` / `bot.py` / `templates/index.html` /
`desktop_launcher.py` pour que l'app embarque le changement.

## Option B — installation manuelle (Terminal)

Fichiers fournis :
- `app.py` + `bot.py` + `templates/index.html` — **interface web locale** (recommandé,
  plus lisible) : un formulaire dans le navigateur à la place du terminal.
- `company_status_updater.py` — le même script, mais en mode terminal (questions posées
  directement dans la console). Fonctionne de façon totalement indépendante de l'interface
  web — utilise celle que tu préfères.
- `login.py` — à lancer une seule fois pour générer `session.json` (Production), utile
  uniquement avec la version terminal (la version web gère la connexion elle-même).
- `requirements.txt` — dépendances Python.
- `input/data.csv` — fichier d'IDs à traiter (modifie-le avec tes propres IDs, ou édite-les
  directement dans l'interface web).

## 1. Installer Python

**Important : utilise une version entre 3.10 et 3.12.** Playwright dépend de `greenlet`,
qui n'a pas encore de version précompilée pour Python 3.13/3.14 (trop récents) — pip
tente alors de le compiler depuis les sources et ça échoue avec une erreur du type
`Failed building wheel for greenlet`. Si `python3 --version` affiche 3.13 ou 3.14,
installe une 3.12 à côté (ça n'enlève rien) :

- **Mac** : vérifie avec `python3 --version` dans le Terminal. Si c'est déjà une 3.10,
  3.11 ou 3.12, rien à faire. Sinon, télécharge l'installeur "macOS 64-bit universal2"
  depuis [python.org/downloads/release/python-3127](https://www.python.org/downloads/release/python-3127/)
  et installe-le normalement — il s'ajoute sous la commande `python3.12`, sans toucher
  à la version existante.
- **Windows** : télécharge et installe Python 3.12 depuis
  [python.org/downloads/release/python-3127](https://www.python.org/downloads/release/python-3127/)
  — coche bien la case "Add python.exe to PATH" pendant l'installation.

## 2. Récupérer ce dossier

Copie l'intégralité de ce dossier `company_status_local/` sur la machine en question
(clé USB, zip envoyé par mail/Slack, `git clone` si tu as accès au repo, etc.).
Garde la structure telle quelle (ne renomme pas les fichiers).

## 3. Ouvrir un terminal dans ce dossier

- **Mac** : clic droit sur le dossier dans le Finder → "Nouveau terminal au dossier"
  (ou ouvre Terminal puis `cd chemin/vers/company_status_local`).
- **Windows** : dans l'explorateur de fichiers, ouvre le dossier, clique dans la barre
  d'adresse, tape `cmd` puis Entrée.

## 4. Créer un environnement virtuel et installer les dépendances

**Mac / Linux :** (remplace `python3` par `python3.12` si `python3 --version` affiche
3.13 ou 3.14 — voir étape 1)
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

**Windows :**
```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

`playwright install chromium` télécharge le navigateur utilisé par le script — à faire
une seule fois (ça prend quelques minutes, ~300 Mo).

## 5. Préparer les IDs à traiter

Ouvre `input/data.csv` avec un éditeur de texte (ou Excel) et remplace le contenu par
tes propres IDs de comptes, un par ligne, sous la colonne `id` :

```
id
358659
358657
```

## 6. Lancer — interface web (recommandé)

```bash
python app.py
```

Le terminal affiche `Ouvre http://127.0.0.1:5050 dans ton navigateur` — ouvre cette
adresse dans Chrome/Safari/Firefox habituel (ce n'est PAS le Chromium automatisé, juste
une page locale sur ta machine, personne d'autre n'y a accès).

Dans la page :
1. Choisis **Environnement** (Production / Sandbox) et **Statut cible**.
2. Si Sandbox : tu peux renseigner email + mot de passe (connexion automatique sans
   Okta), ou laisser vide pour te connecter toi-même.
3. La zone **IDs à traiter** est pré-remplie depuis `input/data.csv` — modifie-la
   directement si besoin (un ID par ligne).
4. Clique **Lancer**.

Un Chromium **visible** s'ouvre alors (pour Prod comme pour Sandbox, s'il n'y a pas déjà
une session valide) :
- Si tu as renseigné email + mot de passe, la connexion est tentée automatiquement.
- Sinon, connecte-toi toi-même dans cette fenêtre (SSO Okta + MFA pour la Sandbox, ou
  email/mot de passe) puis reviens sur la page et clique **« Je suis connecté — continuer »**
  quand un bandeau jaune te le demande.

La progression s'affiche en direct dans la page (zone noire façon terminal), et à la fin
un résumé **✓ Succès : X / Y** apparaît avec un lien pour **télécharger le résultat (CSV)**.

Pour relancer avec d'autres IDs/statut : modifie les champs et reclique **Lancer**, pas
besoin de redémarrer `app.py`. `Ctrl+C` dans le terminal arrête le serveur local.

## 7. Alternative — mode terminal

Si tu préfères rester en ligne de commande, `company_status_updater.py` fait exactement
la même chose avec des questions posées dans le terminal :

```bash
python company_status_updater.py
```

1. **Environnement** : `1` pour Production, `2` pour Sandbox.
2. **Statut cible** : `1` Enregistré, `2` Bloqué, `3` Désactivé.
3. Si Sandbox : un Chromium **visible** s'ouvre sur `admin-qa.payplug.com` — SSO Okta
   (MFA comprise) ou email/mdp directement dans le formulaire, puis tape `o` dans le
   terminal pour confirmer.
4. (Production uniquement, si pas encore fait) lance d'abord `python login.py` une fois
   pour générer `session.json` par connexion manuelle.

Résumé affiché dans le terminal, résultat dans
`results/results_company_status_<date>.csv`.

## Et après ?

- Pour Production comme pour Sandbox, la session est sauvegardée automatiquement
  (`session.json` / `sandbox_session.json`) — les prochains lancements la réutilisent
  tant qu'elle reste active, sans refaire la connexion à chaque fois (que ce soit via
  l'interface web ou le mode terminal : les deux partagent les mêmes fichiers).
- Pour changer à nouveau de compte/statut : modifie `input/data.csv` (ou directement le
  champ IDs de l'interface web) et relance.
- En cas de souci (session expirée, erreur) : relance simplement, une nouvelle
  connexion sera redemandée si besoin.
