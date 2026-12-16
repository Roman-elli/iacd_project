# Defesa Intermédia: 30/10

> **Documento da defesa intermédia (30/10), não atualizado.** O estado atual está no [README](../../README.md).

**Problema:** os slides dizem que temos Kubernetes a correr, `audit_log`, FastAPI, batch diário e métricas de 0,89. Nada disso existe. E apresentam como lacuna o JWT, que já está feito.

## 1. O que fazer

### Slides (tudo por fazer)

| Slide | Mudar |
|---|---|
| 1 Problema | FR-01 a FR-06 iguais ao workbook: FR-01 "no momento da marcação"; FR-02 "pontuação de risco" (não "probabilidade 0–100%"); FR-04 planeado; acrescentar FR-05 e FR-06 |
| 2 Drivers | Hoje só tem o FR-04 e o enunciado pede 3 a 5. Pôr FR-04, NFR-01, SEC-01 e CON-01, cada um com onde se vê na arquitetura (guião, slide 2) |
| 3 Arquitetura lógica | Trocar a imagem por [diagramas/arquitetura_logica.png](../diagramas/arquitetura_logica.png); subtítulo "Componentes, interfaces e dados" |
| 4 Deployment | Trocar a imagem por [diagramas/deployment_k8s.png](../diagramas/deployment_k8s.png); título "Deployment alvo (Kubernetes, planeado)" |
| 5 Decisões | As 3 decisões do guião (D1 deixa de ser "batch diário"; D3 deixa de ser "contentores") |
| 6 Estado | **Retirar** `kubectl get pods`, `audit_log` e "sem JWT". Pôr capturas de ecrã, os 150 testes, as métricas reais, as lacunas e o **diagrama do fluxo**, [diagramas/fluxo_representativo.png](../diagramas/fluxo_representativo.png) (o workbook já aponta para aqui) |
| B1 Dados | `profiles`, `patients`, `appointments`, `predictions` + `audit_log` (planeado) |
| B2 Auditoria | Título "Proposta" |
| B3 YAML | Rótulo "rascunho alvo", ou retirar |
| B4 Tecnologias | **Flask**, não FastAPI |
| B5 Métricas | ROC-AUC 0,733; precisão 0,320; recall 0,575; F1 0,411; threshold 0,58 (os 0,89/82%/85% são falsos) |
| B6 Fuga | "Calculado no treino e na API com a mesma regra" (não "só no batch") |
| B7 Falhas | Colunas "Hoje" e "Alvo"; sem StatefulSet |
| B8 Login | O Supabase Auth emite o JWT e o backend valida-o. Está feito |
| B9 Mockup | Captura de ecrã real (o mockup tem nomes de pacientes, e o sistema não guarda nomes) |
| B10 Contexto | A seta "Sistema hospitalar → Preditor" é planeada; acrescentar o Supabase como sistema externo |
| Gralhas | "Kubernets", "Requirment", "No-Shows)" |

### Workbook (falta pouco)

- [ ] **Folha nova "Interfaces"**, que o enunciado pede explicitamente (anexo A)
- [ ] **Coluna "Estado"** em Requirements. Implementado: FR-02, FR-03, FR-05, FR-06, NFR-01 a 03, CON-01. Parcial: FR-01
      (batch planeado), NFR-04 (sem auditoria), SEC-01 (papéis sem efeito). Planeado: FR-04, NFR-05. Em
      Responsibilities, marcar como planeadas a R-05, a R-08 e a R-09
- [ ] Referências da folha Architecture: `Group_IntermediateDefence.pdf` → nome final; VIEW-PROC "R-05 (auditoria, planeado)"
- [ ] Limpar o "s" perdido na célula D3 da Tech Selection

### Canvas (falta pouco)

- [ ] **H:** acrescentar o risco do modelo: treinado no Brasil em 2016, *concept drift*, pontuação não calibrada
- [ ] **I:** cada ação com responsável e evidência esperada (o template pede as duas)

### Antes da defesa

- [ ] Trocar `XX` pelo número do grupo nos 3 ficheiros
- [ ] **No Mac, os ficheiros do modelo são os antigos** (26/10, threshold 0,5). Correr o notebook outra vez, ou copiar os ficheiros de 27/10
- [ ] `.env` na raiz; arrancar o backend e o frontend; criar 5 a 10 consultas, uma delas de risco alto (a lista vem vazia, porque as 110 mil consultas históricas não têm previsão)
- [ ] Capturas: nova consulta com o resultado, lista de previsões, registo de presenças, `pytest` com 150 testes
- [ ] Ensaiar com cronómetro: 10 minutos

## 3. O que têm de saber

### Implementado vs planeado

| Implementado | Planeado |
|---|---|
| Login (Supabase Auth → JWT validado no backend) | Auditoria (`audit_log`) e papéis com efeito real |
| Nova consulta com previsão na hora, gravada numa transação | Leituras do frontend através do backend |
| Lista de previsões por risco; registo de presenças | Batch diário que atualiza as previsões futuras |
| Treino com avaliação temporal, sem fuga, threshold pelo custo | Monitorização (*drift*) + retreino controlado |
| RLS no Supabase; 150 testes; latência de 0,6 s | Docker + Kubernetes |

### Números

