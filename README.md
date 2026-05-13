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
cd sistema_bolsas

# 2. Instale as dependências
pip install flask openpyxl reportlab

# 3. Inicie o servidor
python3 app.py

# 4. Acesse no navegador
# http://127.0.0.1:5000
```

No Windows, use `python` no lugar de `python3`.

---

## Funcionalidades Implementadas

### Módulo de Candidatos
- Cadastro manual de candidatos (Estágio ou PROMULTI)
- **Importação automática** das planilhas `.xlsx` geradas pelo Google Forms
- Fila ordenada por: data de inscrição + sistema de cotas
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

### Módulo de Unidades e Vagas
- Cadastro de centros acadêmicos e unidades/setores
- Configuração de teto de vagas para Estágios e Bolsas por unidade
- Painel de ocupação com indicador visual (verde/amarelo/vermelho)

### Módulo de Exportação
- **Planilha de Pagamento – Estágios** (`.xlsx`): formato PROGEP com cabeçalho institucional
- **Planilha de Pagamento – PROMULTI** (`.xlsx`): formato com frequência e ofício
- **Declaração de Vínculo** (`.pdf`): gerada por contrato, com dados puxados do banco
- **Declaração para o Orientador** (`.pdf`): gerada por contrato

---

## Estrutura de Arquivos

```
sistema_bolsas/
├── app.py                  # Aplicação Flask principal (rotas)
├── exports_module.py       # Geração de Excel e PDF
├── instalar.sh             # Script de instalação (Linux/Mac)
├── database/
│   ├── __init__.py
│   └── db.py               # Banco de dados SQLite + helpers
├── templates/
│   ├── base.html           # Layout base com sidebar UFPE
│   ├── dashboard.html      # Painel principal
│   ├── candidatos.html     # Lista e importação de candidatos
│   ├── candidato_form.html # Formulário de candidato
│   ├── contratos.html      # Lista de contratos
│   ├── contrato_form.html  # Novo contrato (com validação de CPF/vagas)
│   ├── contrato_detalhe.html # Detalhe + declarações
│   ├── unidades.html       # Gerenciamento de unidades e tetos
│   └── convocacoes.html    # Fila e histórico de convocações
└── exports/                # Arquivos gerados (xlsx, pdf)
```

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