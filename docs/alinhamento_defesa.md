# Alinhamento para a Defesa Intermédia (30/10, entrega até às 14h)

## Ordem de trabalho

1. **Apresentação** (secção 3): slides 3 a 6 e B5 primeiro, porque são os que hoje afirmam coisas falsas.
2. **Workbook** (secção 4): requisitos, responsabilidades, folha Interfaces, ligações aos diagramas.
3. **Canvas** (secção 4): atualizar e exportar para PDF.
4. **Verificar a consistência**: os mesmos IDs, nomes de componentes e estados (implementado/planeado) nos três.
5. **Preparar a demo e a defesa** (secção 12).
6. Cada membro lê as secções 0, 6, 8 e 10 e consegue explicar o fluxo, um componente e uma decisão.

## 0. Como o sistema funciona

### As quatro funcionalidades e como se ligam

```
          ┌──────────────── (1) LOGIN ────────────────┐
          ▼                                           │
 (2) NOVA CONSULTA ──► previsão na hora ──► (3) LISTA DE PREVISÕES ──► equipa liga aos de risco alto
          ▲                                                                  │
          │                                                         dia da consulta
          │                                                                  ▼
          └──── histórico do paciente e risco do bairro ◄── (4) REGISTAR PRESENÇA (veio / faltou)
```

1. **Login:** o funcionário entra com email e password. O Supabase Auth devolve um token (JWT) que identifica a pessoa
   em todos os pedidos seguintes.
2. **Nova consulta:** a rececionista indica o paciente e o dia. O backend calcula **logo** a probabilidade de falta e
   grava a consulta e a previsão. O ecrã mostra o resultado e, se o risco for alto, sugere ligar ao paciente.
3. **Lista de previsões:** consultas ordenadas por risco, com filtros por datas e probabilidade. É aqui que a equipa
   decide a quem ligar.
4. **Registar presença:** depois da consulta, marca-se quem faltou. Isto **não retreina o modelo**, mas muda os dados
   que o modelo recebe na próxima previsão: o histórico do paciente e a taxa de faltas do bairro.

### Treino vs. inferência

| | Treino | Inferência (previsão) |
|---|---|---|
| **O que é** | O modelo aprende padrões com consultas passadas cujo resultado já se conhece | O modelo aplica o que aprendeu a uma consulta nova, cujo resultado ainda não se conhece |
| **Quando** | Uma vez, *offline* (hoje). No futuro, periodicamente (retreino, planeado) | Sempre que se cria uma consulta (hoje). Também num batch diário (planeado) |
| **Onde** | Notebook `mlops/notebooks/note.ipynb` (`mlops/src/train.py`) | Backend: `POST /api/v1/predict-and-save` |
| **Dados** | CSV de 110 mil consultas (Vitória, Brasil, 2016) | Dados do paciente + histórico + estatísticas do bairro, lidos da BD no momento |
| **Duração** | Minutos (5 modelos × 30 tentativas do Optuna) | Milissegundos |
| **Resultado** | 3 ficheiros: `model.pkl`, `model_meta.json`, `neighbourhood_risk.json` | Uma probabilidade e uma decisão (risco alto se ≥ threshold do `model_meta.json`: 0,58) |

O modelo (o "conhecimento") só muda quando se treina outra vez. Os dados que lhe dão à entrada mudam todos os dias,
porque são lidos da BD em cada previsão.

### Exemplo de uma previsão, passo a passo

O paciente 123 marca hoje uma consulta para 15/11.

1. O frontend envia o pedido ao backend, com o token da sessão.
2. O backend confirma o token (quem é o funcionário) e os dados (a data não pode ser passada, entre outros).
3. Lê da BD:
   - o paciente: 30 anos, bairro X, hipertensão;
   - o **histórico**: das consultas dele que já aconteceram e têm presença registada, foram 5 e faltou a 2, portanto
     uma taxa de 40%;
   - a taxa de faltas do bairro X.
4. Calcula as 19 features: dias de espera = 19, SMS, hora e dia da semana da marcação, faixa etária, etc.
5. O modelo devolve, por exemplo, 0,71. Como 0,71 ≥ 0,58 (o threshold), a consulta fica marcada como risco alto.
6. Paciente (se for novo), consulta e previsão ficam gravados **numa só transação**.
7. No dia 15/11 regista-se se o paciente veio. A partir daí, esse resultado entra no histórico das próximas previsões.

Se o paciente for novo, não tem histórico: as features ficam a 0 e o peso passa para os outros fatores (72% das
consultas do dataset estão nesta situação: o Canvas diz 60%, corrigir).

### Os três processos agendados (planeado)

São três coisas diferentes, que não devem ser confundidas:

