# Jobs Spark

Dois jobs em lote (sem streaming), na mesma imagem, cada um num CronJob diário do minikube:

| Job | Requisito | Lê | Escreve | CronJob |
|---|---|---|---|---|
| [jobs/daily_predictions.py](jobs/daily_predictions.py) | FR-01: atualização diária das pontuações | Supabase (JDBC) | Supabase | [2h](../infra/k8s/spark-daily-predictions.yaml) |
| [jobs/event_metrics.py](jobs/event_metrics.py) | NFR-05 (degradação em menos de 1 semana) e FR-07 | Kafka | Parquet | [3h](../infra/k8s/spark-event-metrics.yaml) |

## Pontuações diárias (FR-01)

Depois da marcação, a pontuação de uma consulta pode mudar: o paciente faltou ou veio a outras consultas, as faltas
do bairro mudaram, ou o modelo foi retreinado. A espera, a hora da marcação e o SMS não mudam. Todos os dias o job:

1. Lê do Supabase, por JDBC (`DATABASE_URL`), as consultas, os pacientes e as previsões atuais. A leitura corre no
   executor.
2. Calcula em Spark o histórico de cada paciente (todas as consultas com resultado) e o risco de cada bairro (faltas
   registadas, suavizadas para a taxa global com `smoothed_risk`). É o que o backend faz na marcação, com a vista
   `neighbourhood_stats`. Se a BD ainda não tiver resultados, usa a taxa global do treino (`DEFAULT_RISK`) em todos os bairros, como o treino e o backend.
3. Pontua as consultas de hoje em diante ainda sem resultado, com o modelo do volume `models` (o mesmo do backend),
   em pandas dentro do executor (`mapInPandas`).
4. Grava no driver, numa só transação, com a função `apply_daily_predictions` do
   [schema.sql](../database/schema.sql) ([jobs/supabase_db.py](jobs/supabase_db.py), psycopg). A função só toca em
   consultas ainda sem resultado: uma presença registada enquanto o job corria fica como está. Em `predictions`
   mudam `probability`, `predicted_no_show`, `model_name`, `scored_by = 'spark'` e `updated_at`; a pontuação da
   marcação fica em `initial_probability`.

O log do driver mostra quantas consultas foram pontuadas, quantas mudaram pelo menos 0,01, quantas passaram para um
modelo novo, e as maiores mudanças (antes e agora). `--dry-run` calcula e mostra sem gravar.

Não escreve no `audit_log`: a auditoria regista funcionários a ver ou alterar dados, e o job é um processo. Fica
rastreado no log e em `scored_by` / `updated_at`.

Primeira corrida (15/12, contra o Supabase real, `--dry-run`): leu as 110 mil consultas e pontuou as 2 futuras. A
110550, marcada nesse dia com o modelo atual, ficou com 0,5934, a mesma pontuação do backend. A 110545, marcada com
o modelo de 27/10, passou de 0,6665 para 0,6872 com o modelo atual.

```bash
# Fora do cluster, com o .env da raiz e o modelo local (a partir da raiz):
docker run --rm --env-file .env -v "$PWD/mlops/results/models:/models:ro" \
  --entrypoint /opt/spark/bin/spark-submit noshow-spark:0.4 --master "local[2]" /opt/app/daily_predictions.py --dry-run
# No cluster, sem esperar pelas 2h:
kubectl create job -n no-show-predictor --from=cronjob/spark-daily-predictions spark-daily-predictions-manual
kubectl logs -n no-show-predictor job/spark-daily-predictions-manual -f
```

## Métricas e drift a partir do Kafka (NFR-05)

### O que faz

