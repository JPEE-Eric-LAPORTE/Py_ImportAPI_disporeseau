import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock

from requests import Session

_TOKEN_FILE = "enedis.token"
_TOKEN_MARGIN_SECONDS = 5


class RateLimiter:
    """Rate limiter basé sur un intervalle minimum entre appels."""

    def __init__(self, min_interval_seconds: float):
        self._min_interval = min_interval_seconds
        self._last_call: float = 0.0
        self._lock = Lock()

    def wait(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last_call
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_call = time.monotonic()


def _load_api_config(config: dict) -> dict:
    logger = logging.getLogger(__name__)

    config_path = Path(config["EnvPath"]) / config["API_Enedis_DispoReseau__ConfigFile"]
    try:
        with open(config_path, "r") as f:
            raw = json.load(f)
    except Exception as e:
        logger.error(f"Chargement des credentials Enedis échoué : {e}")
        raise

    # Normalise les clés (supprime les espaces parasites)
    api_config = {k.strip(): v for k, v in raw.items()}

    base_url = api_config["base_url"].rstrip("/")
    api_config["_auth_url"] = base_url + "/" + api_config["auth_endpoint"].lstrip("/")
    api_config["_chantier_url"] = base_url + "/" + api_config["indispo_endpoint"].lstrip("/") + "findByDatesAndPrm"

    logger.info("Credentials Enedis chargés avec succès")
    logger.debug(f"Auth URL    : {api_config['_auth_url']}")
    logger.debug(f"Chantier URL: {api_config['_chantier_url']}")
    return api_config


class EnedisClient:
    def __init__(self, config: dict):
        self._config = config
        self._api_config = _load_api_config(config)
        self._token: str | None = None
        self._expires_at: datetime = datetime.min.replace(tzinfo=timezone.utc)
        self._token_path = Path(config["WorkingPath"]) / _TOKEN_FILE
        self._rate_limiter = RateLimiter(float(config.get("API_RateLimit_seconds", "2")))
        self._session = Session()
        self._session.headers.update({"Accept": "application/json"})
        self._load_token_from_file()

    def _load_token_from_file(self) -> None:
        logger = logging.getLogger(__name__)
        if not self._token_path.exists():
            return
        try:
            data = json.loads(self._token_path.read_text(encoding="utf-8"))
            expires_at = datetime.fromisoformat(data["expires_at"])
            if datetime.now(timezone.utc) < expires_at - timedelta(seconds=_TOKEN_MARGIN_SECONDS):
                self._token = data["access_token"]
                self._expires_at = expires_at
                logger.info(f"Token chargé depuis fichier, valide jusqu'à {expires_at.isoformat()}")
            else:
                logger.info("Token fichier expiré, renouvellement nécessaire")
        except Exception as e:
            logger.warning(f"Impossible de lire le token depuis {self._token_path} : {e}")

    def _save_token_to_file(self) -> None:
        logger = logging.getLogger(__name__)
        try:
            self._token_path.parent.mkdir(parents=True, exist_ok=True)
            self._token_path.write_text(
                json.dumps({
                    "access_token": self._token,
                    "expires_at": self._expires_at.isoformat(),
                }),
                encoding="utf-8",
            )
            logger.debug(f"Token sauvegardé dans {self._token_path}")
        except Exception as e:
            logger.warning(f"Impossible de sauvegarder le token : {e}")

    def _ensure_token(self) -> None:
        logger = logging.getLogger(__name__)
        now = datetime.now(timezone.utc)
        if self._token is not None and now < self._expires_at - timedelta(seconds=_TOKEN_MARGIN_SECONDS):
            return

        logger.info("Acquisition/renouvellement du token OAuth2")

        response = self._session.post(
            self._api_config["_auth_url"],
            data={
                "grant_type":    "client_credentials",
                "client_id":     self._api_config["ClientId"],
                "client_secret": self._api_config["clientsecret"],
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()

        self._token = data["access_token"]
        expires_in = int(data.get("expires_in", 55))
        self._expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        logger.info(f"Token acquis, expire dans {expires_in}s")
        self._save_token_to_file()

    def fetch_chantiers(self, prm_list: list[str]) -> list[dict]:
        logger = logging.getLogger(__name__)
        self._ensure_token()
        self._rate_limiter.wait()

        params = [("prms", prm) for prm in prm_list]

        logger.info(f"Appel REST_CHA_F_PRM : {len(prm_list)} PRM(s)")

        response = self._session.get(
            self._api_config["_chantier_url"],
            params=params,
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=120,
        )
        response.raise_for_status()
        chantiers = response.json()

        logger.info(f"{len(chantiers)} chantier(s) retourné(s) par l'API")
        return chantiers

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "EnedisClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()