| Processo | Treina? | Quando | O que faz |
|---|---|---|---|
| **Batch de inferência** | Não | Todos os dias às 6h | Volta a prever as consultas que ainda não aconteceram, com o histórico atualizado. Exemplo: um paciente marcou para daqui a 3 semanas e, entretanto, faltou a 2 outras consultas; a previsão de hoje já sabe disso, a da marcação não sabia |
| **Monitorização** | Não | Todos os dias | Compara as previsões com o que aconteceu (presenças registadas) e os dados de hoje com os do treino. Grava as métricas e avisa se piorarem (*drift*) |
| **Retreino** | **Sim** | Todas as semanas/meses, ou quando a monitorização avisa | Treina um modelo novo com os dados da BD, avalia-o no período mais recente e **só o promove se for melhor** do que o atual |

Os três podem correr como `CronJob` no Kubernetes (secção 7). A monitorização e o retreino são os mais importantes:
correspondem à fase *Operational Evidence: Observability, Reliability, Trust* do semestre (PL1) e ao risco "concept
drift" do exemplo 2 do professor (*Service Incident Risk Predictor*). Ver secção 11.

---

## 1. Princípio para a defesa

Não é preciso ter o sistema todo implementado. O enunciado pede **a arquitetura proposta**, **evidência do que existe** e **as lacunas entre as duas**. O problema atual é outro: os documentos apresentam como feitas coisas que não existem (pods em Kubernetes, `audit_log`, métricas de 0,89) e como lacuna uma coisa que já está feita (JWT).

| Implementado | Planeado (arquitetura alvo) |
|---|---|
| Login, nova consulta com previsão, lista de previsões, registo de presenças | Leituras do frontend através do backend (API como porta única) |
| Backend Flask com validação do JWT e validação dos dados | Auditoria de acessos (`audit_log`) e papel `auditor` |
| Supabase: tabelas, RLS e função transacional | Batch diário que atualiza as previsões das consultas futuras |
| Treino com avaliação temporal, sem fuga de informação, threshold por custo | Monitorização do desempenho e de *drift* + retreino periódico com promoção controlada |
| Nome e versão do modelo gravados em cada previsão (`predictions.model_name`) | Features gravadas em cada previsão (rastreabilidade e deteção de *drift*) |
| 150 testes automáticos | Docker + Kubernetes |

---

## 2. Problemas do repositório

### Alta prioridade: afetam a defesa ou a qualidade das previsões

| # | Problema | Onde | Porque importa | O que fazer |
|---|---|---|---|---|
| P1 | **Os 3 documentos descrevem outro sistema**: batch, FastAPI, K8s a correr, `audit_log` | Apresentação, Canvas, workbook | É o que o júri avalia (consistência) | Secções 3 e 4 |
| P2 | **A auditoria (FR-04) não existe**, e é o driver principal | — | É a pergunta mais provável do júri | Apresentar como lacuna + proposta (secção 5) |
| P3 | **Os papéis não controlam nada**. `admin`, `doctor` e `receptionist` só aparecem no cabeçalho; qualquer utilizador faz tudo. Não existe papel `auditor`, apesar de "Auditor" ser utilizador-chave nos slides | `frontend/src/app.py`, `schema.sql` | Os slides falam de "acesso restrito por perfil" | Lacuna: acrescentar `auditor` ao CHECK de `profiles.role` e verificar o papel no backend e no RLS |
| P4 | **A idade fica guardada como número fixo**, e não como data de nascimento. Os pacientes importados têm a idade de 2016, e o backend usa essa idade nas previsões. Também não há forma de atualizar os dados de um paciente | `schema.sql` (`patients.age`), `v1_appointments.py` | Para pacientes existentes, a feature `Age`/`AgeGroup` fica errada e cada vez mais desatualizada | Guardar `birth_date` e calcular a idade no momento da previsão |
| P5 | **A feature `AppointmentMonth` só tem 3 valores no treino** (abril 3 mil, maio 81 mil, junho 26 mil), e o teste é só junho. Em produção (novembro) o modelo recebe um valor que nunca viu | `pipeline.py`, `features.py` | O modelo aprende "maio vs junho", o que não generaliza | Retirar a feature e retreinar, ou justificar e assumir |
| P6 | **As probabilidades não estão calibradas** (o treino usa pesos balanceados), mas o ecrã mostra "Probabilidade de faltar: 62%". Na realidade, só cerca de 32% dos sinalizados faltam (precisão 0,320) | `nova_consulta.py`, `previsoes.py` | O FR-02 promete uma probabilidade de 0 a 100%, e o número engana o utilizador | Mostrar "risco alto/baixo" ou uma pontuação, ou calibrar (`CalibratedClassifierCV`) |
| P7 | ~~Dois thresholds diferentes (0,5 na página Previsões, 0,58 no backend)~~ | `previsoes.py`, `api_client.py` | — | **Corrigido**: a página conta como risco alto as consultas com `predicted_no_show`, a decisão gravada pelo backend com o threshold do modelo |
| P17 | ~~O treino não era reprodutível (Optuna sem *seed*)~~ | `train.py` | — | **Corrigido**: `TPESampler(seed=42)`. Duas execuções seguidas dão os mesmos números, já atualizados no README |
| P8 | **O modelo vem de outro contexto**: Vitória, Brasil, 2016. Os bairros de uma clínica portuguesa são todos desconhecidos (recebem a taxa global) e "Bolsa Família" é um programa brasileiro | Dataset | O júri pode perguntar "isto funciona em Portugal?" | Assumir como limitação de prova de conceito: o retreino com dados locais é o caminho |

