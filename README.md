# Sistema de Gestão de Estágios e Bolsas – PROGEP/UFPE

Sistema web desenvolvido para a Coordenação de Provimentos e Concursos da PROGEP/UFPE,
para controle de estagiários (Programa Institucional de Estágios Não Obrigatórios) e
bolsistas (PROMULTI 400 / PROMULTI 572).

---

## Requisitos

- Python 3.10 ou superior
- Pip
- Navegador moderno (Chrome, Firefox, Edge)

---

## Instalação e Execução

```bash
# 1. Entre na pasta do sistema
cd bolsas_estagios_sistema

# 2. Crie um ambiente virtual (opcional, mas recomendado)
python3 -m venv venv
source venv/bin/activate  # No Windows: venv\Scripts\activate

# 3. Instale as dependências
pip install -r requirements.txt

# 4. Inicie o servidor
python run.py

# 5. Acesse no navegador
# http://127.0.0.1:5000
```

No Windows, use `python` no lugar de `python3`.

---

## Funcionalidades Implementadas

### Módulo de Candidatos
- Cadastro manual de candidatos (Estágio ou Bolsa)
- Filtros por modalidade, curso e nome
- Histórico de rejeições por unidade
- Controle de convocações por setor

### Módulo de Convocações
- Seleção de candidatos por unidade e curso
- **Bloqueio automático** de candidatos rejeitados nessa unidade
- Candidatos já convocados são sinalizados (sem bloqueio duplo)
- Registro de resultado (Aprovado / Rejeitado / Desistiu)
- Registro de rejeição com motivo, para impedir reenvio futuro ao mesmo setor

### Módulo de Contratos
- Controle de estágios e bolsas PROMULTI separados
- **Regra de unicidade por CPF**: impede dois contratos ativos do mesmo tipo simultaneamente
- **Controle de teto**: bloqueia novas contratações se a unidade atingiu o limite configurado
- Encerramento de contrato com data e motivo
- Histórico completo (ativos + encerrados)
- Registro de frequência mensal por contrato

### Módulo de Alertas (Dashboard)
- **Vencimento próximo**: contratos com prazo nos próximos 30 dias
- **Confirmação de renovação**: contratos com ~11 meses (1º ano)
- **Encerramento obrigatório**: contratos com ~23 meses (prazo máximo de 2 anos)
- Painel com estatísticas gerais (estágios ativos, bolsas ativas, candidatos, unidades)

### Módulo de Unidades e Vagas
- Cadastro de centros acadêmicos e unidades/setores
- Configuração de teto de vagas para Estágios e Bolsas por unidade
- Painel de ocupação com indicador visual

### Módulo de Exportação
- **Planilha de Pagamento – Estágios** (`.xlsx`): formato PROGEP com cabeçalho institucional
- **Planilha de Pagamento – Bolsas** (`.xlsx`): formato com frequência e ofício
- **Declaração de Vínculo** (`.pdf`): gerada por contrato, com dados puxados do banco
- **Declaração para o Orientador** (`.pdf`): gerada por contrato

---

## Estrutura de Arquivos

```
bolsas_estagios_sistema/
├── run.py                  # Arquivo principal para iniciar a aplicação
├── requirements.txt        # Dependências do projeto
├── README.md              # Este arquivo
├── app/
│   ├── __init__.py        # Inicialização da aplicação Flask
│   ├── models/
│   │   └── models.py      # Banco de dados SQLite + helpers
│   ├── routes/
│   │   └── main.py        # Rotas e lógica da aplicação
│   ├── static/            # Arquivos estáticos (CSS, JS, imagens)
│   ├── templates/
│   │   ├── base.html           # Layout base com sidebar UFPE
│   │   ├── dashboard.html      # Painel principal
│   │   ├── candidatos.html     # Lista e filtros de candidatos
│   │   ├── candidato_form.html # Formulário de candidato
│   │   ├── contratos.html      # Lista de contratos
│   │   ├── contrato_form.html  # Novo contrato (com validação de CPF/vagas)
│   │   ├── contrato_detalhe.html # Detalhe + declarações
│   │   ├── unidades.html       # Gerenciamento de unidades e tetos
│   │   └── convocacoes.html    # Fila e histórico de convocações
│   └── utils/
│       └── exports_module.py   # Geração de Excel e PDF
├── config/                # Configurações da aplicação
└── tests/                 # Testes unitários (em desenvolvimento)
```

