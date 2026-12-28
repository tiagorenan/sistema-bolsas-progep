# Sistema de Gestão de Estágios e Bolsas — PROGEP/UFPE

Aplicação web em Python/Flask para apoiar rotinas administrativas de **Estágios Não Obrigatórios** e **Bolsas PROMULTI**, com controle de candidatos, convocações, contratos, frequência, unidades e relatórios.

> **Versão de portfólio:** este repositório é independente da operação institucional. Use somente dados fictícios. Nunca inclua CPFs, documentos, dados bancários, credenciais ou informações pessoais reais.

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white">
  <img alt="Flask" src="https://img.shields.io/badge/Flask-Web%20App-black?logo=flask">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-Local-003B57?logo=sqlite&logoColor=white">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-Suporte-4169E1?logo=postgresql&logoColor=white">
  <img alt="CI" src="https://github.com/tiagorenan/sistema-bolsas-progep/actions/workflows/ci.yml/badge.svg">
</p>

## Visão geral

O sistema centraliza fluxos administrativos em uma aplicação web com interface responsiva. As modalidades Estágio e Bolsa PROMULTI são isoladas por perfil de acesso, enquanto o perfil Gestor recebe apenas indicadores consolidados.

### Perfis e permissões

| Perfil | Acesso |
|---|---|
| **Estágio** | Candidatos, convocações e contratos de Estágio; cadastra centros/departamentos, cria e atualiza vagas de Estágio e altera somente o teto da sua modalidade. |
| **Bolsa PROMULTI** | Candidatos, convocações e contratos de Bolsa; cadastra centros/departamentos, cria e atualiza vagas PROMULTI e altera somente o teto da sua modalidade. |
| **Gestor** | Dashboard com indicadores agregados. Não acessa fichas individuais, CPFs, documentos ou dados bancários. |

Cada perfil possui uma conta independente armazenada no PostgreSQL (ou SQLite no desenvolvimento local). O primeiro início importa as contas legadas das variáveis privadas de ambiente; depois disso, nome de exibição, usuário e hash da senha são administrados pela seção **Meu perfil**. Cada responsável altera somente a própria conta, sem poder trocar o próprio nível de acesso.

## Funcionalidades

- Autenticação com entradas separadas por perfil e contas persistidas no banco de dados.
- Área **Meu perfil** para atualizar nome de exibição, usuário e senha, mediante confirmação da senha atual.
- Isolamento de dados e operações entre Estágio e Bolsa PROMULTI.
- Cadastro, edição, filtros e importação de candidatos por XLSX.
- Convocações por unidade, registro de resultados e histórico de rejeições.
- Gestão de contratos ativos e encerrados, com validações de unicidade e teto de vagas.
- Registro mensal de frequência.
- Cadastro de centros/departamentos, definição de teto por modalidade, criação de vagas e atualização dos status (Aberta, Em seleção e Ocupada), com isolamento entre Estágio e Bolsa.
- Dashboard gerencial com dados consolidados.
- Geração de declarações PDF e planilhas XLSX.
- Layout responsivo para desktop e dispositivos móveis.

## Tecnologias

**Python · Flask · Jinja · Bootstrap 5 · SQLite · PostgreSQL (suporte de conexão) · Flask-WTF/CSRF · openpyxl · ReportLab · pytest · GitHub Actions**

## Executar localmente (Windows)

### Pré-requisitos
- Python 3.10 ou superior
- Git
- Navegador moderno

### 1. Clonar o repositório

```powershell
git clone https://github.com/tiagorenan/sistema-bolsas-progep.git
cd sistema-bolsas-progep
```

### 2. Criar ambiente virtual e instalar dependências

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configurar os perfis locais

```powershell
python scripts/setup_local.py
```

O assistente solicita um usuário e uma senha para cada perfil (Estágio, Bolsa PROMULTI e Gestor), exige no mínimo 12 caracteres e grava os hashes no arquivo local `.env`. Na primeira inicialização, essas contas são importadas para a tabela `usuarios_sistema`; as alterações posteriores são salvas no banco de dados.

**As credenciais são definidas por quem instala o projeto.** Não existe senha padrão publicada. O arquivo `.env` é ignorado pelo Git e nunca deve ser compartilhado.

### 4. Iniciar a aplicação

```powershell
python run.py
```