### Média prioridade: operação e evidência

| # | Problema | Onde | O que fazer |
|---|---|---|---|
| P9 | As 110 mil consultas históricas **não têm previsão**. A lista de Previsões só mostra as consultas criadas na app, por isso numa demo está vazia | `load_data.py` | Antes da demo, criar algumas consultas. O batch (planeado) resolveria isto |
| P10 | **Num clone novo, o backend não arranca**: os ficheiros do modelo estão em `mlops/results/` (ignorado pelo git) e só o notebook inteiro os gera. Não há script de treino fora do notebook | `.gitignore`, `mlops/` | Um `run_training.py` que chama `train.py` (necessário também para o `Job` em K8s) |
| P11 | O notebook está gravado **sem outputs** e não há nenhum ficheiro de métricas no repositório. Os resultados do README não são verificáveis | `note.ipynb` | Guardar `model_meta.json` / um `metrics.json` como evidência |
| P12 | **Registar presença**: qualquer utilizador pode alterar qualquer consulta passada, mesmo uma já registada, e não fica gravado quem alterou | `schema.sql` (política "Registar presença") | Só permitir quando `no_show IS NULL`, acrescentar `updated_by`, e auditar. Estes dados alimentam o modelo |
| P13 | Pequena diferença entre o treino e a API no histórico: o treino conta consultas de dias **anteriores** ao da marcação; a API conta também as do próprio dia se a presença já estiver registada | `v1_appointments.py` | Filtrar `appointment_day < hoje` |
| P14 | O backend usa o servidor de desenvolvimento do Flask; os Dockerfiles do backend e do mlops e o compose estão vazios | `backend/`, `infra/` | Planeado: gunicorn + Docker + K8s |
| P15 | 1 teste falha no Windows sem `PYTHONUTF8=1` (`read_text()` sem `encoding`, 6 sítios) | `tests/` | `read_text(encoding="utf-8")` |
| P16 | A caixa "Só consultas futuras" filtra na verdade "sem presença registada" (inclui consultas passadas por registar) | `previsoes.py` | Mudar o texto da caixa ou o filtro |

---

## 3. Apresentação: alterações por slide

| Slide | O que mudar |
|---|---|
| 1. Problema e requisitos | FR-01: "Prever o risco de cada consulta no momento da marcação; atualizar diariamente as consultas futuras (planeado)". FR-02: "pontuação de risco" (ver P6). FR-03 está implementado (lista ordenada). FR-04 é planeado. Utilizadores: a "Assistente administrativa" corresponde aos papéis `receptionist`/`admin` da app; o "Auditor" ainda não existe na app (P3) |
| 2. Drivers | Usar **SEC-01** em todo o lado. Drivers: FR-04, NFR-01, SEC-01, CON-01. Para cada driver, uma frase de "onde se vê na arquitetura" (FR-04 → backend como porta única; NFR-01 → treino separado do backend; SEC-01 → JWT validado no backend + RLS; CON-01 → nenhum componente escreve no sistema hospitalar nem envia SMS) |
| 3. Arquitetura lógica | Redesenhar com o diagrama da secção 6: componentes reais, setas numeradas com o protocolo, planeado a tracejado (auditoria, batch, monitorização, retreino) |
| 4. Deployment | "Deployment alvo (Kubernetes) — planeado". Supabase externo em vez do StatefulSet. Acrescentar os `CronJob` de monitorização e retreino (secção 7). Caixa "Hoje: 2 processos locais (backend + frontend) + Supabase cloud" |
| 5. Decisões | As 3 decisões da secção 8 |
| 6. Estado | Evidência: fluxo de nova consulta (captura de ecrã), 150 testes, métricas reais, RLS. Lacunas: auditoria e papéis (P2, P3), leituras diretas à BD, deployment, monitorização. Próximo passo e risco: secção 10. **Retirar** `kubectl get pods`, `audit_log` e "X-User/sem JWT" |
| B1 Dados | `profiles`, `patients`, `appointments`, `predictions` + `audit_log` (planeado) |
| B2 Auditoria | "Proposta", com o SQL da secção 5 |
| B3 YAML | Retirar, ou rotular "rascunho alvo" |
| B4 Tecnologias | Flask (ver secção 8) |
| B5 Métricas | LightGBM (README, reprodutível): ROC-AUC 0,733 (walk-forward 0,732 ± 0,011); precisão 0,320; recall 0,575; F1 0,411; threshold 0,58. Simulação de impacto (8 dias de teste): chamadas 1322 h → 439 h; cerca de 1120 faltas evitadas |
| B6 Fuga de informação | Calculado no treino (`past_outcomes`) e na API, com a mesma regra; testes garantem que são iguais |
| B7 Falhas | Colunas "Hoje" e "Alvo (K8s)" |
| B8 Login | Já está feito: Supabase Auth emite o JWT e o backend valida-o |
| B9 Mockup | Captura de ecrã da página real |
| B10 Contexto | A seta "Sistema Hospitalar → Preditor" é **planeada**. Hoje os dados entram pelo CSV histórico (carga única) e pela rececionista na app. Acrescentar o Supabase como sistema externo |
| Novos backups | Monitorização e retreino (secção 11); RGPD (secção 9); limitações do modelo (P5, P6, P8) |
| Gralhas e nome | "Kubernets", "Requirment"; ficheiro `GroupXX_IntermediateDefence.pdf` |