---

## Tecnologias Utilizadas

- **Flask**: Framework web Python
- **SQLite**: Banco de dados relacional
- **openpyxl**: Geração de planilhas Excel
- **reportlab**: Geração de documentos PDF
- **ttkbootstrap**: Estilos Bootstrap para interface

---

## Banco de Dados

O banco de dados SQLite é criado automaticamente na primeira execução (`sistema.db`).
Principais tabelas: `unidades`, `vagas`, `candidatos`, `contratos`, `convocacoes`, `rejeicoes`, `frequencias`.

---

## Autor

Desenvolvido para o Extencionismo 4 - UFPE

---

## Banco de Dados (SQLite)

O sistema usa SQLite (`database/sistema.db`) — sem necessidade de instalação de servidor.
As tabelas são:

| Tabela | Descrição |
|--------|-----------|
| `unidades` | Centros e setores com tetos de vagas |
| `vagas` | Vagas individuais por unidade |
| `candidatos` | Inscrições (importadas ou manuais) |
| `contratos` | Contratos de estágio e bolsa |
| `convocacoes` | Histórico de envios para entrevista |
| `rejeicoes` | Rejeições por setor (impede reenvio) |
| `frequencias` | Controle mensal de frequência |

---

## Observações de Uso

1. **Importe as planilhas do Google Forms** pela tela de Candidatos (botão "Importar xlsx").
   O sistema detecta automaticamente o cabeçalho e ignora duplicatas.

2. **Configure as unidades primeiro** (Unidades / Vagas) antes de criar contratos.

3. **Exporte as planilhas de pagamento** pelo menu lateral — elas são geradas com os dados
   de todos os contratos ativos do mês.

4. **As declarações PDF** são geradas individualmente pela tela de detalhe do contrato.

---

## Desenvolvido por

Projeto de extensão – UFPE  
Para a Coordenação de Provimentos e Concursos – PROGEP/UFPE

---

## Publicação segura (Render + Cloudflare)

A aplicação continua sendo servida pelo Flask (templates e arquivos estáticos). O Worker da Cloudflare atua como proxy reverso para o Render; não publique a pasta `app/templates` diretamente no Pages, pois os templates usam Jinja.

### Segurança antes de receber dados reais

- Em produção, o sistema exige `SECRET_KEY`, `ORIGIN_TOKEN`, `DATABASE_URL` e credenciais independentes para os três perfis: `ESTAGIO_USERNAME`/`ESTAGIO_PASSWORD_HASH`, `BOLSA_USERNAME`/`BOLSA_PASSWORD_HASH` e `GESTOR_USERNAME`/`GESTOR_PASSWORD_HASH`.
- A autenticação separa os perfis Estágio, Bolsa PROMULTI e Gestor. Estágio e Bolsa acessam somente seus próprios registros; Gestor visualiza exclusivamente indicadores agregados, sem fichas individuais. A sessão usa cookies HttpOnly, Secure em produção e SameSite=Lax.
- O Worker envia `X-Origin-Token` para impedir acesso direto à origem Render. Esse token deve existir apenas nos secrets do Worker e nas variáveis privadas do Render, nunca no JavaScript do navegador.
- As rotas POST recebem proteção CSRF. Não habilite a aplicação pública sem definir as credenciais e configurar o proxy.
- O endpoint `/healthz` é público para o health check do Render e não retorna dados pessoais.
- Configure também Cloudflare Access (política de identidade/e-mail institucional) para limitar quem chega ao Worker. O login interno continua sendo uma segunda barreira.

### Render

1. No Render, crie um Blueprint a partir deste repositório e selecione `render.yaml`.
2. Selecione o plano Free. O Blueprint cria apenas o Web Service; o banco PostgreSQL gratuito deve ser provisionado separadamente em um provedor com plano gratuito (por exemplo, Supabase Free).
3. Defina as seis variáveis de credenciais (`ESTAGIO_USERNAME`, `ESTAGIO_PASSWORD_HASH`, `BOLSA_USERNAME`, `BOLSA_PASSWORD_HASH`, `GESTOR_USERNAME`, `GESTOR_PASSWORD_HASH`) e `DATABASE_URL` como secrets/variáveis privadas do serviço. Não use SQLite em produção: o disco do Render Free é efêmero.
4. Gere o hash de senha localmente (não envie a senha em chats nem a coloque no Git):

