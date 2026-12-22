import hmac
import os
from datetime import timedelta
from urllib.parse import urlsplit

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import check_password_hash

from .models.models import init_db

ROLE_CONFIG = {
    "ESTAGIO": ("ESTAGIO_USERNAME", "ESTAGIO_PASSWORD_HASH"),
    "BOLSA": ("BOLSA_USERNAME", "BOLSA_PASSWORD_HASH"),
    "GESTOR": ("GESTOR_USERNAME", "GESTOR_PASSWORD_HASH"),
}


def _credentials():
    return {
        role: (os.environ.get(user_key), os.environ.get(hash_key))
        for role, (user_key, hash_key) in ROLE_CONFIG.items()
    }


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    production = os.environ.get("APP_ENV", "").lower() == "production"
    origin_token = os.environ.get("ORIGIN_TOKEN")
    credentials = _credentials()

    if production:
        required = ["SECRET_KEY", "ORIGIN_TOKEN", "DATABASE_URL"]
        for user_key, hash_key in ROLE_CONFIG.values():
            required.extend([user_key, hash_key])
        missing = [key for key in required if not os.environ.get(key)]
        if missing:
            raise RuntimeError("Variáveis obrigatórias ausentes: " + ", ".join(missing))

    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or "local-development-key-change-me",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=production,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        WTF_CSRF_TIME_LIMIT=3600,
        WTF_CSRF_SSL_STRICT=production,
    )
    CSRFProtect(app)

    @app.before_request
    def enforce_origin_and_role():
        if request.endpoint == "healthz":
            return None
        if origin_token and not hmac.compare_digest(
            request.headers.get("X-Origin-Token", ""), origin_token
        ):
            abort(403)

        public = {"healthz", "login", "logout", "static", "access_estagio", "access_bolsa", "access_gestor"}
        if request.endpoint in public:
            return None

        # Compatibilidade para desenvolvimento local sem credenciais configuradas.
        if not production and not any(user and password for user, password in credentials.values()):
            return None

        role = session.get("role")
        if role not in ROLE_CONFIG:
            next_path = request.full_path if request.query_string else request.path
            return redirect(url_for("login", next=next_path))

        if role == "GESTOR":
            if request.endpoint != "main.dashboard":
                abort(403)
            return None

        expected = role
        modality = request.view_args.get("modalidade") if request.view_args else None
        modality = modality or request.args.get("modalidade") or request.form.get("modalidade")
        if modality and modality != expected:
            abort(403)

        if request.endpoint == "main.dashboard":
            return None
        if request.endpoint in {"main.unidades"}:
            if request.method != "GET":
                abort(403)
            return None
        if request.endpoint == "main.editar_unidade":
            return None
        if request.endpoint and request.endpoint.startswith("main."):
            return None
        abort(403)

    @app.route("/acesso/estagios")
    def access_estagio():
        return redirect(url_for("login", role="ESTAGIO"))

    @app.route("/acesso/bolsas")
    def access_bolsa():
        return redirect(url_for("login", role="BOLSA"))

    @app.route("/acesso/gestor")
    def access_gestor():
        return redirect(url_for("login", role="GESTOR"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        selected_role = request.values.get("role", "").upper()
        if selected_role and selected_role not in ROLE_CONFIG:
            abort(400)
        if request.method == "POST":
            role = selected_role
            username_key, hash_key = ROLE_CONFIG.get(role, (None, None))
            expected_user = os.environ.get(username_key) if username_key else None
            expected_hash = os.environ.get(hash_key) if hash_key else None
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            if expected_user and expected_hash and hmac.compare_digest(username, expected_user) and check_password_hash(expected_hash, password):
                session.clear()
                session["authenticated"] = True
                session["username"] = username
                session["role"] = role
                session.permanent = True
                destination = request.form.get("next", "")
                parsed = urlsplit(destination)
                if destination.startswith("/") and not destination.startswith("//") and not parsed.netloc:
                    return redirect(destination)
                return redirect(url_for("main.dashboard"))
            flash("Usuário ou senha inválidos para este perfil.", "danger")
        return render_template("login.html", role=selected_role, next=request.args.get("next", ""))

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("Sessão encerrada.", "success")
        return redirect(url_for("login"))

    @app.route("/healthz")
    def healthz():
        return jsonify({"status": "ok"}), 200

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        if production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.context_processor
    def inject_globals():
        from datetime import datetime
        meses = ["JANEIRO", "FEVEREIRO", "MARÇO", "ABRIL", "MAIO", "JUNHO",
                 "JULHO", "AGOSTO", "SETEMBRO", "OUTUBRO", "NOVEMBRO", "DEZEMBRO"]
        hoje = datetime.now()
        return dict(now_mes=f"{meses[hoje.month - 1]}/{hoje.year}")

    @app.template_filter("fmt_date")
    def fmt_date(value):
        from datetime import datetime
        if not value:
            return "—"
        try:
            return datetime.strptime(value, "%Y-%m-%d").strftime("%d/%m/%Y")
        except (TypeError, ValueError):
            return value

    @app.template_filter("brl")
    def brl(value):
        try:
            return f"R$ {float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        except (TypeError, ValueError):
            return "—"

    init_db()
    from .routes.main import main_bp
    app.register_blueprint(main_bp)
    return app
