# Plano — Defesa Intermédia (IACD 2026/2027)

> Gerado a 26/10/2026. Entrega: **sexta 30/10, 14h**.

## Resumo do projeto

**Preditor de Faltas a Consultas** (Beatriz Mourato, Samuel Crespo, Thales Lopes). O sistema prevê a probabilidade de um paciente faltar a uma consulta, para que a equipa administrativa só ligue aos pacientes com risco alto. O dataset do Kaggle tem cerca de 110 mil consultas e uma taxa de faltas de 20%.

## O que o enunciado pede

- **3 ficheiros:**
  - `GroupXX_IntermediateDefence.pdf` (cerca de 6 slides de conteúdo, mais backups)
  - `GroupXX_ProjectVisionCanvas.pdf`
  - `GroupXX_ProjectWorkbook.xlsx`
- Os três têm de ser **consistentes e rastreáveis entre si**.
- **Formato:** 10 min de apresentação e 5 min de discussão técnica.
- **Critérios de avaliação:**

  | Critério | Peso |
  |---|---|
  | Problema e Requisitos | 20% |
  | Arquitetura | 20% |
  | Decisões e trade-offs | 20% |
  | Evidência de implementação e deployment | 15% |
  | **Defesa técnica e compreensão da equipa** | **25%** |

- **Conteúdo obrigatório dos slides:**
  - problema, contexto, utilizadores e requisitos funcionais principais
  - 3 a 5 requisitos que determinam a arquitetura (NFRs)
  - arquitetura lógica: componentes, responsabilidades, interfaces, data stores e dependências externas
  - arquitetura de deployment
  - 2 a 3 decisões no formato *Requisito → Decisão → Racional → Trade-off*
  - estado atual, com evidência concreta e um fluxo representativo de ponta a ponta
  - gaps entre a arquitetura apresentada e o que está implementado
- **Estrutura recomendada:**
  - Problema e Requisitos (2 min)
  - Arquitetura (4 min)
  - Decisões (2 min)
  - Estado da implementação (2 min)

## O que já existe

| Peça | Estado |
|---|---|
| Modelos (`model_development/`) | ✅ 5 modelos com Optuna e várias seeds. O escolhido é o **LightGBM** (AUC 0.75, recall 0.80, precision 0.32). Há também SHAP e uma simulação de eficiência operacional |
| Base de dados (`database/schema.sql`) | ✅ Supabase com `patients`, `appointments`, `predictions`, `profiles`, RLS e a vista `appointment_overview` |
| Carga do CSV (`database/load_data.py`) | ✅ Feita (os dados já estão no Supabase) |
| Dashboard (`frontend/app.py`) | ✅ Streamlit com login (Supabase Auth), lista de previsões e criação de consultas. Tem Dockerfile |
| Workbook / Canvas | ⚠️ Versão da PL2, precisa de ser atualizada |

## Gaps críticos

1. **Não existe job de previsão.** O dashboard lê a tabela `predictions`, mas nada escreve nela. Neste momento o fluxo de ponta a ponta não funciona.
2. **Os `.pkl` não servem para inferência.** O `StandardScaler` e a lista de colunas do `get_dummies` não foram guardados, por isso não é possível aplicar o modelo a consultas novas. É preciso exportar um artefacto com modelo, scaler, colunas, limiar e métricas.
3. **Logs de auditoria (FR-04, Must) não estão implementados.** São também a "prova de segurança" prometida no Canvas (secção G).
4. **Não há deployment real.** O workbook fala em "Deployment Kubernetes" e em slides de um `Apresentacao.pdf` que não está no repositório.
5. **Inconsistências entre artefactos:**
   - O Canvas (E) e o FR-01 falam em "especialidade médica", mas o dataset não tem essa coluna.
   - Os utilizadores no Canvas são "assistentes administrativos e Auditor", mas os roles na BD são `admin/doctor/receptionist`.
   - A folha Tech Selection ainda não tem produtos concretos (por exemplo Supabase, Streamlit, Docker, LightGBM, scheduler).
   - O NFR-01 e o SC-01 falam em "API", mas não existe uma API própria. Na prática, a API é o PostgREST do Supabase.
   - A data e a versão do Canvas (25/10, V1) estão desatualizadas e o Canvas está em .docx, mas a entrega pede PDF.
6. **Limpeza no repositório:**
   - `model_development/src/app.py` é um exemplo Flask de "todos" que sobrou.
   - O `.DS_Store` está versionado.
   - Os modelos Baseline em `results/models` não aparecem no `config.py`.