```bash
python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('SUA_SENHA_FORTE'))"
```

5. Gere um hash independente para cada senha e guarde nos respectivos `*_PASSWORD_HASH`; configure também os três `*_USERNAME`. Defina `APP_ENV=production`, `SECRET_KEY`, `ORIGIN_TOKEN` e `DATABASE_URL` como variáveis secretas. O Blueprint gera valores aleatórios para `SECRET_KEY` e `ORIGIN_TOKEN`.
6. O banco PostgreSQL começa vazio. Antes de usar dados reais, planeje a importação dos dados locais SQLite e valide os totais e relacionamentos. Não copie um arquivo SQLite com dados pessoais para o Git.

### Cloudflare Worker

1. Crie um Worker usando `cloudflare/worker.js` e publique-o.
2. Configure a variável `RENDER_ORIGIN` com a URL exata do Web Service no Render.
3. Cadastre `ORIGIN_TOKEN` como secret do Worker com o mesmo valor configurado no Render.
4. Associe um domínio/rota ao Worker e configure Cloudflare Access para esse hostname.
5. Teste login, formulários, geração de arquivos e acesso direto à URL Render (deve retornar 403 fora do Worker).

O arquivo `cloudflare/wrangler.toml` serve como ponto de partida para publicação via Wrangler. O Worker precisa ser o único caminho público de acesso à aplicação; não exponha o token ao navegador.

### Desenvolvimento local (Windows)

A aplicação usa SQLite local automaticamente quando `DATABASE_URL` não está definida. Para configurar os três perfis sem colocar senhas no código:

```powershell
# Na pasta raiz do repositório
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt

# Cria .env local e solicita três senhas distintas
python scripts/setup_local.py

# Inicia a aplicação
python run.py
```

Abra `http://127.0.0.1:5000`. A página inicial apresenta as três entradas: Estágios, Bolsas PROMULTI e Gestor. O arquivo `.env` contém credenciais locais e está no `.gitignore`; nunca o envie ao GitHub.

Para validar automaticamente as telas e as permissões, execute:

```powershell
python -m compileall -q app run.py
pytest -q
```

Os testes criam um banco SQLite temporário com registros fictícios, verificam as páginas principais, as rotas de contrato e as restrições dos três perfis. Não use dados pessoais reais nos testes. Nunca reutilize a chave local em produção.

### Limitações do plano gratuito

- O Render Free suspende o serviço após 15 minutos sem tráfego; a primeira requisição pode levar cerca de um minuto para acordar.
- O sistema de arquivos do Render Free é efêmero. Nunca grave o banco SQLite nem uploads no disco local do serviço.
- O limite mensal de horas gratuitas é compartilhado pelo workspace; ao esgotar, os serviços podem ser suspensos até o próximo mês.
- O Supabase Free tem quotas, pode pausar projetos inativos e não substitui backups e SLA de um banco pago.
- Cloudflare Workers Free tem limite de 100 mil requisições por dia e 10 ms de CPU por requisição.
- Estes planos gratuitos são apropriados para desenvolvimento, demonstração e homologação, não para um sistema institucional com CPFs e dados bancários reais. Não coloque dados pessoais reais nessa implantação.

### Dados existentes

A mudança para PostgreSQL não copia automaticamente o conteúdo de `app/models/sistema.db`. Faça backup e migração controlada antes de apontar a produção para dados reais.


### Perfis e permissões

- **Estágio:** administra candidatos, convocações e contratos de Estágio; consulta a estrutura e altera somente o teto de vagas de Estágio.
- **Bolsa PROMULTI:** administra candidatos, convocações e contratos de Bolsa; consulta a estrutura e altera somente o teto de vagas de Bolsa.
- **Gestor:** acessa apenas o painel consolidado, com totais e ocupação por centro. Não possui rotas para consultar fichas, CPFs, documentos, dados bancários, exportações ou alterar registros.
- O acesso de cada perfil usa usuário e hash de senha próprios, configurados em variáveis privadas do ambiente. As senhas em texto puro não devem ser armazenadas no repositório.
- A página inicial oferece três entradas: `/acesso/estagios`, `/acesso/bolsas` e `/acesso/gestor`.
