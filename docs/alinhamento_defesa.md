# Alinhamento para a Defesa Intermédia (30/10, entrega até às 14h)

## Princípio

Não é preciso ter o sistema todo implementado. O enunciado pede **a arquitetura proposta**, **evidência do que já
existe** e **as lacunas entre as duas**. O problema atual é outro: os documentos apresentam como *feitas* coisas que
não existem (pods em Kubernetes, `audit_log`, métricas de 0,89) e descrevem como *planeadas* ou *em falta* coisas que já
estão feitas (autenticação com JWT).

Regra para todos os documentos: cada elemento fica marcado como **Implementado** ou **Planeado**.

| Implementado (pode ser mostrado) | Planeado (arquitetura alvo) |
|---|---|
| Frontend Streamlit com login, nova consulta, lista de previsões e registo de presenças | Leituras do frontend a passar pelo backend (API como porta única) |
| Backend Flask com `POST /api/v1/predict-and-save` | Auditoria de acessos (`audit_log`) |
| Autenticação com o JWT do Supabase, validado no backend | Batch diário que atualiza as previsões das consultas futuras |
| Supabase: tabelas, RLS e função transacional | Imagens Docker e deployment em Kubernetes |
| Treino (notebook + `mlops/src`): avaliação temporal, sem fuga de informação, threshold por custo | Retreino periódico com os dados da BD |
| 150 testes automáticos, incluindo testes de contrato | |

---

## 1. Apresentação

| Slide | Problema atual | O que mudar |
|---|---|---|
| 1. Problema e requisitos | O FR-01 diz "prever diariamente", mas o sistema prevê no momento da marcação | FR-01: "Prever o risco de cada consulta no momento da marcação; atualizar diariamente as consultas futuras (planeado)" |
| 2. Drivers | IDs diferentes do workbook (SEC-01 aqui, SC-01 no workbook) | Usar **SEC-01** em todo o lado. Os drivers mantêm-se: FR-04, NFR-01, SEC-01, CON-01 |
| 3. Arquitetura lógica | Componentes que não existem como tal (Batch); setas sem rótulo; falta a autenticação | Redesenhar com os componentes reais (ver secção 4). Pôr rótulos nas setas com o protocolo e os dados. O que for planeado fica a tracejado |
| 4. Deployment | Apresentado como se existisse. Inclui um PostgreSQL em StatefulSet que não é o que usamos | Título "Deployment alvo (Kubernetes) — planeado". Trocar o PostgreSQL pelo **Supabase externo** (ver secção 5). Acrescentar uma caixa "Hoje: 2 processos locais + Supabase cloud" |
| 5. Decisões | A decisão 1 (batch) e a 2 (API como porta única) não correspondem ao código | Usar as 3 decisões da secção 6 |
| 6. Estado | `kubectl get pods`, `audit_log` e a lacuna "X-User/sem JWT" são falsos | Evidência: fluxo de nova consulta (captura de ecrã), 150 testes, métricas reais, RLS. Lacunas: auditoria, leituras diretas à BD, deployment |
| B1 Modelo de dados | Tabelas diferentes das reais | `profiles`, `patients`, `appointments`, `predictions` + `audit_log` (planeado) |
| B2 Auditoria | Apresentada como feita | Título "Proposta"; usar o SQL da secção 3 |
| B3 YAML | Manifests que não existem | Retirar, ou rotular "rascunho alvo" |
| B4 Tecnologias | "FastAPI venceu", mas o código usa Flask | Flask; justificação na secção 6 |
| B5 Métricas | 0,89 / 82% / 85% não vêm de nenhum resultado nosso | Valores reais: ROC-AUC 0,731; precisão 0,318; recall 0,564; F1 0,407. Juntar a simulação de impacto (chamadas: 1322 h → 432 h; cerca de 1100 faltas evitadas em 8 dias) |
| B6 Fuga de informação | "Calculado só no Batch, nunca na API" | Calculado no treino (`past_outcomes`) e na API, com a mesma regra: só consultas que já aconteceram. Há testes que o garantem |
| B7 Falhas | Assume K8s e Postgres próprio | Duas colunas: "Hoje" e "Alvo (K8s)" |
| B8 Login | Descreve um JWT "por fazer" | Já está feito: Supabase Auth emite o JWT e o backend valida-o (`api/auth.py`) |
| B9 Mockup | Mockup | Captura de ecrã da página real "Previsões" |
| Gralhas | "Kubernets", "Requirment" | Corrigir |
| Nome do ficheiro | | `GroupXX_IntermediateDefence.pdf` |

