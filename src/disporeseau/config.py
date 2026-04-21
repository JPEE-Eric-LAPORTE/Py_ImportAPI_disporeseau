import logging
import os
from pathlib import Path
from xml.etree import ElementTree as ET

from dotenv import load_dotenv


def load_configuration(project: str) -> dict:
    load_dotenv()

    tree = ET.parse(Path(__file__).resolve().parents[2] / "config" / "Config.xml")
    root = tree.getroot()

    config: dict[str, str] = {}
    for elem in root.findall(".//add"):
        key = elem.get("key")
        value = elem.get("value")
        config[key] = value

    environment = os.getenv("ENVIRONMENT", "prod").lower()

    config["is_dev"] = environment == "dev"

    if environment == "dev":
        config[project + "_LogFilePath"] = config["DEV_" + project + "_LogFilePath"]
        config["WorkingPath"] = config["DEV_WorkingPath"]
        config["EnvPath"] = config["DEV_EnvPath"]

    logging.basicConfig(
        format="%(asctime)s - %(filename)s -  %(name)s - %(lineno)d - %(funcName)s - %(levelname)s - %(message)s",
        handlers=[
            logging.FileHandler(config[project + "_LogFilePath"]),
            logging.StreamHandler(),
        ],
    )

    return config
