import hmac
import os
from datetime import timedelta
from urllib.parse import urlsplit

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import check_password_hash

from .models.models import init_db


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    production = os.environ.get("APP_ENV", "").lower() == "production"
    admin_username = os.environ.get("ADMIN_USERNAME")
    admin_password_hash = os.environ.get("ADMIN_PASSWORD_HASH")
    origin_token = os.environ.get("ORIGIN_TOKEN")

    if production:
        missing = [
            name for name, value in (
                ("SECRET_KEY", os.environ.get("SECRET_KEY")),
                ("ORIGIN_TOKEN", origin_token),
                ("ADMIN_USERNAME", admin_username),
                ("ADMIN_PASSWORD_HASH", admin_password_hash),
                ("DATABASE_URL", os.environ.get("DATABASE_URL")),
            ) if not value
        ]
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
    def enforce_origin_and_login():
        if request.endpoint == "healthz":
            return None

        if origin_token and not hmac.compare_digest(
            request.headers.get("X-Origin-Token", ""), origin_token
        ):
            abort(403)

        if request.endpoint in {"login", "static"} or not (admin_username and admin_password_hash):
            return None

        if not session.get("authenticated"):
            next_path = request.full_path if request.query_string else request.path
            return redirect(url_for("login", next=next_path))
        return None

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not (admin_username and admin_password_hash):
            if production:
                abort(503)
            flash("Configure ADMIN_USERNAME e ADMIN_PASSWORD_HASH para habilitar o login.", "warning")
            return render_template("login.html")

        if session.get("authenticated"):
            return redirect(url_for("main.dashboard"))

        if request.method == "POST":
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            if hmac.compare_digest(username, admin_username) and check_password_hash(admin_password_hash, password):
                session.clear()
                session["authenticated"] = True
                session["username"] = username
                session.permanent = True
                destination = request.form.get("next", "")
                parsed = urlsplit(destination)
                if destination.startswith("/") and not destination.startswith("//") and not parsed.netloc:
                    return redirect(destination)
                return redirect(url_for("main.dashboard"))
            flash("Usuário ou senha inválidos.", "danger")

        return render_template("login.html", next=request.args.get("next", ""))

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

    # Contexto e filtros usados pelos templates existentes.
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
