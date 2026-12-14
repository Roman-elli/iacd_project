# Job Spark: métricas e drift a partir do Kafka

[jobs/event_metrics.py](jobs/event_metrics.py) é um job em lote (sem streaming), que fecha a NFR-05 (detetar
degradação em menos de 1 semana) e liga o Kafka ao Spark (FR-07). No minikube corre num CronJob diário
([infra/k8s/spark-event-metrics.yaml](../infra/k8s/spark-event-metrics.yaml)).

## O que faz

1. Lê tudo o que os tópicos `appointments` e `appointment-outcomes` ainda guardam (o Kafka guarda 7 dias).
2. Uma linha por consulta. Se houver vários resultados, fica o último (uma presença pode ser corrigida na app).
3. Pontua as consultas que chegaram sem previsão, ou seja, as do gerador:
   - modelo: o do volume `models`, o mesmo do backend;
   - histórico do paciente: só resultados do mesmo hospital, já conhecidos antes da marcação, sem nada do futuro;
   - risco do bairro: o `neighbourhood_risk.json` do treino.

   As consultas da app guardam a previsão feita na marcação.
4. Junta cada previsão ao seu resultado e calcula as métricas: matriz de confusão, precisão, recall, F1 e ROC-AUC.
5. Compara os últimos 7 dias com o teste do treino (`metrics` do `model_meta.json`). Veredicto:

   | Veredicto | Quando |
   |---|---|
   | `degradado` | O recall ou o ROC-AUC caíram mais de 0,05 face ao teste |
   | `poucos dados` | Menos de 200 consultas com resultado |
   | `sem referência` | Previsões de um modelo que já não é o atual |
   | `ok` | Nenhuma das anteriores |

6. *Drift*: PSI de 7 variáveis de entrada nas marcações dos últimos 7 dias, face ao dataset do treino (o CSV vai na
   imagem). As variáveis são o género, a faixa etária, a espera, o SMS, a hora e o dia da marcação, e o dia da consulta.
   Classificação: abaixo de 0,1 `estável`, de 0,1 a 0,2 `moderado`, a partir de 0,2 `drift`.

Cada corrida reescreve os Parquet em `/data/event-metrics` (volume `spark-data`):

| Pasta | Uma linha por |
|---|---|
| `predictions` | Consulta: previsão, quem a fez (`app` ou `spark`) e resultado, se já houver |
| `metrics_daily` | Dia do resultado × modelo × origem |
| `metrics_window` | Modelo × origem nos últimos 7 dias, total (`hospital_id` nulo) e por hospital, com o veredicto |
| `drift` | Origem × variável: PSI e estado |

O log do driver mostra a tabela das métricas e a do *drift*.

## Como corre no Kubernetes

O pod do CronJob é o driver: `spark-submit --master k8s://... --deploy-mode client`. O driver pede ao Kubernetes
1 executor (1 GB), que corre noutro pod (`event-metrics-exec-1`). No fim, o driver apaga-o. A ServiceAccount `spark`
tem uma Role que deixa criar e apagar esses pods. O driver e o executor montam o volume `models` (só leitura) e o
`spark-data`.

A imagem ([Dockerfile](Dockerfile)) parte do `python:3.12-slim`. O `model.pkl` só abre com o Python e as versões do
treino, e a imagem oficial do Spark traz Python 3.10. Por isso copia-se da imagem oficial `spark:4.3.0` o Spark, o
Java e o `entrypoint.sh` que os pods dos executores usam. O conector Kafka (`spark-sql-kafka` e dependências) vem do
Maven Central.

```bash
docker build -f spark/Dockerfile -t noshow-spark:0.1 .     # a partir da raiz
minikube image load noshow-spark:0.1
kubectl apply -k infra/k8s
kubectl create job -n no-show-predictor --from=cronjob/spark-event-metrics spark-event-metrics-manual   # correr já
kubectl get pods -n no-show-predictor -w                    # o pod do executor aparece e desaparece
kubectl logs -n no-show-predictor job/spark-event-metrics-manual
kubectl delete job -n no-show-predictor spark-event-metrics-manual   # antes de o voltar a correr com o mesmo nome
```

A UI do Spark está no driver enquanto o job corre: `kubectl port-forward -n no-show-predictor <pod do job> 4040` e abrir http://localhost:4040.

**Plano B:** se o modo Kubernetes falhar, o mesmo job corre só no pod do driver. Basta trocar `--master` por
`local[2]` e tirar as opções `spark.kubernetes.*` e `spark.executor.*`.

## Primeira corrida (14/12, minikube)

- Demorou cerca de 1,5 min com 13 mil consultas do gerador.
- **Modelo:** 12 955 consultas com resultado. Recall de 0,63 (o teste tinha 0,57) e ROC-AUC de 0,728 (o teste tinha
  0,733). Veredicto: `ok`.
- **Drift:** a hora e o dia da semana da marcação, e o dia da semana da consulta, dão `drift`. É de esperar: o gerador
  marca tudo "agora" (num só dia, a qualquer hora), e o dataset tem horários de clínica. As restantes 4 variáveis
  estão `estável`. Mostra que a deteção funciona; uma mudança real nos dados também apareceria aqui.

## Testes

- [tests/test_spark_monitoring.py](../tests/test_spark_monitoring.py): o que não precisa do Spark. Corre na suite normal.
- [tests/test_spark_job.py](../tests/test_spark_job.py): o job com um Spark local e eventos em memória. Precisa do Java
  e do PySpark, por isso fora da imagem faz skip. Para o correr dentro da imagem, a partir da raiz:

```bash
docker run --rm --user 0 -v "$PWD:/repo" -w /repo --entrypoint sh noshow-spark:0.1 \
  -c "pip install -q pytest && python -m pytest --noconftest -p no:cacheprovider tests/test_spark_job.py"
```
