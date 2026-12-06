import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("PO_MERGEFLOW_DATA_DIR", Path.cwd() / "data")).expanduser()
if os.environ.get("PO_MERGEFLOW_DATA_DIR"):
    REGISTRY_DATA_DIR = DATA_DIR
elif os.name == "nt" and os.environ.get("APPDATA"):
    REGISTRY_DATA_DIR = Path(os.environ["APPDATA"]) / "PO Merge Flow" / "data"
else:
    REGISTRY_DATA_DIR = DATA_DIR
UPLOAD_DIR = DATA_DIR / "uploads"
OUTPUT_DIR = DATA_DIR / "exports"
TEMP_DIR = DATA_DIR / "temp"
LEARNED_REGISTRY_PATH = REGISTRY_DATA_DIR / "learned_supplier_registry.json"
REGISTRY_DB_PATH = Path(
    os.environ.get("PO_MERGEFLOW_REGISTRY_DB", REGISTRY_DATA_DIR / "supplier_registry.sqlite3")
).expanduser()
if os.environ.get("LOCALAPPDATA"):
    DEFAULT_REGISTRY_BACKUP_DIR = Path(os.environ["LOCALAPPDATA"]) / "PO Merge Flow" / "registry-backups"
else:
    DEFAULT_REGISTRY_BACKUP_DIR = DATA_DIR / "registry-backups"
REGISTRY_BACKUP_DIR = Path(
    os.environ.get("PO_MERGEFLOW_REGISTRY_BACKUP_DIR", DEFAULT_REGISTRY_BACKUP_DIR)
).expanduser()
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_BATCH_FILES = 100
MAX_BATCH_UPLOAD_BYTES = 500 * 1024 * 1024

UPLOAD_DIR.mkdir(exist_ok=True, parents=True)
OUTPUT_DIR.mkdir(exist_ok=True, parents=True)
TEMP_DIR.mkdir(exist_ok=True, parents=True)

DEFAULT_CURRENCY = "BDT"
