"""Générateurs HTML sécurisés (CSP nonce, zéro XSS) pour l'interface web."""

import html
from typing import Any


def render_login_page(
    csp_nonce: str,
    provider_name: str = "Google",
    error_message: str = "",
    config_error: str = "",
) -> str:
    """Génère la page de connexion fédérée OAuth2 / OIDC."""
    safe_nonce = html.escape(csp_nonce, quote=True)
    safe_provider = html.escape(provider_name or "Google", quote=True)
    safe_error = html.escape(error_message, quote=True) if error_message else ""
    safe_config_error = html.escape(config_error, quote=True) if config_error else ""

    alert_html = ""
    if safe_config_error:
        alert_html = (
            f'<div class="alert alert-warn">'
            f"<strong>Configuration requise :</strong> {safe_config_error}"
            f"</div>"
        )
    elif safe_error:
        alert_html = f'<div class="alert alert-error">{safe_error}</div>'

    login_button_html = (
        '<button type="button" class="btn btn-primary btn-disabled" disabled>'
        f"Se connecter avec {safe_provider}</button>"
        if safe_config_error
        else f'<a class="btn btn-primary" href="/auth/login">Se connecter avec {safe_provider}</a>'
    )

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Connexion — gkeep-to-ourgroceries</title>
  <style nonce="{safe_nonce}">
    :root {{
      --bg: #0f172a;
      --card: #1e293b;
      --border: #334155;
      --text: #f8fafc;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-hover: #0ea5e9;
      --danger-bg: rgba(239, 68, 68, 0.14);
      --danger-border: rgba(239, 68, 68, 0.45);
      --danger-text: #fecaca;
      --warn-bg: rgba(245, 158, 11, 0.14);
      --warn-border: rgba(245, 158, 11, 0.45);
      --warn-text: #fde68a;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: radial-gradient(circle at top, #1e293b 0%, var(--bg) 65%);
      color: var(--text);
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 1.5rem;
    }}
    .login-card {{
      width: 100%;
      max-width: 440px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 2rem;
      box-shadow: 0 20px 45px rgba(0, 0, 0, 0.35);
    }}
    .brand {{
      display: inline-flex;
      align-items: center;
      gap: 0.5rem;
      font-size: 0.82rem;
      font-weight: 600;
      color: var(--accent);
      text-transform: uppercase;
      letter-spacing: 0.06em;
      margin-bottom: 0.75rem;
    }}
    h1 {{
      margin: 0 0 0.5rem;
      font-size: 1.5rem;
      font-weight: 700;
    }}
    p {{
      margin: 0 0 1.5rem;
      color: var(--muted);
      line-height: 1.5;
      font-size: 0.95rem;
    }}
    .alert {{
      border-radius: 10px;
      padding: 0.85rem 1rem;
      margin-bottom: 1.25rem;
      font-size: 0.9rem;
      line-height: 1.45;
    }}
    .alert-error {{
      background: var(--danger-bg);
      border: 1px solid var(--danger-border);
      color: var(--danger-text);
    }}
    .alert-warn {{
      background: var(--warn-bg);
      border: 1px solid var(--warn-border);
      color: var(--warn-text);
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 100%;
      padding: 0.85rem 1.2rem;
      border-radius: 10px;
      font-weight: 600;
      font-size: 0.98rem;
      text-decoration: none;
      border: none;
      cursor: pointer;
      transition: background 0.15s ease;
    }}
    .btn-primary {{
      background: var(--accent);
      color: #0f172a;
    }}
    .btn-primary:hover {{
      background: var(--accent-hover);
    }}
    .btn-disabled {{
      background: #334155;
      color: #94a3b8;
      cursor: not-allowed;
    }}
    .foot {{
      margin-top: 1.25rem;
      font-size: 0.8rem;
      color: var(--muted);
      text-align: center;
    }}
  </style>
