# gkeep-to-ourgroceries

Pont de synchronisation serverless (**Google Keep → OurGroceries**) hébergé gratuitement sur **Vercel**, déclenché par **cron-job.org** et doté d'une **interface web sécurisée (OAuth2 / OIDC)**.

Il permet de parler naturellement à **Gemini for Home / Google Home** (*« Hey Google, ajoute du lait à ma liste de courses »*) et de retrouver automatiquement ses articles dans **OurGroceries**, sans créer de doublons grâce à un **matching intelligent par IA (Gemini Flash)** — avec repli automatique sur un nettoyage syntaxique et Fuzzy Matching français — sur les articles existants (actifs ou barrés) de la liste cible.

---

## Architecture

```text
[Gemini for Home / Google Home]
       │ (Vocal : "Ajoute du lait à ma liste de courses")
       ▼
[Google Keep] (Une ou plusieurs listes tampon, personnelles ou partagées)
       │
       ▼  (Toutes les 5 min via cron-job.org -> GET /api/sync)
[Vercel Serverless Function (Python)]
  1. Lit les articles non cochés des listes Google Keep configurées via gkeepapi
     (S'arrête immédiatement s'il n'y a aucun article : 0 appel Gemini à vide)
  2. Réconciliation intelligente via Gemini Flash (gratuit Google AI Studio)
     avec les éléments présents (actifs ou barrés) de la liste cible OurGroceries :
     • Associe marques/variantes habituelles ("Lait" -> "Lait Lactel") et synonymes
     • Fallback automatique sur le Fuzzy Matching local (mots-clés, accents, pluriels)
     • Match barré   -> Décoche l'article existant (conserve sa catégorie)
     • Match actif   -> Ignore (évite les doublons)
     • Aucun match   -> Crée le nouvel article (avec auto-catégorisation)
  3. Coche les articles synchronisés dans Google Keep
       │
       ▼
[Application OurGroceries]
```

Une interface web accessible sur `/` (`api/web.py`) permet également de superviser les listes, simuler/déclencher la synchronisation, tester le matching et nettoyer les anciens articles rayés après connexion OIDC.

---

## Structure du projet

```text
├── api/
│   ├── sync.py                  # Point d'entrée Serverless Vercel (/api/sync, protégé par CRON_SECRET)
│   └── web.py                   # Point d'entrée Serverless Vercel (UI web, OIDC /auth/*, /api/web/*)
├── gkeep_to_ourgroceries/
│   ├── auth.py                  # Authentification OIDC (PKCE, JWKS, liste blanche), sessions & CSRF
│   ├── config.py                # Chargement des variables d'environnement et constantes
│   ├── keep.py                  # Client Google Keep, listes partagées et reprise sur conflit
│   ├── matching.py              # Nettoyage syntaxique, Fuzzy Matching FR et client Gemini
│   ├── sync_service.py          # Orchestration de la synchronisation et services web
│   └── web_ui.py                # Pages HTML/CSS/JS sécurisées (CSP nonce, zéro XSS)
├── scripts/
│   ├── setup_wizard.py          # Assistant interactif local (Google Keep + OurGroceries + Gemini)
│   ├── cleanup_crossed_off.py   # Utilitaire CLI de purge des anciens articles rayés OurGroceries
│   └── run_web_local.py         # Serveur HTTP local pour tester l'interface web et le login OIDC
├── tests/
│   ├── test_keep_lists.py       # Tests unitaires multi-listes Keep, partage et orchestration
│   ├── test_matching.py         # Tests unitaires du Fuzzy Matching français
│   └── test_web_auth.py         # Tests unitaires OIDC, liste blanche, CSRF, sécurité HTTP et web API
├── .env.example                 # Modèle des variables d'environnement
├── pyproject.toml               # Configuration Python
├── requirements.txt             # Dépendances Python installées par Vercel
└── vercel.json                  # Configuration Vercel (fonctions & réécritures)
```

---

## Guide d'installation pas à pas

