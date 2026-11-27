"""Client Google Keep, résolution des listes (personnelles et partagées) et synchronisation."""

import re
from typing import Any
from urllib.parse import unquote

from gkeep_to_ourgroceries.config import get_env_clean

try:
    import gkeepapi
except ImportError:  # Permet d'exécuter les tests unitaires sans gkeepapi installé
    gkeepapi = None

# Cache en mémoire du client Google Keep pour les exécutions successives ("Warm Container")
_KEEP_CACHE: dict[str, Any] = {
    "email": None,
    "master_token": None,
    "client": None,
}

KEEP_NOTE_URL_RE = re.compile(
    r"^https?://keep\.google\.com/(?:u/\d+/)?#[a-z]+/([^/?#]+)",
    re.IGNORECASE,
)


def parse_keep_note_ids(raw_value: str) -> list[str]:
    """
    Découpe GOOGLE_KEEP_NOTE_ID en liste d'identifiants/titres normalisés
    (séparés par virgules ou retours à la ligne, avec prise en charge des URL Keep).
    """
    if not raw_value:
        return []

    identifiers: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,\r\n]+", raw_value):
        token = part.strip()
        if len(token) >= 2 and (
            (token[0] == '"' and token[-1] == '"')
            or (token[0] == "'" and token[-1] == "'")
        ):
            token = token[1:-1].strip()
        if not token:
            continue

        url_match = KEEP_NOTE_URL_RE.match(token)
        if url_match:
            token = unquote(url_match.group(1)).strip()

        if token and token not in seen:
            seen.add(token)
            identifiers.append(token)

    return identifiers


def describe_keep_note_sharing(note: Any, current_email: str = "") -> dict[str, Any]:
    """Analyse l'état de partage (propriétaire, collaborateurs) d'une note Google Keep."""
    collaborators = getattr(note, "collaborators", None)
    current_norm = current_email.strip().lower()

    all_emails: list[str] = []
    seen_emails: set[str] = set()
    owner_email: str | None = None
    current_role: str | None = None

    if collaborators is not None:
        all_fn = getattr(collaborators, "all", None)
        if callable(all_fn):
            try:
                entries = all_fn()
            except Exception:
                entries = []
            for entry in entries or []:
                email_str = (
                    entry.strip()
                    if isinstance(entry, str)
                    else (getattr(entry, "email", "") or "").strip()
                )
                if email_str and email_str.lower() not in seen_emails:
                    seen_emails.add(email_str.lower())
                    all_emails.append(email_str)

        raw_collab_map = getattr(collaborators, "_collaborators", None)
        if isinstance(raw_collab_map, dict):
            for raw_email, role in raw_collab_map.items():
                email_str = (
                    raw_email.strip()
                    if isinstance(raw_email, str)
                    else (getattr(raw_email, "email", "") or "").strip()
                )
                if not email_str:
                    continue
                role_val = getattr(role, "value", role)
                if role_val == "O" and owner_email is None:
                    owner_email = email_str
                if current_norm and email_str.lower() == current_norm:
                    current_role = str(role_val) if role_val is not None else None
                if not callable(all_fn) and role_val in ("O", "W", "A"):
                    if email_str.lower() not in seen_emails:
                        seen_emails.add(email_str.lower())
                        all_emails.append(email_str)

    other_collaborators = [
        email for email in all_emails if not current_norm or email.lower() != current_norm
    ]
    shared_with_me = bool(
        (owner_email and current_norm and owner_email.lower() != current_norm)
        or current_role == "W"
    )
    shared = bool(shared_with_me or other_collaborators)

    return {
        "shared": shared,
        "shared_with_me": shared_with_me,
        "owner": owner_email,
        "collaborators": all_emails,
        "other_collaborators": other_collaborators,
    }


def format_keep_note_summary(note: Any, current_email: str = "") -> str:
    """Formate une note Google Keep pour les messages d'erreur et de diagnostic."""
    title = (getattr(note, "title", "") or "").strip() or "(sans titre)"
    sharing = describe_keep_note_sharing(note, current_email=current_email)
    tags: list[str] = []
    if sharing["shared_with_me"]:
        if sharing["owner"]:
            tags.append(f"[partagée par {sharing['owner']}]")
        else:
            tags.append("[partagée avec vous]")
    elif sharing["other_collaborators"]:
        tags.append(f"[partagée avec {', '.join(sharing['other_collaborators'])}]")
    if getattr(note, "archived", False):
        tags.append("[archivée]")
    tag_str = f" {' '.join(tags)}" if tags else ""
    return f"'{title}'{tag_str} (id={getattr(note, 'id', '?')})"