1. Lê tudo o que os tópicos `appointments` e `appointment-outcomes` ainda guardam (o Kafka guarda 30 dias; ver [Quanto tempo
   guarda o Kafka](#quanto-tempo-guarda-o-kafka)).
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

6. *Drift*: PSI de 7 variáveis de entrada nas marcações que chegaram ao Kafka nos últimos 7 dias, face ao dataset do
   treino (o CSV vai na imagem). Conta a data de chegada e não a da marcação, porque o gerador data as marcações até
   7 dias atrás. As variáveis são o género, a faixa etária, a espera, o SMS, a hora e o dia da marcação, e o dia da consulta.
   Classificação: abaixo de 0,1 `estável`, de 0,1 a 0,2 `moderado`, a partir de 0,2 `drift`.

Cada corrida reescreve os Parquet em `/data/event-metrics` (volume `spark-data`):

| Pasta | Uma linha por |
|---|---|
| `predictions` | Consulta: previsão, quem a fez (`app` ou `spark`) e resultado, se já houver |
| `metrics_daily` | Dia do resultado × modelo × origem |
| `metrics_window` | Modelo × origem nos últimos 7 dias, total (`hospital_id` nulo) e por hospital, com o veredicto |
| `drift` | Origem × variável: PSI e estado |

O log do driver mostra a tabela das métricas e a do *drift*.

### Quanto tempo guarda o Kafka

30 dias (`KAFKA_LOG_RETENTION_HOURS` em [kafka.yaml](../infra/k8s/kafka.yaml)). São duas contas diferentes:

- **Drift:** bastavam 7 dias. Só usa as marcações, sem esperar pelo resultado, e compara-as sempre com o treino.
- **Métricas do modelo:** a marcação tem de ainda cá estar quando chega o seu resultado. Contas feitas no dataset:

  | O Kafka guarda | Consultas marcadas com mais antecedência do que isso |
  |---|---|
  | 7 dias | 36,0% |
  | 30 dias | 9,4% |
  | 60 dias | 1,9% |

  Nas marcadas com mais de 7 dias falta-se 32% das vezes, contra 13,5% nas outras: perdê-las enviesava as métricas.

**Limites:** as consultas da app marcadas com mais de 30 dias podem ficar fora das métricas (na BD estão sempre). As do
gerador não, porque o tempo dele está comprimido. Com o gerador sempre ligado, 30 dias são cerca de 5 milhões de
marcações para ler em cada corrida, o que não foi testado: convém pausá-lo quando não faz falta.

**Espaço:** estimado com mensagens reais do gerador, cada consulta ocupa ~700 bytes (marcação ~480, resultado ~215).
Quase não comprimem, porque a 2 por segundo seguem uma a uma. 30 dias do gerador sempre ligado são ~3,6 GB, ou até
~4,4 GB, porque o Kafka apaga ficheiros inteiros, com até 7 dias de mensagens cada. Daí o volume de 6 GB.

### Como corre no Kubernetes

O pod do CronJob é o driver: `spark-submit --master k8s://... --deploy-mode client`. O driver pede ao Kubernetes
1 executor (1 GB), que corre noutro pod (`event-metrics-exec-1`). No fim, o driver apaga-o. A ServiceAccount `spark`
tem uma Role que deixa criar e apagar esses pods. O driver e o executor montam o volume `models` (só leitura) e o
`spark-data`.

A imagem ([Dockerfile](Dockerfile)) parte do `python:3.12-slim`. O `model.pkl` só abre com o Python e as versões do
treino, e a imagem oficial do Spark traz Python 3.10. Por isso copia-se da imagem oficial `spark:4.3.0` o Spark, o
Java e o `entrypoint.sh` que os pods dos executores usam. O conector Kafka (`spark-sql-kafka` e dependências) e o driver JDBC
do Postgres vêm do Maven Central; o psycopg, do PyPI.

```bash
docker build -f spark/Dockerfile -t noshow-spark:0.4 .     # a partir da raiz
minikube image load noshow-spark:0.4
kubectl apply -k infra/k8s
kubectl create job -n no-show-predictor --from=cronjob/spark-event-metrics spark-event-metrics-manual   # correr já
kubectl get pods -n no-show-predictor -w                    # o pod do executor aparece e desaparece
kubectl logs -n no-show-predictor job/spark-event-metrics-manual
kubectl delete job -n no-show-predictor spark-event-metrics-manual   # antes de o voltar a correr com o mesmo nome
```

A UI do Spark está no driver enquanto o job corre: `kubectl port-forward -n no-show-predictor <pod do job> 4040` e abrir http://localhost:4040.

**Plano B:** se o modo Kubernetes falhar, o mesmo job corre só no pod do driver. Basta trocar `--master` por
`local[2]` e tirar as opções `spark.kubernetes.*` e `spark.executor.*`.

### Primeira corrida (14/12, minikube)

- Demorou cerca de 1,5 min com 13 mil consultas do gerador.
- **Modelo:** 12 955 consultas com resultado. Recall de 0,63 (o teste tinha 0,57) e ROC-AUC de 0,728 (o teste tinha
  0,733). Veredicto: `ok`.
- **Drift:** a hora e o dia da semana da marcação, e o dia da semana da consulta, deram `drift`, porque o gerador
  marcava tudo "agora" (a qualquer hora e em qualquer dia) e o dataset tem horários de clínica. Desde a #39, o gerador
  mantém a hora e os dias da semana originais. Faltava um passo: o job escolhia as marcações recentes pela data da
  marcação e deixava de fora parte das do gerador, o que ainda dava `drift` falso no dia da semana (PSI de 1,2 a 1,5
  às 3h, em simulação). Agora escolhe-as pela chegada ao Kafka, e o PSI dessa variável fica em ~0 na mesma simulação.

## Testes

- [tests/spark/test_monitoring.py](../tests/spark/test_monitoring.py): o que não precisa do Spark. Corre na suite normal.
- [tests/spark/test_supabase_db.py](../tests/spark/test_supabase_db.py): as opções JDBC. A gravação é testada num
  Postgres real em [tests/database/test_schema.py](../tests/database/test_schema.py).
- [tests/spark/test_event_metrics.py](../tests/spark/test_event_metrics.py) e
  [tests/spark/test_daily_predictions.py](../tests/spark/test_daily_predictions.py): os jobs com um Spark local e
  dados em memória. O segundo compara cada pontuação com a do backend (`MLEngine` + `build_features`) para os mesmos
  dados. Precisam do Java e do PySpark, por isso fora da imagem fazem skip. No CI correm no job `testes-spark`. Para os
  correr dentro da imagem, a partir da raiz (com um modelo em `mlops/results/models`):

```bash
docker run --rm --user 0 -v "$PWD:/repo" -w /repo --entrypoint sh noshow-spark:0.4 \
  -c "pip install -q pytest && python -m pytest --noconftest -p no:cacheprovider tests/spark/test_event_metrics.py tests/spark/test_daily_predictions.py"
```
