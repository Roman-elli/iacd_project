# Demo ao vivo (8 min)

Corre no PC do Thales, no minikube. Comandos para o **PowerShell**, na raiz do projeto. O guião segue a consulta
marcada no passo 1: o modelo pontua-a, o Kafka recebe-a e o Spark mede o modelo com eventos como ela.

| Tempo | Bloco | Requisitos |
|---|---|---|
| 0:00 | [1. Cluster](#1-cluster-000) | — |
| 0:30 | [2. App](#2-app-030) | FR-01 a FR-05, SEC-01 |
| 3:30 | [3. Kafka](#3-kafka-330) | FR-06 |
| 4:30 | [4. Resiliência](#4-resiliência-430) | NFR-06 |
| 5:30 | [5. MLflow](#5-mlflow-530) | Registo do modelo |
| 6:30 | [6. Spark](#6-spark-630) | FR-01 (nova pontuação), FR-07 |
| 7:30 | Margem | — |

## Preparação

### Uma vez

- No Supabase, 3 contas com linha em `profiles`: `admin`, `receptionist` e `doctor`. As credenciais não vão para o git.
- Imagens no minikube: ver [infra/k8s/README.md](../../infra/k8s/README.md). Para o treino a pedido, também a
  `noshow-mlops:0.2`:

```powershell
docker build -f mlops/Dockerfile -t noshow-mlops:0.2 .
minikube image load noshow-mlops:0.2
```

### 30 minutos antes

```powershell
# Docker Desktop ligado primeiro
minikube start
kubectl get pods -n no-show-predictor                                   # tudo Running 1/1
kubectl scale deploy/generator -n no-show-predictor --replicas=1        # eventos a entrar no Kafka
kubectl delete job -n no-show-predictor spark-event-metrics-manual spark-daily-predictions-manual --ignore-not-found
```

Correr `scripts/demo_seed.sql` no SQL Editor do Supabase: repõe o paciente de demo `9100000000000000` e uma consulta
dele ontem, por registar.

### Terminais (um por linha, ficam abertos)

| # | Para quê | Comando |
|---|---|---|
| T1 | App em http://localhost:8080 | `kubectl port-forward -n ingress-nginx svc/ingress-nginx-controller 8080:80` |
| T2 | MLflow em http://localhost:5001 | `kubectl port-forward -n no-show-predictor svc/mlflow 5001:5000` |
| T3 | Comandos da demo | — |
| T4 | Eventos do Kafka | O comando do passo 3, já a correr |

### Browser

- 3 janelas com sessão iniciada na app: `receptionist` (normal), `doctor` (anónima) e `admin` (outro browser).
- 1 separador no MLflow, em **Models → no-show-predictor**.
- Marcar uma consulta de teste, para o backend não estar frio na primeira previsão.

## 1. Cluster (0:00)

Em T3:

```powershell
kubectl get pods -n no-show-predictor
kubectl create job -n no-show-predictor --from=cronjob/spark-event-metrics spark-event-metrics-manual
```

- Mostrar: 2 réplicas do backend, frontend, Kafka, gerador e MLflow.
- O job das métricas arranca já, porque demora a correr. O resultado aparece no passo 6.

## 2. App (0:30)

| # | Janela | Página | Ação | Mostrar |
|---|---|---|---|---|
| 1 | receptionist | Nova consulta | Número `9100000000000000` → **Verificar paciente** | Género, idade e bairro: confirma de quem é o número |
| 2 | receptionist | Nova consulta | Dia da consulta, SMS → **Criar consulta** | Pontuação de risco e, se for alta, o aviso para ligar |
| 3 | receptionist | Previsões | — | A consulta nova na lista, ordenada pelo risco |
| 4 | receptionist | Registar presença | Dia: ontem → marcar a falta → **Guardar** | O resultado fica registado |
| 5 | doctor | Previsões e Nova consulta | — | Vê as previsões; em Nova consulta aparece o aviso, sem formulário |
| 6 | admin | Auditoria | — | As ações dos passos 1 a 5: quem, o quê e quando |

## 3. Kafka (3:30)

Em T4 (já aberto antes da demo; Ctrl+C para sair):

```powershell
kubectl exec -it -n no-show-predictor kafka-0 -- /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server kafka:9092 --topic appointments
```

- Mostrar o evento da consulta do passo 2 (`source` = app) no meio dos do gerador (`source` = generator).

Se os eventos do gerador passarem depressa demais para encontrar o da app, parar o gerador em T3 e voltar a ligá-lo
logo a seguir:

```powershell
kubectl scale deploy/generator -n no-show-predictor --replicas=0        # parar
kubectl scale deploy/generator -n no-show-predictor --replicas=1        # voltar a ligar
```

- Ao parar, envia o que tem na fila e termina; ao voltar, retoma em poucos segundos.

Em T3, se houver tempo:

```powershell
kubectl exec -n no-show-predictor kafka-0 -- /opt/kafka/bin/kafka-get-offsets.sh --bootstrap-server kafka:9092 --topic-partitions appointments,appointment-outcomes
```

- Mensagens por partição: 2 tópicos, 3 partições cada.

## 4. Resiliência (4:30)

Em T3:

```powershell
kubectl delete -n no-show-predictor (kubectl get pods -n no-show-predictor -l app=backend -o name | Select-Object -First 1) --wait=false
kubectl get pods -n no-show-predictor -l app=backend -w
```

- Logo a seguir, marcar uma consulta na janela `receptionist`: o outro pod responde.
- O pod novo fica pronto em cerca de 6 s (medido: [docs/medicoes](../medicoes/README.md)). Ctrl+C para sair.

## 5. MLflow (5:30)

No separador do MLflow:

- **Models → no-show-predictor**: a versão com o alias `production` é a que pontuou a consulta do passo 2 (o mesmo
  nome que a app mostra). A última versão treinada tem também o alias `candidate`.
- **Experiments**: o run de treino, com o ROC-AUC (0,733), o recall e o threshold (0,58).

## 6. Spark (6:30)

Em T3:

```powershell
kubectl get pods -n no-show-predictor                                   # o pod do job: Completed
kubectl logs -n no-show-predictor job/spark-event-metrics-manual --tail 40
```

- Tabela das métricas: recall e ROC-AUC dos últimos 7 dias, face ao teste do treino, com o veredicto.
- Tabela do drift: PSI de 7 variáveis de entrada.
- Se o job ainda estiver a correr, mostrar o pod do executor (`event-metrics-exec-1`) e voltar no fim.

Depois, a nova pontuação das consultas futuras (FR-01), em T3:

```powershell
kubectl create job -n no-show-predictor --from=cronjob/spark-daily-predictions spark-daily-predictions-manual
kubectl logs -n no-show-predictor job/spark-daily-predictions-manual -f   # Ctrl+C no fim
```

- O log mostra quantas consultas futuras foram pontuadas de novo e as maiores mudanças de pontuação. A consulta do
  passo 2 está entre elas.
- Na página Previsões (`receptionist`), essa consulta tem a pontuação nova e a coluna **Atualizada** com a hora; a
  da marcação continua na coluna **Na marcação**.
- Este job **escreve no Supabase partilhado**: atualiza as previsões das consultas futuras, como faz todas as noites
  às 2h. Correr só uma vez por demo.

## Se pedirem um treino

Em T3. O treino completo demora cerca de 6 min (5 modelos × 30 trials): lançar, mostrar o início do log e voltar no
fim da demo.

```powershell
kubectl delete job -n no-show-predictor training --ignore-not-found     # o Job anterior tem o mesmo nome
kubectl apply -f infra/k8s/training-job.yaml
kubectl logs -n no-show-predictor job/training -f                       # Ctrl+C sai do log; o treino continua
```

- O log mostra os 5 modelos, o escolhido na validação e, no fim, **Promovido** ou **Não promovido**, com o motivo.
- Com os mesmos dados, o esperado é **Não promovido**: o `production` e o volume `models` não mudam.
- No MLflow: um run `training` novo, com um run filho por modelo, e uma versão nova com o alias `candidate`.
- A API continua a responder durante o treino (NFR-01, medido com o treino a correr).
- Se for promovido: `kubectl rollout restart deploy/backend -n no-show-predictor` para o backend passar a usá-lo.

## Depois

```powershell
kubectl delete job -n no-show-predictor spark-event-metrics-manual spark-daily-predictions-manual
kubectl scale deploy/generator -n no-show-predictor --replicas=0        # senão enche o volume do Kafka
minikube stop
```