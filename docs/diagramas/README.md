# Diagramas

| Vista | Defesa final | Defesa intermédia |
|---|---|---|
| Arquitetura lógica | [arquitetura_final.svg](arquitetura_final.svg) / [.png](arquitetura_final.png) | [arquitetura_logica.svg](arquitetura_logica.svg) / [.png](arquitetura_logica.png) |
| Deployment | [deployment_final.svg](deployment_final.svg) / [.png](deployment_final.png) | [deployment_k8s.svg](deployment_k8s.svg) / [.png](deployment_k8s.png) |
| Fluxo de uma marcação | | [fluxo_representativo.svg](fluxo_representativo.svg) / [.png](fluxo_representativo.png) |

Os da intermédia ficam para a comparação pedida na defesa. Os finais mostram o que está em `infra/k8s` a 16/12/2026.
O deployment usa os nomes dos manifestos e mostra também os dois Jobs que não estão sempre no cluster: `training`,
lançado à mão, e `kafka-topics`, que se apaga 10 minutos depois de terminar.

## Interfaces

Cada seta dos diagramas finais tem um destes códigos. A I-01 a I-09 vêm da defesa intermédia (a I-06, a I-08 e a I-09
mudaram); a I-11 a I-14 são novas.

| ID | De → Para | Protocolo | O que passa | Estado |
|---|---|---|---|---|
| I-01 | Utilizador → Ingress → Frontend | HTTP e WebSocket | Páginas Streamlit | Implementado (sem TLS no minikube) |
| I-02 | Frontend → Supabase Auth | HTTPS + chave pública | Email e password → token de sessão | Implementado |
| I-03 | Frontend → Backend | HTTP/JSON + token | `POST /api/v1/predict-and-save` | Implementado |
| I-04 | Frontend → Supabase | HTTPS + chave pública + RLS | Só o perfil de quem entrou | Implementado |
| I-05 | Backend → Supabase | HTTPS + chave secreta | Validação do token; leituras; escritas por funções transacionais, com `audit_log` | Implementado |
| I-06 | Treino → volume `models` → jobs Spark e backend | Ficheiros | `model.pkl`, `model_meta.json`, `neighbourhood_risk.json`; o backend só os usa se o MLflow falhar | Implementado |
| I-07 | Frontend → Backend | HTTP/JSON + token | `GET /predictions`, `/appointments/date-range`, `/patients/<id>`, `/attendance/pending` e `/audit`; `POST /attendance` | Implementado |
| I-08 | `spark-daily-predictions` ↔ Supabase | Postgres (JDBC a ler, psycopg a gravar) | Consultas, pacientes e previsões → pontuações novas das consultas futuras | Implementado |
| I-09 | Kafka → `spark-event-metrics` → volume `spark-data` | Kafka; ficheiros Parquet | Marcações e resultados → previsões, métricas do modelo e *drift* | Implementado |
| I-10 | Retreino periódico → Artefactos | Por definir | Modelo novo treinado com os dados da BD, se for melhor | Planeado (não está nos diagramas) |
| I-11 | Backend → Kafka | Kafka/JSON | `AppointmentScheduled` e `AppointmentOutcome`, depois de gravar | Implementado |
| I-12 | Gerador → Kafka | Kafka/JSON | Os mesmos eventos, dos hospitais 1 a 7 | Implementado |
| I-13 | Treino → MLflow | HTTP | Parâmetros, métricas e a versão nova com o alias `production` | Implementado |
| I-14 | MLflow → Backend | HTTP | Modelo `production`, no arranque do pod | Implementado |
