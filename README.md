# Previsão de Faltas a Consultas

Sistema que dá uma pontuação de risco de um paciente faltar a uma consulta médica (*no-show*), para que a equipa possa concentrar lembretes e confirmações nos casos de maior risco.

O modelo é treinado com o dataset público [Medical Appointment No Shows](https://www.kaggle.com/datasets/joniarroba/noshowappointments)
(~110 mil consultas em Vitória, Brasil, 2016). Na aplicação, os funcionários fazem login, marcam consultas e consultam as previsões.

## Arquitetura

```mermaid
flowchart LR
    U([Funcionário]) --> F["Frontend<br/>Streamlit"]
    F -- "login e perfil<br/>(publishable key + RLS)" --> S[("Supabase<br/>Postgres + Auth")]
    F -- "leituras, marcações<br/>e presenças<br/>(token de sessão)" --> B["Backend<br/>Flask"]
    B -- "secret key<br/>RPC transacional<br/>+ audit_log" --> S
    B -- "eventos<br/>(se KAFKA_BOOTSTRAP_SERVERS)" --> K[["Kafka<br/>appointments<br/>appointment-outcomes"]]
    G["Gerador<br/>dataset real como<br/>hospitais 1..7"] -- "consultas e resultados" --> K
    K -- "lido em lote<br/>(CronJob diário)" --> P["Spark<br/>event_metrics.py"]
    M -- "modelo" --> P
    P -- "previsões, métricas<br/>e drift" --> Q[("Parquet<br/>volume spark-data")]
    S -- "consultas e pacientes<br/>(JDBC, CronJob diário)" --> D["Spark<br/>daily_predictions.py"]
    D -- "pontuações das<br/>consultas futuras" --> S
    M -- "modelo" --> D
    N["Treino (mlops)<br/>Job no cluster"] -- "regista o treino e<br/>a versão production" --> R[("MLflow<br/>registry<br/>volume mlflow-data")]
    R -- "modelo production,<br/>no arranque" --> B
    N -- "grava" --> M[["Artefactos do modelo<br/>volume models"]]
    M -. "só se o MLflow falhar" .-> B
    L["database/load_data.py"] -- "carrega o CSV" --> S
```

Diagramas da defesa final: [arquitetura lógica](docs/diagramas/arquitetura_final.png) e
[deployment no Kubernetes](docs/diagramas/deployment_final.png). Os códigos das setas (I-01 a I-14) estão explicados em
[docs/diagramas/README.md](docs/diagramas/README.md).

| Componente | Pasta | O que faz |
|---|---|---|
| **MLOps** | [mlops/](mlops/) | Limpa os dados, cria features, otimiza 5 modelos com Optuna, avalia-os e exporta o escolhido (LightGBM) para `mlops/results/models/`. Corre pelo notebook ou por `python -m src.run_training` (também em Docker) e regista cada treino no MLflow. |
| **Backend** | [backend/](backend/) | API Flask. Valida o pedido, autentica o utilizador e aplica o seu papel, calcula as features, chama o modelo e grava paciente, consulta e previsão numa só transação. Regista presenças e faltas. Serve as leituras do frontend. Regista cada acesso a dados de pacientes no `audit_log`. Publica as consultas e os resultados no Kafka. |
| **Base de dados** | [database/](database/) | Schema do Supabase (tabelas, vistas, auditoria, funções transacionais, RLS) e script de carga do CSV. |
| **Gerador** | [generator/](generator/) | Reproduz o dataset real no Kafka como se fossem consultas de outros hospitais (1..7; a app é o 0): marcações dos últimos 7 dias, com a hora, o dia da semana e a antecedência originais, e o resultado real quando a consulta "acontece", com o tempo comprimido. Dá volume ao Kafka e dados ao Spark para medir o modelo. |
| **Spark** | [spark/](spark/) | Dois jobs em lote, cada um num CronJob diário com os executores em pods. `daily_predictions.py` (FR-01) volta a pontuar as consultas futuras no Supabase com o histórico, o risco do bairro e o modelo do dia. `event_metrics.py` lê os tópicos do Kafka, pontua as consultas do gerador, junta cada marcação ao seu resultado e calcula as métricas do modelo (contra o teste do treino) e o *drift* das entradas (FR-07), em Parquet. |
| **Frontend** | [frontend/](frontend/) | App Streamlit: login; nova consulta (via backend, mostra logo a pontuação de risco); lista de previsões com filtros e exportação CSV; registo de presenças; auditoria (só admin). Tudo passa pelo backend, menos o login. |
| **Testes** | [tests/](tests/) | Testes unitários e de contrato entre as partes (ver [Testes](#testes)). |

### Como é feita uma previsão

1. O frontend envia `POST /api/v1/predict-and-save` com o token de sessão do Supabase.
2. O backend valida o token, exige o papel `receptionist` ou `admin` ([api/auth.py](backend/src/api/auth.py)) e valida os
   dados ([domain/schemas.py](backend/src/domain/schemas.py)).
3. Vai buscar à BD o paciente, o histórico de presenças (só consultas que já aconteceram) e as estatísticas de faltas
   por bairro (vista `neighbourhood_stats`).
4. Constrói as mesmas 19 features do treino ([shared/noshow_shared/features.py](shared/noshow_shared/features.py)) e calcula a pontuação
   de risco ([core/ml_engine.py](backend/src/core/ml_engine.py)).
5. Grava tudo com a função `create_appointment_with_prediction`, incluindo o registo no `audit_log`: ou fica tudo
   gravado, ou nada.
6. O frontend mostra a pontuação e, se passar o threshold do modelo, sugere confirmar a consulta com o paciente.

Depois da consulta, a página **Registar presença** envia ao backend (`POST /api/v1/attendance`) quem faltou e quem veio.
O backend grava `no_show` e publica um `AppointmentOutcome` por consulta. Esses registos alimentam o histórico dos
pacientes e o risco dos bairros usados nas previsões seguintes.

Todos os dias, às 2h, o [job Spark `daily_predictions.py`](spark/) volta a pontuar as consultas de hoje em diante
ainda sem resultado (FR-01), com o que se sabe nesse dia: presenças e faltas registadas depois da marcação, o risco
atual dos bairros e o modelo atual. Calcula as features como o backend e grava com a função
`apply_daily_predictions`. A pontuação da marcação fica em `initial_probability`; a página Previsões mostra as duas.

### Eventos no Kafka

O Kafka recebe as consultas e os resultados de dois produtores. Quem os consome é o [job Spark](spark/), uma vez por
dia e em lote (sem streaming): junta cada marcação ao seu resultado para medir o modelo e detetar *drift*. A BD
continua a ser a fonte de verdade da app; o Kafka é uma cópia dos acontecimentos.

| Produtor | Hospital | `appointments` (`AppointmentScheduled`) | `appointment-outcomes` (`AppointmentOutcome`) |
|---|---|---|---|
| Backend | `HOSPITAL_ID` (0) | Cada consulta criada, depois de gravada, com a probabilidade, o modelo e a decisão | Cada presença ou falta registada |
| [Gerador](generator/) | 1..7 | Uma linha do dataset real por evento (2/s), sem previsão | A falta real da linha, quando a consulta "acontece" (10 s por dia de antecedência) |

- Os eventos estão definidos em [shared/noshow_shared/events.py](shared/noshow_shared/events.py) e vão em JSON. Cada
  um tem um `event_id`; marcação e resultado ligam-se pelo `appointment_id` (os do gerador começam em 10^16 e não
  chocam com os da BD).
- A chave da mensagem é o hospital, por isso os eventos de um hospital ficam por ordem na mesma partição. Cada tópico
  tem 3 partições e o produtor escolhe-a pelo CRC32 da chave: a partição 0 recebe o hospital 7, a 1 os hospitais
  2 a 6, e a 2 os hospitais 0 e 1. Com menos de 7 hospitais, a partição 0 fica vazia.
- O Kafka guarda as mensagens 30 dias, para a marcação ainda lá estar quando chega o resultado
  ([porquê](spark/README.md#quanto-tempo-guarda-o-kafka)).
- O backend nunca falha um pedido por causa do Kafka: se não conseguir publicar, regista no log e segue. O gerador,
  pelo contrário, espera que o Kafka recupere.
- Comandos para ver os eventos: [infra/k8s/README.md](infra/k8s/README.md#verificar).

### Contrato entre o treino e a API

O notebook e o script de treino exportam, com `save_artifacts` ([mlops/src/train.py](mlops/src/train.py)):

| Ficheiro | Conteúdo |
|---|---|
| `model.pkl` | `Pipeline` com o pré-processador e o modelo (nunca ficam dessincronizados) |
| `model_meta.json` | Colunas esperadas, threshold, nome/versão do modelo, versão do scikit-learn, métricas, suavização dos bairros |
| `neighbourhood_risk.json` | Risco de cada bairro no treino e a taxa global (`DEFAULT_RISK`). O backend e o job diário só usam o `DEFAULT_RISK`, se a BD ainda não tiver presenças registadas; o job de métricas usa o risco por bairro nas consultas do gerador |

O risco do bairro é suavizado para a média global (`(faltas + 20 × taxa_global) / (consultas + 20)`), para que bairros
com poucas consultas não fiquem com 0% ou 100%. A API aplica a mesma fórmula às faltas registadas na BD, por isso o
valor atualiza-se sozinho à medida que se registam presenças.

O código que o treino e a API têm de partilhar está no pacote [shared/](shared/) (`noshow_shared`), que o backend,
o mlops, o gerador e o job Spark importam:

| Módulo | Conteúdo |
|---|---|
| `features.py` | Intervalos das idades e dos dias de espera; `build_features` (uma consulta, usada pela API); `build_features_batch` (muitas consultas de uma vez); `smoothed_risk` (a fórmula acima) |
| `events.py` | Eventos do Kafka: `AppointmentScheduled`, `AppointmentOutcome` e o `PatientData` que a API também valida |

## Metodologia de ML

**Sem fuga de informação.** O modelo prevê no momento da marcação, por isso cada consulta de treino só usa o que se
sabia nesse dia: o histórico do paciente e o risco do bairro contam apenas consultas que já tinham acontecido antes do
dia da marcação (`past_outcomes` em [train.py](mlops/src/train.py)). É exatamente o que a API encontra na BD, e há testes
que o comparam com a API e com um cálculo de força bruta. Numa versão anterior, ~30% do histórico usado no treino
ainda não tinha acontecido quando a consulta foi marcada.

**Avaliação temporal.** Em produção o modelo prevê consultas futuras, por isso:

- **Teste:** os últimos dias de consulta (1 a 8 de junho de 2016, ~24% das consultas), usados só para a avaliação final.
- **Hiperparâmetros (Optuna):** treino nos dias mais antigos do conjunto de treino, validação nos mais recentes.
- **Validação walk-forward:** 4 janelas crescentes no treino (treina no passado, valida no bloco seguinte), para ter
  média ± desvio do ROC-AUC.
- O pré-processador está dentro do `Pipeline`, por isso só aprende com os dados de treino de cada avaliação.

**Threshold pelo custo.** O threshold é o que maximiza os minutos poupados nas previsões de validação: cada paciente
sinalizado custa uma chamada de 3 min e cada falta sinalizada é evitada em 40% dos casos, recuperando 30 min de consulta
(parâmetros em [config.py](mlops/src/config.py), os mesmos da simulação de impacto). Os modelos usam pesos balanceados,
por isso as probabilidades não estão calibradas: o threshold é escolhido nos dados e não fixado em 0,5, e a app
mostra o valor como "pontuação de risco" e não como percentagem.

**Modelo final.** O escolhido (LightGBM) é treinado de novo com todos os dados e exportado. O SHAP e a simulação de
impacto usam a versão treinada só no treino, avaliada nos dias de teste.

### Promoção controlada

Com `--promote-if-better` (o que o Job do cluster usa), o modelo novo só substitui o que está em `production` se for
melhor ([promotion.py](mlops/src/promotion.py)):

1. O candidato é escolhido pela validação walk-forward, nunca pelo teste.
2. O modelo em produção foi treinado com todos os dados, incluindo os dias de teste. Para a comparação ser justa, é
   treinado outra vez, com o mesmo algoritmo e hiperparâmetros, só com os dias de treino.
3. Os dois são avaliados nos mesmos dias de teste. O novo é promovido se o ROC-AUC subir pelo menos 0,005
   (`--min-gain`) e o recall não cair mais de 0,05.
4. Se for rejeitado, fica no MLflow como `candidate` e os artefactos que a API e o Spark usam não mudam.

A decisão, o motivo e as métricas dos dois ficam no run do MLflow (`promotion`, `promotion_reason`, `production_*`).
Se o MLflow não responder, o treino falha em vez de promover sem comparar. Com os mesmos dados e a mesma seed, repetir o
treino dá "não promovido".

### Resultados

Execução completa do treino (5 modelos × 30 trials). Precisão, recall e F1 no threshold escolhido de cada modelo.

| Modelo | ROC-AUC walk-forward | Threshold | ROC-AUC teste | Precisão | Recall | F1 |
|---|---|---|---|---|---|---|
| LightGBM (exportado) | 0,732 ± 0,011 | 0,58 | 0,733 | 0,320 | 0,575 | 0,411 |
| XGBoost | 0,732 ± 0,011 | 0,56 | 0,732 | 0,305 | 0,678 | 0,420 |
| RandomForest | 0,730 ± 0,010 | 0,57 | 0,730 | 0,311 | 0,633 | 0,417 |
| LogisticRegression | 0,733 ± 0,010 | 0,59 | 0,728 | 0,304 | 0,663 | 0,417 |
| KNN | 0,697 ± 0,011 | 0,23 | 0,698 | 0,289 | 0,620 | 0,395 |

Números do treino em Docker de 14/12 (`docker compose ... run --rm mlops`, ver [passo 8](#8-treinar-com-docker-e-mlflow));
ficam em `mlops/results/models_evaluation_results.csv`, que não vai para o git, e os do modelo exportado também em
`model_meta.json`. O Optuna usa uma seed fixa (`TPESampler(seed=42)`): na mesma imagem, correr outra vez dá estes
números. Fora dela podem mudar ligeiramente nos modelos de árvores (uma execução local de 28/10 deu ao LightGBM
threshold 0,57 e recall 0,600). O modelo da defesa final, `LightGBM_20261215`, foi treinado no cluster a 15/12 e tem as
mesmas métricas.

Os quatro melhores modelos ficam a menos de 0,005 de AUC uns dos outros. Com a metodologia anterior (split aleatório e
fuga de informação no histórico) o LightGBM tinha 0,749: a diferença é otimismo da avaliação, não perda de qualidade.

Simulação de impacto nos 8 dias de teste (26 450 consultas, 4 882 faltas), com o LightGBM:

| | Sem modelo | Com modelo |
|---|---|---|
| Chamadas de confirmação | 1 322 h (ligar a todos) | 469 h (só alto risco) |
| Horas de consulta vazias | 2 441 h | 1 855 h (cerca de 1 170 faltas evitadas) |

## Estrutura do repositório

```
backend/
  Dockerfile              imagem da API (gunicorn; o modelo entra por volume)
backend/src/
  app.py                  create_app(): cliente Supabase, MLEngine e rotas
  api/auth.py             require_auth (token e perfil em profiles) e require_role (papéis)
  api/v1_appointments.py  POST /api/v1/predict-and-save
  api/v1_attendance.py    POST /api/v1/attendance e GET /api/v1/attendance/pending
  api/v1_predictions.py   GET /api/v1/predictions e GET /api/v1/appointments/date-range
  api/v1_audit.py         GET /api/v1/audit (só admin)
  api/v1_patients.py      GET /api/v1/patients/<id> (resumo do paciente, antes de marcar)
  api/query.py            validação da query string das leituras
  core/audit.py           regista as leituras no audit_log
  core/ml_engine.py       carrega os artefactos e prevê
  core/observability.py   uma linha de log por pedido e a verificação da BD do /health
  domain/schemas.py       validação dos pedidos (pydantic)
database/
  schema.sql              tabelas, vistas, audit_log, funções transacionais e RLS (pode correr várias vezes)
  load_data.py            carrega mlops/data/processed_appointments.csv para a BD
frontend/
  Dockerfile              imagem do Streamlit
frontend/src/
  app.py                  login e página inicial
  api_client.py           login no Supabase; leituras, consultas e presenças no backend
  roles.py                papéis que marcam consultas e registam presenças
  pages/                  nova_consulta.py, previsoes.py, registar_presenca.py, auditoria.py
generator/
  Dockerfile              imagem do gerador (inclui o CSV do dataset)
  src/generator.py        reproduz o dataset no Kafka (marcações e resultados)
mlops/
  Dockerfile              imagem do treino (python -m src.run_training)
  assets/                 dataset original
  data/                   dataset processado
  notebooks/note.ipynb    dados → features → treino e exportação (run_experiment) → SHAP → impacto
  src/                    config, pipeline (limpeza), train (features, avaliação temporal, exportação), analyze,
                          run_training (script e run_experiment), tracking (MLflow), promotion (só se for melhor)
  results/                modelos, gráficos e base do MLflow gerados (não vão para o git)
spark/
  Dockerfile              imagem dos jobs Spark (Python 3.12 + Spark 4.3 + conector Kafka + JDBC do Postgres)
  jobs/daily_predictions.py  job diário (FR-01): Supabase → pontuações novas das consultas futuras → Supabase
  jobs/supabase_db.py     opções JDBC e gravação das pontuações (psycopg)
  jobs/event_metrics.py   job em lote: Kafka → previsões, métricas e drift em Parquet
  jobs/monitoring.py      a parte sem Spark: pontuar, ROC-AUC, PSI e veredicto
shared/noshow_shared/     código partilhado: features, risco do bairro, eventos do Kafka
scripts/                  medição da latência do backend (NFR-01, 02 e 06), limpeza dos pacientes de teste e
                          comparação das features do treino com as da API (NFR-03)
tests/                    pytest, uma pasta por parte: backend, frontend, database, mlops, shared, generator,
                          spark, infra (Dockerfiles, compose, versões) e contracts (frontend ↔ backend)
tests/support/            código de apoio: dados sintéticos, fakes do Supabase e do modelo, app do backend
infra/k8s/                manifestos do minikube: backend, frontend, Ingress, MLflow, Job de treino, Kafka, gerador e
                          os 2 CronJobs do Spark
infra/docker-compose.yml  backend + frontend em contentores; com --profile train, também mlflow + mlops
                          (backend e mlops são construídos a partir da raiz, por causa do shared/)
infra/mlflow/Dockerfile   servidor MLflow
.github/workflows/ci.yml  CI: lint, testes, manifestos e imagens
docs/                     entregáveis, diagramas, medições das NFRs, melhorias conhecidas e checklist do Docker;
                          arquivo/ tem os documentos da defesa intermédia
```

## Estado do projeto

### Feito

| Fase | Resumo |
|---|---|
| 1. Correções rápidas | Limpeza do código, `debug` só com `FLASK_DEBUG=1`, Dockerfile do frontend, papéis `admin` / `doctor` / `receptionist`, métricas reais na página Previsões, remoção de idades negativas. |
| 2. Contrato treino ↔ API | A API calcula as 19 features do treino; artefacto único (`model.pkl`) com metadados; modelo final treinado com 100% dos dados; versões do scikit-learn e LightGBM fixadas iguais; risco dos bairros suavizado. |
| 3. Base de dados | Função transacional `create_appointment_with_prediction`; vista `neighbourhood_stats`; presenças gravadas pela função `record_attendance`, só em consultas que já aconteceram; schema reexecutável. |
| 4. Backend | Autenticação com o token do Supabase (`created_by` vem do token); validação completa dos pedidos; erros 400 / 401 / 404 / 409 sem expor detalhes internos; risco do bairro calculado na BD; Supabase atualizado para 2.33 (aceita as chaves `sb_secret_` / `sb_publishable_`). |
| 5. Frontend ligado ao backend | "Nova consulta" chama a API e mostra a pontuação de risco; nova página "Registar presença"; o frontend deixou de poder inserir pacientes e consultas diretamente (só o backend cria); erros de rede tratados no login e nas chamadas à API. |
| 6. Retreino sem fuga de informação | Histórico e risco do bairro só com consultas anteriores à marcação (iguais aos da API); avaliação temporal (teste nos últimos dias, Optuna e walk-forward só no treino); pré-processador dentro do `Pipeline`; threshold escolhido pelo custo; SHAP e simulação de impacto em dias futuros. Ver [Metodologia de ML](#metodologia-de-ml). |
| 7. Contentores | Dockerfile do backend (gunicorn, modelo montado por volume só de leitura); `docker-compose` com backend e frontend; cada serviço recebe só as chaves de que precisa; o backend não tem porta aberta para fora, só o frontend lhe chega. |
| 8. Treino reprodutível e MLflow | Script de treino (`python -m src.run_training`) partilhado com o notebook; Dockerfile do mlops; servidor MLflow no compose; cada treino regista parâmetros, métricas e artefactos; modelo versionado no registry (`candidate` / `production`); o backend pode carregá-lo do registry. |
| 9. Kubernetes | Manifestos do minikube em [infra/k8s/](infra/k8s/): backend com 2 réplicas, frontend, Ingress como única entrada, probes, limites de CPU e memória, e chaves num Secret. |
| 10. MLflow e treino no cluster | Servidor MLflow com volume próprio (1 réplica, SQLite); o treino corre como Job, lançado à mão, e promove a versão nova a `production`; o backend carrega-a no arranque e usa o volume `models` se o MLflow falhar. |
| 11. Eventos | Kafka com os tópicos `appointments` e `appointment-outcomes`; o backend publica cada marcação e cada presença depois de gravar; o [gerador](generator/) simula outros 7 hospitais com o dataset real. |
| 12. Jobs Spark | Dois CronJobs diários: `spark-daily-predictions` volta a pontuar as consultas futuras (FR-01) e `spark-event-metrics` mede o modelo e o *drift* com os eventos do Kafka (FR-07). Ver [spark/](spark/). |
| 13. Papéis e auditoria | Só `receptionist` e `admin` marcam e registam presenças, e só `admin` vê a auditoria. Os funcionários só leem dados de pacientes pelo backend, e cada leitura e escrita deles fica no `audit_log` (FR-04). |
| 14. Observabilidade | Uma linha de log por pedido, com `request_id` (o mesmo do `audit_log`) e latência; `/health` verifica o modelo e a BD, `/health/live` só o processo. |
| 15. CI | Lint, testes (incluindo os do Spark, dentro da imagem), validação dos manifestos e construção das 6 imagens em cada push. |
| 16. Medições | NFR-01, NFR-02 e NFR-06 medidas no cluster a 15/12, todas cumpridas ([docs/medicoes/](docs/medicoes/)); NFR-03 com 0 diferenças em 1000 consultas ([scripts/](scripts/)). |

### Planeado

| Fase | Resumo |
|---|---|
| Retreino periódico (R-09) | Treinar com os dados da BD e avaliar no mês mais recente. A promoção só se for melhor já está feita ([Promoção controlada](#promoção-controlada)). |

As melhorias conhecidas e as limitações estão em [docs/melhorias_backend_bd.md](docs/melhorias_backend_bd.md).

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
               -r mlops/requirements-notebook.txt -r database/requirements.txt -r tests/requirements.txt
uv pip install -e shared    # pacote partilhado (noshow_shared); sem ele a API, o notebook e os testes não importam
```

O `mlops/requirements-notebook.txt` inclui o `mlops/requirements.txt` (treino) mais o Jupyter e o SHAP.

### 3. Variáveis de ambiente

Criar um `.env` na raiz (não vai para o git):

| Variável | Usada por | Valor |
|---|---|---|
| `SUPABASE_URL` | frontend, backend | URL do projeto (`https://<id>.supabase.co`) |
| `SUPABASE_KEY` | frontend | Publishable key (`sb_publishable_...`) |
| `SUPABASE_SECRET_KEY` | backend | Secret key (`sb_secret_...`). Nunca a pôr no frontend. |
| `BACKEND_URL` | frontend (opcional) | URL da API; por omissão `http://127.0.0.1:5000` (no Windows, `localhost` acrescenta 2 s a cada pedido) |
| `DATABASE_URL` | `load_data.py`, job Spark diário | Connection string do Postgres (Supabase → Connect → Session pooler) |
| `MODELS_DIR` | backend (opcional) | Pasta dos artefactos; por omissão `mlops/results/models` (no Docker, `/models`) |
| `MLFLOW_TRACKING_URI` | mlops, backend (opcional) | Servidor MLflow. No mlops, sem ele regista em `mlops/results/mlflow.db`. No backend, se estiver definido, o modelo vem do registry (alias `production`) em vez de `MODELS_DIR`; se o MLflow falhar no arranque, usa `MODELS_DIR` |
| `KAFKA_BOOTSTRAP_SERVERS` | backend (opcional) | Kafka onde o backend publica cada consulta criada (tópico `appointments`). Sem ele, não publica eventos. No Kubernetes: `kafka:9092` |
| `HOSPITAL_ID` | backend (opcional) | Número deste hospital nos eventos do Kafka (e chave das mensagens); por omissão `0` |
| `BACKEND_MLFLOW_URI` | docker compose (opcional) | Valor que o compose passa ao backend como `MLFLOW_TRACKING_URI` (ver [passo 8](#8-treinar-com-docker-e-mlflow)) |
| `FLASK_DEBUG` | backend (opcional) | `1` para modo debug em desenvolvimento |

### 4. Base de dados

1. No Supabase, SQL Editor: correr [database/schema.sql](database/schema.sql).
2. Carregar o dataset: `uv run python database/load_data.py` (`--reset` apaga e volta a carregar).
3. Em Authentication → Sign In / Providers, desligar *Allow new users to sign up*: as contas são criadas à mão.
4. Criar os utilizadores em Authentication → Users e, para cada um, uma linha em `profiles`
   (`id` = id do utilizador, `name`, `role` ∈ `admin` / `doctor` / `receptionist`). Uma conta sem linha em
   `profiles` não entra na app, não lê nada e o backend recusa-a (ver [Papéis](#papéis)).

### 5. Treinar o modelo

Pela linha de comandos (a partir de `mlops/`), ou no contentor ([passo 8](#8-treinar-com-docker-e-mlflow)):

```bash
cd mlops
uv run python -m src.run_training                                     # 5 modelos × 30 trials
uv run python -m src.run_training --models LogisticRegression --n-trials 5   # teste rápido
uv run python -m src.run_training --export-model auto --promote       # exporta o de maior ROC-AUC walk-forward
uv run python -m src.run_training --export-model auto --promote-if-better    # só se for melhor do que o atual
```

Ou abrir [mlops/notebooks/note.ipynb](mlops/notebooks/note.ipynb) com o kernel do `.venv` e fazer **Restart & Run All**
(chama a mesma função, `run_experiment`, e acrescenta o SHAP e a simulação de impacto).
Os artefactos ficam em `mlops/results/models/`. O treino completo (5 modelos × 30 trials do Optuna + validação
walk-forward) demora alguns minutos.

O modelo exportado é o `EXPORT_MODEL` de [config.py](mlops/src/config.py) (LightGBM); `auto` escolhe o de maior ROC-AUC
na validação walk-forward (nunca o do teste). Cada treino fica registado no MLflow: em `MLFLOW_TRACKING_URI`, ou, sem ele,
em `mlops/results/mlflow.db` (para ver: `uv run mlflow ui --backend-store-uri sqlite:///mlops/results/mlflow.db`).

### 6. Arrancar

Em dois terminais (o frontend precisa da API para criar consultas):

```bash
uv run python backend/src/app.py               # API em http://localhost:5000
uv run streamlit run frontend/src/app.py       # App em http://localhost:8501
```

### 7. Arrancar com Docker (alternativa ao passo 6)

Precisa do Docker Desktop a correr, do `.env` (passo 3) e do modelo treinado (passo 5): os artefactos não estão nas
imagens, entram por um volume.

```bash
docker compose --env-file .env -f infra/docker-compose.yml up --build    # App em http://localhost:8501
docker compose -f infra/docker-compose.yml down                          # parar
```

- O `--env-file .env` é necessário porque o compose está em `infra/` e, sem ele, procura o `.env` nessa pasta.
- O frontend chega ao backend pela rede interna do compose (`http://backend:5000`). O backend não tem porta aberta para
  fora; para o testar diretamente, acrescentar `ports: ["5000:5000"]` ao serviço `backend`.
- O frontend só arranca depois de o `/health` do backend responder 200, ou seja, com o modelo carregado e o Supabase
  a responder.
- Depois de retreinar, basta `docker compose ... restart backend`: a imagem não muda.

### 8. Treinar com Docker e MLflow

O treino corre num contentor (`mlops`) e regista tudo num servidor MLflow (`mlflow`), ambos no *profile* `train`
do compose, por isso não arrancam com o `up` normal. Precisa do Docker Desktop (sem `.env`, o compose avisa que `SUPABASE_*` não estão definidas; é só um aviso, o treino não as usa).

```bash
docker compose -f infra/docker-compose.yml --profile train up -d mlflow            # UI em http://localhost:5001
docker compose -f infra/docker-compose.yml --profile train run --rm mlops          # treino completo
docker compose -f infra/docker-compose.yml --profile train run --rm mlops --models LightGBM --n-trials 10 --promote
docker compose -f infra/docker-compose.yml --profile train down                    # parar (o histórico fica no volume)
```

- Os argumentos do script são os do [run_training.py](mlops/src/run_training.py) (`--help` lista-os). Os artefactos da API
  ficam também em `mlops/results/models/`, a pasta que o backend monta, por isso `restart backend` continua a bastar.
- Cada treino cria no MLflow um run `training` com os parâmetros, o `n_rows`, os dias de treino e de teste e o commit do
  git, e um run filho por modelo (hiperparâmetros, ROC-AUC walk-forward, métricas de teste, threshold e matriz de confusão).
- A nova versão do modelo `no-show-predictor` fica com o alias `candidate`. Só passa a `production` com `--promote`,
  com `--promote-if-better` se for melhor (ver [Promoção controlada](#promoção-controlada)), ou se ainda não existir
  nenhuma versão em produção.
- **Backend a ler do registry (opcional):** definir `BACKEND_MLFLOW_URI=http://mlflow:5000` no `.env` e arrancar com
  `--profile train` (para o `mlflow` estar de pé). O backend descarrega a versão com o alias `production` no arranque
  (`MLFLOW_MODEL_NAME` e `MLFLOW_MODEL_ALIAS` mudam o nome e o alias); depois de promover outra versão, `restart backend`.
  Sem `BACKEND_MLFLOW_URI`, usa o volume como até aqui.
- O servidor MLflow só aceita pedidos cujo `Host` esteja em `--allowed-hosts` ([infra/mlflow/Dockerfile](infra/mlflow/Dockerfile));
  se mudarem os nomes ou as portas no compose, atualizem-no (o erro é um 403).

### Testes

```bash
uv run pytest
```

Os testes não usam o Supabase real (é substituído por um fake em memória) nem leem o `.env`. Os testes do
[schema.sql](database/schema.sql) correm num Postgres local criado pelo `pgserver`. Os testes de contrato garantem que:

- o pedido que o frontend monta é aceite pela rota real do backend (de ponta a ponta, sem rede);
- as features da API são as mesmas do treino, para a mesma consulta;
- os artefactos gerados pelo código de treino servem à rota real;
- os inserts respeitam as colunas obrigatórias do schema e os parâmetros da função SQL;
- o risco do bairro calculado na BD é igual ao do treino para os mesmos dados;
- o job Spark diário dá a uma consulta a mesma pontuação que o backend daria nesse dia (corre dentro da imagem do
  Spark, ver [spark/README.md](spark/README.md#testes)).

### CI e qualidade do código

O GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) corre em cada push, em
qualquer branch (o PR mostra o resultado do último commit):

| Job | O que verifica |
|---|---|
| `lint` | `ruff check` (erros, ordem dos imports, sintaxe antiga, bugs prováveis) e `black --check` (formatação) |
| `testes` | `pytest` com cobertura; a tabela por ficheiro fica no resumo da execução |
| `testes-spark` | Os testes dos jobs Spark, dentro da imagem do Spark, com um modelo treinado no momento (LightGBM, 2 trials) |
| `kubernetes` | Os manifestos de `infra/k8s` montam-se com o kustomize e são válidos (`kubeconform`) |
| `docker` | As 6 imagens constroem (backend, frontend, mlops, mlflow, gerador e Spark), sem publicar |

No job `testes`, os do Spark fazem skip e correm no `testes-spark` (ver [spark/README.md](spark/README.md#testes)). A configuração do ruff e do
black (linhas de 120) está no [pyproject.toml](pyproject.toml). Antes de um commit:

```bash
uv pip install ruff==0.17.7 black==26.12.0     # as versões do CI
uv run ruff check --fix . && uv run black .
```

O commit que formatou todo o código está no [.git-blame-ignore-revs](.git-blame-ignore-revs). O GitHub salta-o no
*blame*; localmente: `git config blame.ignoreRevsFile .git-blame-ignore-revs`.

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
| 403 | Conta sem perfil em `profiles`, ou papel `doctor` |
| 404 | Paciente existente não encontrado |
| 409 | Número de paciente já usado |
| 500 | Erro interno (o detalhe fica só no log do servidor) |

### `POST /api/v1/attendance`

Cabeçalho `Authorization: Bearer <access_token da sessão Supabase>`. Regista se cada paciente faltou (`true`) ou veio
(`false`); de 1 a 500 consultas, cada uma só uma vez.

```json
{ "outcomes": [ { "appointment_id": 10, "no_show": true }, { "appointment_id": 11, "no_show": false } ] }
```

Só grava consultas que já aconteceram (dia até hoje, em UTC). As outras, e as que não existem, vêm em `ignored`. A
função `record_attendance` grava as presenças e o registo no `audit_log` numa só transação. Por cada consulta gravada
publica um `AppointmentOutcome` no tópico `appointment-outcomes`.

| Código | Quando |
|---|---|
| 200 | `{"saved": 1, "ignored": [11]}` |
| 400 | Corpo inválido, lista vazia ou com mais de 500, consulta repetida |
| 401 | Sem token ou sessão inválida |
| 403 | Conta sem perfil em `profiles`, ou papel `doctor` |
| 500 | Erro interno; não ficou nada gravado (`"saved": 0`) |

### Leituras

Todas com o cabeçalho `Authorization: Bearer <access_token>`. As que mostram dados de pacientes ficam no `audit_log`
antes de responder: se o registo falhar, respondem 500 sem os dados. Parâmetros inválidos dão 400.

| Rota | Parâmetros | Devolve | Papéis | Auditoria |
|---|---|---|---|---|
| `GET /api/v1/predictions` | `start`, `end`, `only_pending`, `min_probability`, `limit` (até 500) | `{"counts": {"total", "predicted", "high_risk"}, "rows": [...]}`, da pontuação atual mais alta para a mais baixa, com a da marcação (`initial_probability`) e `updated_at` | todos | `view_predictions` |
| `GET /api/v1/appointments/date-range` | — | `{"first", "last"}` (dias da primeira e da última consulta) | todos | não (sem dados de pacientes) |
| `GET /api/v1/attendance/pending` | `day` | `{"rows": [...]}`, uma linha por consulta sem presença registada | `receptionist`, `admin` | `view_pending_attendance` |
| `GET /api/v1/patients/<id>` | — | `{"patient_id", "gender", "age", "neighbourhood"}`, ou 404 | `receptionist`, `admin` | `view_patient` (também com 404) |
| `GET /api/v1/audit` | `patient_id` (opcional), `limit` (até 500, 100 por omissão) | `{"rows": [...]}`, os mais recentes primeiro, com `user_name` e `user_role` | `admin` | `view_audit` |

### `GET /health` e `GET /health/live`

`/health` diz se o backend está pronto: modelo carregado e BD a responder. É a readiness probe do Kubernetes e o
healthcheck do compose. Responde 200, ou 503 se a BD falhar (só com o tipo do erro, nunca a mensagem).

```json
{
  "status": "ok",
  "model": {"name": "LightGBM_20261214", "trained_at": "2026-12-14T15:39:32+00:00", "threshold": 0.58,
            "source": "volume"},
  "database": {"ok": true, "latency_ms": 320.5},
  "kafka": {"enabled": true},
  "hospital_id": 0
}
```

Com o modelo do MLflow, `source` é `"mlflow"` e há `"registry": {"name", "alias", "version"}`. A verificação da BD é
uma leitura de 1 linha de `patients`, guardada 15 s em cada worker.

`/health/live` só diz que o processo responde (`{"status": "ok", "model": ...}`), sem tocar na BD. É a liveness probe:
se o Supabase cair, os pods saem do Service mas não são reiniciados.

### Logs

Cada pedido escreve uma linha `key=value` no stdout (`docker logs`, `kubectl logs`):

```
2026-12-14 21:54:08,750 INFO request_id=4f1c... method=POST path=/api/v1/predict-and-save status=201 latency_ms=84.2
user=8b1d... role=receptionist patient_id=7 new_patient=false probability=0.4213 predicted_no_show=false model=LightGBM_20261214
appointment_id=1043
```

(numa só linha). As presenças acrescentam `outcomes`, `saved` e `ignored`; as leituras, `rows`. Os erros 5xx ficam com nível `ERROR`; os
`/health` com resposta 200 não ficam no log, porque o Kubernetes chama-os a cada 5 s. O `request_id` vem no cabeçalho
`X-Request-ID` da resposta; se o pedido já trouxer um (até 64 letras, números, `.`, `_` ou `-`), é esse o usado.

## Base de dados

| Objeto | Descrição |
|---|---|
| `profiles` | Funcionários (ligados a `auth.users`), com papel `admin`, `doctor` ou `receptionist` |
| `patients` | Dados demográficos e clínicos |
| `appointments` | Consultas; `no_show` fica `NULL` até a consulta acontecer |
| `predictions` | A previsão atual de cada consulta (uma por consulta); `initial_probability` / `initial_model_name` guardam a da marcação, `scored_by` diz quem pontuou por último (`app` ou `spark`) |
| `appointment_overview` | Vista para o frontend: consulta + paciente + previsão |
| `neighbourhood_stats` | Vista com faltas por bairro (só consultas passadas), usada pelo backend |
| `audit_log` | Quem fez o quê, a que consultas e pacientes, e quando (FR-04); só cresce |
| `create_appointment_with_prediction` | Função transacional: paciente, consulta, previsão e auditoria; só o backend (service role) a pode chamar |
| `record_attendance` | Função transacional: presenças de consultas passadas e auditoria; só o backend |
| `apply_daily_predictions` | Função transacional: pontuações do job Spark diário, só em consultas ainda sem resultado |

Pela API do Supabase, o frontend (publishable key + token do utilizador) só lê o próprio perfil, no login. Tudo o
resto passa pelo backend: as tabelas e as vistas não dão nenhum privilégio ao `anon` nem ao `authenticated`, e uma
leitura direta dá erro de permissão. Assim nenhuma leitura escapa ao `audit_log`, porque o Postgres não tem triggers
em `SELECT`. O backend usa a secret key, que ignora o RLS, e por isso exige sempre um token válido e aplica os papéis.

### Papéis

| Ação | `admin` | `doctor` | `receptionist` | Onde é aplicado |
|---|---|---|---|---|
| Ver previsões | sim | sim | sim | Backend: `@require_auth` (conta com perfil) |
| Marcar consulta | sim | não | sim | Backend: `@require_role(*FRONT_DESK)` |
| Verificar paciente | sim | não | sim | Backend: `@require_role(*FRONT_DESK)` |
| Ver consultas por registar e registar presenças | sim | não | sim | Backend: `@require_role(*FRONT_DESK)` |
| Ver a auditoria | sim | não | não | Backend: `@require_role("admin")` |

- Uma conta sem linha em `profiles` (criada com o signup aberto por engano, por exemplo) recebe 403 em tudo.
- `profiles` só tem política de leitura do próprio perfil: ninguém cria o seu perfil nem muda o seu papel pela API.
- O frontend recusa no login uma conta sem perfil e não mostra a quem não tem o papel os formulários de Nova consulta
  e Registar presença, nem a página Auditoria. É só para não mostrar uma página que ia falhar: quem decide é o backend.
- O backend lê o papel em `profiles` a cada pedido (mais uma ida à BD). A alternativa sem esse custo é pôr o papel no
  JWT com um Custom Access Token Hook do Supabase.
- O papel aparece na linha de log de cada pedido (`role=...`).

### Auditoria

O `audit_log` responde a "quem viu ou alterou o paciente Y, e quando?" (FR-04). Cada linha tem o funcionário
(`user_id`), a ação, as consultas e os pacientes envolvidos (arrays), os detalhes (filtros de uma leitura, contagens
de um registo) e o `request_id`, o mesmo da linha de log do backend.

| Ação | Quando | Gravada |
|---|---|---|
| `create_appointment` | Marcação | Na mesma transação da consulta (NFR-04) |
| `register_attendance` | Registo de presenças (só se gravou alguma) | Na mesma transação das presenças |
| `view_predictions` | Página Previsões: as linhas mostradas (até 500) | Antes de devolver os dados |
| `view_pending_attendance` | Página Registar presença: as consultas do dia (ao abrir, mudar de dia, Atualizar ou gravar) | Antes de devolver os dados |
| `view_audit` | Página Auditoria | Antes de devolver os dados |
| `view_patient` | Nova consulta, botão Verificar paciente (também quando não existe) | Antes de devolver os dados |

- Só cresce: nem o backend (`service_role`) pode alterar ou apagar linhas; só o dono das tabelas, no SQL Editor.
- Não tem chaves estrangeiras: o registo fica mesmo que o paciente, a consulta ou o perfil sejam apagados.
- O Streamlit volta a correr a página a cada mudança de filtro, por isso cada mudança é uma leitura nova e um registo
  novo. Em Registar presença, a lista do dia fica guardada na sessão: marcar faltas na tabela não volta a pedi-la.
- O admin vê-o na página Auditoria, com filtro por paciente. No SQL Editor:
  `SELECT * FROM audit_log WHERE 7 = ANY(patient_ids) ORDER BY created_at DESC;` (usa o índice GIN).

## Dataset e licença

[Medical Appointment No Shows](https://www.kaggle.com/datasets/joniarroba/noshowappointments), licença
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
