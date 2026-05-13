from flask import Flask
from .models.models import init_db

def create_app():
    # Nota: No seu VS Code, os templates estão dentro de app/templates
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.secret_key = "progep_ufpe_2025_secret"

    init_db()

    # Filtros e Contexto Global (O que o Claude atualizou)
    @app.context_processor
    def inject_globals():
        from datetime import datetime
        meses = ["JANEIRO","FEVEREIRO","MARÇO","ABRIL","MAIO","JUNHO",
                  "JULHO","AGOSTO","SETEMBRO","OUTUBRO","NOVEMBRO","DEZEMBRO"]
        hoje = datetime.now()
        return dict(now_mes=f"{meses[hoje.month-1]}/{hoje.year}")

    @app.template_filter("fmt_date")
    def fmt_date(v):
        from datetime import datetime
        if not v: return "—"
        try: return datetime.strptime(v, "%Y-%m-%d").strftime("%d/%m/%Y")
        except: return v

    @app.template_filter("brl")
    def brl(v):
        try: return f"R$ {float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        except: return "—"

    # Registro das rotas
    from .routes.main import main_bp
    app.register_blueprint(main_bp)

    return app