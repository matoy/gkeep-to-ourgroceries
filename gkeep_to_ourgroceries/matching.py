"""Nettoyage syntaxique, matching algorithmique français et réconciliation IA via Gemini."""

from difflib import SequenceMatcher
from functools import lru_cache
import json
import re
import unicodedata
import urllib.error
from urllib.parse import quote
import urllib.request

from gkeep_to_ourgroceries.config import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_KEEP_CROSSED_OFF,
    DEFAULT_MATCH_CUTOFF,
)

# Préfixes conversationnels fréquents dictés à Gemini for Home / Google Home
PREFIX_COMMANDS_RE = re.compile(
    r"^(?:s['’]il\s+te\s+pla[iî]t\s+)?"
    r"(?:peux-tu\s+|tu\s+peux\s+)?"
    r"(?:il\s+(?:me\s+|nous\s+)?faut|j['’]ai\s+besoin\s+(?:de\s+|d['’])|"
    r"penser\s+[àa]\s+(?:acheter|prendre)|acheter|prendre|r?ajouter?|mets?|mettre)\s+",
    re.IGNORECASE,
)

# Articles définis, indéfinis et partitifs en début d'expression
LEADING_ARTICLES_RE = re.compile(
    r"^(?:du\s+|de\s+la\s+|de\s+l['’]\s*|des\s+|un\s+|une\s+|"
    r"le\s+|la\s+|l['’]\s*|les\s+|d['’]\s*|de\s+|quelques\s+)",
    re.IGNORECASE,
)

FRENCH_STOPWORDS = {
    "les",
    "des",
    "aux",
    "avec",
    "sans",
    "pour",
    "dans",
    "sur",
    "une",
    "mon",
    "ton",
    "son",
    "mes",
    "tes",
    "ses",
}


def clean_item_title(raw_title: str) -> str:
    """Nettoie l'intitulé brut issu de Google Keep (commandes vocales, articles)."""
    name = raw_title.strip()
    if not name:
        return ""

    # Suppression des verbes d'action éventuels ("ajoute", "il me faut", etc.)
    name = PREFIX_COMMANDS_RE.sub("", name).strip()

    # Suppression des articles/partitifs en début de chaîne (ex: "du lait" -> "lait")
    for _ in range(2):
        cleaned = LEADING_ARTICLES_RE.sub("", name).strip()
        if cleaned == name or not cleaned:
            break
        name = cleaned

    # Normalisation des espaces multiples
    name = re.sub(r"\s+", " ", name).strip()
    return name


