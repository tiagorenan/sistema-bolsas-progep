from dotenv import load_dotenv
load_dotenv()

import os
from app import create_app

app = create_app()

if __name__ == "__main__":
    print("=" * 60)
    print("  SISTEMA PROGEP/UFPE - INICIADO")
    print("  Acesse: http://127.0.0.1:5000")
    print("=" * 60)
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "").lower() in {"1", "true", "yes"},
    )