| | |
|---|---|
| Dataset | 110 mil consultas, Vitória (Brasil), 2016; 20% de faltas |
| Modelo | LightGBM. ROC-AUC 0,733; precisão 0,32; recall 0,58 |
| Threshold 0,58 | Escolhido pelo custo: cada chamada custa 3 min; cada falta apanhada recupera 30 min × 40% = 12 min. Uma chamada compensa se pelo menos 25% dos sinalizados faltarem; com 32%, compensa |
| Impacto (8 dias de teste) | Chamadas: 1322 h → 439 h; cerca de 1120 faltas evitadas |
| Sem histórico | 72% das consultas (o paciente nunca teve uma consulta anterior) |
| Próprio dia | 35% das consultas, mas só 4,6% dessas faltam (28,5% nas restantes) |

### Respostas curtas às perguntas do enunciado

- **Requisito com mais influência:** FR-04 (auditoria). Obriga o backend a ser a única porta de acesso aos dados (D2). As escritas já passam pelo backend; as leituras ainda não, e é a lacuna principal.
- **Porque é que este componente existe em separado:**
  - backend: tem a chave secreta e valida tudo num só sítio;
  - treino: é pesado e não pode afetar a API;
  - Supabase: os dados sobrevivem a qualquer outro componente.
- **E se juntassem o treino ao backend:** um treino (minutos de CPU) deixava as marcações lentas ou paradas.
- **Fluxo representativo:** guião, slide 6.
- **Onde estão os dados:** no Supabase (perfis, pacientes, consultas, previsões). Os ficheiros do modelo estão no disco do backend.
- **Se o backend falhar:** não se marcam consultas; a lista e as presenças continuam (hoje vão diretas à BD). No alvo há 2 réplicas.
- **Se o Supabase falhar:** para tudo, exceto o treino. É o ponto único de falha, assumido.
- **Maior lacuna:** auditoria e papéis.
- **Próximo passo:** auditoria com leituras através do backend; depois Docker e K8s; depois monitorização e retreino.
- **Risco principal:** o modelo. Precisão de 32%, treinado no Brasil em 2016, pontuação não calibrada. Deteta-se com a monitorização e corrige-se com o retreino com dados locais.

### Perguntas difíceis prováveis

- **"Se a lista mostra todas as consultas, o que audita a auditoria?"** É um controlo detetivo, não preventivo. Toda a gente vê o que precisa para trabalhar, mas cada ação fica registada: quem, que ação, que consultas, quando. As restrições vêm do JWT, dos papéis e do RLS.
- **"Porque não registam no frontend?"** Com o JWT e a chave pública, qualquer utilizador consegue consultar o Supabase sem passar pelo Streamlit. O Postgres também não tem triggers em leituras. Por isso tem de ser no backend.
-  **"0,58 quer dizer 58% de probabilidade?"** Não. O treino dá mais peso às faltas (`class_weight`), por isso a pontuação não está calibrada. É por isso que falamos em "pontuação de risco".
- **"Isto funciona em Portugal?"** Ainda não se sabe: é uma prova de conceito. Os bairros portugueses são todos desconhecidos para o modelo. O caminho é retreinar com dados locais.
- **"Porque Flask e não FastAPI?"** A equipa já conhecia o Flask, a carga de uma clínica é baixa e a validação é feita com pydantic na mesma. Trade-off: sem async e sem documentação OpenAPI automática.
- **"RGPD?"** Não guardamos nomes nem contactos: o paciente é identificado só por um número. O Supabase está na Irlanda. O sistema só sugere chamadas: quem decide é uma pessoa.
- **"Porque não MLflow?"** É a evolução prevista para o retreino: as versões e a promoção ficam no registry. Hoje, um contrato por ficheiros chega.

---

## Anexo A: interfaces (folha do workbook e setas do slide 3)

| ID | De → Para | Protocolo | O que passa | Estado |
|---|---|---|---|---|
| I-01 | Utilizador → Frontend | HTTPS | Páginas Streamlit | Implementado |
| I-02 | Frontend → Supabase Auth | HTTPS | Email/password → JWT | Implementado |
| I-03 | Frontend → Backend | HTTP/JSON + JWT | `POST /api/v1/predict-and-save` | Implementado |
| I-04 | Frontend → Supabase | HTTPS + chave pública + RLS | Só o perfil do próprio utilizador, no login | Implementado (15/12: as leituras passaram para a I-07) |
| I-05 | Backend → Supabase | HTTPS + chave secreta | Paciente, histórico, bairro; RPC transacional | Implementado |
| I-06 | Treino → Backend | Ficheiros | `model.pkl`, `model_meta.json`, `neighbourhood_risk.json` | Implementado |
| I-07 | Frontend → Backend | HTTP/JSON + JWT | `GET /predictions`, `GET /attendance/pending`, `POST /attendance`, `GET /audit`, com `audit_log` | Implementado (15/12) |
| I-08 | Batch → Supabase | HTTPS + chave secreta | Novas previsões das consultas futuras | Planeado |
| I-09 | Monitorização → Supabase | HTTPS + chave secreta | Previsões + presenças → métricas | Planeado |
| I-10 | Retreino → Artefactos | Ficheiros por versão | Modelo novo, se for melhor | Planeado |

## Anexo B: texto para o bloco G do Canvas

> O modelo é avaliado por tempo, sem fuga de informação: ROC-AUC 0,73, recall 0,58, precisão 0,32, acima dos 25% a
> partir dos quais uma chamada compensa. A previsão aparece no momento da marcação e fica gravada com o utilizador e a
> versão do modelo. Registar uma falta muda a previsão seguinte do mesmo paciente. Planeado: um registo de auditoria
> mostra que o utilizador X acedeu ao paciente Y, e as métricas reais são calculadas a partir das presenças registadas.