@lru_cache(maxsize=512)
def normalize_for_comparison(text: str) -> str:
    """Normalise une chaîne pour la comparaison (minuscules, sans accents ni ligatures)."""
    text = text.lower().strip()
    text = text.replace("œ", "oe").replace("æ", "ae")
    # Décomposition Unicode et suppression des accents
    decomposed = unicodedata.normalize("NFKD", text)
    without_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    # Remplacement de la ponctuation et des tirets/apostrophes par des espaces
    cleaned = re.sub(r"['’\-_,.;:!?/\\()\[\]]+", " ", without_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


@lru_cache(maxsize=512)
def singularize_french(normalized_text: str) -> str:
    """Rapprochement singulier/pluriel basique mot par mot pour le français."""
    words = []
    for word in normalized_text.split():
        if len(word) > 4 and word.endswith("eaux"):
            words.append(word[:-1])  # ex: poireaux -> poireau, gateaux -> gateau
        elif len(word) > 3 and word.endswith(("s", "x")):
            words.append(word[:-1])  # ex: tomates -> tomate, oeufs -> oeuf, choux -> chou
        else:
            words.append(word)
    return " ".join(words)


def format_new_item_name(cleaned_name: str) -> str:
    """Formate proprement un nouvel article avec une majuscule initiale."""
    if not cleaned_name:
        return ""
    return cleaned_name[0].upper() + cleaned_name[1:]


def is_item_crossed_off(item: dict) -> bool:
    """
    Vérifie si un article OurGroceries est barré.
    L'API OurGroceries utilise principalement 'crossedOffAt' (timestamp)
    et parfois 'crossedOff' (booléen).
    """
    return bool(item.get("crossedOffAt") or item.get("crossedOff"))


def crossed_off_timestamp(item: dict) -> float:
    """Retourne l'horodatage numérique de rayure (crossedOffAt), ou 0.0 si absent."""
    raw = item.get("crossedOffAt")
    if raw is None or isinstance(raw, bool):
        return 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def split_crossed_off_for_cleanup(
    og_items: list[dict],
    keep_count: int = DEFAULT_KEEP_CROSSED_OFF,
) -> tuple[list[dict], list[dict]]:
    """
    Sépare les articles rayés entre ceux à conserver (les `keep_count` plus récents
    selon `crossedOffAt`) et les plus anciens à supprimer.
    """
    keep_n = max(0, keep_count)
    crossed_items = [item for item in og_items if is_item_crossed_off(item)]
    crossed_sorted = sorted(
        crossed_items,
        key=crossed_off_timestamp,
        reverse=True,
    )
    return crossed_sorted[:keep_n], crossed_sorted[keep_n:]


def significant_words(singularized_text: str) -> list[str]:
    """Extrait les mots significatifs (longueur >= 3, hors mots outils français)."""
    return [
        w
        for w in singularized_text.split()
        if len(w) >= 3 and w not in FRENCH_STOPWORDS
    ]


def parse_and_match_item(
    raw_title: str,
    og_items: list[dict],
    cutoff: float = DEFAULT_MATCH_CUTOFF,
) -> tuple[dict | None, float, str]:
    """
    Cherche la meilleure correspondance parmi les éléments présents (actifs ou barrés)
    de la liste cible OurGroceries.

    Retourne un tuple :
      (matched_item_dict_or_None, best_similarity_score, formatted_clean_name)
    """
    cleaned_name = clean_item_title(raw_title)
    formatted_name = format_new_item_name(cleaned_name)
    if not cleaned_name:
        return None, 0.0, ""

    norm_input = normalize_for_comparison(cleaned_name)
    sing_input = singularize_french(norm_input)
    sig_input = significant_words(sing_input)

    best_item = None
    best_score = 0.0

    for item in og_items:
        item_value = item.get("value", "").strip()
        if not item_value:
            continue

        norm_cat = normalize_for_comparison(item_value)
        sing_cat = singularize_french(norm_cat)
        cat_words = sing_cat.split()

        if norm_input == norm_cat or (sing_input and sing_input == sing_cat):
            score = 1.0
        else:
            score_raw = SequenceMatcher(None, norm_input, norm_cat).ratio()
            score_sing = SequenceMatcher(None, sing_input, sing_cat).ratio()
            score = max(score_raw, score_sing)

            # Correspondance par mot-clé / mot directeur (ex: "Lait" -> "Lait Lactel")
            if sig_input and cat_words and all(w in cat_words for w in sig_input):
                token_score = 0.88 if cat_words[0] == sig_input[0] else 0.80
                score = max(score, token_score)

        # En cas d'égalité parfaite de score, on privilégie l'article barré (à réactiver),
        # puis le plus récemment rayé.
        if score > best_score:
            best_score = score
            best_item = item
        elif score == best_score and best_item is not None:
            item_crossed = is_item_crossed_off(item)
            best_crossed = is_item_crossed_off(best_item)
            if (item_crossed and not best_crossed) or (
                item_crossed
                and best_crossed
                and crossed_off_timestamp(item) > crossed_off_timestamp(best_item)
            ):
                best_item = item

    if best_item is not None and best_score >= cutoff:
        return best_item, round(best_score, 3), best_item["value"]

    return None, round(best_score, 3), formatted_name


def _pick_best_matching_item(matches: list[dict]) -> dict | None:
    """Privilégie un article barré (le plus récemment rayé), sinon le premier article trouvé."""
    if not matches:
        return None
    crossed = [item for item in matches if is_item_crossed_off(item)]
    if crossed:
        return max(crossed, key=crossed_off_timestamp)
    return matches[0]


def find_exact_local_match(raw_title: str, og_items: list[dict]) -> dict | None:
    """
    Cherche une correspondance directe (score == 1.0 : insensible à la casse,
    aux accents/ligatures et au singulier/pluriel) dans la liste OurGroceries,
    afin d'éviter un appel Gemini inutile.
    """
    cleaned_name = clean_item_title(raw_title)
    if not cleaned_name:
        return None

    norm_input = normalize_for_comparison(cleaned_name)
    if not norm_input:
        return None
    sing_input = singularize_french(norm_input)

    exact_matches: list[dict] = []
    for item in og_items:
        item_value = item.get("value", "").strip()
        if not item_value:
            continue
        norm_cat = normalize_for_comparison(item_value)
        sing_cat = singularize_french(norm_cat)
        if norm_input == norm_cat or (sing_input and sing_input == sing_cat):
            exact_matches.append(item)

    return _pick_best_matching_item(exact_matches)


def find_catalog_item(matched_name: str | None, og_items: list[dict]) -> dict | None:
    """Retrouve un dictionnaire d'article dans og_items depuis le nom renvoyé par Gemini."""
    if not matched_name:
        return None
    candidate = matched_name.strip()
    if not candidate or candidate.lower() in ("null", "none"):
        return None

    # 1. Correspondance exacte
    exact = [item for item in og_items if item.get("value", "") == candidate]
    if exact:
        return _pick_best_matching_item(exact)

    # 2. Correspondance insensible à la casse
    lower_cand = candidate.lower()
    case_insensitive = [
        item for item in og_items if item.get("value", "").strip().lower() == lower_cand
    ]
    if case_insensitive:
        return _pick_best_matching_item(case_insensitive)

    # 3. Correspondance normalisée (sans accents / ligatures)
    norm_cand = normalize_for_comparison(candidate)
    if norm_cand:
        normalized = [
            item
            for item in og_items
            if normalize_for_comparison(item.get("value", "")) == norm_cand
        ]
        if normalized:
            return _pick_best_matching_item(normalized)

    return None


def match_items_with_gemini(
    raw_titles: list[str],
    og_items: list[dict],
    api_key: str,
    model: str = DEFAULT_GEMINI_MODEL,
) -> list[dict]:
    """
    Appelle l'API Gemini Flash pour réconcilier intelligemment en un seul batch
    les articles Google Keep avec le catalogue d'articles OurGroceries.
    """
    if not raw_titles:
        return []

    catalog_values: list[str] = []
    seen: set[str] = set()
    for item in og_items:
        val = item.get("value", "").strip()
        if val and val not in seen:
            seen.add(val)
            catalog_values.append(val)

    indexed_items = [
        {"item_index": idx, "spoken_item": title}
        for idx, title in enumerate(raw_titles)
    ]

    prompt = (
        "Tu es un assistant chargé de réconcilier des articles de liste de courses en français "
        "dictés à la voix sur Google Home (Google Keep) avec les articles déjà existants dans "
        "la liste OurGroceries de l'utilisateur.\n\n"
        "Règles :\n"
        "1. Pour chaque article dans `items`, nettoie mentalement les commandes vocales et articles "
        "(ex: 'ajoute du', 'de la', 'des', 'un', 'il me faut').\n"
        "2. Cherche si un article du `catalog` correspond sémantiquement :\n"
        "   - Associe un nom générique à la marque ou variante habituelle du catalogue "
        "(ex: 'Lait' -> 'Lait Lactel', 'Beurre' -> 'Beurre demi-sel').\n"
        "   - Reconnais les synonymes et métonymies courantes "
        "(ex: 'Sopalin' -> 'Essuie-tout', 'PQ' -> 'Papier toilette', 'Coca' -> 'Cola').\n"
        "   - Reconnais les équivalences culinaires, régionales et d'ingrédients désignant le même produit en rayon "
        "(ex: 'galettes blé noir' ou 'galettes de sarrasin' -> 'galettes bretonnes', "
        "'crème liquide' -> 'crème fleurette', 'fromage râpé' -> 'emmental râpé').\n"
        "   - Tolère le singulier/pluriel, les accents, les ligatures (oeufs/œufs) et les fautes de dictée vocale.\n"
        "   - Privilégie la réutilisation d'un article existant du `catalog` dès qu'il s'agit du même produit acheté habituellement par le foyer. "
        "Ne crée un nouvel article (`null`) que si le produit est réellement distinct (ex: 'galettes de riz' vs 'galettes bretonnes').\n"
        "3. Si un article du catalogue correspond, renseigne `matched_catalog_item` avec sa chaîne EXACTE "
        "telle qu'elle apparaît dans `catalog` (sinon mets `null`).\n"
        "4. Renseigne `clean_new_name` avec le nom propre nettoyé et une majuscule initiale (ex: 'Chocolat noir').\n"
        "5. Renseigne `confidence` entre 0.0 et 1.0 et `reason` avec une courte explication en français.\n\n"
        f"catalog = {json.dumps(catalog_values, ensure_ascii=False)}\n"
        f"items = {json.dumps(indexed_items, ensure_ascii=False)}"
    )

    base_generation_config = {
        "temperature": 0.1,
        "responseMimeType": "application/json",
        "responseSchema": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "item_index": {"type": "INTEGER"},
                    "matched_catalog_item": {"type": "STRING", "nullable": True},
                    "clean_new_name": {"type": "STRING"},
                    "confidence": {"type": "NUMBER"},
                    "reason": {"type": "STRING"},
                },
                "required": [
                    "item_index",
                    "matched_catalog_item",
                    "clean_new_name",
                    "confidence",
                    "reason",
                ],
            },
        },
    }

    fallback_models = [
        model,
        DEFAULT_GEMINI_MODEL,
        "gemini-flash-lite-latest",
        "gemini-3.8-flash",
        "gemini-flash-latest",
    ]
    candidate_models = list(dict.fromkeys(m for m in fallback_models if m))

    response_data = None
    last_error = ""

    for candidate_model in candidate_models:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{quote(candidate_model, safe='')}:generateContent?key={quote(api_key, safe='')}"
        )
        generation_config = dict(base_generation_config)
        if candidate_model.startswith("gemini-3") and "lite" not in candidate_model:
            generation_config["thinkingConfig"] = {"thinkingLevel": "low"}

        request_body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(request_body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                response_data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as http_err:
            err_body = http_err.read().decode("utf-8", errors="replace")
            if http_err.code in (503, 429, 404):
                last_error = f"HTTP {http_err.code} ({candidate_model}) : {err_body[:200]}"
                continue
            raise RuntimeError(
                f"HTTP {http_err.code} Gemini API ({candidate_model}) : {err_body[:250]}"
            ) from http_err
        except (urllib.error.URLError, TimeoutError) as net_err:
            last_error = f"Timeout/Réseau ({candidate_model}) : {net_err}"
            continue

    if response_data is None:
        raise RuntimeError(f"Gemini indisponible : {last_error}")

    candidates = response_data.get("candidates", [])
    if not candidates:
        raise RuntimeError("Réponse Gemini vide (aucun candidat retourné).")

    parts = candidates[0].get("content", {}).get("parts", [])
    text_payload = "".join(part.get("text", "") for part in parts).strip()
    if not text_payload:
        raise RuntimeError("Réponse Gemini vide (texte absent).")

    parsed = json.loads(text_payload)
    if not isinstance(parsed, list):
        raise ValueError("Le JSON renvoyé par Gemini n'est pas une liste.")

    return parsed
