import json
import logging
import smtplib
import traceback
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import pandas as pd

SCRIPT_NAME = "DISPO Réseau — Import chantiers"


def _load_smtp_config(config: dict) -> dict:
    logger = logging.getLogger(__name__)

    config_path = Path(config["EnvPath"]) / config["SmtpConfigFile"]
    try:
        with open(config_path, "r") as f:
            smtp_config = json.load(f)
    except Exception as e:
        logger.error(f"Chargement des credentials SMTP échoué : {e}")
        raise

    logger.info("Credentials SMTP chargés avec succès")
    return smtp_config


def _send_email(config: dict, subject: str, text: str, html: str, to_addrs: list[str]) -> None:
    logger = logging.getLogger(__name__)

    smtp_config = _load_smtp_config(config)

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = config["SmtpFromEmail"]
    msg["To"] = ", ".join(to_addrs)
    msg.attach(MIMEText(text, "plain"))
    msg.attach(MIMEText(html, "html"))

    s = smtplib.SMTP(smtp_config["SmtpServer"])
    s.sendmail(config["SmtpFromEmail"], to_addrs, msg.as_string())
    s.quit()

    logger.info("Mail envoyé avec succès")


def send_summary_email(
    config: dict,
    df_chantiers: pd.DataFrame,
    df_impacts: pd.DataFrame,
    df_skipped: pd.DataFrame,
) -> None:
    logger = logging.getLogger(__name__)

    try:
        subject = config["SmtpFromLabel"] + "Exécution terminée avec succès"
        to_addrs = [config["SmtpToEmail"]]

        nb_chantiers = len(df_chantiers)
        nb_impacts = len(df_impacts)

        text = f"Bonjour,\n\nLe script {SCRIPT_NAME} s'est terminé avec succès.\n\n"
        text += f"{nb_chantiers} chantier(s) traité(s), {nb_impacts} impact(s) traité(s).\n"
        if not df_skipped.empty:
            text += f"\n{len(df_skipped)} erreur(s) non fatale(s).\n"
        text += "\nBonne journée !"

        html_chantiers = (
            df_chantiers.to_html(index=False, border=1)
            if not df_chantiers.empty
            else "<p><i>Aucun chantier traité.</i></p>"
        )

        html_skipped = ""
        if not df_skipped.empty:
            html_skipped = f"""
                <h3 style="color:orange;">Erreurs : {len(df_skipped)}</h3>
                {df_skipped.to_html(index=False, border=1)}
            """

        html = f"""
            <html><body>
                <p>Bonjour,</p>
                <p>Le script <b>{SCRIPT_NAME}</b> s'est terminé avec succès.</p>
                <h3>{nb_chantiers} chantier(s) / {nb_impacts} impact(s) traité(s)</h3>
                {html_chantiers}
                {html_skipped}
                <p>Bonne journée !</p>
            </body></html>
        """

        _send_email(config, subject, text, html, to_addrs)

    except Exception as e:
        logger.error(f"Erreur lors de l'envoi du mail de synthèse : {e}")


def send_error_email(config: dict, error: Exception) -> None:
    logger = logging.getLogger(__name__)

    try:
        subject = config["SmtpFromLabel"] + "ECHEC de l'exécution"
        to_addrs = [config["SmtpToEmail"], config["SmtpToEmail_OnError"]]

        error_text = "".join(traceback.format_exception(type(error), error, error.__traceback__))

        text = (
            f"Bonjour,\n\n"
            f"Le script {SCRIPT_NAME} a rencontré une erreur fatale.\n\n"
            f"Erreur : {error}\n\n"
            f"Détail :\n{error_text}\n\n"
            f"Merci de vérifier les logs."
        )

        html = f"""
            <html><body>
                <p>Bonjour,</p>
                <p>Le script <b>{SCRIPT_NAME}</b> a rencontré une
                   <span style="color:red;"><b>erreur fatale</b></span>.</p>
                <p><b>Erreur :</b> {error}</p>
                <pre style="background:#f4f4f4;padding:10px;border:1px solid #ddd;">{error_text}</pre>
                <p>Merci de vérifier les logs.</p>
            </body></html>
        """

        _send_email(config, subject, text, html, to_addrs)

    except Exception as e:
        logger.error(f"Erreur lors de l'envoi du mail d'erreur : {e}")
