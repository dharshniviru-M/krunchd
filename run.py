"""krunchd: python run.py  -> http://localhost:8000  (creates + seeds ota.db on first start)"""
import os
from ota.web import create_app, ensure_db

db = os.environ.get("OTA_DB", "ota.db")
ensure_db(db)
app = create_app(db)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), debug=False)