def resolve_keep_notes(
    keep: Any,
    identifiers: list[str],
    current_email: str = "",
) -> list[Any]:
    """
    Résout une liste d'identifiants Google Keep (id, server_id ou titre exact)
    en objets List dédupliqués, incluant les listes partagées avec le compte.
    """
    all_notes = [
        n
        for n in keep.all()
        if not getattr(n, "trashed", False) and not getattr(n, "deleted", False)
    ]
    by_id: dict[str, Any] = {}
    by_server_id: dict[str, Any] = {}
    for note in all_notes:
        nid = getattr(note, "id", None)
        if nid:
            by_id[nid] = note
        sid = getattr(note, "server_id", None)
        if sid:
            by_server_id[sid] = note

    resolved: list[Any] = []
    seen_resolved_ids: set[str] = set()
    non_checklists: list[Any] = []
    seen_non_checklist_ids: set[str] = set()
    missing: list[str] = []

    def _record_candidate(candidate: Any) -> None:
        cid = getattr(candidate, "id", None)
        if not hasattr(candidate, "unchecked"):
            if cid is None or cid not in seen_non_checklist_ids:
                if cid is not None:
                    seen_non_checklist_ids.add(cid)
                non_checklists.append(candidate)
            return
        if cid is None or cid not in seen_resolved_ids:
            if cid is not None:
                seen_resolved_ids.add(cid)
            resolved.append(candidate)

    for ident in identifiers:
        candidate = by_id.get(ident) or by_server_id.get(ident)
        if candidate is None and hasattr(keep, "get"):
            fetched = keep.get(ident)
            if (
                fetched is not None
                and not getattr(fetched, "trashed", False)
                and not getattr(fetched, "deleted", False)
            ):
                candidate = fetched

        if candidate is not None:
            _record_candidate(candidate)
            continue

        ident_lower = ident.strip().lower()
        title_matches = [
            n
            for n in all_notes
            if (getattr(n, "title", "") or "").strip().lower() == ident_lower
        ]
        if not title_matches:
            missing.append(ident)
            continue

        checklist_matches = [n for n in title_matches if hasattr(n, "unchecked")]
        if not checklist_matches:
            for n in title_matches:
                _record_candidate(n)
            continue

        active_matches = [
            n for n in checklist_matches if not getattr(n, "archived", False)
        ]
        chosen = active_matches if active_matches else checklist_matches
        for n in chosen:
            _record_candidate(n)

    if non_checklists:
        bad = ", ".join(
            f"'{getattr(n, 'title', '') or '(sans titre)'}' (id={getattr(n, 'id', '?')})"
            for n in non_checklists
        )
        raise ValueError(
            f"La ou les notes Google Keep suivantes ne sont pas des listes à cases à cocher : {bad}."
        )

    if missing:
        available = ", ".join(
            format_keep_note_summary(n, current_email=current_email)
            for n in all_notes
        ) or "aucune note trouvée"
        missing_str = ", ".join(f"'{m}'" for m in missing)
        raise ValueError(
            f"GOOGLE_KEEP_NOTE_ID : liste(s) introuvable(s) dans Google Keep ({missing_str}). "
            f"Notes disponibles : {available}"
        )

    return resolved


def collect_keep_pending_items(
    keep_notes: list[Any],
    current_email: str = "",
) -> tuple[list[dict], list[dict]]:
    """Extrait tous les articles non cochés et les métadonnées des listes Keep résolues."""
    pending_items: list[dict] = []
    keep_lists_meta: list[dict] = []

    for note in keep_notes:
        if not hasattr(note, "unchecked"):
            raise ValueError(
                f"La note Google Keep '{getattr(note, 'title', getattr(note, 'id', '?'))}' "
                "n'est pas une liste à cases à cocher."
            )

        note_title = (getattr(note, "title", "") or "").strip() or "(sans titre)"
        note_server_id = getattr(note, "server_id", None)
        sharing = describe_keep_note_sharing(note, current_email=current_email)

        note_pending: list[dict] = []
        for item in note.unchecked:
            text = (getattr(item, "text", "") or "").strip()
            if not text:
                continue
            note_pending.append(
                {
                    "id": item.id,
                    "title": text,
                    "keep_note_id": note.id,
                    "keep_note_server_id": note_server_id,
                    "keep_note_title": note_title,
                    "keep_item_server_id": getattr(item, "server_id", None),
                    "_keep_item": item,
                    "_keep_note": note,
                }
            )

        pending_items.extend(note_pending)
        meta: dict[str, Any] = {
            "id": note.id,
            "title": note_title,
            "shared": sharing["shared"],
            "shared_with_me": sharing["shared_with_me"],
            "unchecked_count": len(note_pending),
        }
        if sharing["owner"]:
            meta["owner"] = sharing["owner"]
        keep_lists_meta.append(meta)

    return pending_items, keep_lists_meta


def _apply_keep_item_checked(keep_item: Any, keep_note: Any = None) -> None:
    """Coche un article Google Keep en veillant à renseigner parent_server_id (listes partagées)."""
    if keep_note is not None:
        note_server_id = getattr(keep_note, "server_id", None)
        if note_server_id and getattr(keep_item, "parent_server_id", None) is None:
            keep_item.parent_server_id = note_server_id
    keep_item.checked = True