Acesse [http://127.0.0.1:5000](http://127.0.0.1:5000).

## Testes automatizados

Com o ambiente virtual ativado:

```powershell
python -m compileall -q app run.py
pytest -q
```

A suíte utiliza banco temporário e registros fictícios. Verifica telas e rotas principais, endpoint de saúde, cabeçalhos de segurança, geração de PDF, frequência e restrições de acesso entre perfis.

### Situação da validação

- [x] Compilação Python no GitHub Actions.
- [x] Testes automatizados aprovados no GitHub Actions.
- [ ] Inspeção visual final em navegador desktop e celular.
- [ ] Demonstração online publicada e testada com banco e contas fictícias.

Acompanhe o [workflow de integração contínua](https://github.com/tiagorenan/sistema-bolsas-progep/actions/workflows/ci.yml) para consultar a execução mais recente.

## Capturas de tela

As capturas devem ser realizadas com a aplicação realmente em execução e com dados inteiramente fictícios. **As capturas reais ainda não foram incluídas neste repositório**: não usamos mockups ou imagens ilustrativas como se fossem telas do sistema.

Após a conferência visual local, adicione as imagens em `docs/screenshots/` e atualize esta seção. Capturas recomendadas:
1. Tela de autenticação com os três perfis.
2. Dashboard de Estágio.
3. Dashboard de Bolsa PROMULTI.
4. Dashboard agregado do Gestor.
5. Listagens de candidatos e contratos.
6. Layout em viewport mobile.

Antes de registrar as imagens, verifique se não há nomes, CPFs, documentos, e-mails, tokens ou outros dados pessoais/internos visíveis.

## Estrutura do projeto

```text
.
├── app/
│   ├── models/          # Persistência e consultas
│   ├── routes/          # Rotas e regras da aplicação
│   ├── static/          # CSS, JavaScript e recursos
│   ├── templates/       # Templates Jinja
│   └── utils/           # Exportação de documentos
├── cloudflare/          # Worker e configuração do proxy
├── config/              # Configurações
├── scripts/             # Configuração local
├── tests/               # Testes automatizados
├── .github/workflows/   # Integração contínua
├── render.yaml          # Blueprint de referência
├── requirements.txt
└── run.py
```

## Arquitetura e publicação

A aplicação é servida pelo Flask; os templates Jinja precisam ser renderizados no servidor e não devem ser publicados diretamente como arquivos estáticos no Cloudflare Pages.

O repositório contém configuração de referência para Render e um Cloudflare Worker para encaminhamento à origem. A implantação exige configurar secrets e um banco PostgreSQL persistente. O banco SQLite local não é migrado automaticamente.

**Não há uma URL de demonstração pública ativa documentada neste README.** Os arquivos de implantação são preparação técnica, não prova de que o serviço esteja hospedado. Antes de divulgar uma demo, configure contas exclusivas para demonstração, dados fictícios, persistência e teste os três perfis.

### Variáveis de ambiente de produção

Configure de forma privada:
- `APP_ENV=production`
- `SECRET_KEY`, `ORIGIN_TOKEN`, `DATABASE_URL`
- `ESTAGIO_USERNAME` e `ESTAGIO_PASSWORD_HASH`
- `BOLSA_USERNAME` e `BOLSA_PASSWORD_HASH`
- `GESTOR_USERNAME` e `GESTOR_PASSWORD_HASH`
- `PUBLIC_BASE_URL`: URL pública HTTPS do sistema, por exemplo `https://sistema-sugeb-demo.onrender.com`.
- Para SMTP (recomendado quando não há domínio próprio): `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD` e, opcionalmente, `MAIL_FROM`.
- Alternativamente, `RESEND_API_KEY` e `MAIL_FROM` para envio pelo Resend com domínio verificado.

A recuperação de senha utiliza um e-mail previamente confirmado em Meu perfil. Os links são de uso único e expiram em 30 minutos. Para Gmail, use `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=465`, `SMTP_USERNAME` com seu endereço Gmail e `SMTP_PASSWORD` com uma senha de app do Google (não a senha normal da conta). A conta Google precisa ter a verificação em duas etapas ativada para gerar uma senha de app. Guarde as credenciais somente nas variáveis privadas do Render, nunca no GitHub.


O Worker também precisa de `RENDER_ORIGIN` e do secret `ORIGIN_TOKEN`. Nunca grave valores reais dessas variáveis no código, README, issues ou capturas de tela.

## Segurança e uso responsável

- Não utilize dados reais de estudantes, estagiários, bolsistas ou servidores na versão pública.
- Não reutilize credenciais institucionais na demonstração.
- Mantenha `.env`, bancos locais, exports e arquivos de dados fora do Git.
- O Gestor deve permanecer restrito a indicadores agregados.
- Uma implantação gratuita serve para demonstração e testes controlados, não para processar dados pessoais institucionais sem avaliação, infraestrutura, governança e autorização apropriadas.

## Contexto e autoria

Projeto desenvolvido no contexto de atividades relacionadas à PROGEP/UFPE, com foco na organização de rotinas de gestão de estágios e bolsas. Esta versão é independente e voltada à demonstração de desenvolvimento de software.

**Tiago Renan** · [GitHub](https://github.com/tiagorenan)

---
Se este projeto for útil, acompanhe o repositório e consulte o histórico de commits para conhecer sua evolução.


### Gestão de estagiários e histórico
A interface de Estagiários permite edição rápida dos vínculos e importação de planilhas XLSX legadas; a tela de Contratos encerrados também recebe importação do histórico. A manutenção de centros e departamentos inclui edição dos dados organizacionais e contatos.
