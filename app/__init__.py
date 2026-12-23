import hmac
import os
from datetime import timedelta
from urllib.parse import urlsplit

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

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


def init_auth_connection():
    from .models.models import get_conn
    return get_conn()


def bootstrap_auth_users():
    from .models.models import get_conn
    conn = get_conn()
    for role, (user_key, hash_key) in ROLE_CONFIG.items():
        username = os.environ.get(user_key)
        password_hash = os.environ.get(hash_key)
        if username and password_hash:
            conn.execute(
                """INSERT INTO usuarios_sistema (role, username, display_name, password_hash)
                   VALUES (?, ?, ?, ?) ON CONFLICT(role) DO NOTHING""",
                (role, username, username, password_hash),
            )
    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM usuarios_sistema").fetchone()[0]
    conn.close()
    return count > 0


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    production = os.environ.get("APP_ENV", "").lower() == "production"
    if production:
        required = ["SECRET_KEY", "DATABASE_URL"]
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
        public = {"healthz", "login", "logout", "static", "access_estagio", "access_bolsa", "access_gestor"}
        if request.endpoint in public:
            return None

        # Compatibilidade para desenvolvimento local sem credenciais configuradas.
        if not production and not app.config.get("AUTH_ENABLED"):
            return None

        role = session.get("role")
        if role not in ROLE_CONFIG:
            next_path = request.full_path if request.query_string else request.path
            return redirect(url_for("login", next=next_path))

        if request.endpoint == "profile":
            return None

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

    @app.route("/perfil", methods=["GET", "POST"])
    def profile():
        role = session.get("role")
        conn = init_auth_connection()
        user = conn.execute(
            "SELECT role, username, display_name FROM usuarios_sistema WHERE role=?",
            (role,),
        ).fetchone()
        if not user:
            conn.close()
            session.clear()
            flash("Conta não encontrada. Solicite a regularização do acesso.", "danger")
            return redirect(url_for("login"))
        if request.method == "POST":
            current_password = request.form.get("current_password", "")
            new_username = request.form.get("username", "").strip()
            display_name = request.form.get("display_name", "").strip()
            new_password = request.form.get("new_password", "")
            confirm_password = request.form.get("confirm_password", "")
            stored = conn.execute(
                "SELECT password_hash FROM usuarios_sistema WHERE role=?", (role,)
            ).fetchone()
            if not check_password_hash(stored["password_hash"], current_password):
                flash("A senha atual não confere.", "danger")
            elif not new_username or not display_name:
                flash("Preencha o nome e o usuário de acesso.", "danger")
            elif new_password and len(new_password) < 10:
                flash("A nova senha deve ter pelo menos 10 caracteres.", "danger")
            elif new_password and new_password != confirm_password:
                flash("A confirmação da nova senha não confere.", "danger")
            else:
                try:
                    duplicate = conn.execute(
                        "SELECT role FROM usuarios_sistema WHERE username=? AND role<>?",
                        (new_username, role),
                    ).fetchone()
                    if duplicate:
                        flash("Este usuário de acesso já está em uso.", "danger")
                    elif new_password:
                        conn.execute(
                            "UPDATE usuarios_sistema SET username=?, display_name=?, password_hash=?, updated_at=CURRENT_TIMESTAMP WHERE role=?",
                            (new_username, display_name, generate_password_hash(new_password), role),
                        )
                        conn.commit()
                        session["username"] = new_username
                        session["display_name"] = display_name
                        flash("Nome e senha atualizados com sucesso.", "success")
                        user = {"role": role, "username": new_username, "display_name": display_name}
                    else:
                        conn.execute(
                            "UPDATE usuarios_sistema SET username=?, display_name=?, updated_at=CURRENT_TIMESTAMP WHERE role=?",
                            (new_username, display_name, role),
                        )
                        conn.commit()
                        session["username"] = new_username
                        session["display_name"] = display_name
                        flash("Dados do perfil atualizados com sucesso.", "success")
                        user = {"role": role, "username": new_username, "display_name": display_name}
                except Exception:
                    conn.rollback()
                    flash("Não foi possível atualizar os dados. Verifique se o usuário já existe.", "danger")
        conn.close()
        return render_template("perfil.html", user=user)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        selected_role = request.values.get("role", "").upper()
        if selected_role and selected_role not in ROLE_CONFIG:
            abort(400)
        if request.method == "POST":
            role = selected_role
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            conn = init_auth_connection()
            account = conn.execute(
                "SELECT username, display_name, password_hash FROM usuarios_sistema WHERE role=?",
                (role,),
            ).fetchone() if role else None
            conn.close()
            if account and hmac.compare_digest(username, account["username"]) and check_password_hash(account["password_hash"], password):
                session.clear()
                session["authenticated"] = True
                session["username"] = username
                session["display_name"] = account["display_name"]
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
    app.config["AUTH_ENABLED"] = bootstrap_auth_users()
    if production and not app.config["AUTH_ENABLED"]:
        raise RuntimeError("Nenhuma conta de acesso foi inicializada no banco de dados.")
    from .routes.main import main_bp
    app.register_blueprint(main_bp)
    return app