</head>
<body>
  <main class="login-card">
    <div class="brand">Google Keep &rarr; OurGroceries</div>
    <h1>gkeep-to-ourgroceries</h1>
    <p>Connectez-vous avec un compte autorisé pour superviser vos listes, simuler le matching IA et déclencher la synchronisation.</p>
    {alert_html}
    {login_button_html}
    <div class="foot">Accès protégé par OIDC + PKCE et liste blanche d'adresses e-mail.</div>
  </main>
</body>
</html>
"""


def render_dashboard_page(csp_nonce: str, session: dict[str, Any]) -> str:
    """Génère le tableau de bord interactif sécurisé (CSP nonce, zéro innerHTML non sûr)."""
    safe_nonce = html.escape(csp_nonce, quote=True)
    safe_email = html.escape(str(session.get("email", "")), quote=True)
    safe_name = html.escape(str(session.get("name", "") or session.get("email", "")), quote=True)
    safe_csrf = html.escape(str(session.get("csrf", "")), quote=True)

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="csrf-token" content="{safe_csrf}">
  <title>Tableau de bord — gkeep-to-ourgroceries</title>
  <style nonce="{safe_nonce}">
    :root {{
      --bg: #0b1120;
      --surface: #111827;
      --card: #1e293b;
      --border: #334155;
      --text: #f8fafc;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-hover: #0ea5e9;
      --ok: #22c55e;
      --ok-bg: rgba(34, 197, 94, 0.15);
      --warn: #f59e0b;
      --warn-bg: rgba(245, 158, 11, 0.15);
      --danger: #ef4444;
      --danger-bg: rgba(239, 68, 68, 0.15);
      --info: #818cf8;
      --info-bg: rgba(129, 140, 248, 0.15);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .container {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 1.25rem;
    }}
    .topbar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
      padding: 1rem 1.25rem;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      margin-bottom: 1.25rem;
    }}
    .topbar-title {{
      display: flex;
      flex-direction: column;
    }}
    .topbar-title h1 {{
      margin: 0;
      font-size: 1.25rem;
    }}
    .topbar-title span {{
      color: var(--muted);
      font-size: 0.85rem;
    }}
    .topbar-actions {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.6rem;
    }}
    .user-pill {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 0.35rem 0.85rem;
      font-size: 0.85rem;
      color: var(--text);
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 0.4rem;
      padding: 0.55rem 0.95rem;
      border-radius: 9px;
      border: 1px solid transparent;
      font-weight: 600;
      font-size: 0.88rem;
      cursor: pointer;
      background: var(--card);
      color: var(--text);
      border-color: var(--border);
    }}
    .btn:hover:not(:disabled) {{
      border-color: var(--accent);
    }}
    .btn:disabled {{
      opacity: 0.55;
      cursor: not-allowed;
    }}
    .btn-primary {{
      background: var(--accent);
      color: #0f172a;
      border-color: var(--accent);
    }}
    .btn-primary:hover:not(:disabled) {{
      background: var(--accent-hover);
    }}
    .btn-danger {{
      background: var(--danger-bg);
      color: #fecaca;
      border-color: rgba(239, 68, 68, 0.45);
    }}
    .btn-danger:hover:not(:disabled) {{
      background: rgba(239, 68, 68, 0.28);
    }}
    .stats-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
      gap: 1rem;
      margin-bottom: 1.25rem;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 1.15rem 1.25rem;
    }}
    .card h2 {{
      margin: 0 0 0.75rem;
      font-size: 1.02rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
    }}
    .stat-value {{
      font-size: 1.75rem;
      font-weight: 700;
      margin: 0.25rem 0;
    }}
    .muted {{
      color: var(--muted);
      font-size: 0.88rem;
    }}
    .main-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 1.25rem;
      margin-top: 1.25rem;
    }}
    .stack {{
      display: flex;
      flex-direction: column;
      gap: 1.25rem;
    }}
    .row-actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem;
      align-items: center;
    }}
    .input {{
      flex: 1 1 200px;
      min-width: 0;
      padding: 0.55rem 0.8rem;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--text);
      font-size: 0.92rem;
    }}
    .input-sm {{
      width: 90px;
      flex: 0 0 auto;
    }}
    .badge {{
      display: inline-flex;
      align-items: center;
      padding: 0.18rem 0.55rem;
      border-radius: 999px;
      font-size: 0.76rem;
      font-weight: 600;
      border: 1px solid transparent;
    }}
    .badge-ok {{ background: var(--ok-bg); color: #86efac; border-color: rgba(34, 197, 94, 0.35); }}
    .badge-warn {{ background: var(--warn-bg); color: #fde68a; border-color: rgba(245, 158, 11, 0.35); }}
    .badge-info {{ background: var(--info-bg); color: #c7d2fe; border-color: rgba(129, 140, 248, 0.35); }}
    .badge-err {{ background: var(--danger-bg); color: #fecaca; border-color: rgba(239, 68, 68, 0.35); }}
    .badge-muted {{ background: var(--card); color: var(--muted); border-color: var(--border); }}
    .table-wrap {{
      overflow-x: auto;
      margin-top: 0.9rem;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.87rem;
    }}
    th, td {{
      text-align: left;
      padding: 0.55rem 0.6rem;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    th {{
      color: var(--muted);
      font-weight: 600;
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }}
    .list-box {{
      max-height: 290px;
      overflow-y: auto;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: var(--bg);
      padding: 0.4rem;
      margin-top: 0.75rem;
    }}
    .list-item {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.6rem;
      padding: 0.45rem 0.6rem;
      border-radius: 7px;
      font-size: 0.88rem;
    }}
    .list-item:nth-child(odd) {{
      background: rgba(30, 41, 59, 0.45);
    }}
    .tabs {{
      display: flex;
      gap: 0.4rem;
      margin-bottom: 0.65rem;
    }}
    .tab-btn {{
      padding: 0.35rem 0.75rem;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--muted);
      cursor: pointer;
      font-size: 0.84rem;
      font-weight: 600;
    }}
    .tab-btn.active {{
      background: var(--card);
      color: var(--text);
      border-color: var(--accent);
    }}
    .banner {{
      border-radius: 10px;
      padding: 0.75rem 0.95rem;
      margin-top: 0.85rem;
      font-size: 0.88rem;
      border: 1px solid var(--border);
      background: var(--card);
    }}
    .banner-ok {{ background: var(--ok-bg); border-color: rgba(34, 197, 94, 0.4); color: #dcfce7; }}
    .banner-err {{ background: var(--danger-bg); border-color: rgba(239, 68, 68, 0.4); color: #fee2e2; }}
    .hidden {{ display: none; }}
    .mt-sm {{ margin-top: 0.65rem; }}
  </style>
</head>
<body>
  <div class="container">
    <header class="topbar">
      <div class="topbar-title">
        <h1>gkeep-to-ourgroceries</h1>
        <span>Tableau de bord Google Keep &rarr; OurGroceries</span>
      </div>
      <div class="topbar-actions">
        <span class="user-pill" title="{safe_email}">{safe_name} ({safe_email})</span>
        <button type="button" class="btn" id="btn-refresh">Actualiser</button>
        <button type="button" class="btn btn-danger" id="btn-logout">Déconnexion</button>
      </div>
    </header>

    <section class="stats-grid">
      <article class="card">
        <h2>Google Keep <span id="keep-status-badge" class="badge badge-muted">Chargement...</span></h2>
        <div class="stat-value" id="keep-pending-count">-</div>
        <div class="muted" id="keep-lists-summary">Lecture des listes Keep...</div>
      </article>
      <article class="card">
        <h2>OurGroceries <span id="og-status-badge" class="badge badge-muted">Chargement...</span></h2>
        <div class="stat-value" id="og-counts">-</div>
        <div class="muted" id="og-list-name">Lecture du catalogue...</div>
      </article>
      <article class="card">
        <h2>Moteur &amp; Sécurité <span id="gemini-badge" class="badge badge-muted">-</span></h2>
        <div class="stat-value" id="matching-cutoff">-</div>
        <div class="muted" id="config-summary">Chargement...</div>
      </article>
    </section>

    <section class="card">
      <h2>
        Synchronisation Google Keep &rarr; OurGroceries
        <div class="row-actions">
          <button type="button" class="btn" id="btn-sync-dry">Simuler (Dry-run)</button>
          <button type="button" class="btn btn-primary" id="btn-sync-run">Synchroniser maintenant</button>
        </div>
      </h2>
      <div id="sync-feedback" class="banner hidden"></div>
      <div id="sync-table-wrap" class="table-wrap hidden">
        <table>
          <thead>
            <tr>
              <th>Keep (brut)</th>
              <th>Liste</th>
              <th>OurGroceries</th>
              <th>Action</th>
              <th>Moteur</th>
              <th>Score</th>
              <th>Explication</th>
            </tr>
          </thead>
          <tbody id="sync-results-body"></tbody>
        </table>
      </div>
    </section>

    <div class="main-grid">
      <div class="stack">
        <section class="card">
          <h2>File d'attente Google Keep</h2>
          <div id="keep-error-banner" class="banner banner-err hidden"></div>
          <div id="keep-pending-list" class="list-box"></div>
        </section>

        <section class="card">
          <h2>Bac à sable Matching &amp; Ajout rapide</h2>
          <p class="muted">Testez une commande vocale contre le catalogue OurGroceries + Gemini ou ajoutez directement un article.</p>
          <div class="row-actions">
            <input type="text" id="sandbox-input" class="input" placeholder="Ex : ajoute du lait ou galettes blé noir">
            <button type="button" class="btn" id="btn-test-match">Tester (Sandbox)</button>
            <button type="button" class="btn btn-primary" id="btn-quick-add">Ajouter</button>
          </div>
          <div id="sandbox-result" class="banner hidden"></div>
        </section>
      </div>

      <div class="stack">
        <section class="card">
          <h2>Catalogue OurGroceries</h2>
          <div id="og-error-banner" class="banner banner-err hidden"></div>
          <div class="tabs">
            <button type="button" class="tab-btn active" id="tab-active">Actifs (<span id="tab-active-count">0</span>)</button>
            <button type="button" class="tab-btn" id="tab-crossed">Rayés (<span id="tab-crossed-count">0</span>)</button>
          </div>
          <input type="text" id="og-filter-input" class="input" placeholder="Filtrer les articles OurGroceries...">
          <div id="og-items-list" class="list-box"></div>
        </section>

        <section class="card">
          <h2>Nettoyage des anciens articles rayés</h2>
          <p class="muted">Conserve uniquement les N articles rayés les plus récents dans OurGroceries.</p>
          <div class="row-actions">
            <label for="cleanup-keep-input" class="muted">Conserver :</label>
            <input type="number" id="cleanup-keep-input" class="input input-sm" min="0" value="80">
            <button type="button" class="btn" id="btn-cleanup-preview">Prévisualiser</button>
            <button type="button" class="btn btn-danger hidden" id="btn-cleanup-confirm">Confirmer la suppression</button>
          </div>
          <div id="cleanup-feedback" class="banner hidden"></div>
          <div id="cleanup-preview-list" class="list-box hidden"></div>
        </section>
      </div>
    </div>
  </div>

  <script nonce="{safe_nonce}">
    (function () {{
      const csrfToken = document.querySelector('meta[name="csrf-token"]').getAttribute('content') || '';
      let overviewState = null;
      let activeOgTab = 'active';
      let lastCleanupKeep = 80;

      const ACTION_META = {{
        uncrossed_existing: {{ label: 'Décoché', cls: 'badge-ok' }},
        already_active: {{ label: 'Déjà actif', cls: 'badge-info' }},
        created_new: {{ label: 'Créé', cls: 'badge-warn' }},
      }};

      const ENGINE_META = {{
        exact_local: {{ label: 'Exact local', cls: 'badge-muted' }},
        gemini: {{ label: 'Gemini AI', cls: 'badge-info' }},
        algorithmic_fallback: {{ label: 'Fallback local', cls: 'badge-warn' }},
      }};

      function clearEl(el) {{
        while (el.firstChild) {{
          el.removeChild(el.firstChild);
        }}
      }}

      function makeBadge(text, cls) {{
        const span = document.createElement('span');
        span.className = 'badge ' + cls;
        span.textContent = text;
        return span;
      }}

      function setBanner(el, msg, isError) {{
        el.textContent = msg;
        el.className = 'banner ' + (isError ? 'banner-err' : 'banner-ok');
      }}

      function hideEl(el) {{
        el.classList.add('hidden');
      }}

      async function apiGet(url) {{
        const resp = await fetch(url, {{
          method: 'GET',
          credentials: 'same-origin',
          headers: {{ 'Accept': 'application/json' }},
        }});
        if (resp.status === 401) {{
          window.location.assign('/');
          throw new Error('Session expirée.');
        }}
        const data = await resp.json();
        if (!resp.ok) {{
          throw new Error(data.message || ('HTTP ' + resp.status));
        }}
        return data;
      }}

      async function apiPost(url, payload) {{
        const resp = await fetch(url, {{
          method: 'POST',
          credentials: 'same-origin',
          headers: {{
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-CSRF-Token': csrfToken,
          }},
          body: JSON.stringify(payload || {{}}),
        }});
        if (resp.status === 401) {{
          window.location.assign('/');
          throw new Error('Session expirée.');
        }}
        const data = await resp.json();
        if (!resp.ok) {{
          throw new Error(data.message || ('HTTP ' + resp.status));
        }}
        return data;
      }}

      function renderOgItems() {{
        const box = document.getElementById('og-items-list');
        clearEl(box);
        if (!overviewState || !overviewState.ourgroceries || !overviewState.ourgroceries.ok) {{
          const empty = document.createElement('div');
          empty.className = 'list-item muted';
          empty.textContent = 'Catalogue indisponible.';
          box.appendChild(empty);
          return;
        }}
        const og = overviewState.ourgroceries;
        const sourceItems = activeOgTab === 'active' ? og.active_items : og.crossed_off_items;
        const query = (document.getElementById('og-filter-input').value || '').trim().toLowerCase();
        const filtered = query
          ? sourceItems.filter((it) => String(it.value || '').toLowerCase().includes(query))
          : sourceItems;

        if (!filtered.length) {{
          const empty = document.createElement('div');
          empty.className = 'list-item muted';
          empty.textContent = query ? 'Aucun article ne correspond au filtre.' : 'Aucun article dans cet onglet.';
          box.appendChild(empty);
          return;
        }}

        filtered.forEach((it) => {{
          const row = document.createElement('div');
          row.className = 'list-item';
          const nameSpan = document.createElement('span');
          nameSpan.textContent = it.value || '(sans nom)';
          row.appendChild(nameSpan);
          if (activeOgTab === 'crossed' && it.crossedOffAt) {{
            const ts = Number(it.crossedOffAt);
            if (!Number.isNaN(ts) && ts > 0) {{
              const dateSpan = document.createElement('span');
              dateSpan.className = 'muted';
              const ms = ts > 1e11 ? ts : ts * 1000;
              dateSpan.textContent = new Date(ms).toLocaleDateString('fr-FR');
              row.appendChild(dateSpan);
            }}
          }}
          box.appendChild(row);
        }});
      }}

      function renderOverview(data) {{
        overviewState = data;
        const keep = data.keep || {{}};
        const og = data.ourgroceries || {{}};
        const cfg = data.config || {{}};

        const keepBadge = document.getElementById('keep-status-badge');
        const keepCountEl = document.getElementById('keep-pending-count');
        const keepSummaryEl = document.getElementById('keep-lists-summary');
        const keepErrBanner = document.getElementById('keep-error-banner');
        const keepBox = document.getElementById('keep-pending-list');
        clearEl(keepBox);

        if (keep.ok) {{
          keepBadge.textContent = 'Connecté';
          keepBadge.className = 'badge badge-ok';
          hideEl(keepErrBanner);
          keepCountEl.textContent = String((keep.pending_items || []).length) + ' en attente';
          const listNames = (keep.lists || []).map((l) => l.title + (l.shared ? ' (partagée)' : ''));
          keepSummaryEl.textContent = listNames.length ? listNames.join(' • ') : 'Aucune liste configurée';

          if (!keep.pending_items || !keep.pending_items.length) {{
            const empty = document.createElement('div');
            empty.className = 'list-item muted';
            empty.textContent = 'Aucun article non coché dans Google Keep.';
            keepBox.appendChild(empty);
          }} else {{
            keep.pending_items.forEach((it) => {{
              const row = document.createElement('div');
              row.className = 'list-item';
              const left = document.createElement('span');
              left.textContent = it.title;
              row.appendChild(left);
              row.appendChild(makeBadge(it.keep_note_title || 'Keep', 'badge-muted'));
              keepBox.appendChild(row);
            }});
          }}
        }} else {{
          keepBadge.textContent = 'Erreur';
          keepBadge.className = 'badge badge-err';
          keepCountEl.textContent = 'Erreur';
          keepSummaryEl.textContent = 'Vérifiez GOOGLE_KEEP_*';
          setBanner(keepErrBanner, keep.error || 'Erreur Google Keep', true);
        }}

        const ogBadge = document.getElementById('og-status-badge');
        const ogCountsEl = document.getElementById('og-counts');
        const ogListNameEl = document.getElementById('og-list-name');
        const ogErrBanner = document.getElementById('og-error-banner');

        if (og.ok) {{
          ogBadge.textContent = 'Connecté';
          ogBadge.className = 'badge badge-ok';
          hideEl(ogErrBanner);
          ogCountsEl.textContent = String(og.active_count) + ' actifs / ' + String(og.crossed_off_count) + ' rayés';
          ogListNameEl.textContent = 'Liste : ' + (og.list_name || og.list_id);
          document.getElementById('tab-active-count').textContent = String(og.active_count);
          document.getElementById('tab-crossed-count').textContent = String(og.crossed_off_count);
        }} else {{
          ogBadge.textContent = 'Erreur';
          ogBadge.className = 'badge badge-err';
          ogCountsEl.textContent = 'Erreur';
          ogListNameEl.textContent = 'Vérifiez OG_*';
          setBanner(ogErrBanner, og.error || 'Erreur OurGroceries', true);
        }}
        renderOgItems();

        const gemBadge = document.getElementById('gemini-badge');
        gemBadge.textContent = cfg.gemini_enabled ? 'Gemini actif' : 'Fallback local';
        gemBadge.className = 'badge ' + (cfg.gemini_enabled ? 'badge-info' : 'badge-warn');
        document.getElementById('matching-cutoff').textContent = 'Cutoff ' + String(cfg.match_cutoff ?? 0.75);
        const keepRet = cfg.keep_crossed_off !== null && cfg.keep_crossed_off !== undefined
          ? ('Rétention rayés : ' + cfg.keep_crossed_off)
          : 'Rétention rayés : manuelle';
        const cronText = cfg.cron_secret_configured ? 'CRON protégé' : 'CRON ouvert';
        document.getElementById('config-summary').textContent =
          (cfg.gemini_enabled ? cfg.gemini_model : 'Sans clé Gemini') + ' • ' + keepRet + ' • ' + cronText;

        if (cfg.keep_crossed_off !== null && cfg.keep_crossed_off !== undefined) {{
          document.getElementById('cleanup-keep-input').value = String(cfg.keep_crossed_off);
        }}
      }}

      async function loadOverview() {{
        const refreshBtn = document.getElementById('btn-refresh');
        refreshBtn.disabled = true;
        try {{
          const data = await apiGet('/api/web/overview');
          renderOverview(data);
        }} catch (err) {{
          const syncFeedback = document.getElementById('sync-feedback');
          setBanner(syncFeedback, err.message || 'Erreur lors du chargement.', true);
        }} finally {{
          refreshBtn.disabled = false;
        }}
      }}

      function renderSyncResults(payload) {{
        const feedback = document.getElementById('sync-feedback');
        const wrap = document.getElementById('sync-table-wrap');
        const tbody = document.getElementById('sync-results-body');
        clearEl(tbody);

        const prefix = payload.dry_run ? '[Simulation] ' : '';
        setBanner(feedback, prefix + (payload.message || 'Terminé.'), false);

        const items = payload.items || [];
        if (!items.length) {{
          hideEl(wrap);
          return;
        }}
        wrap.classList.remove('hidden');

        items.forEach((it) => {{
          const tr = document.createElement('tr');
          const act = ACTION_META[it.action] || {{ label: it.action || '-', cls: 'badge-muted' }};
          const eng = ENGINE_META[it.matching_engine] || {{ label: it.matching_engine || '-', cls: 'badge-muted' }};

          const tdRaw = document.createElement('td');
          tdRaw.textContent = it.raw_title || '';
          const tdList = document.createElement('td');
          tdList.textContent = it.keep_note_title || '-';
          const tdOg = document.createElement('td');
          tdOg.textContent = it.ourgroceries_name || '';
          const tdAct = document.createElement('td');
          tdAct.appendChild(makeBadge(act.label, act.cls));
          const tdEng = document.createElement('td');
          tdEng.appendChild(makeBadge(eng.label, eng.cls));
          const tdScore = document.createElement('td');
          tdScore.textContent = String(it.similarity_score ?? '-');
          const tdReason = document.createElement('td');
          tdReason.textContent = it.reason || '';

          tr.appendChild(tdRaw);
          tr.appendChild(tdList);
          tr.appendChild(tdOg);
          tr.appendChild(tdAct);
          tr.appendChild(tdEng);
          tr.appendChild(tdScore);
          tr.appendChild(tdReason);
          tbody.appendChild(tr);
        }});
      }}

      async function runSync(dryRun) {{
        const btnDry = document.getElementById('btn-sync-dry');
        const btnRun = document.getElementById('btn-sync-run');
        const feedback = document.getElementById('sync-feedback');
        btnDry.disabled = true;
        btnRun.disabled = true;
        setBanner(feedback, dryRun ? 'Simulation en cours...' : 'Synchronisation en cours...', false);
        try {{
          const res = await apiPost('/api/web/sync', {{ dry_run: dryRun }});
          renderSyncResults(res);
          await loadOverview();
        }} catch (err) {{
          setBanner(feedback, err.message || 'Erreur de synchronisation.', true);
        }} finally {{
          btnDry.disabled = false;
          btnRun.disabled = false;
        }}
      }}

      async function runSandbox(isQuickAdd) {{
        const input = document.getElementById('sandbox-input');
        const btnTest = document.getElementById('btn-test-match');
        const btnAdd = document.getElementById('btn-quick-add');
        const box = document.getElementById('sandbox-result');
        const text = (input.value || '').trim();
        if (!text) {{
          setBanner(box, 'Saisissez un article avant de lancer.', true);
          return;
        }}
        btnTest.disabled = true;
        btnAdd.disabled = true;
        try {{
          const endpoint = isQuickAdd ? '/api/web/quick-add' : '/api/web/test-match';
          const res = await apiPost(endpoint, {{ text: text }});
          clearEl(box);
          box.className = 'banner banner-ok';
          const act = ACTION_META[res.action] || {{ label: res.action, cls: 'badge-muted' }};
          const eng = ENGINE_META[res.matching_engine] || {{ label: res.matching_engine, cls: 'badge-muted' }};

          const line1 = document.createElement('div');
          const strong = document.createElement('strong');
          strong.textContent = (isQuickAdd ? 'Appliqué : ' : 'Simulation : ') + res.ourgroceries_name + ' ';
          line1.appendChild(strong);
          line1.appendChild(makeBadge(act.label, act.cls));
          line1.appendChild(document.createTextNode(' '));
          line1.appendChild(makeBadge(eng.label + ' (' + res.similarity_score + ')', eng.cls));

          const line2 = document.createElement('div');
          line2.className = 'muted mt-sm';
          line2.textContent = res.reason || '';

          box.appendChild(line1);
          box.appendChild(line2);
          if (isQuickAdd) {{
            input.value = '';
            await loadOverview();
          }}
        }} catch (err) {{
          setBanner(box, err.message || 'Erreur matching.', true);
        }} finally {{
          btnTest.disabled = false;
          btnAdd.disabled = false;
        }}
      }}

      async function runCleanup(dryRun) {{
        const keepInput = document.getElementById('cleanup-keep-input');
        const btnPrev = document.getElementById('btn-cleanup-preview');
        const btnConf = document.getElementById('btn-cleanup-confirm');
        const feedback = document.getElementById('cleanup-feedback');
        const listBox = document.getElementById('cleanup-preview-list');

        const keepCount = Number.parseInt(keepInput.value, 10);
        if (Number.isNaN(keepCount) || keepCount < 0) {{
          setBanner(feedback, 'Saisissez un nombre >= 0.', true);
          return;
        }}

        btnPrev.disabled = true;
        btnConf.disabled = true;
        try {{
          const res = await apiPost('/api/web/cleanup', {{ keep: keepCount, dry_run: dryRun }});
          clearEl(listBox);
          if (dryRun) {{
            lastCleanupKeep = keepCount;
            if (res.delete_count === 0) {{
              setBanner(feedback, 'Rien à supprimer (' + res.total_crossed_off + ' rayés <= ' + keepCount + ').', false);
              hideEl(listBox);
              hideEl(btnConf);
            }} else {{
              setBanner(
                feedback,
                res.delete_count + ' ancien(s) article(s) rayé(s) à supprimer (sur ' + res.total_crossed_off + ', ' + res.kept_count + ' conservés).',
                false
              );
              listBox.classList.remove('hidden');
              (res.items_to_delete || []).forEach((it) => {{
                const row = document.createElement('div');
                row.className = 'list-item';
                const nameSpan = document.createElement('span');
                nameSpan.textContent = it.value || '(sans nom)';
                row.appendChild(nameSpan);
                listBox.appendChild(row);
              }});
              btnConf.textContent = 'Confirmer la suppression (' + res.delete_count + ')';
              btnConf.classList.remove('hidden');
            }}
          }} else {{
            setBanner(feedback, res.delete_count + ' ancien(s) article(s) rayé(s) supprimé(s).', false);
            hideEl(listBox);
            hideEl(btnConf);
            await loadOverview();
          }}
        }} catch (err) {{
          setBanner(feedback, err.message || 'Erreur lors du nettoyage.', true);
        }} finally {{
          btnPrev.disabled = false;
          btnConf.disabled = false;
        }}
      }}

      document.getElementById('btn-refresh').addEventListener('click', loadOverview);
      document.getElementById('btn-logout').addEventListener('click', async () => {{
        try {{
          await apiPost('/auth/logout', {{}});
        }} finally {{
          window.location.assign('/');
        }}
      }});
      document.getElementById('btn-sync-dry').addEventListener('click', () => runSync(true));
      document.getElementById('btn-sync-run').addEventListener('click', () => runSync(false));
      document.getElementById('btn-test-match').addEventListener('click', () => runSandbox(false));
      document.getElementById('btn-quick-add').addEventListener('click', () => runSandbox(true));
      document.getElementById('sandbox-input').addEventListener('keydown', (e) => {{
        if (e.key === 'Enter') {{
          e.preventDefault();
          runSandbox(false);
        }}
      }});
      document.getElementById('tab-active').addEventListener('click', () => {{
        activeOgTab = 'active';
        document.getElementById('tab-active').classList.add('active');
        document.getElementById('tab-crossed').classList.remove('active');
        renderOgItems();
      }});
      document.getElementById('tab-crossed').addEventListener('click', () => {{
        activeOgTab = 'crossed';
        document.getElementById('tab-crossed').classList.add('active');
        document.getElementById('tab-active').classList.remove('active');
        renderOgItems();
      }});
      document.getElementById('og-filter-input').addEventListener('input', renderOgItems);
      document.getElementById('btn-cleanup-preview').addEventListener('click', () => runCleanup(true));
      document.getElementById('btn-cleanup-confirm').addEventListener('click', () => {{
        runCleanup(false);
      }});

      loadOverview();
    }})();
  </script>
</body>
</html>
"""
