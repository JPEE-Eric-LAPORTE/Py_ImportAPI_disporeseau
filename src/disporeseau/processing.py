import logging
from datetime import datetime, timedelta, timezone

import pandas as pd
import pyodbc
from tabulate import tabulate

from .api import EnedisClient
from .database import get_prm_list, get_last_chantier_date, upsert_chantiers, upsert_impacts

_BUFFER_DAYS = 30
_LOOKAHEAD_DAYS = 365


_DATE_DEBUT_MIN = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _compute_date_range(last_date: pd.Timestamp | None) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    date_fin = now + timedelta(days=_LOOKAHEAD_DAYS)

    if last_date is None:
        date_debut = now - timedelta(days=1)
    else:
        date_debut = last_date.to_pydatetime() - timedelta(days=_BUFFER_DAYS)
        if date_debut.tzinfo is None:
            date_debut = date_debut.replace(tzinfo=timezone.utc)

    if date_debut < _DATE_DEBUT_MIN:
        date_debut = _DATE_DEBUT_MIN

    return date_debut, date_fin


def _flatten_response(chantiers: list[dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    chantier_rows = []
    impact_rows = []

    for chantier in chantiers:
        chantier_id = chantier["id"]
        chantier_rows.append({
            "pk_id_chantier":  chantier_id,
            "dateDebut":       chantier.get("dateDebut"),
            "dateFin":         chantier.get("dateFin"),
            "statusChantier":  chantier.get("statusChantier"),
            "dateCreation":    chantier.get("dateCreation"),
            "dateModification": chantier.get("dateModification"),
            "typeChantier":    chantier.get("typeChantier"),
            "motifChantier":   chantier.get("motifChantier"),
        })

        for impact in chantier.get("impacts", []):
            impact_rows.append({
                "pk_id_impact":         impact["id"],
                "fk_id_chantier":       chantier_id,
                "dateDebut":            impact.get("dateDebut"),
                "dateFin":              impact.get("dateFin"),
                "valeurLimitation":     impact.get("valeurLimitation"),
                "typeIndispo":          impact.get("typeIndispo"),
                "libMotifIntervention": impact.get("libMotifIntervention"),
                "prm":                  impact.get("prm"),
                "numeroContrat":        impact.get("numeroContrat"),
            })

    df_chantiers = pd.DataFrame(chantier_rows)
    df_impacts = pd.DataFrame(impact_rows)
    return df_chantiers, df_impacts


def process_disporeseau(
    conn: pyodbc.Connection,
    config: dict,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    logger = logging.getLogger(__name__)

    # 1. Liste des PRMs
    try:
        df_prms = get_prm_list(conn)
    except Exception as e:
        logger.error(f"Impossible de récupérer les PRMs : {e}", exc_info=True)
        raise

    if df_prms.empty:
        logger.warning("Aucun PRM trouvé dans R_Centrale_EFFICY — arrêt du traitement")
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    prm_list = df_prms["Numero_PRM"].astype(str).tolist()

    if config.get("is_dev"):
        dev_prm = config.get("DEV_PRM", "")
        prm_list = [dev_prm] if dev_prm else prm_list[:1]
        logger.info(f"Mode DEV : appel limité au PRM {prm_list[0]}")

    # 2. Plage de dates
    try:
        last_date = get_last_chantier_date(conn)
    except Exception as e:
        logger.error(f"Impossible de récupérer la dernière date : {e}", exc_info=True)
        raise

    date_debut, date_fin = _compute_date_range(last_date)
    logger.info(f"Filtre dates : {date_debut.strftime('%d/%m/%Y')} -> {date_fin.strftime('%d/%m/%Y')}")

    # 3. Appel API — un PRM à la fois, sans dates
    chantiers: list[dict] = []
    try:
        with EnedisClient(config) as client:
            for prm in prm_list:
                logger.info(f"Appel API pour PRM {prm}")
                try:
                    result = client.fetch_chantiers([prm])
                    chantiers.extend(result)
                except Exception as e:
                    logger.error(f"Erreur API pour PRM {prm} : {e}", exc_info=True)
    except Exception as e:
        logger.error(f"Erreur initialisation client Enedis : {e}", exc_info=True)
        raise

    if not chantiers:
        logger.info("L'API n'a retourné aucun chantier pour la période")
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    # 4. Aplatissement + filtre a posteriori sur la plage de dates
    df_chantiers, df_impacts = _flatten_response(chantiers)
    logger.info(f"{len(df_chantiers)} chantier(s) / {len(df_impacts)} impact(s) avant filtre dates")

    if not df_chantiers.empty and "dateDebut" in df_chantiers.columns:
        df_chantiers["dateDebut"] = pd.to_datetime(df_chantiers["dateDebut"], utc=True, errors="coerce")
        df_chantiers = df_chantiers[
            (df_chantiers["dateDebut"] >= date_debut) &
            (df_chantiers["dateDebut"] <= date_fin)
        ]
        ids_gardes = set(df_chantiers["pk_id_chantier"])
        df_impacts = df_impacts[df_impacts["fk_id_chantier"].isin(ids_gardes)]

    logger.info(f"{len(df_chantiers)} chantier(s) / {len(df_impacts)} impact(s) à traiter")
    logger.info(tabulate(df_chantiers.head(10), headers="keys", tablefmt="psql", showindex=False))

    # 5. UPSERT en BDD
    skipped: list[dict] = []
    try:
        upsert_chantiers(conn, df_chantiers)
    except Exception as e:
        logger.error(f"Erreur UPSERT T_CHANTIER : {e}", exc_info=True)
        skipped.append({"etape": "upsert_chantiers", "erreur": str(e)})
        raise

    try:
        upsert_impacts(conn, df_impacts)
    except Exception as e:
        logger.error(f"Erreur UPSERT T_EXPL_CHANTIER_ENEDIS_IMPACT : {e}", exc_info=True)
        skipped.append({"etape": "upsert_impacts", "erreur": str(e)})
        raise

    df_skipped = pd.DataFrame(skipped)
    return df_chantiers, df_impacts, df_skipped