## Arquitetura proposta

```
[CSV / Sistema hospitalar] → (Loader) ─┐
                                       ▼
[Trainer offline] → artefacto ─→ [Batch Prediction Job] ⇄ Supabase Postgres
                                                             ▲ (Auth JWT + PostgREST + RLS)
                       [Dashboard Streamlit] ────────────────┘  → audit_log
```

- **Loader:** faz a ingestão inicial dos dados e simula o sistema de origem (R-01).
- **Trainer (offline):** treina e valida o modelo e exporta o artefacto (R-06).
- **Batch Prediction Job:** lê as consultas e o histórico, calcula as features e escreve em `predictions` (R-02, R-03).
- **Supabase:** Postgres (dados), Auth (JWT) e PostgREST com RLS (API, SC-01).
- **Dashboard:** mostra o risco à equipa administrativa (R-04).
- **audit_log:** regista quem viu o quê (R-05, FR-04).
- **Como cumpre o NFR-01:** o treino, o batch e o dashboard são processos independentes. Se o batch falhar, o dashboard continua a mostrar as últimas previsões.

## Decisões candidatas para os slides

1. **Scoring em batch diário em vez de inferência online.**
   - **Ganho:** isolamento e simplicidade.
   - **Trade-off:** as consultas marcadas para o próprio dia (35%) só são avaliadas na próxima execução.
2. **Supabase (Auth + PostgREST + RLS) em vez de uma API própria (FastAPI).**
   - **Ganho:** cumpre o SC-01, com o JWT validado à entrada e o RLS na BD.
   - **Trade-off:** vendor lock-in, e a auditoria de leituras deixa de ser automática.
3. **LightGBM com class_weight balanceado, a dar prioridade ao recall.**
   - **Trade-off:** mais falsos positivos (precision 0.32), ou seja, mais chamadas, mas muito menos do que ligar a todos.
   - **Nota:** as probabilidades não estão calibradas e o limiar de 0.5 no frontend é arbitrário. É a pergunta em aberto do Canvas.

## Plano (até sexta)

| Dia | Tarefas |
|---|---|
| **Seg 26** | Fechar as decisões abaixo. Limpar o repositório. |
| **Ter 27** | Exportar o artefacto do modelo. Criar `batch/predict.py`, que lê o histórico da BD, calcula as features com o mesmo código do treino e faz upsert em `predictions`. Criar a tabela `audit_log` e o registo de acessos. |
| **Qua 28** | Deployment (containers e agendamento do batch). Recolher evidência: screenshots, logs e um fluxo demonstrável ("rececionista cria consulta → job corre → risco aparece → acesso fica auditado"). Atualizar o workbook e o Canvas. |
| **Qui 29** | Slides e backups com as respostas às perguntas da secção 8 do enunciado. Ensaio cronometrado com os três. |
| **Sex 30** | Revisão de consistência entre os 3 ficheiros e entrega antes das 14h. |

## Decisões em aberto (da equipa)

1. **Deployment:** Kubernetes (minikube), Docker Compose local, ou cloud (por exemplo Render ou Streamlit Cloud com GitHub Actions a correr o job)?
   - *Recomendação:* Docker Compose com GitHub Actions em cron. O Kubernetes fica como "próximo passo".
2. **Auditoria:** implementar já ou apresentar como gap?
   - *Recomendação:* implementar através de uma função RPC no Postgres que regista o acesso e devolve os dados, porque assim não se consegue ler sem deixar registo.
3. **Número do grupo** e quem fica com cada parte (slides, workbook/Canvas, código).
4. É preciso o `.env` (`DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_KEY`) localmente para testar o job contra o Supabase. O `.env` não vai para o git.

## Perguntas a preparar (secção 8 do enunciado)

- Que requisito mais influenciou a arquitetura, e onde se vê o seu impacto?
- Qual é a responsabilidade de cada componente, e porque é que existe separado?
- O que mudaria se juntássemos dois componentes?
- Que alternativa considerámos, e que trade-off aceitámos?
- Como é que a arquitetura se reflete na implementação e no deployment?
- Conseguem percorrer um pedido ou fluxo de dados representativo?
- Onde estão guardados os dados, e que componente é responsável por eles?
- O que acontece se um componente ou instância falhar?
- Qual é o gap mais importante entre a arquitetura e o que está implementado?
- Qual é o próximo passo de engenharia, e qual é o principal risco técnico?
