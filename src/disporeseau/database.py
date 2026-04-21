import base64
import json
import logging
from pathlib import Path

import pandas as pd
import pyodbc
from tabulate import tabulate


class DatabaseConnection:
    def __init__(self, config: dict, credentials_file: str):
        self._config = config
        self._credentials_file = credentials_file
        self._connection: pyodbc.Connection | None = None

    def __enter__(self) -> pyodbc.Connection:
        self._connection = _create_connection(self._config, self._credentials_file)
        return self._connection

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._connection:
            self._connection.close()


def _create_connection(config: dict, credentials_file: str) -> pyodbc.Connection:
    logger = logging.getLogger(__name__)

    credentials_path = Path(config["EnvPath"]) / credentials_file
    try:
        with open(credentials_path, "r") as f:
            creds = json.load(f)
    except Exception as e:
        logger.error(f"Chargement des credentials BDD échoué : {e}")
        raise

    password = base64.b64decode(creds["password"]).decode("utf-8")

    try:
        connection = pyodbc.connect(
            f"DRIVER={{SQL Server}};"
            f"SERVER={creds['server']};"
            f"DATABASE={creds['database']};"
            f"UID={creds['username']};"
            f"PWD={password}"
        )
    except pyodbc.Error as e:
        logger.error(f"Connexion BDD impossible : {e}")
        raise

    logger.info("Connexion BDD établie")
    return connection


def get_prm_list(connection: pyodbc.Connection) -> pd.DataFrame:
    logger = logging.getLogger(__name__)
    cursor = connection.cursor()

    logger.info("Récupération des PRMs en exploitation depuis R_Centrale_EFFICY")

    sql_query = """
        SELECT
            F_REF_Exploit,
            [Numero_PRM]
        FROM
            [dbo].[R_Centrale_EFFICY]
        WHERE
            [Numero_PRM] IS NOT NULL
            AND [Numero_PRM] <> ''
    """

    try:
        cursor.execute(sql_query)
    except Exception as e:
        logger.error(f"Récupération des PRMs échouée : {e}")
        raise

    columns = [column[0] for column in cursor.description]
    rows = cursor.fetchall()
    df = pd.DataFrame.from_records(rows, columns=columns)

    logger.info(f"{len(df)} PRM(s) en exploitation trouvés")
    logger.info(tabulate(df.head(10), headers="keys", tablefmt="psql", showindex=False))
    return df


def get_last_chantier_date(connection: pyodbc.Connection) -> pd.Timestamp | None:
    logger = logging.getLogger(__name__)
    cursor = connection.cursor()

    try:
        cursor.execute("SELECT MAX(dateDebut) AS derniere_date FROM [dbo].[T_EXPL_CHANTIER_ENEDIS_IMPACT]")
    except Exception as e:
        logger.error(f"Récupération de la dernière date échouée : {e}")
        raise

    row = cursor.fetchone()
    if row and row[0] is not None:
        last_date = pd.Timestamp(row[0])
        logger.info(f"Dernière date en BDD : {last_date}")
        return last_date

    logger.info("Aucun impact existant en BDD, utilisation de la date par défaut (hier)")
    return None


def upsert_chantiers(connection: pyodbc.Connection, df: pd.DataFrame) -> int:
    logger = logging.getLogger(__name__)

    if df.empty:
        logger.info("Aucun chantier à insérer/mettre à jour")
        return 0

    cursor = connection.cursor()

    merge_sql = """
        MERGE [dbo].[T_EXPL_CHANTIER_ENEDIS] AS target
        USING (VALUES (?, ?, ?, ?, ?, ?, ?, ?)) AS source
            (pk_id_chantier, dateDebut, dateFin, statusChantier,
             dateCreation, dateModification, typeChantier, motifChantier)
        ON target.pk_id_chantier = source.pk_id_chantier
        WHEN MATCHED AND (
            ISNULL(target.statusChantier, '') <> ISNULL(source.statusChantier, '')
            OR ISNULL(CAST(target.dateModification AS NVARCHAR), '')
               <> ISNULL(CAST(source.dateModification AS NVARCHAR), '')
        ) THEN
            UPDATE SET
                dateDebut        = source.dateDebut,
                dateFin          = source.dateFin,
                statusChantier   = source.statusChantier,
                dateCreation     = source.dateCreation,
                dateModification = source.dateModification,
                typeChantier     = source.typeChantier,
                motifChantier    = source.motifChantier
        WHEN NOT MATCHED THEN
            INSERT (pk_id_chantier, dateDebut, dateFin, statusChantier,
                    dateCreation, dateModification, typeChantier, motifChantier)
            VALUES (source.pk_id_chantier, source.dateDebut, source.dateFin,
                    source.statusChantier, source.dateCreation, source.dateModification,
                    source.typeChantier, source.motifChantier);
    """

    count = 0
    for _, row in df.iterrows():
        cursor.execute(
            merge_sql,
            row["pk_id_chantier"],
            row["dateDebut"],
            row["dateFin"],
            row["statusChantier"],
            row.get("dateCreation"),
            row.get("dateModification"),
            row["typeChantier"],
            row.get("motifChantier"),
        )
        count += cursor.rowcount

    connection.commit()
    logger.info(f"UPSERT T_EXPL_CHANTIER_ENEDIS : {count} ligne(s) affectée(s)")
    return count


def upsert_impacts(connection: pyodbc.Connection, df: pd.DataFrame) -> int:
    logger = logging.getLogger(__name__)

    if df.empty:
        logger.info("Aucun impact à insérer/mettre à jour")
        return 0

    cursor = connection.cursor()

    merge_sql = """
        MERGE [dbo].[T_EXPL_CHANTIER_ENEDIS_IMPACT] AS target
        USING (VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)) AS source
            (pk_id_impact, fk_id_chantier, dateDebut, dateFin, valeurLimitation,
             typeIndispo, libMotifIntervention, prm, numeroContrat)
        ON target.pk_id_impact = source.pk_id_impact
        WHEN MATCHED AND (
            ISNULL(target.valeurLimitation, -1) <> ISNULL(source.valeurLimitation, -1)
            OR ISNULL(target.typeIndispo, -1) <> ISNULL(source.typeIndispo, -1)
        ) THEN
            UPDATE SET
                fk_id_chantier       = source.fk_id_chantier,
                dateDebut            = source.dateDebut,
                dateFin              = source.dateFin,
                valeurLimitation     = source.valeurLimitation,
                typeIndispo          = source.typeIndispo,
                libMotifIntervention = source.libMotifIntervention,
                prm                  = source.prm,
                numeroContrat        = source.numeroContrat
        WHEN NOT MATCHED THEN
            INSERT (pk_id_impact, fk_id_chantier, dateDebut, dateFin, valeurLimitation,
                    typeIndispo, libMotifIntervention, prm, numeroContrat)
            VALUES (source.pk_id_impact, source.fk_id_chantier, source.dateDebut,
                    source.dateFin, source.valeurLimitation, source.typeIndispo,
                    source.libMotifIntervention, source.prm, source.numeroContrat);
    """

    count = 0
    for _, row in df.iterrows():
        cursor.execute(
            merge_sql,
            row["pk_id_impact"],
            row["fk_id_chantier"],
            row["dateDebut"],
            row["dateFin"],
            row.get("valeurLimitation"),
            row.get("typeIndispo"),
            row.get("libMotifIntervention"),
            row.get("prm"),
            row.get("numeroContrat"),
        )
        count += cursor.rowcount

    connection.commit()
    logger.info(f"UPSERT T_EXPL_CHANTIER_ENEDIS_IMPACT : {count} ligne(s) affectée(s)")
    return count
