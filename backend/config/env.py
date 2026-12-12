"""Environment loading for the whole project.

`.env` lives at the repo root so docker-compose, the Django process and Celery
all read one file. `AutoConfig(search_path=ROOT_DIR)` is pinned explicitly
because python-decouple's autodiscovery is relative to the importing module,
which is fragile under `manage.py`, Celery and pytest alike.
"""
from pathlib import Path

from decouple import AutoConfig, UndefinedValueError

# This file lives at <repo>/backend/config/env.py, so:
#   parent          -> backend/config
#   parent.parent   -> backend      (BASE_DIR: Django project root)
#   parent x3       -> repo root    (ROOT_DIR: where .env and docker-compose live)
# Getting this wrong silently breaks template discovery, static/media paths and
# .env loading, because Django falls back to defaults rather than erroring.
BASE_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BASE_DIR.parent

_config = AutoConfig(search_path=ROOT_DIR)


def env(key: str, default=UndefinedValueError, cast=str):
    """Read a setting from the environment, falling back to `.env`.

    Falls back to the UPPERCASE key name: `.env` convention (and Docker
    env_file on Linux, where os.environ is case-sensitive) stores keys in
    uppercase, while some lookups use mixed case (`Fystack_API_KEY`).
    Without this, production refuses to boot with "missing" Fystack secrets
    that are in fact set - verified in the Docker prod stack. Both cases are
    probed explicitly because decouple returns the default silently rather
    than raising when a default is supplied.
    """
    for candidate in dict.fromkeys((key, key.upper())):
        try:
            return _config(candidate, cast=cast)
        except UndefinedValueError:
            continue
    if default is UndefinedValueError:
        return _config(key, cast=cast)  # raises UndefinedValueError
    return _config(key, default=default, cast=cast)


def env_bool(key: str, default: bool = False) -> bool:
    raw = env(key, default=str(default))
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def env_list(key: str, default: str = "") -> list[str]:
    raw = env(key, default=default)
    return [item.strip() for item in str(raw).split(",") if item.strip()]


__all__ = ["BASE_DIR", "ROOT_DIR", "env", "env_bool", "env_list", "UndefinedValueError"]
