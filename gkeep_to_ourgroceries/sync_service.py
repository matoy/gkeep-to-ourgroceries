"""Orchestration de la synchronisation Google Keep -> OurGroceries, services web et vérification HTTP."""

import asyncio
from collections.abc import Callable
from functools import partial
import hmac
from typing import Any

from gkeep_to_ourgroceries.config import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_KEEP_CROSSED_OFF,
    DEFAULT_MATCH_CUTOFF,
    get_env_clean,
)
from gkeep_to_ourgroceries.keep import (
    get_google_keep_pending_items,
    mark_google_keep_items_checked,
)
from gkeep_to_ourgroceries.matching import (
    clean_item_title,
    crossed_off_timestamp,
    find_catalog_item,
    find_exact_local_match,
    format_new_item_name,
    is_item_crossed_off,
    match_items_with_gemini,
    parse_and_match_item,
    split_crossed_off_for_cleanup,
)

try:
    from ourgroceries import OurGroceries
except ImportError:  # Permet d'exécuter les tests unitaires sans ourgroceries installé
    OurGroceries = None


async def _gather_bounded(
    coro_factories: list[Callable[[], Any]],
    limit: int = 5,
) -> None:
    """Exécute des appels réseau asynchrones en parallèle avec une concurrence bornée."""
    if not coro_factories:
        return
    sem = asyncio.Semaphore(limit)

    async def _run_one(factory: Callable[[], Any]) -> Any:
        async with sem:
            return await factory()

    await asyncio.gather(*(_run_one(factory) for factory in coro_factories))