### Étape 1 : Lancer l'assistant local (`setup_wizard.py`)

Aucun projet Google Cloud ni écran de consentement OAuth2 n'est nécessaire pour Google Keep lui-même.
Sur votre ordinateur (Python 3.11+), exécutez :

```bash
pip install -r requirements.txt gpsoauth
python scripts/setup_wizard.py
```

L'assistant vous guide pas à pas pour :
1. **Google Keep (`GOOGLE_KEEP_EMAIL`, `GOOGLE_KEEP_MASTER_TOKEN`, `GOOGLE_KEEP_NOTE_ID`)** :
   - Ouvrir `https://accounts.google.com/EmbeddedSetup` dans votre navigateur.
   - Récupérer une seule fois le cookie `oauth_token` (`F12 > Application > Cookies > https://accounts.google.com > oauth_token`) et le convertir automatiquement en Master Token permanent (`aas_et/...`).
   - Afficher toutes vos listes Google Keep — **personnelles comme partagées avec votre compte** — (avec le nombre d'articles cochés / non cochés) et en sélectionner **une ou plusieurs** (ex. `1,2`).
2. **OurGroceries (`OG_USERNAME`, `OG_PASSWORD`, `OG_LIST_ID`)** :
   - Se connecter à votre compte et choisir la liste cible OurGroceries.
3. **Gemini AI (`GEMINI_API_KEY`)** *(recommandé, gratuit)* :
   - Renseigner et tester votre clé gratuite générée sur [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
4. **Sécurité (`CRON_SECRET`)** :
   - Générer (ou conserver) un jeton secret et afficher le récapitulatif des variables à copier dans Vercel.

> [!IMPORTANT]
> **Sécurité du Master Token Google Keep**
> Le Master Token (`aas_et/...`) offre un accès très large au compte Google concerné (équivalent à une session mobile connectée) : ne le partagez jamais et ne commitez jamais votre fichier `.env`.
>
> **Bonne pratique recommandée :** créez un **compte Google secondaire dédié** uniquement à cette synchronisation, générez son Master Token, puis partagez simplement votre liste de courses Google Keep depuis votre compte principal vers ce compte secondaire.

---

### Étape 2 : Déployer sur Vercel

1. Poussez les fichiers sur votre dépôt GitHub :
   ```bash
   git add .
   git commit -m "feat: initial gkeep-to-ourgroceries setup"
   git push origin main
   ```
2. Connectez-vous sur [Vercel](https://vercel.com/) → **Settings > Environment Variables** de votre projet (ou lors d'un import **Add New... > Project**), et ajoutez les variables affichées par l'assistant :

| Variable | Description |
| :--- | :--- |
| `GOOGLE_KEEP_EMAIL` | Adresse e-mail du compte Google Keep |
| `GOOGLE_KEEP_MASTER_TOKEN` | Master Token permanent (`aas_et/...`) généré par `setup_wizard.py` |
| `GOOGLE_KEEP_NOTE_ID` | Un ou plusieurs IDs (ou titres exacts) de listes Google Keep séparés par des virgules (ex. `id1,id2`), y compris des listes partagées avec ce compte |
| `OG_USERNAME` | Adresse e-mail de votre compte OurGroceries |
| `OG_PASSWORD` | Mot de passe OurGroceries |
| `OG_LIST_ID` | ID de la liste de courses OurGroceries cible |
| `GEMINI_API_KEY` | *(Recommandé, gratuit)* Clé Google AI Studio pour le matching intelligent |
| `GEMINI_MODEL` | *(Optionnel)* Modèle Gemini utilisé (défaut : `gemini-3.5-flash-lite`) |
| `CRON_SECRET` | Jeton secret protégeant l'endpoint `/api/sync` |
| `MATCH_CUTOFF` | *(Optionnel)* Seuil de similarité de secours entre `0.0` et `1.0` (défaut : `0.75`) |
| `OG_KEEP_CROSSED_OFF` | *(Optionnel)* Nombre maximal d'articles rayés récents à conserver dans OurGroceries (désactivé par défaut) |

3. Déployez le projet sur Vercel.

---

### Étape 3 : Tester et automatiser avec cron-job.org

#### Test manuel via `curl`
Une fois déployé sur Vercel, ajoutez un article dans votre liste Google Keep (ou demandez à Google Home) puis testez en mode simulation `dry_run=1` (en passant le secret dans le header HTTP) :
```bash
curl -H "Authorization: Bearer VOTRE_CRON_SECRET" "https://VOTRE-PROJET.vercel.app/api/sync?dry_run=1"
```
Puis en conditions réelles (cochera l'article dans Keep et le poussera dans OurGroceries) :
```bash
curl -H "Authorization: Bearer VOTRE_CRON_SECRET" "https://VOTRE-PROJET.vercel.app/api/sync"
```

#### Automatisation toutes les 5 minutes sur cron-job.org
1. Créez un compte gratuit sur [cron-job.org](https://cron-job.org/).
2. Cliquez sur **Create Cronjob** :
   - **Title** : `Sync Google Keep to OurGroceries`
   - **URL** : `https://VOTRE-PROJET.vercel.app/api/sync`
   - **Execution schedule** : Every **5 minutes**
3. Dans l'onglet **Advanced** → **Headers**, ajoutez :
   - Key : `Authorization`
   - Value : `Bearer VOTRE_CRON_SECRET`
   *(ou bien Key : `X-Cron-Secret`, Value : `VOTRE_CRON_SECRET`)*
4. Cliquez sur **Create**.

---

## Interface Web & Authentification OAuth2 / OIDC

L'application expose sur `/` un tableau de bord web protégé par authentification fédérée **OIDC** (Google par défaut, ou tout IdP OIDC standard) et liste blanche stricte d'adresses e-mail.

### Fonctionnalités de l'interface web
- **Supervision en direct** : état et file d'attente des listes Google Keep, catalogue OurGroceries filtrable (onglets *Actifs* et *Rayés*), et statut du moteur IA.
- **Simulation (`Dry-run`) & Synchronisation manuelle** : déclenchement en un clic avec tableau détaillé des correspondances (moteur utilisé, score et explication).
- **Bac à sable Matching (Sandbox)** : testez n'importe quelle phrase dictée contre le catalogue OurGroceries + Gemini sans rien modifier.
- **Ajout rapide** : ajoutez ou réactivez directement un article dans OurGroceries en profitant du même smart matching anti-doublons.
- **Nettoyage des articles rayés** : prévisualisation puis confirmation de la suppression des anciens articles rayés au-delà des `N` plus récents.

### Configuration OAuth2 avec Google Cloud Console (exemple IdP Google)
1. Ouvrez [Google Cloud Console → APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials).
2. Configurez l'**écran de consentement OAuth** (ex. type *Externe*, scopes `openid`, `email`, `profile`, en ajoutant vos utilisateurs testeurs si l'app reste en mode *Testing*).
3. Créez des identifiants **OAuth client ID** → type **Web application**.
4. Dans **Authorized redirect URIs**, ajoutez :
   - En production Vercel : `https://VOTRE-PROJET.vercel.app/auth/callback`
   - En test local : `http://localhost:8000/auth/callback`
5. Générez un `SESSION_SECRET` aléatoire (au moins 32 caractères) :
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
6. Ajoutez les variables dans `.env` (en local) et dans **Vercel → Settings > Environment Variables** :

| Variable | Description |
| :--- | :--- |
| `OAUTH_CLIENT_ID` | Client ID OAuth2 / OIDC |
| `OAUTH_CLIENT_SECRET` | Client Secret OAuth2 / OIDC |
| `OAUTH_ALLOWED_EMAILS` | Adresses e-mail autorisées séparées par des virgules (ex. `vous@gmail.com,partenaire@gmail.com`). **Fail-closed** : si vide ou absente, tout accès est bloqué. |
| `SESSION_SECRET` | Secret aléatoire (>= 32 caractères) signant les cookies de session |
| `OAUTH_ISSUER_URL` | *(Optionnel)* URL de l'émetteur OIDC (défaut : `https://accounts.google.com` ; compatible Authentik, Keycloak, Entra ID, Auth0, etc.) |
| `OAUTH_PROVIDER_NAME` | *(Optionnel)* Libellé affiché sur le bouton de connexion (défaut : `Google`) |
| `APP_BASE_URL` | *(Optionnel)* URL canonique de l'application (ex. `https://VOTRE-PROJET.vercel.app` ; auto-détectée sur Vercel via `VERCEL_URL` ou définie à `http://localhost:8000` par le lanceur local) |
| `SESSION_TTL_SECONDS` | *(Optionnel)* Durée de session en secondes (défaut : `43200`, soit 12 h ; bornée entre 300 s et 7 jours) |

### Mesures de sécurité appliquées
- **Authorization Code Flow + PKCE (`S256`)**, avec `state` et `nonce` stockés dans un cookie temporaire signé `HttpOnly`.
- **Validation cryptographique de l'`id_token`** via les clés JWKS de l'IdP (algorithmes asymétriques uniquement : `RS*`/`ES*`, rejet strict de `none`/`HS*`) et vérification stricte `email_verified === true`.
- **Liste blanche fail-closed avec révocation immédiate** : `OAUTH_ALLOWED_EMAILS` est re-vérifiée à chaque requête (retirer un e-mail révoque immédiatement sa session).
- **Cookies durcis** : `__Host-gkeep_session` et `__Host-gkeep_oauth` en HTTPS (`HttpOnly`, `Secure`, `SameSite=Lax`, HMAC-SHA256 à clés dérivées par domaine).
- **Protection CSRF** sur toutes les routes `POST` (`X-CSRF-Token` + contrôle `Origin` et `Sec-Fetch-Site`).
- **En-têtes HTTP stricts** : `Content-Security-Policy` avec `nonce` par requête (`frame-ancestors 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, et `HSTS` en HTTPS.
- **Isolation** : `/api/sync` reste exclusivement protégé par `CRON_SECRET` pour `cron-job.org`, et aucun secret serveur n'est transmis au navigateur.

### Tester l'interface web en local

```bash
python scripts/run_web_local.py
```

Puis ouvrez [http://localhost:8000](http://localhost:8000).

---

## Nettoyage des articles rayés OurGroceries

À force d'utilisation, l'historique des articles rayés dans OurGroceries s'accumule (ce qui augmente la taille du catalogue envoyé à Gemini). Trois options permettent de ne conserver que les **N articles les plus récemment rayés** :

- **Via l'interface web** : panneau *Nettoyage des anciens articles rayés* (prévisualisation + confirmation).
- **Via le script CLI local (`scripts/cleanup_crossed_off.py`)** :
  ```bash
  # Aperçu sans suppression (conserve les 80 plus récents par défaut)
  python scripts/cleanup_crossed_off.py --dry-run

  # Suppression interactive en conservant les 80 plus récents
  python scripts/cleanup_crossed_off.py --keep 80

  # Suppression sans confirmation
  python scripts/cleanup_crossed_off.py --keep 80 --yes
  ```
- **Automatiquement lors de `/api/sync`** :
  - Définissez `OG_KEEP_CROSSED_OFF=80` dans les variables d'environnement Vercel pour l'appliquer à chaque synchronisation, **ou** passez le paramètre d'URL ponctuellement :
    ```bash
    curl -H "Authorization: Bearer VOTRE_CRON_SECRET" "https://VOTRE-PROJET.vercel.app/api/sync?keep_crossed_off=80&dry_run=1"
    ```

---

## Tests unitaires

Les tests fonctionnent hors ligne, sans identifiants Google ni OurGroceries :

```bash
python -m unittest discover -s tests -v
```
