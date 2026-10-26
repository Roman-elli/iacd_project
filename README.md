# Previsão de Faltas a Consultas

Sistema que estima a probabilidade de um paciente faltar a uma consulta médica (*no-show*), para que a equipa
possa concentrar lembretes e confirmações nos casos de maior risco.

O modelo é treinado com o dataset público [Medical Appointment No Shows](https://www.kaggle.com/datasets/joniarroba/noshowappointments)
(~110 mil consultas em Vitória, Brasil, 2016). Na aplicação, os funcionários fazem login, marcam consultas e consultam
as previsões.

## Arquitetura

```mermaid
flowchart LR
    U([Funcionário]) --> F["Frontend<br/>Streamlit"]
    F -- "login e leituras<br/>(publishable key + RLS)" --> S[("Supabase<br/>Postgres + Auth")]
    F -. "POST /api/v1/predict-and-save<br/>(fase 5, por fazer)" .-> B["Backend<br/>Flask"]
    B -- "secret key<br/>RPC transacional" --> S
    B -- carrega --> M[["Artefactos do modelo<br/>model.pkl + metadados"]]
    N["MLOps<br/>notebook + src/"] -- gera --> M
    L["database/load_data.py"] -- "carrega o CSV" --> S
```

| Componente | Pasta | O que faz |
|---|---|---|
| **MLOps** | [mlops/](mlops/) | Limpa os dados, cria features, otimiza 5 modelos com Optuna, avalia-os e exporta o escolhido (LightGBM) para `mlops/results/models/`. |
| **Backend** | [backend/](backend/) | API Flask. Valida o pedido, autentica o utilizador, calcula as features, chama o modelo e grava paciente, consulta e previsão numa só transação. |
| **Base de dados** | [database/](database/) | Schema do Supabase (tabelas, vistas, função transacional, RLS) e script de carga do CSV. |
| **Frontend** | [frontend/](frontend/) | App Streamlit: login, nova consulta e lista de previsões com filtros e exportação CSV. |
| **Testes** | [tests/](tests/) | Testes unitários e de contrato entre as partes (ver [Testes](#testes)). |

### Como é feita uma previsão

1. O frontend envia `POST /api/v1/predict-and-save` com o token de sessão do Supabase.
2. O backend valida o token ([api/auth.py](backend/src/api/auth.py)) e os dados ([domain/schemas.py](backend/src/domain/schemas.py)).
3. Vai buscar à BD o paciente, o histórico de presenças (só consultas que já aconteceram) e as estatísticas de faltas
   por bairro (vista `neighbourhood_stats`).
4. Constrói as mesmas 19 features do treino ([core/features.py](backend/src/core/features.py)) e calcula a probabilidade
   ([core/ml_engine.py](backend/src/core/ml_engine.py)).
5. Grava tudo com a função `create_appointment_with_prediction`: ou fica tudo gravado, ou nada.

### Contrato entre o treino e a API

O notebook exporta, com `save_artifacts` ([mlops/src/train.py](mlops/src/train.py)):

| Ficheiro | Conteúdo |
|---|---|
| `model.pkl` | `Pipeline` com o pré-processador e o modelo (nunca ficam dessincronizados) |
| `model_meta.json` | Colunas esperadas, threshold, nome/versão do modelo, versão do scikit-learn, métricas, suavização dos bairros |
| `neighbourhood_risk.json` | Risco de cada bairro no treino; usado só se a BD ainda não tiver presenças registadas |

O risco do bairro é suavizado para a média global (`(faltas + 20 × taxa_global) / (consultas + 20)`), para que bairros
com poucas consultas não fiquem com 0% ou 100%. A API aplica a mesma fórmula às faltas registadas na BD, por isso o
valor atualiza-se sozinho à medida que se registam presenças.

## Estrutura do repositório

```
backend/src/
  app.py                  create_app(): cliente Supabase, MLEngine e rotas
  api/auth.py             require_auth: valida o token de sessão
  api/v1_appointments.py  POST /api/v1/predict-and-save
  core/features.py        features de uma consulta (iguais às do treino)
  core/ml_engine.py       carrega os artefactos e prevê
  domain/schemas.py       validação dos pedidos (pydantic)
database/
  schema.sql              tabelas, vistas, função transacional e RLS (pode correr várias vezes)
  load_data.py            carrega mlops/data/processed_appointments.csv para a BD
frontend/src/
  app.py                  login e página inicial
  api_client.py           acesso ao Supabase
  pages/                  nova_consulta.py, previsoes.py
mlops/
  assets/                 dataset original
  data/                   dataset processado
  notebooks/note.ipynb    pipeline completo: dados → treino → avaliação → exportação → SHAP → impacto
  src/                    config, pipeline (limpeza), train (features, modelos, exportação), analyze
  results/                modelos e gráficos gerados (não vão para o git)
tests/                    pytest
infra/                    docker-compose (por fazer)
```

## Estado do projeto

### Feito

| Fase | Resumo |
|---|---|
| 1. Correções rápidas | Limpeza do código, `debug` só com `FLASK_DEBUG=1`, Dockerfile do frontend, papéis `admin` / `doctor` / `receptionist`, métricas reais na página Previsões, remoção de idades negativas. |
| 2. Contrato treino ↔ API | A API calcula as 19 features do treino; artefacto único (`model.pkl`) com metadados; modelo final treinado com 100% dos dados; versões do scikit-learn e LightGBM fixadas iguais; risco dos bairros suavizado. |
| 3. Base de dados | Função transacional `create_appointment_with_prediction`; vista `neighbourhood_stats`; permissão para registar presenças (só a coluna `no_show`, só em consultas passadas); schema reexecutável. |
| 4. Backend | Autenticação com o token do Supabase (`created_by` vem do token); validação completa dos pedidos; erros 400 / 401 / 404 / 409 sem expor detalhes internos; risco do bairro calculado na BD; Supabase atualizado para 2.33 (aceita as chaves `sb_secret_` / `sb_publishable_`). |

### Planeado

| Fase | Resumo |
|---|---|
| 5. Frontend ligado ao backend | A página "Nova consulta" passa a chamar a API e mostra a probabilidade logo; nova página "Registar presença". **Hoje o frontend ainda grava diretamente no Supabase, sem previsão.** |
| 6. Retreino sem fuga de informação | O histórico do paciente no treino ainda usa consultas que não tinham acontecido na marcação (~30% dos pares). Corrigir, avaliar com split temporal (AUC esperado ~0.72 em vez de ~0.75), escolher o threshold pelo custo e alinhar o risco do bairro entre treino e API. |
| 7. Infraestrutura | Dockerfiles do backend e do mlops, `docker-compose`, modelo versionado. |
| 8. Retreino periódico (opcional) | Treinar com os dados da BD, avaliar no mês mais recente e só promover se for melhor. |

Os testes marcados com `xfail` documentam o que falta: correr `pytest -ra` lista-os com o motivo.

## Como correr

### 1. Pré-requisitos

- Python 3.12 e [uv](https://docs.astral.sh/uv/)
- macOS: `brew install libomp` (necessário para o XGBoost e o LightGBM)
- Um projeto Supabase

### 2. Ambiente

Um só ambiente serve para todas as partes:

```bash
uv venv --python 3.12
uv pip install -r backend/requirements.txt -r frontend/requirements.txt \
               -r mlops/requirements.txt -r database/requirements.txt -r tests/requirements.txt
```

### 3. Variáveis de ambiente

Criar um `.env` na raiz (não vai para o git):

| Variável | Usada por | Valor |
|---|---|---|
| `SUPABASE_URL` | frontend, backend | URL do projeto (`https://<id>.supabase.co`) |
| `SUPABASE_KEY` | frontend | Publishable key (`sb_publishable_...`) |
| `SUPABASE_SECRET_KEY` | backend | Secret key (`sb_secret_...`). Nunca a pôr no frontend. |
| `DATABASE_URL` | `load_data.py` | Connection string do Postgres (Supabase → Connect → Session pooler) |
| `MODELS_DIR` | backend (opcional) | Pasta dos artefactos; por omissão `mlops/results/models` |
| `FLASK_DEBUG` | backend (opcional) | `1` para modo debug em desenvolvimento |

### 4. Base de dados

1. No Supabase, SQL Editor: correr [database/schema.sql](database/schema.sql).
2. Carregar o dataset: `uv run python database/load_data.py` (`--reset` apaga e volta a carregar).
3. Criar os utilizadores em Authentication → Users e, para cada um, uma linha em `profiles`
   (`id` = id do utilizador, `name`, `role` ∈ `admin` / `doctor` / `receptionist`).

### 5. Treinar o modelo

Abrir [mlops/notebooks/note.ipynb](mlops/notebooks/note.ipynb) com o kernel do `.venv` e fazer **Restart & Run All**.
Os artefactos ficam em `mlops/results/models/`. O treino completo (5 modelos × 30 trials × 50 partições) demora.

### 6. Arrancar

```bash
uv run python backend/src/app.py               # API em http://localhost:5000
uv run streamlit run frontend/src/app.py       # App em http://localhost:8501
```

### Testes

```bash
uv run pytest
```

Os testes não usam o Supabase real (é substituído por um fake em memória) nem leem o `.env`. Os testes do
[schema.sql](database/schema.sql) correm num Postgres local criado pelo `pgserver`. Os testes de contrato garantem que:

- as features da API são as mesmas do treino, para a mesma consulta;
- os artefactos gerados pelo código de treino servem à rota real;
- os inserts respeitam as colunas obrigatórias do schema e os parâmetros da função SQL;
- o risco do bairro calculado na BD é igual ao do treino para os mesmos dados.

## API

### `POST /api/v1/predict-and-save`

Cabeçalho `Authorization: Bearer <access_token da sessão Supabase>`.

```json
{
  "patient_id": 123,
  "is_new_patient": true,
  "patient_data": {
    "gender": "F", "age": 30, "neighbourhood": "JARDIM DA PENHA",
    "scholarship": false, "hipertension": true, "diabetes": false, "alcoholism": false, "handcap": 0
  },
  "appointment_data": { "appointment_day": "2026-11-15", "sms_received": true }
}
```

`patient_data` só é obrigatório quando `is_new_patient` é `true`.

| Código | Quando |
|---|---|
| 201 | `{"appointment_id", "probability", "predicted_no_show"}` |
| 400 | Corpo inválido, data no passado, paciente novo sem dados |
| 401 | Sem token ou sessão inválida |
| 404 | Paciente existente não encontrado |
| 409 | Número de paciente já usado, ou perfil do utilizador em falta |
| 500 | Erro interno (o detalhe fica só no log do servidor) |

### `GET /health`

Verificação simples de que a API está no ar.

## Base de dados

| Objeto | Descrição |
|---|---|
| `profiles` | Funcionários (ligados a `auth.users`), com papel `admin`, `doctor` ou `receptionist` |
| `patients` | Dados demográficos e clínicos |
| `appointments` | Consultas; `no_show` fica `NULL` até a consulta acontecer |
| `predictions` | Uma previsão por consulta e por modelo |
| `appointment_overview` | Vista para o frontend: consulta + paciente + previsão |
| `neighbourhood_stats` | Vista com faltas por bairro (só consultas passadas), usada pelo backend |
| `create_appointment_with_prediction` | Função transacional; só o backend (service role) a pode chamar |

Com RLS ativo, qualquer utilizador com login lê os dados e só pode alterar a coluna `no_show` de consultas que já
aconteceram. O backend usa a secret key, que ignora o RLS, e por isso exige sempre um token válido.

## Dataset e licença

[Medical Appointment No Shows](https://www.kaggle.com/datasets/joniarroba/noshowappointments), licença
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