def _read_matching_settings() -> tuple[float, str, str]:
    cutoff_str = get_env_clean("MATCH_CUTOFF", str(DEFAULT_MATCH_CUTOFF))
    cutoff = float(cutoff_str or DEFAULT_MATCH_CUTOFF)
    gemini_api_key = get_env_clean("GEMINI_API_KEY")
    gemini_model = get_env_clean("GEMINI_MODEL", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL
    return cutoff, gemini_api_key, gemini_model


def _read_env_keep_crossed_off() -> int | None:
    env_keep_crossed = get_env_clean("OG_KEEP_CROSSED_OFF")
    if not env_keep_crossed:
        return None
    try:
        val = int(env_keep_crossed)
    except ValueError as err:
        raise ValueError(
            f"Variable OG_KEEP_CROSSED_OFF invalide ('{env_keep_crossed}') : un entier >= 0 est attendu."
        ) from err
    if val < 0:
        raise ValueError("OG_KEEP_CROSSED_OFF doit être un entier supérieur ou égal à 0.")
    return val


async def _connect_ourgroceries() -> tuple[Any, str, dict, list[dict]]:
    """Connecte à OurGroceries et récupère la liste cible et ses articles."""
    og_user = get_env_clean("OG_USERNAME")
    og_pass = get_env_clean("OG_PASSWORD")
    og_list_id = get_env_clean("OG_LIST_ID")
    if not all([og_user, og_pass, og_list_id]):
        raise ValueError(
            "Variables OurGroceries manquantes : OG_USERNAME, OG_PASSWORD et OG_LIST_ID sont requis."
        )

    if OurGroceries is None:
        raise RuntimeError(
            "Le module Python 'ourgroceries' est requis pour la synchronisation OurGroceries."
        )

    og = OurGroceries(og_user, og_pass)
    try:
        await og.login()
    except Exception as login_err:
        raise RuntimeError(
            f"Échec de connexion OurGroceries (login) pour '{og_user}' : {login_err}"
        ) from login_err

    try:
        list_details = await og.get_list_items(list_id=og_list_id)
    except Exception as list_err:
        try:
            lists_response = await og.get_my_lists()
            shopping_lists = lists_response.get("shoppingLists", [])
        except Exception as my_lists_err:
            raise RuntimeError(
                f"Échec OurGroceries get_list_items(OG_LIST_ID='{og_list_id}') : {list_err} ; "
                f"et échec get_my_lists() : {my_lists_err}"
            ) from list_err

        matched_list = next(
            (
                sl
                for sl in shopping_lists
                if sl.get("name", "").strip().lower() == og_list_id.lower()
            ),
            None,
        )
        if matched_list is not None:
            og_list_id = matched_list["id"]
            list_details = await og.get_list_items(list_id=og_list_id)
        else:
            available = ", ".join(
                f"'{sl.get('name', '?')}' (id={sl.get('id', '?')})"
                for sl in shopping_lists
            ) or "aucune liste trouvée"
            raise ValueError(
                f"OG_LIST_ID='{og_list_id}' invalide ou introuvable ({list_err}). "
                f"Listes OurGroceries disponibles : {available}"
            ) from list_err

    og_items = list_details.get("list", {}).get("items", [])
    return og, og_list_id, list_details, og_items


def _reconcile_titles(
    raw_titles: list[str],
    og_items: list[dict],
    cutoff: float,
    gemini_api_key: str,
    gemini_model: str,
) -> list[dict[str, Any]]:
    """
    Réconcilie une liste de titres bruts avec le catalogue OurGroceries :
    1. Correspondance directe locale (sans appel Gemini)
    2. Réconciliation sémantique en batch via Gemini Flash
    3. Fallback algorithmique local
    """
    exact_local_matches: dict[int, dict] = {}
    unresolved_indices: list[int] = []
    for idx, raw_title in enumerate(raw_titles):
        exact_item = find_exact_local_match(raw_title, og_items)
        if exact_item is not None:
            exact_local_matches[idx] = exact_item
        else:
            unresolved_indices.append(idx)

    gemini_matches: dict[int, dict] = {}
    gemini_error: str | None = None
    if gemini_api_key and unresolved_indices:
        try:
            unresolved_titles = [raw_titles[i] for i in unresolved_indices]
            raw_results = match_items_with_gemini(
                unresolved_titles,
                og_items,
                api_key=gemini_api_key,
                model=gemini_model,
            )
            for entry in raw_results:
                if isinstance(entry, dict) and isinstance(entry.get("item_index"), int):
                    sub_idx = entry["item_index"]
                    if 0 <= sub_idx < len(unresolved_indices):
                        gemini_matches[unresolved_indices[sub_idx]] = entry
        except Exception as exc:
            gemini_error = str(exc)

    results: list[dict[str, Any]] = []
    for idx, raw_title in enumerate(raw_titles):
        if idx in exact_local_matches:
            matched_item = exact_local_matches[idx]
            target_name = matched_item["value"]
            score = 1.0
            matching_engine = "exact_local"
            reason = "Correspondance directe dans la liste OurGroceries (sans appel Gemini)."
        elif idx in gemini_matches:
            entry = gemini_matches[idx]
            matched_catalog_name = entry.get("matched_catalog_item")
            confidence = round(float(entry.get("confidence") or 0.0), 3)
            reason = str(entry.get("reason", "")).strip()

            has_catalog_name = bool(
                matched_catalog_name
                and str(matched_catalog_name).strip().lower() not in ("null", "none")
            )
            if has_catalog_name:
                matched_item = find_catalog_item(str(matched_catalog_name), og_items)
                if matched_item is not None:
                    target_name = matched_item["value"]
                    score = confidence
                    matching_engine = "gemini"
                else:
                    matched_item, score, target_name = parse_and_match_item(
                        raw_title, og_items, cutoff=cutoff
                    )
                    matching_engine = "algorithmic_fallback"
                    reason = (
                        f"Article '{matched_catalog_name}' introuvable dans OurGroceries "
                        "— fallback algorithmique"
                    )
            else:
                clean_new = format_new_item_name(
                    str(entry.get("clean_new_name", "")).strip()
                )
                if not clean_new:
                    clean_new = format_new_item_name(clean_item_title(raw_title))
                matched_item = find_catalog_item(clean_new, og_items)
                target_name = matched_item["value"] if matched_item else clean_new
                score = confidence
                matching_engine = "gemini"
        else:
            matched_item, score, target_name = parse_and_match_item(
                raw_title, og_items, cutoff=cutoff
            )
            matching_engine = "algorithmic_fallback"
            if gemini_error:
                reason = f"Fallback algorithmique (erreur Gemini : {gemini_error})"
            elif gemini_api_key:
                reason = "Fallback algorithmique (article absent de la réponse Gemini)"
            else:
                reason = "Matching algorithmique (GEMINI_API_KEY non configuré)"

        results.append(
            {
                "raw_title": raw_title,
                "matched_item": matched_item,
                "target_name": target_name,
                "score": score,
                "matching_engine": matching_engine,
                "reason": reason,
            }
        )

    return results


def _build_sync_response(
    dry_run: bool,
    has_pending_items: bool,
    processed_items: list[dict],
    keep_crossed_off: int | None,
    deleted_crossed_off_items: list[dict],
    keep_lists: list[dict],
) -> dict:
    """Construit la réponse JSON standardisée de /api/sync."""
    if has_pending_items:
        message = f"{len(processed_items)} article(s) traité(s) avec succès."
    else:
        message = "Aucun nouvel article à synchroniser."

    if deleted_crossed_off_items:
        message = (
            f"{message} {len(deleted_crossed_off_items)} ancien(s) article(s) "
            "rayé(s) supprimé(s)."
        )

    response: dict[str, Any] = {
        "status": "ok",
        "source": "google_keep",
        "dry_run": dry_run,
        "synced_count": len(processed_items),
        "message": message,
        "items": processed_items,
        "keep_lists": keep_lists,
    }
    if keep_crossed_off is not None:
        response["deleted_crossed_off_count"] = len(deleted_crossed_off_items)
        response["deleted_crossed_off_items"] = deleted_crossed_off_items
    return response


async def sync_keep_to_groceries(
    dry_run: bool = False,
    keep_crossed_off: int | None = None,
) -> dict:
    """
    Exécute la synchronisation complète :
    1. Lit les articles non cochés dans les listes Google Keep configurées.
    2. Nettoie éventuellement les anciens articles rayés OurGroceries au-delà des `keep_crossed_off` plus récents.
    3. Réconcilie chaque article avec OurGroceries (Gemini Flash + fallback algorithmique).
    4. Décoche l'article existant ou crée le nouvel article dans OurGroceries.
    5. Coche l'article dans Google Keep.
    """
    if keep_crossed_off is None:
        keep_crossed_off = _read_env_keep_crossed_off()
    if keep_crossed_off is not None and keep_crossed_off < 0:
        raise ValueError("keep_crossed_off doit être un entier supérieur ou égal à 0.")

    # Validation rapide des identifiants OurGroceries avant de solliciter Keep
    og_user = get_env_clean("OG_USERNAME")
    og_pass = get_env_clean("OG_PASSWORD")
    og_list_id_env = get_env_clean("OG_LIST_ID")
    if not all([og_user, og_pass, og_list_id_env]):
        raise ValueError(
            "Variables OurGroceries manquantes : OG_USERNAME, OG_PASSWORD et OG_LIST_ID sont requis."
        )

    cutoff, gemini_api_key, gemini_model = _read_matching_settings()

    # 1. Récupération des articles non cochés depuis Google Keep
    keep_client, pending_items, keep_lists_meta = get_google_keep_pending_items()

    if not pending_items and keep_crossed_off is None:
        return _build_sync_response(
            dry_run=dry_run,
            has_pending_items=False,
            processed_items=[],
            keep_crossed_off=None,
            deleted_crossed_off_items=[],
            keep_lists=keep_lists_meta,
        )

    # 2. Connexion à OurGroceries et lecture des éléments de la liste cible
    og, og_list_id, _, og_items = await _connect_ourgroceries()

    # 2b. Nettoyage optionnel des anciens articles rayés au-delà des `keep_crossed_off` plus récents
    deleted_crossed_off_items: list[dict] = []
    if keep_crossed_off is not None:
        _, items_to_delete = split_crossed_off_for_cleanup(
            og_items, keep_count=keep_crossed_off
        )
        if items_to_delete:
            deleted_mem_ids = {id(item) for item in items_to_delete}
            delete_tasks: list[Callable[[], Any]] = []
            for item in items_to_delete:
                item_id = item.get("id")
                if not dry_run and item_id:
                    delete_tasks.append(
                        partial(og.remove_item_from_list, og_list_id, item_id)
                    )
                deleted_crossed_off_items.append(
                    {
                        "id": item_id,
                        "value": item.get("value", ""),
                        "crossedOffAt": item.get("crossedOffAt"),
                    }
                )
            if delete_tasks:
                await _gather_bounded(delete_tasks, limit=5)
            og_items = [item for item in og_items if id(item) not in deleted_mem_ids]

    if not pending_items:
        return _build_sync_response(
            dry_run=dry_run,
            has_pending_items=False,
            processed_items=[],
            keep_crossed_off=keep_crossed_off,
            deleted_crossed_off_items=deleted_crossed_off_items,
            keep_lists=keep_lists_meta,
        )

    # 3. Réconciliation exacte locale + Gemini Flash + fallback algorithmique
    reconciled = _reconcile_titles(
        [entry["title"] for entry in pending_items],
        og_items,
        cutoff=cutoff,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
    )

    # 4. Traitement de chaque article et préparation des écritures OurGroceries
    processed_items: list[dict] = []
    og_write_tasks: list[Callable[[], Any]] = []
    items_to_mark_done: list[dict] = []

    for keep_entry, match_res in zip(pending_items, reconciled):
        raw_title = match_res["raw_title"]
        matched_item = match_res["matched_item"]
        target_name = match_res["target_name"]
        score = match_res["score"]
        matching_engine = match_res["matching_engine"]
        reason = match_res["reason"]

        if not target_name:
            continue

        # Évite les doublons si le même nouvel article a déjà été créé plus haut dans ce lot
        if matched_item is None:
            in_batch_existing = find_catalog_item(target_name, og_items)
            if in_batch_existing is not None:
                matched_item = in_batch_existing
                target_name = in_batch_existing["value"]

        if matched_item is not None:
            if is_item_crossed_off(matched_item):
                action = "uncrossed_existing"
                if not dry_run and matched_item.get("id"):
                    item_id = matched_item["id"]
                    og_write_tasks.append(
                        partial(
                            og.toggle_item_crossed_off,
                            list_id=og_list_id,
                            item_id=item_id,
                            cross_off=False,
                        )
                    )
                matched_item["crossedOff"] = False
                matched_item["crossedOffAt"] = None
            else:
                action = "already_active"
        else:
            action = "created_new"
            if not dry_run:
                item_val = target_name
                og_write_tasks.append(
                    partial(
                        og.add_item_to_list,
                        list_id=og_list_id,
                        value=item_val,
                        auto_category=True,
                    )
                )
            og_items.append(
                {"id": None, "value": target_name, "crossedOff": False, "crossedOffAt": None}
            )

        items_to_mark_done.append(keep_entry)
        processed_items.append(
            {
                "keep_item_id": keep_entry["id"],
                "raw_title": raw_title,
                "ourgroceries_name": target_name,
                "action": action,
                "similarity_score": score,
                "matching_engine": matching_engine,
                "reason": reason,
                "keep_note_id": keep_entry["keep_note_id"],
                "keep_note_title": keep_entry["keep_note_title"],
            }
        )

    # 5. Exécution parallèle des écritures OurGroceries, puis clôture dans Google Keep
    if not dry_run:
        await _gather_bounded(og_write_tasks, limit=5)
        if items_to_mark_done:
            mark_google_keep_items_checked(keep_client, items_to_mark_done)

    return _build_sync_response(
        dry_run=dry_run,
        has_pending_items=True,
        processed_items=processed_items,
        keep_crossed_off=keep_crossed_off,
        deleted_crossed_off_items=deleted_crossed_off_items,
        keep_lists=keep_lists_meta,
    )


async def get_dashboard_overview() -> dict[str, Any]:
    """
    Retourne l'état complet pour le tableau de bord web (Google Keep, OurGroceries et config publique),
    sans jamais exposer de secret.
    """
    keep_state: dict[str, Any] = {
        "ok": False,
        "error": None,
        "lists": [],
        "pending_items": [],
    }
    try:
        _, pending_items, keep_lists_meta = get_google_keep_pending_items()
        keep_state = {
            "ok": True,
            "error": None,
            "lists": keep_lists_meta,
            "pending_items": [
                {
                    "id": it["id"],
                    "title": it["title"],
                    "keep_note_id": it["keep_note_id"],
                    "keep_note_title": it["keep_note_title"],
                }
                for it in pending_items
            ],
        }
    except Exception as exc:
        keep_state["error"] = str(exc)

    og_state: dict[str, Any] = {
        "ok": False,
        "error": None,
        "list_id": get_env_clean("OG_LIST_ID"),
        "list_name": "",
        "active_count": 0,
        "crossed_off_count": 0,
        "active_items": [],
        "crossed_off_items": [],
    }
    try:
        _, resolved_list_id, list_details, og_items = await _connect_ourgroceries()
        list_info = list_details.get("list", {})
        active_items = [
            {
                "id": item.get("id"),
                "value": item.get("value", ""),
            }
            for item in og_items
            if not is_item_crossed_off(item)
        ]
        crossed_raw = sorted(
            (item for item in og_items if is_item_crossed_off(item)),
            key=crossed_off_timestamp,
            reverse=True,
        )
        crossed_items = [
            {
                "id": item.get("id"),
                "value": item.get("value", ""),
                "crossedOffAt": item.get("crossedOffAt"),
            }
            for item in crossed_raw
        ]
        og_state = {
            "ok": True,
            "error": None,
            "list_id": resolved_list_id,
            "list_name": list_info.get("name") or resolved_list_id,
            "active_count": len(active_items),
            "crossed_off_count": len(crossed_items),
            "active_items": active_items,
            "crossed_off_items": crossed_items,
        }
    except Exception as exc:
        og_state["error"] = str(exc)

    cutoff, gemini_api_key, gemini_model = _read_matching_settings()
    try:
        keep_crossed_off = _read_env_keep_crossed_off()
    except ValueError:
        keep_crossed_off = None

    return {
        "status": "ok",
        "keep": keep_state,
        "ourgroceries": og_state,
        "config": {
            "gemini_enabled": bool(gemini_api_key),
            "gemini_model": gemini_model,
            "match_cutoff": cutoff,
            "keep_crossed_off": keep_crossed_off,
            "cron_secret_configured": bool(get_env_clean("CRON_SECRET")),
        },
    }


def _determine_match_action(matched_item: dict | None) -> str:
    if matched_item is None:
        return "created_new"
    if is_item_crossed_off(matched_item):
        return "uncrossed_existing"
    return "already_active"


async def test_match_phrase(raw_text: str) -> dict[str, Any]:
    """Teste une phrase dans le bac à sable contre le catalogue OurGroceries + Gemini sans rien modifier."""
    cleaned_input = (raw_text or "").strip()
    if not cleaned_input:
        raise ValueError("Veuillez saisir un article ou une phrase à tester.")

    cutoff, gemini_api_key, gemini_model = _read_matching_settings()
    _, _, _, og_items = await _connect_ourgroceries()
    match_res = _reconcile_titles(
        [cleaned_input],
        og_items,
        cutoff=cutoff,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
    )[0]

    target_name = match_res["target_name"]
    if not target_name:
        raise ValueError("Aucun nom d'article exploitable détecté dans cette saisie.")

    action = _determine_match_action(match_res["matched_item"])
    return {
        "status": "ok",
        "raw_title": cleaned_input,
        "ourgroceries_name": target_name,
        "action": action,
        "similarity_score": match_res["score"],
        "matching_engine": match_res["matching_engine"],
        "reason": match_res["reason"],
    }


async def quick_add_item(raw_text: str) -> dict[str, Any]:
    """Ajoute ou réactive un article directement dans OurGroceries en utilisant le smart matching."""
    cleaned_input = (raw_text or "").strip()
    if not cleaned_input:
        raise ValueError("Veuillez saisir un article à ajouter.")

    cutoff, gemini_api_key, gemini_model = _read_matching_settings()
    og, og_list_id, _, og_items = await _connect_ourgroceries()
    match_res = _reconcile_titles(
        [cleaned_input],
        og_items,
        cutoff=cutoff,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
    )[0]

    matched_item = match_res["matched_item"]
    target_name = match_res["target_name"]
    if not target_name:
        raise ValueError("Aucun nom d'article exploitable détecté dans cette saisie.")

    action = _determine_match_action(matched_item)
    if action == "uncrossed_existing" and matched_item is not None and matched_item.get("id"):
        await og.toggle_item_crossed_off(
            list_id=og_list_id,
            item_id=matched_item["id"],
            cross_off=False,
        )
    elif action == "created_new":
        await og.add_item_to_list(
            list_id=og_list_id,
            value=target_name,
            auto_category=True,
        )

    return {
        "status": "ok",
        "raw_title": cleaned_input,
        "ourgroceries_name": target_name,
        "action": action,
        "similarity_score": match_res["score"],
        "matching_engine": match_res["matching_engine"],
        "reason": match_res["reason"],
    }


async def cleanup_ourgroceries_crossed_off(
    keep_count: int = DEFAULT_KEEP_CROSSED_OFF,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Prévisualise ou supprime les anciens articles rayés OurGroceries au-delà de `keep_count`."""
    if keep_count < 0:
        raise ValueError("keep_count doit être un entier supérieur ou égal à 0.")

    og, og_list_id, list_details, og_items = await _connect_ourgroceries()
    list_name = list_details.get("list", {}).get("name") or og_list_id

    kept_items, items_to_delete = split_crossed_off_for_cleanup(
        og_items, keep_count=keep_count
    )
    delete_payload = [
        {
            "id": item.get("id"),
            "value": item.get("value", ""),
            "crossedOffAt": item.get("crossedOffAt"),
        }
        for item in items_to_delete
    ]

    if not dry_run and items_to_delete:
        delete_tasks = [
            partial(og.remove_item_from_list, og_list_id, item["id"])
            for item in items_to_delete
            if item.get("id")
        ]
        await _gather_bounded(delete_tasks, limit=5)

    return {
        "status": "ok",
        "dry_run": dry_run,
        "keep_count": keep_count,
        "list_name": list_name,
        "total_crossed_off": len(kept_items) + len(items_to_delete),
        "kept_count": len(kept_items),
        "delete_count": len(delete_payload),
        "items_to_delete": delete_payload,
    }


def is_authorized(headers) -> bool:
    """Vérifie le jeton CRON_SECRET via les headers HTTP s'il est configuré dans les variables d'environnement."""
    expected_secret = get_env_clean("CRON_SECRET")
    if not expected_secret:
        return True

    # 1. Header Authorization: Bearer <CRON_SECRET>
    auth_header = headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        provided = auth_header[len("Bearer ") :].strip()
        if hmac.compare_digest(provided, expected_secret):
            return True

    # 2. Header X-Cron-Secret: <CRON_SECRET>
    cron_header = headers.get("X-Cron-Secret", "").strip()
    if cron_header and hmac.compare_digest(cron_header, expected_secret):
        return True

    return False