## 4. Canvas e workbook

**Canvas**
- [ ] Exportar `docs/GroupXX_ProjectVisionCanvas.docx` para **PDF** e trocar `XX` pelo número do grupo (nos 3 ficheiros); acertar a versão (V0 / V1)
- [ ] B: os mesmos utilizadores da apresentação (assistente administrativa, auditor)
- [ ] D: "pontuação de risco" em vez de "probabilidade de 0 a 100%" (P6)
- [ ] E: retirar "especialidade médica"; fontes: dataset público (treino) + dados introduzidos na app + presenças registadas
- [ ] F: dentro: "previsão na marcação + atualização diária", "registo de presenças", "auditoria de acessos", "monitorização e retreino". Fora: sistema hospitalar, SMS, remarcações (sem alteração)
- [ ] G: trocar "o pipeline batch atualiza o dashboard" por "a previsão aparece no momento da marcação" e "as métricas reais são calculadas a partir das presenças registadas"
- [ ] H: o risco dos 35% do próprio dia fica resolvido pela previsão na marcação. Novos riscos: modelo treinado no Brasil em 2016 (P8); *concept drift*; dados de saúde numa cloud (secção 9). Questão aberta resolvida: o threshold é escolhido pelo custo das chamadas. Os pacientes sem histórico são 72% (o Canvas diz 60%)
- [ ] I: novas ações (auditoria, leituras via API, Docker/K8s, monitorização, retreino com dados locais), com responsável
- [ ] Pitch: "prevê o risco no momento da marcação" em vez de "prevê diariamente em batch"
- [ ] Assinalar a Quality check

**Workbook: Requirements**
- [ ] Nome `GroupXX_ProjectWorkbook.xlsx`; FR-01 e FR-02 como na apresentação
- [ ] Novos FRs (já implementados): FR-05 "Criar consulta (e paciente novo) com previsão imediata"; FR-06 "Registar presença/falta depois da consulta"
- [ ] NFRs mensuráveis: NFR-02 previsão em menos de 2 s (p95); NFR-03 features iguais entre treino e API (testes de contrato); NFR-04 consulta + previsão + auditoria gravadas de forma atómica; NFR-05 uma degradação do modelo é detetada em menos de 1 semana (monitorização)
- [ ] *Security Constraint* com o ID **SEC-01** (não colidir com o *Selection Criterion* SC-01)

**Workbook: Responsibilities**
- [ ] R-01 deixa de ser "ingestão diária em batch": passa a "Carga do histórico (única) e receção dos dados de cada consulta"
- [ ] Novas: R-07 "Registo de presenças (rótulos)" (FR-06); R-08 "Monitorização do modelo" (NFR-05); R-09 "Retreino e promoção controlada" (NFR-01, NFR-05)

**Workbook: Architecture**
- [ ] VIEW-CTX → B10 (com a correção da secção 3); retirar "Gestores" dos elementos, se não estiverem no diagrama
- [ ] VIEW-PROC → **diagrama novo**: o fluxo da secção 0 (exemplo de uma previsão) ou o ciclo das 4 funcionalidades
- [ ] VIEW-DEP → slide 4
- [ ] Nova linha VIEW-LOG (arquitetura lógica) → slide 3

**Workbook: Interfaces e Tech Selection**
- [ ] **Folha nova "Interfaces"**, com a tabela da secção 6
- [ ] TN-01 (orquestração batch) passa a cobrir o batch, a monitorização e o retreino (CronJobs)
- [ ] Nova TN-06 "Observabilidade do modelo e do serviço" (R-08)
- [ ] Coluna "Produto escolhido / alternativa" (secção 8)

**README** (o repositório é evidência)
- [ ] Secção "Planeado": acrescentar auditoria, papéis, leituras via backend, monitorização e retreino

---

## 5. Auditoria (FR-04): proposta

