import logging

from src.disporeseau.config import load_configuration
from src.disporeseau.database import DatabaseConnection
from src.disporeseau.email import send_summary_email, send_error_email
from src.disporeseau.processing import process_disporeseau


def main() -> None:
    logger = logging.getLogger(__name__)
    logging.getLogger().setLevel(logging.DEBUG)

    config = load_configuration("disporeseau")

    mode = "DEV" if config.get("is_dev") else "PROD"
    logger.info("============================================")
    logger.info(f" Lancement du script DISPO Réseau [{mode}]")
    logger.info("============================================")

    try:
        with DatabaseConnection(config, "BDD_dbMiddle_password.json") as conn:
            logger.info("Connexion BDD établie")
            df_chantiers, df_impacts, df_skipped = process_disporeseau(conn, config)

        logger.info("============================================")
        logger.info(f" Fin de script - {len(df_chantiers)} chantiers, {len(df_impacts)} impacts traités")
        logger.info("============================================")

        send_summary_email(config, df_chantiers, df_impacts, df_skipped)

    except Exception as e:
        logger.error(f"Erreur fatale du script : {e}", exc_info=True)
        send_error_email(config, e)

if __name__ == "__main__":
    main()
