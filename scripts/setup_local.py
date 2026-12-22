from getpass import getpass
from pathlib import Path
import secrets

from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"

def ask_account(label, default_user):
    username = input(f"Usuário para {label} [{default_user}]: ").strip() or default_user
    while True:
        password = getpass(f"Senha para {label} (mínimo 12 caracteres): ")
        confirm = getpass("Confirme a senha: ")
        if password != confirm:
            print("As senhas não coincidem. Tente novamente.")
        elif len(password) < 12:
            print("Use pelo menos 12 caracteres.")
        else:
            break
    return username, generate_password_hash(password)

def main():
    print("Configuração local do Sistema PROGEP/UFPE")
    print("As credenciais serão gravadas apenas no arquivo .env local (ignorado pelo Git).")
    accounts = [
        ("Estágios", "ESTAGIO", "estagio.local"),
        ("Bolsas PROMULTI", "BOLSA", "bolsa.local"),
        ("Gestor", "GESTOR", "gestor.local"),
    ]
    lines = [
        "APP_ENV=development",
        f"SECRET_KEY={secrets.token_urlsafe(48)}",
        "FLASK_DEBUG=1",
    ]
    for label, role, default_user in accounts:
        username, password_hash = ask_account(label, default_user)
        lines.extend([f"{role}_USERNAME={username}", f"{role}_PASSWORD_HASH={password_hash}"])
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nArquivo criado: {ENV_FILE}")
    print("Agora execute: python run.py")
    print("Não compartilhe nem envie o arquivo .env ao GitHub.")

if __name__ == "__main__":
    main()
