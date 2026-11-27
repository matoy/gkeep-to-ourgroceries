"""Constantes et utilitaires de configuration pour gkeep-to-ourgroceries."""

import os

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_MATCH_CUTOFF = 0.75
DEFAULT_KEEP_CROSSED_OFF = 80


def get_env_clean(key: str, default: str = "") -> str:
    """Lit une variable d'environnement en supprimant espaces et guillemets éventuels."""
    raw = os.environ.get(key)
    if raw is None:
        return default
    val = raw.strip()
    if len(val) >= 2 and (
        (val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")
    ):
        val = val[1:-1].strip()
    return val


def load_env_file(env_path: str | os.PathLike[str] = ".env") -> dict[str, str]:
    """Charge les variables d'un fichier .env s'il est présent."""
    env_vars: dict[str, str] = {}
    if not os.path.exists(env_path):
        return env_vars

    with open(env_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            env_vars[key] = val
    return env_vars