Uma tabela onde cada linha diz "o utilizador X fez a ação Y sobre o paciente Z, à hora H". Só aceita inserções.

```sql
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id       BIGSERIAL PRIMARY KEY,
    user_id        UUID NOT NULL REFERENCES profiles(id),
    action         VARCHAR(30) NOT NULL,      -- 'create_appointment', 'view_predictions', 'register_attendance'
    patient_id     BIGINT,
    appointment_id BIGINT,
    details        JSONB,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Imutável: os triggers aplicam-se a todos, incluindo o service_role (que ignora o RLS, mas não os triggers)
CREATE OR REPLACE FUNCTION forbid_audit_changes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log não pode ser alterado nem apagado';
END;
$$;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION forbid_audit_changes();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_audit_changes();

ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Auditor lê auditoria" ON audit_log FOR SELECT TO authenticated
    USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role IN ('admin', 'auditor')));
```

**Onde se escreve:**
1. **Criar consulta** (já passa pelo backend): mais um `INSERT INTO audit_log` dentro de
   `create_appointment_with_prediction`, na mesma transação.
2. **Ver previsões e registar presenças** (hoje o frontend fala diretamente com o Supabase): novos endpoints no backend
   (`GET /api/v1/predictions`, `PATCH /api/v1/appointments/attendance`). Cada um regista em `audit_log` e só depois
   responde. Depois, retira-se ao frontend a permissão de ler e alterar as tabelas diretamente, e a auditoria deixa de
   poder ser contornada. As bases de dados não conseguem registar leituras com triggers (só escritas); por isso as
   leituras têm de passar pelo backend.

## 6. Arquitetura lógica, componentes e interfaces

Legenda: caixas e setas contínuas = implementado; tracejadas (`┄ ┆`) = planeado. Os números são as interfaces da
tabela a seguir.

```
      Rececionista / Assistente administrativa                         ┆ Auditor (planeado)
                        │ (1) HTTPS                                      ┆
┌───────────────────────▼──────────── FRONTEND (Streamlit) ─────────────▼─────────┐
│ Login │ Nova consulta │ Lista de previsões │ Registar presença │ ┄ Auditoria ┄ │
└───┬──────────────┬───────────────────────┬┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┘
    │ (2) login,   │ (3) POST              ┆ (7) alvo: leituras e presenças
    │ (4) leituras │ /predict-and-save     ┆     através do backend (auditadas)
    │ e presenças  ▼ + JWT                 ▼
    │ (hoje     ┌──────────────────── BACKEND API (Flask) ───────────────┐     ┌──────────────────────┐
    │  direto)  │ valida JWT → valida dados → features → modelo →        │◄(6)─┤ ARTEFACTOS DO MODELO │
    │           │ grava numa transação      ┄ regista auditoria ┄        │     │ model.pkl + meta     │
    │           └───────────────────────────┬────────────────────────────┘     └──────────▲───────────┘
    │                                       │ (5) leituras + RPC (secret key)             │ gera
    ▼                                       ▼                                             │
┌─────────────────────────────── SUPABASE (externo) ─────────────────────────┐  ┌──────────┴───────────┐
│ Auth (JWT) · RLS                                                           │  │ TREINO (mlops)       │
│ profiles · patients · appointments · predictions                           │  │ notebook + src/      │
│ ┄ audit_log ┄ · ┄ model_monitoring ┄                                       │  │ ◄── CSV 2016         │
└──────▲─────────────────────▲┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄▲┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┘  └──────────────────────┘
       │ carga única         ┆ (8)                       ┆ (9)
┌──────┴───────┐   ┌┄┄┄┄┄┄┄┄┄┴┄┄┄┄┄┄┄┄┄┄┐   ┌┄┄┄┄┄┄┄┄┄┄┄┄┴┄┄┄┄┄┄┄┄┄┐   ┌┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┐
│ load_data.py │   ┆ BATCH (6h)          ┆   ┆ MONITORIZAÇÃO         ┆┄┄►┆ RETREINO             ┆
│ CSV 2016→BD  │   ┆ reprevê as futuras  ┆   ┆ métricas reais, drift ┆   ┆ treina, compara e    ┆
└──────────────┘   └┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┘   └┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┘   ┆ promove (10)         ┆
                                                                         └┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┘
```

| Componente | Responsabilidade | Porque é separado |
|---|---|---|
| Frontend | Interface dos 4 fluxos | É o que o utilizador controla: não pode ter chaves nem lógica do modelo |
| Backend API | Autenticar, validar, calcular features, prever, gravar | Única porta de escrita (SEC-01, FR-04); tem a secret key |
| Supabase | Dados, autenticação, regras de acesso (RLS) | Os dados sobrevivem a qualquer outro componente |
| Artefactos do modelo | Contrato entre o treino e o serviço | Permite trocar de modelo sem mexer no código |
| Treino | Produzir e avaliar o modelo | Pesado e lento: não pode afetar a API (NFR-01) |
| load_data.py | Carga inicial do histórico | Ferramenta de arranque, corre uma vez |
| Batch, monitorização, retreino (planeado) | Secções 0 e 11 | Trabalho agendado, fora do caminho dos pedidos |