## 2. Canvas e workbook

**Canvas**
- [ ] Exportar para **PDF**: `GroupXX_ProjectVisionCanvas.pdf`
- [ ] Acertar a versão (o cabeçalho diz V0 e o campo diz V1)
- [ ] E: retirar "especialidade médica" (o dataset não tem essa informação)
- [ ] F: "previsão na marcação + atualização diária (batch)" e "auditoria de acessos"
- [ ] H: o risco "35% das marcações do próprio dia ficam fora do batch" fica resolvido com a previsão na marcação. Novo risco: dados de saúde num serviço cloud externo (Supabase)
- [ ] I: novas ações (auditoria, leituras via API, Docker e K8s) em vez de "encontrar o dataset" e "treinar uma baseline", que já estão feitos
- [ ] Assinalar a Quality check

**Workbook**
- [ ] Nome: `GroupXX_ProjectWorkbook.xlsx`
- [ ] FR-01 reescrito como na apresentação
- [ ] Requisitos não funcionais **mensuráveis**, por exemplo:
  - NFR-02: previsão devolvida em menos de 2 s (p95)
  - NFR-03: as features da API são iguais às do treino para a mesma consulta (verificado por testes de contrato)
  - NFR-04: a consulta, a previsão e o registo de auditoria ficam gravados de forma atómica
- [ ] Mudar o ID da *Security Constraint* para **SEC-01**, para não colidir com o *Selection Criterion* SC-01
- [ ] Folha Architecture: corrigir as ligações. VIEW-CTX é o B10. VIEW-DEP é o slide 4. VIEW-PROC precisa de **um diagrama novo** (o slide 6 é texto)
- [ ] **Folha nova "Interfaces"** (o enunciado pede *responsibilities and interfaces*), com as interfaces da secção 4
- [ ] Tech Selection: acrescentar uma coluna "Produto escolhido / alternativa" (Flask vs FastAPI, Supabase vs Postgres próprio, Streamlit vs React, LightGBM vs XGBoost, Kubernetes vs Docker Compose)

---

## 3. Auditoria (FR-04): proposta

**O que é:** uma tabela onde cada linha diz "o utilizador X fez a ação Y sobre o paciente Z, à hora H". A tabela só aceita
inserções: ninguém consegue alterar nem apagar linhas, nem o próprio backend.

```sql
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id       BIGSERIAL PRIMARY KEY,
    user_id        UUID NOT NULL REFERENCES profiles(id),
    action         VARCHAR(30) NOT NULL,      -- 'create_appointment', 'view_predictions', ...
    patient_id     BIGINT,
    appointment_id BIGINT,
    details        JSONB,                     -- ex.: filtros usados, ids devolvidos
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Imutável: os triggers aplicam-se a todos, incluindo o service_role, que ignora o RLS mas não os triggers
CREATE OR REPLACE FUNCTION forbid_audit_changes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log não pode ser alterado nem apagado';
END;
$$;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION forbid_audit_changes();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_audit_changes();

-- RLS sem políticas de escrita: o frontend não escreve. Só o auditor lê.
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Auditor lê auditoria" ON audit_log FOR SELECT TO authenticated
    USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role IN ('admin', 'auditor')));
```

**Onde se escreve:**
1. **Criar uma consulta (já passa pelo backend):** dentro de `create_appointment_with_prediction` faz-se mais um
   `INSERT INTO audit_log`. Fica na mesma transação: ou ficam gravadas a consulta, a previsão e a auditoria, ou não fica
   nada.
