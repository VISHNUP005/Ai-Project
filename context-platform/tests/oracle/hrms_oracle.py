"""TEST-ONLY oracle. Run with the HRMS virtualenv inside a materialised copy of one HRMS ref.
It executes the HRMS app (our own sample code) to print what FastAPI/SQLAlchemy themselves report,
so the platform's static analysis can be checked against ground truth. The engine never does this."""
import json
import os
import sys

os.environ["HRMS_DATABASE_URL"] = "sqlite://"
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True
sys.path.insert(0, os.getcwd())

from app.main import app as fastapi_app  # noqa: E402
import app.models  # noqa: E402,F401  (registers all tables)
from app.database import Base  # noqa: E402

tables = {t.name: {"columns": {c.name: {"nullable": c.nullable, "primary_key": c.primary_key, "type": type(c.type).__name__,
                                        "foreign_keys": [fk.target_fullname for fk in c.foreign_keys]} for c in t.columns}}
          for t in Base.metadata.tables.values()}
print(json.dumps({"openapi": fastapi_app.openapi(), "tables": tables}))