| ID | De → Para | Protocolo | O que passa | Estado |
|---|---|---|---|---|
| I-01 | Utilizador → Frontend | HTTPS (browser) | Páginas Streamlit | Implementado |
| I-02 | Frontend → Supabase Auth | HTTPS | Email/password → JWT | Implementado |
| I-03 | Frontend → Backend | HTTP/JSON + `Bearer <JWT>` | `POST /api/v1/predict-and-save` | Implementado |
| I-04 | Frontend → Supabase (PostgREST) | HTTPS + publishable key + RLS | Leituras; `UPDATE no_show` | Implementado; substituído por I-07 (planeado) |
| I-05 | Backend → Supabase | HTTPS + secret key | Leituras + RPC transacional | Implementado |
| I-06 | Trainer → Backend | Ficheiros | `model.pkl`, `model_meta.json`, `neighbourhood_risk.json` | Implementado (pasta local) |
| I-07 | Frontend → Backend | HTTP/JSON + JWT | `GET /predictions`, `PATCH /attendance` (com auditoria) | Planeado |
| I-08 | Batch → Supabase | HTTPS + secret key | Lê as consultas futuras e grava as previsões atualizadas (usa também os artefactos, I-06) | Planeado |
| I-09 | Monitorização → Supabase | HTTPS + secret key | Lê previsões + presenças; grava em `model_monitoring` | Planeado |
| I-10 | Retreino → Artefactos | Ficheiros (pasta por versão) | Modelo novo + marca de "versão atual" se for promovido | Planeado |

## 7. Deployment alvo em Kubernetes (planeado)

| Componente | Objeto Kubernetes | Porquê |
|---|---|---|
| Backend | `Deployment` com 2 réplicas + `Service` | Não guarda estado (está tudo na BD), por isso pode ter réplicas. Se uma cair, a outra responde |
| Frontend | `Deployment` + `Service` exposto | Entrada dos utilizadores |
| Trainer | `Job` | Corre uma vez e termina |
| Batch de inferência | `CronJob` (`0 6 * * *`) | Recalcula as previsões das consultas futuras com o histórico atualizado. Não treina |
| Monitorização | `CronJob` (diário) | Calcula as métricas reais e o *drift*; grava em `model_monitoring` |
| Retreino | `CronJob` (semanal/mensal) ou `Job` lançado por um alerta | Treina, avalia e só promove o modelo novo se for melhor |
| Artefactos do modelo | `PersistentVolumeClaim` `models` | O trainer escreve; o backend e o batch leem |
| Segredos | `Secret` | Chaves fora das imagens e do git |
| Base de dados | Externa (Supabase) | Inclui Auth, RLS e backups. Um Postgres próprio (`StatefulSet`) obrigaria a fazer a autenticação de raiz |

Passos: Dockerfiles do backend e do mlops → `docker-compose` (teste local) → manifests K8s.

## 8. Decisões-chave (Requirement → Decision → Rationale → Trade-off)

**D1. Previsão no momento da marcação + batch diário de atualização (planeado)**: FR-01, FR-02
- Razão: 35% das consultas são marcadas para o próprio dia, e um batch de madrugada nunca as veria. O batch continua a
  ser útil porque o histórico muda e as previsões antigas ficam desatualizadas.
- Trade-off: o modelo fica no caminho do pedido (latência; se falhar, não se marcam consultas). Há dois sítios a
  calcular features (mitigado: ambos usam `core/features.py`).
- Alternativas: só batch (perde o próprio dia); só tempo real (previsões desatualizadas).

**D2. Backend como única porta de escrita (implementado); também das leituras, com auditoria (planeado)**: FR-04, SEC-01
- Razão: validação num só sítio, atomicidade (paciente + consulta + previsão, tudo ou nada) e auditoria que não pode ser
  contornada.
- Trade-off: um salto de rede extra; o backend passa a ser crítico (2 réplicas no alvo); a auditoria cresce sempre.

**D3. Treino separado do serviço, com um contrato de artefacto**: NFR-01
- Razão: o treino (minutos, muito CPU) não afeta a API; o modelo em produção recebe exatamente as features do treino
  (o pré-processamento vai dentro do `model.pkl`, há testes de contrato e as versões das bibliotecas estão fixadas).
- Trade-off: trocar de modelo obriga a reiniciar o backend; as versões têm de ser mantidas sincronizadas.