2. **Ver previsões (hoje o frontend lê diretamente do Supabase):** é preciso fazer passar as leituras pelo backend.
   - Novo endpoint `GET /api/v1/predictions?start=...&end=...` com `@require_auth`. O backend lê `appointment_overview`,
     grava em `audit_log` os `patient_id` devolvidos e responde.
   - `REVOKE SELECT` de `patients`, `appointments` e `predictions` ao papel `authenticated`. Assim o frontend deixa de
     conseguir ler diretamente e a auditoria não pode ser contornada.
   - Alternativa sem endpoint: uma função SQL `get_predictions(...)` chamada por RPC, que regista e devolve os dados.
     É menos código, mas põe mais lógica dentro da BD.

Para a defesa basta apresentar isto como **arquitetura proposta + lacuna**. O ponto 1 é pequeno e pode ficar feito se
houver tempo.

---

## 4. Componentes e interfaces (para o slide 3 e a folha Interfaces)

| ID | De → Para | Protocolo | O que passa | Estado |
|---|---|---|---|---|
| I-01 | Utilizador → Frontend | HTTPS (browser) | Páginas Streamlit | Implementado |
| I-02 | Frontend → Supabase Auth | HTTPS | Email/password → JWT de sessão | Implementado |
| I-03 | Frontend → Backend | HTTP/JSON + `Authorization: Bearer <JWT>` | `POST /api/v1/predict-and-save` | Implementado |
| I-04 | Frontend → Supabase (PostgREST) | HTTPS + publishable key + RLS | Leituras de `appointment_overview`; `UPDATE no_show` | Implementado; passa a I-07 (planeado) |
| I-05 | Backend → Supabase | HTTPS + secret key | Leituras + RPC `create_appointment_with_prediction` | Implementado |
| I-06 | Trainer → Backend | Ficheiros (`model.pkl`, `model_meta.json`, `neighbourhood_risk.json`) | Artefacto do modelo | Implementado (pasta local) |
| I-07 | Frontend → Backend | HTTP/JSON + JWT | `GET /api/v1/predictions` (com auditoria) | Planeado |
| I-08 | Batch → Supabase | SQL/HTTPS + secret key | Novas previsões das consultas futuras | Planeado |

## 5. Deployment alvo em Kubernetes (planeado)

| Componente | Objeto Kubernetes | Porquê |
|---|---|---|
| Backend | `Deployment` com 2 réplicas + `Service` | Se uma réplica falhar, a outra continua a responder. O backend não guarda estado, por isso pode ter várias réplicas |
| Frontend | `Deployment` + `Service` (exposto) | Ponto de entrada dos utilizadores |
| Trainer | `Job` | Corre uma vez e termina. Não deve ocupar recursos de forma permanente |
| Batch diário | `CronJob` (`0 6 * * *`) | Recalcula as previsões das consultas futuras com o histórico atualizado |
| Artefactos do modelo | `PersistentVolumeClaim` `models` | O trainer escreve, o backend e o batch leem |
| Segredos | `Secret` | `SUPABASE_SECRET_KEY` fica fora das imagens e do git |
| Base de dados | **Externa** (Supabase) | Inclui Auth, RLS e backups geridos. Se fosse um Postgres próprio num `StatefulSet`, teríamos de implementar a autenticação |

Antes do Kubernetes vêm os Dockerfiles do backend e do mlops (o do frontend já existe). Um `docker-compose` serve como
passo intermédio para testar localmente.

## 6. Decisões-chave (Requirement → Decision → Rationale → Trade-off)

**D1. Previsão no momento da marcação, com batch diário de atualização (planeado)**
- Requisitos: FR-01, FR-02
- Decisão: o backend calcula a previsão quando a consulta é criada. Um batch diário recalcula as previsões das consultas
  futuras.
- Razão: 35% das consultas são marcadas para o próprio dia, e um batch só de madrugada nunca as apanharia. O batch
  continua a ser útil porque o histórico do paciente muda à medida que se registam presenças.
- Trade-off: o modelo fica no caminho do pedido (mais latência; se o modelo falhar, não se marcam consultas). Há dois
  sítios a calcular features. Mitigação: os dois usam o mesmo módulo, `core/features.py`.
