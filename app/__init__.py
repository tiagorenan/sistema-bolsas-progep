import hashlib
import hmac
import html
import json
import os
import re
import secrets
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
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



def _utc_now():
    return datetime.now(timezone.utc)


def _token_hash(raw_token):
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _new_account_token(conn, role, purpose, target_email=None):
    now = _utc_now()
    conn.execute(
        "UPDATE tokens_recuperacao SET used_at=? WHERE role=? AND purpose=? AND used_at IS NULL",
        (now.isoformat(), role, purpose),
    )
    raw_token = secrets.token_urlsafe(32)
    expires_at = (now + timedelta(minutes=30)).isoformat()
    conn.execute(
        """INSERT INTO tokens_recuperacao (role, purpose, token_hash, target_email, expires_at)
           VALUES (?, ?, ?, ?, ?)""",
        (role, purpose, _token_hash(raw_token), target_email, expires_at),
    )
    return raw_token


def _valid_account_token(conn, raw_token, purpose):
    if not raw_token or len(raw_token) > 200:
        return None
    row = conn.execute(
        """SELECT id, role, purpose, target_email, expires_at
           FROM tokens_recuperacao
           WHERE token_hash=? AND purpose=? AND used_at IS NULL""",
        (_token_hash(raw_token), purpose),
    ).fetchone()
    if not row:
        return None
    try:
        expires_at = datetime.fromisoformat(row["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    if expires_at <= _utc_now():
        return None
    return row


def _send_account_email(to_email, subject, html_body, text_body):
    """Send transactional mail via Resend or authenticated SMTP (e.g. Gmail)."""
    api_key = os.environ.get("RESEND_API_KEY")
    from_email = os.environ.get("MAIL_FROM")
    if api_key and from_email:
        payload = json.dumps({
            "from": from_email,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as response:
                return 200 <= response.status < 300
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
            return False

    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_username = os.environ.get("SMTP_USERNAME", "").strip()
    smtp_password = os.environ.get("SMTP_PASSWORD", "")
    smtp_port = int(os.environ.get("SMTP_PORT", "465"))
    if not all((smtp_host, smtp_username, smtp_password)):
        return False

    from email.message import EmailMessage
    import smtplib
    import ssl

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = from_email or smtp_username
    message["To"] = to_email
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")
    try:
        context = ssl.create_default_context()
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=12, context=context) as server:
                server.login(smtp_username, smtp_password)
                server.send_message(message)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=12) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(smtp_username, smtp_password)
                server.send_message(message)
        return True
    except (OSError, smtplib.SMTPException, TimeoutError, ValueError):
        return False


def _public_link(endpoint, **values):
    base_url = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base_url and os.environ.get("APP_ENV", "").lower() != "production":
        base_url = request.url_root.rstrip("/")
    if not base_url or (os.environ.get("APP_ENV", "").lower() == "production" and not base_url.startswith("https://")):
        return None
    return base_url + url_for(endpoint, **values)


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
        public = {"healthz", "login", "logout", "static", "access_estagio", "access_bolsa", "access_gestor", "forgot_password", "reset_password", "confirm_email"}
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
            if request.endpoint not in {"main.dashboard", "main.regras_prazo", "main.excluir_registros", "main.reabrir_pagamento", "main.lixeira_registros", "main.restaurar_lixeira"}:
                abort(403)
            return None

        expected = role
        modality = request.view_args.get("modalidade") if request.view_args else None
        modality = modality or request.args.get("modalidade") or request.form.get("modalidade")
        modality = {"estagios": "ESTAGIO", "bolsas": "BOLSA"}.get(modality, modality)
        if modality and modality != expected:
            abort(403)

        if request.endpoint == "main.dashboard":
            return None
        if request.endpoint in {"main.unidades", "main.editar_unidade", "main.nova_vaga", "main.editar_vaga"}:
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
            """SELECT u.role, u.username, u.display_name, c.email, c.pending_email
               FROM usuarios_sistema u
               LEFT JOIN usuarios_contato c ON c.role=u.role
               WHERE u.role=?""",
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
            new_email = request.form.get("email", "").strip().lower()
            new_password = request.form.get("new_password", "")
            confirm_password = request.form.get("confirm_password", "")
            stored = conn.execute(
                "SELECT password_hash FROM usuarios_sistema WHERE role=?", (role,)
            ).fetchone()
            if not check_password_hash(stored["password_hash"], current_password):
                flash("A senha atual não confere.", "danger")
            elif not new_username or not display_name:
                flash("Preencha o nome e o usuário de acesso.", "danger")
            elif new_email and not re.fullmatch(r"[^@\s]+@[^\s@]+\.[^\s@]+", new_email):
                flash("Informe um endereço de e-mail válido.", "danger")
            elif new_password and len(new_password) < 10:
                flash("A nova senha deve ter pelo menos 10 caracteres.", "danger")
            elif new_password and new_password != confirm_password:
                flash("A confirmação da nova senha não confere.", "danger")
            else:
                try:
                    duplicate_user = conn.execute(
                        "SELECT role FROM usuarios_sistema WHERE username=? AND role<>?",
                        (new_username, role),
                    ).fetchone()
                    duplicate_email = conn.execute(
                        """SELECT role FROM usuarios_contato
                           WHERE role<>? AND (LOWER(email)=? OR LOWER(pending_email)=?)""",
                        (role, new_email, new_email),
                    ).fetchone() if new_email else None
                    if duplicate_user:
                        flash("Este usuário de acesso já está em uso.", "danger")
                    elif duplicate_email:
                        flash("Este e-mail já está associado a outra conta.", "danger")
                    else:
                        if new_password:
                            conn.execute(
                                """UPDATE usuarios_sistema
                                   SET username=?, display_name=?, password_hash=?, updated_at=CURRENT_TIMESTAMP
                                   WHERE role=?""",
                                (new_username, display_name, generate_password_hash(new_password), role),
                            )
                        else:
                            conn.execute(
                                """UPDATE usuarios_sistema SET username=?, display_name=?,
                                   updated_at=CURRENT_TIMESTAMP WHERE role=?""",
                                (new_username, display_name, role),
                            )
                        current_email = (user["email"] or "").lower()
                        if new_email != current_email:
                            conn.execute(
                                """INSERT INTO usuarios_contato (role, email, pending_email, email_verified_at)
                                   VALUES (?, NULL, ?, NULL)
                                   ON CONFLICT(role) DO UPDATE SET
                                   pending_email=excluded.pending_email, updated_at=CURRENT_TIMESTAMP""",
                                (role, new_email or None),
                            )
                            if new_email:
                                recent_verifications = conn.execute(
                                    """SELECT COUNT(*) FROM tokens_recuperacao
                                       WHERE role=? AND purpose='email_verify' AND created_at >= ?""",
                                    (role, (_utc_now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")),
                                ).fetchone()[0]
                                if recent_verifications < 5:
                                    raw_token = _new_account_token(conn, role, "email_verify", new_email)
                                    verification_link = _public_link("confirm_email", token=raw_token)
                                else:
                                    verification_link = None
                            else:
                                verification_link = None
                        else:
                            verification_link = None
                        conn.commit()
                        session["username"] = new_username
                        session["display_name"] = display_name
                        if new_email and new_email != current_email:
                            if verification_link:
                                safe_name = html.escape(display_name)
                                safe_link = html.escape(verification_link, quote=True)
                                sent = _send_account_email(
                                    new_email,
                                    "Confirme seu e-mail - SUGEB",
                                    f"<p>Olá, {safe_name}.</p><p>Confirme seu endereço de e-mail para usar a recuperação de senha:</p><p><a href=\"{safe_link}\">Confirmar e-mail</a></p><p>O link expira em 30 minutos.</p>",
                                    f"Olá, {display_name}. Confirme seu e-mail neste link: {verification_link}. O link expira em 30 minutos.",
                                )
                                if sent:
                                    flash("Perfil atualizado. Enviamos um link para confirmar seu novo e-mail.", "success")
                                else:
                                    flash("Perfil atualizado, mas o envio do e-mail não está configurado ou falhou. Tente salvar novamente após a configuração.", "warning")
                            else:
                                flash("Perfil atualizado. O envio de e-mail ainda não está configurado.", "warning")
                        else:
                            flash("Dados do perfil atualizados com sucesso." if not new_password else "Nome e senha atualizados com sucesso.", "success")
                        user = {
                            "role": role, "username": new_username, "display_name": display_name,
                            "email": current_email if new_email == current_email else user["email"],
                            "pending_email": new_email if new_email != current_email else user["pending_email"],
                        }
                except Exception:
                    conn.rollback()
                    flash("Não foi possível atualizar os dados. Verifique se o usuário ou e-mail já existe.", "danger")
        conn.close()
        return render_template("perfil.html", user=user)

    @app.route("/esqueci-senha", methods=["GET", "POST"])
    def forgot_password():
        if request.method == "POST":
            email_address = request.form.get("email", "").strip().lower()
            if email_address and len(email_address) <= 254:
                conn = init_auth_connection()
                account = conn.execute(
                    """SELECT u.role, u.display_name
                       FROM usuarios_sistema u
                       JOIN usuarios_contato c ON c.role=u.role
                       WHERE LOWER(c.email)=? AND c.email_verified_at IS NOT NULL""",
                    (email_address,),
                ).fetchone()
                if account:
                    recent = conn.execute(
                        """SELECT COUNT(*) FROM tokens_recuperacao
                           WHERE role=? AND purpose='password_reset'
                           AND created_at >= ?""",
                        (account["role"], (_utc_now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")),
                    ).fetchone()[0]
                    if recent < 5:
                        raw_token = _new_account_token(conn, account["role"], "password_reset", email_address)
                        conn.commit()
                        reset_link = _public_link("reset_password", token=raw_token)
                        if reset_link:
                            safe_name = html.escape(account["display_name"])
                            safe_link = html.escape(reset_link, quote=True)
                            _send_account_email(
                                email_address,
                                "Redefinição de senha - SUGEB",
                                f"<p>Olá, {safe_name}.</p><p>Recebemos uma solicitação para redefinir a senha da sua conta SUGEB.</p><p><a href=\"{safe_link}\">Criar nova senha</a></p><p>O link expira em 30 minutos e só pode ser usado uma vez. Se você não solicitou a alteração, ignore este e-mail.</p>",
                                f"Olá, {account['display_name']}. Redefina sua senha neste link: {reset_link}. O link expira em 30 minutos. Se não solicitou, ignore.",
                            )
                conn.close()
            flash("Se houver uma conta com esse e-mail confirmado, enviaremos as instruções de recuperação.", "success")
        return render_template("esqueci_senha.html")

    @app.route("/redefinir-senha/<token>", methods=["GET", "POST"])
    def reset_password(token):
        conn = init_auth_connection()
        token_row = _valid_account_token(conn, token, "password_reset")
        if not token_row:
            conn.close()
            return render_template("redefinir_senha.html", valid=False)
        if request.method == "POST":
            new_password = request.form.get("new_password", "")
            confirm_password = request.form.get("confirm_password", "")
            if len(new_password) < 10:
                flash("A nova senha deve ter pelo menos 10 caracteres.", "danger")
            elif new_password != confirm_password:
                flash("A confirmação da senha não confere.", "danger")
            else:
                now = _utc_now().isoformat()
                conn.execute(
                    "UPDATE usuarios_sistema SET password_hash=?, updated_at=CURRENT_TIMESTAMP WHERE role=?",
                    (generate_password_hash(new_password), token_row["role"]),
                )
                conn.execute(
                    "UPDATE tokens_recuperacao SET used_at=? WHERE role=? AND purpose='password_reset' AND used_at IS NULL",
                    (now, token_row["role"]),
                )
                conn.commit()
                conn.close()
                session.clear()
                flash("Senha redefinida. Entre com sua nova senha.", "success")
                return redirect(url_for("login"))
        conn.close()
        return render_template("redefinir_senha.html", valid=True)

    @app.route("/confirmar-email/<token>", methods=["GET", "POST"])
    def confirm_email(token):
        conn = init_auth_connection()
        token_row = _valid_account_token(conn, token, "email_verify")
        if not token_row:
            conn.close()
            return render_template("confirmar_email.html", valid=False, success=False)
        if request.method == "GET":
            conn.close()
            return render_template("confirmar_email.html", valid=True, success=False)
        now = _utc_now().isoformat()
        updated = conn.execute(
            """UPDATE usuarios_contato SET email=pending_email, pending_email=NULL,
               email_verified_at=?, updated_at=CURRENT_TIMESTAMP
               WHERE role=? AND pending_email=?""",
            (now, token_row["role"], token_row["target_email"]),
        )
        if updated.rowcount:
            conn.execute("UPDATE tokens_recuperacao SET used_at=? WHERE id=?", (now, token_row["id"]))
            conn.commit()
            conn.close()
            return render_template("confirmar_email.html", valid=True, success=True)
        conn.close()
        return render_template("confirmar_email.html", valid=False, success=False)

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

    @app.template_filter("cpf")
    def fmt_cpf(value):
        if value is None:
            return "—"
        digits = re.sub(r"\D", "", str(value))
        if len(digits) != 11:
            return value
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"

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