| Tecnologia | Alternativa | Porquê | Trade-off |
|---|---|---|---|
| Flask | FastAPI | Simples e conhecido pela equipa. A carga de uma clínica é baixa, e chega com vários workers gunicorn. A validação é feita com pydantic na mesma | Sem async (os pedidos à BD bloqueiam o worker); sem documentação OpenAPI automática |
| Supabase (Postgres) | Postgres próprio / MongoDB | Relacional (transações, triggers), Auth e RLS incluídos | Serviço externo; dados de saúde na cloud (secção 9) |
| Streamlit | React | Dashboard em Python, desenvolvimento rápido | Menos controlo visual |
| LightGBM | XGBoost, RF, LR, KNN | Os 4 melhores ficam a menos de 0,005 de AUC; o LightGBM é rápido | Menos interpretável (compensado com SHAP) |
| Kubernetes (alvo) | Docker Compose | Réplicas, reinício automático, Job e CronJob | Muito mais configuração |

## 9. RGPD: dados de saúde na cloud

- **Natureza dos dados:** hipertensão, diabetes e alcoolismo são dados de saúde, uma *categoria especial* (art. 9.º do
  RGPD). O sistema guarda **apenas** o necessário para o modelo e **não guarda nomes nem contactos**: o paciente é
  identificado só por um número (pseudonimização). O dataset de treino é público e anonimizado.
- **Onde ficam:** o Supabase deixa escolher a região do projeto. A escolha deve ser **na UE** (ex.: Frankfurt), e é
  preciso confirmar a do nosso projeto. O Supabase é um subcontratante (art. 28.º), com acordo de tratamento de dados.
- **Segurança (art. 32.º):** HTTPS em todas as ligações; encriptação em repouso no Supabase; RLS (cada utilizador só faz
  o que lhe é permitido); a chave secreta só existe no backend; e a **auditoria** (FR-04) existe precisamente para
  provar quem acedeu a quê.
- **Decisões automatizadas (art. 22.º):** o sistema só sugere uma chamada; quem decide é uma pessoa. O CON-01 proíbe
  ações automáticas (SMS, remarcações).
- **Alternativa e trade-off:** Postgres próprio dentro do hospital (StatefulSet no K8s): os dados nunca saem da
  instituição, mas é preciso implementar a autenticação, os backups e a alta disponibilidade. Como o Supabase é
  Postgres, o esquema (`schema.sql`) é portável; o acoplamento está no Auth.

## 10. Perguntas do enunciado: respostas curtas

- **Requisito com mais influência:** FR-04 → D2 (o backend como porta única). A parte das leituras ainda é lacuna.
- **Fluxo representativo:** secção 0, "Exemplo de uma previsão".
- **Onde estão os dados:** Supabase (perfis, pacientes, consultas, previsões). Os artefactos do modelo estão no
  sistema de ficheiros do backend.
- **Se o backend falhar:** não se marcam consultas; a lista e o registo de presenças continuam a funcionar (hoje). No
  alvo, 2 réplicas.
- **Se o Supabase falhar:** tudo para, exceto o treino. É o ponto único de falha assumido.
- **Lacuna mais importante:** auditoria e papéis (P2, P3).
- **Próximo passo e risco principal:** auditoria + leituras via backend, depois Docker e K8s, depois monitorização e
  retreino. O risco principal é o modelo: ROC-AUC 0,73, precisão de cerca de 32%, treinado no Brasil em 2016 (P5, P6, P8).
  A monitorização (secção 11) é a forma de o detetar em produção, e o retreino com dados locais a forma de o corrigir.
  Mesmo assim, poupa cerca de 880 h de chamadas em 8 dias face a ligar a todos.

---

## 11. Monitorização e retreino (planeado)

O semestre termina na fase *Operational Evidence: Deployment · Observability · Reliability · Trust* (PL1, slide 3), e o
exemplo 2 do professor, o mais parecido com o nosso projeto, lista como riscos "concept drift" e "unclear action
threshold" e como evidência "data and model version traceability". É aqui que o projeto se pode distinguir.

### O que se monitoriza

| Tipo | Pergunta | Como | Quando se sabe |
|---|---|---|---|
| **Desempenho real** | O modelo continua a acertar? | Juntar `predictions` com `appointments.no_show` e calcular precisão, recall e ROC-AUC por semana e por `model_name` | Só depois da consulta. O "rótulo" chega com atraso (dias ou semanas depois da previsão) |
| **Data drift** | Os pacientes de hoje são parecidos com os do treino? | Comparar distribuições (idade, dias de espera, % SMS, % bairros desconhecidos, % sem histórico) com as do treino, por exemplo com PSI (*Population Stability Index*) | Logo no momento da previsão |
| **Prediction drift** | O modelo está a dar riscos diferentes do habitual? | Probabilidade média e % de risco alto por semana | Logo no momento da previsão |
| **Operacional** | O serviço está saudável? | Latência do `/predict-and-save`, taxa de erros 4xx/5xx | Contínuo |