- Alternativa rejeitada: só batch (perde as consultas do próprio dia); só tempo real (as previsões antigas ficam
  desatualizadas).

**D2. Backend como única porta de escrita; leituras através do backend com auditoria (planeado)**
- Requisitos: FR-04, SEC-01
- Decisão: só o backend (secret key) cria pacientes, consultas e previsões, através de uma função transacional. O
  frontend não tem permissão de INSERT. No alvo, as leituras também passam pelo backend e ficam registadas em
  `audit_log`.
- Razão: validação num único sítio, atomicidade (ou fica tudo gravado ou nada) e auditoria que não pode ser contornada.
- Trade-off: um salto de rede extra; o backend passa a ser um ponto crítico (por isso tem 2 réplicas no alvo); a tabela
  de auditoria cresce sempre.
- Estado atual: as escritas já estão assim. As leituras ainda são diretas (lacuna).

**D3. Treino separado do serviço, com um contrato de artefacto único**
- Requisito: NFR-01
- Decisão: o treino gera um `Pipeline` (pré-processamento + modelo) e um `model_meta.json`. O backend só carrega esses
  ficheiros. As versões do scikit-learn e do LightGBM estão fixadas iguais nos dois lados, e há testes de contrato entre o
  treino e a API.
- Razão: um treino que falhe ou demore não afeta a API, e o modelo em produção usa exatamente as features do treino.
- Trade-off: trocar de modelo obriga a reiniciar o backend (o modelo é carregado uma vez em memória); é preciso manter as
  versões das bibliotecas sincronizadas.

**Tecnologias (B4)**

| Escolha | Alternativa | Porquê | Trade-off |
|---|---|---|---|
| Flask | FastAPI | Simples, conhecido pela equipa. A inferência é CPU e síncrona, por isso o async não traz ganhos. A validação é feita com pydantic na mesma | Sem documentação OpenAPI automática |
| Supabase (Postgres) | Postgres próprio / MongoDB | Relacional (integridade, transações, triggers para a auditoria), com Auth e RLS incluídos | Dependência de um serviço externo; dados de saúde numa cloud de terceiros (RGPD) |
| Streamlit | React | Desenvolvimento rápido de um dashboard de dados em Python | Menos controlo sobre a interface; recarrega a página a cada interação |
| LightGBM | XGBoost, Random Forest, Regressão Logística, KNN | Os quatro primeiros ficam a menos de 0,005 de ROC-AUC entre si. O LightGBM é rápido a treinar e a prever | Menos interpretável do que a Regressão Logística (compensado com SHAP) |
| Kubernetes (alvo) | Docker Compose | Réplicas, reinício automático, CronJob e Job nativos | Muito mais configuração. Compose fica como passo intermédio |

## 7. Perguntas do enunciado: respostas curtas

- **Requisito com mais influência:** FR-04 (auditoria). Levou à decisão D2: a BD não aceita escritas do frontend e o
  backend é a porta de entrada. A parte das leituras ainda é lacuna.
- **Fluxo representativo:** nova consulta → `POST /predict-and-save` com JWT → o backend valida o token e os dados → lê o
  histórico e as estatísticas do bairro → calcula as 19 features → o modelo devolve a probabilidade → a RPC transacional
  grava tudo → o frontend mostra o risco.
- **Onde estão os dados:** no Supabase (pacientes, consultas, previsões, perfis). Os artefactos do modelo estão no
  sistema de ficheiros do backend.
- **Se o backend falhar:** não se marcam consultas; a lista de previsões e o registo de presenças continuam a funcionar
  (hoje). No alvo há 2 réplicas.
- **Se o Supabase falhar:** tudo para, exceto o treino. É o ponto único de falha assumido.
- **Lacuna mais importante:** a auditoria das leituras (FR-04).
- **Próximo passo e risco principal:** `audit_log` + leituras via backend, depois Dockerfiles e Kubernetes. O risco
  principal é o desempenho do modelo (ROC-AUC 0,73, precisão de 32%): cerca de 2 em cada 3 chamadas são para pacientes
  que viriam na mesma. Mesmo assim, poupa cerca de 890 h de chamadas em 8 dias.