def mark_google_keep_items_checked(
    keep_client: Any,
    items_to_mark_done: list[dict],
) -> None:
    """
    Coche les articles traités dans Google Keep et synchronise avec reprise en cas de conflit
    (notamment lors d'éditions concurrentes sur une liste partagée).
    """
    if not items_to_mark_done:
        return

    for entry in items_to_mark_done:
        _apply_keep_item_checked(entry["_keep_item"], entry.get("_keep_note"))

    if keep_client is None:
        return

    try:
        keep_client.sync()
        return
    except Exception:
        pass

    try:
        keep_client.sync(resync=True)

        notes_by_id: dict[str, Any] = {}
        notes_by_server_id: dict[str, Any] = {}
        for note in keep_client.all():
            if getattr(note, "trashed", False) or getattr(note, "deleted", False):
                continue
            nid = getattr(note, "id", None)
            if nid:
                notes_by_id[nid] = note
            sid = getattr(note, "server_id", None)
            if sid:
                notes_by_server_id[sid] = note

        reapplied = False
        for entry in items_to_mark_done:
            note_id = entry.get("keep_note_id")
            note_sid = entry.get("keep_note_server_id")
            refreshed_note = notes_by_id.get(note_id) if note_id else None
            if refreshed_note is None and note_sid:
                refreshed_note = notes_by_server_id.get(note_sid)
            if refreshed_note is None and note_id and hasattr(keep_client, "get"):
                candidate = keep_client.get(note_id)
                if (
                    candidate is not None
                    and not getattr(candidate, "trashed", False)
                    and not getattr(candidate, "deleted", False)
                ):
                    refreshed_note = candidate

            if refreshed_note is None or not hasattr(refreshed_note, "unchecked"):
                continue

            target_item_id = entry.get("id")
            target_item_sid = entry.get("keep_item_server_id")
            matched_item = next(
                (
                    it
                    for it in refreshed_note.unchecked
                    if target_item_id and getattr(it, "id", None) == target_item_id
                ),
                None,
            )
            if matched_item is None and target_item_sid:
                matched_item = next(
                    (
                        it
                        for it in refreshed_note.unchecked
                        if getattr(it, "server_id", None) == target_item_sid
                    ),
                    None,
                )

            if matched_item is not None:
                _apply_keep_item_checked(matched_item, refreshed_note)
                reapplied = True

        if reapplied:
            keep_client.sync()
    except Exception:
        _KEEP_CACHE["client"] = None
        raise


def get_google_keep_pending_items() -> tuple[Any, list[dict], list[dict]]:
    """
    Authentifie (ou rafraîchit via sync incrémentale) le client Google Keep
    via Master Token et retourne : (keep_client, liste_articles_non_cochés, métadonnées_listes).
    """
    if gkeepapi is None:
        raise RuntimeError(
            "Le module Python 'gkeepapi' est requis pour la synchronisation Google Keep."
        )

    keep_email = get_env_clean("GOOGLE_KEEP_EMAIL") or get_env_clean("OG_USERNAME")
    keep_master_token = get_env_clean("GOOGLE_KEEP_MASTER_TOKEN")
    raw_note_ids = get_env_clean("GOOGLE_KEEP_NOTE_ID") or get_env_clean("GOOGLE_KEEP_NOTE_IDS")
    note_identifiers = parse_keep_note_ids(raw_note_ids)

    if not all([keep_email, keep_master_token]) or not note_identifiers:
        raise ValueError(
            "Variables Google Keep manquantes : GOOGLE_KEEP_EMAIL, "
            "GOOGLE_KEEP_MASTER_TOKEN et GOOGLE_KEEP_NOTE_ID sont requis."
        )

    def _authenticate_fresh() -> Any:
        client = gkeepapi.Keep()
        try:
            client.authenticate(keep_email, keep_master_token)
        except Exception as auth_err:
            _KEEP_CACHE["client"] = None
            raise RuntimeError(
                f"Échec d'authentification Google Keep pour '{keep_email}' : {auth_err}"
            ) from auth_err
        _KEEP_CACHE["email"] = keep_email
        _KEEP_CACHE["master_token"] = keep_master_token
        _KEEP_CACHE["client"] = client
        return client

    keep = None
    used_cache = False
    if (
        _KEEP_CACHE["client"] is not None
        and _KEEP_CACHE["email"] == keep_email
        and _KEEP_CACHE["master_token"] == keep_master_token
    ):
        cached_keep = _KEEP_CACHE["client"]
        try:
            cached_keep.sync()
            keep = cached_keep
            used_cache = True
        except Exception:
            _KEEP_CACHE["client"] = None
            keep = None

    if keep is None:
        keep = _authenticate_fresh()

    try:
        keep_notes = resolve_keep_notes(keep, note_identifiers, current_email=keep_email)
    except ValueError:
        if not used_cache:
            raise
        try:
            keep.sync(resync=True)
        except Exception:
            keep = _authenticate_fresh()
        keep_notes = resolve_keep_notes(keep, note_identifiers, current_email=keep_email)

    pending_items, keep_lists_meta = collect_keep_pending_items(
        keep_notes, current_email=keep_email
    )
    return keep, pending_items, keep_lists_meta