O *data drift* e o *prediction drift* servem de **alarme antecipado**: avisam antes de haver rótulos para medir o
desempenho real. Para isso, cada previsão tem de gravar as features que usou (uma coluna `features JSONB` em
`predictions`). Isso também dá rastreabilidade: para cada previsão sabe-se que modelo e que dados a produziram.

### Como se retreina com segurança

1. **Quando:** periodicamente (ex.: mensal) ou quando a monitorização passa um limite (ex.: PSI > 0,2 ou ROC-AUC
   semanal abaixo de 0,68).
2. **Com que dados:** as consultas da BD com presença registada, com a mesma regra sem fuga de informação
   (`past_outcomes`).
3. **Avaliação:** o modelo novo (*challenger*) e o atual (*champion*) são avaliados no **mesmo período mais recente**,
   que nenhum dos dois viu no treino.
4. **Promoção:** o modelo novo só substitui o atual se for melhor. Os modelos ficam guardados por versão
   (`models/LightGBM_20261201/`), e o backend lê a versão marcada como atual. Voltar atrás é mudar essa marca.
5. **Rastreabilidade:** o `model_name` com a data já vai gravado em cada previsão. Cada modelo guarda as métricas no
   `model_meta.json`.

### Trade-offs a defender

- O retreino automático pode piorar o modelo sem ninguém dar por isso. Por isso existe a regra "só promove se for
  melhor" e a possibilidade de voltar à versão anterior.
- Os rótulos chegam com atraso e só para as consultas com presença registada. Se a equipa não registar as presenças,
  não há monitorização do desempenho nem dados para retreinar. Por isso o registo de presenças é uma peça crítica do
  sistema, e não um extra.
- Retreinar com os dados da clínica resolve o problema de o modelo ter sido treinado no Brasil (P8), mas só depois de
  haver volume suficiente de consultas locais.

---

## 12. Verificação do sistema a correr (27/10)

Backend + frontend locais, Supabase real, modelo `LightGBM_20261027`, utilizador de teste `teste.defesa@exemplo.pt`
(papel `receptionist`). Usa evidência para o slide 6.

- **Login:** o JWT é emitido pelo Supabase; uma password errada é recusada; o perfil é lido com RLS.
- **Nova consulta:** a previsão chega logo. Consulta + previsão ficam gravadas com `created_by` e o nome do modelo.
  Recalculada fora do backend com os dados da BD, dá exatamente a mesma probabilidade.
- **Histórico:** para um paciente com 8 consultas e 3 faltas, o backend usou exatamente esse histórico.
- **Ciclo:** registar faltas pelo frontend fez subir a previsão seguinte do mesmo paciente (0,074 → 0,111), sem
  retreino. A subida não é estritamente monótona (2 faltas: 0,114; 3 faltas: 0,111), porque o modelo é de árvores.
  Este teste também confirmou o P13: uma falta registada no próprio dia já conta para o histórico.
- **Previsões:** a contagem de risco alto bate certo com `predicted_no_show` na BD; a lista sai ordenada.
- **Segurança:** com o JWT do utilizador, o frontend **não** consegue inserir pacientes, chamar a função transacional,
  registar presença numa consulta futura nem alterar outra coluna além de `no_show`; cada utilizador só lê o próprio
  perfil.
- **Erros:** 401 (sem token / token inválido), 400 (data passada), 404 (paciente inexistente), 409 (número repetido).
- **Latência:** mediana 0,6 s, máximo 0,8 s (NFR-02 cumprido). Antes da correção eram 2,6 s: no Windows,
  `localhost` tenta primeiro IPv6 e perde 2 s. O `BACKEND_URL` passou a usar `127.0.0.1` por omissão. Do tempo
  restante, cerca de 0,3 s é a vista `neighbourhood_stats`, que agrega as 110 mil consultas em cada pedido (melhoria
  possível: vista materializada ou cache).
- **Páginas Streamlit:** o login, as Previsões, a Nova consulta (com o aviso de risco alto) e o Registar presença
  renderizam sem erros.

## 13. Antes da defesa

- [x] Correr o notebook para gerar `mlops/results/models/` (feito a 27/10 no PC do Samuel, com seed fixa; noutro PC, correr outra vez dá o mesmo modelo, P10)
- [ ] Criar o `.env` na raiz (ver README, "Variáveis de ambiente") e correr backend + frontend uma vez antes da defesa
- [ ] Criar 5 a 10 consultas na app para a lista de Previsões não estar vazia (P9), com pelo menos uma de risco alto
- [ ] Capturas de ecrã: nova consulta com o resultado, lista de previsões, registo de presenças, `pytest` com 150 testes
- [ ] Confirmar a região do projeto Supabase (Settings → General) para a pergunta do RGPD
- [x] Commit da correção do threshold (P7)
- [ ] Commit final deste ficheiro e do README atualizado, e push/merge para o `main`
- [ ] Ensaiar: 10 minutos, cada membro apresenta uma parte e sabe responder às perguntas da secção 10
