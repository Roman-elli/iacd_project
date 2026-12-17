# Kubernetes (minikube)

Backend (2 réplicas), frontend, Kafka, gerador e jobs Spark no namespace `no-show-predictor`. O Supabase continua fora do cluster.

| Ficheiro | O que cria |
|---|---|
| `namespace.yaml` | Namespace `no-show-predictor` |
| `models-pvc.yaml` | Volume `models` com os artefactos do modelo, montado só para leitura no backend em `/models` |
| `mlflow.yaml` | Servidor MLflow (1 réplica, `noshow-mlflow:0.1`): Deployment, Service `mlflow:5000` e volume `mlflow-data` (1 GB) com a base SQLite e os artefactos |
| `training-job.yaml` | Job do treino completo (`noshow-mlops:0.2`): regista no MLflow e só muda o modelo em `production` e o volume `models` se o novo for melhor. **Fora do kustomization**: corre-se à mão (ver [Treinar no cluster](#treinar-no-cluster)) |
| `backend.yaml` | Deployment com 2 réplicas, readiness em `/health` (modelo e BD), liveness em `/health/live` e limites de CPU/memória; publica cada consulta criada no Kafka; Service interno `backend:5000` |
| `frontend.yaml` | Deployment do Streamlit, que chama `http://backend:5000`; Service `frontend:8501` |
| `ingress.yaml` | Ingress (nginx) que leva tudo para o frontend |
| `kafka.yaml` | Kafka com 1 broker em modo KRaft (StatefulSet, heap de 512 MB, volume de 6 GB, guarda as mensagens 30 dias); os clientes usam `kafka:9092` |
| `kafka-topics.yaml` | Job que cria os tópicos `appointments` e `appointment-outcomes` (3 partições cada) |
| `generator.yaml` | Deployment do gerador: 2 marcações/s dos hospitais 1..7 e os resultados, 10 s por dia de antecedência (ver [generator/](../../generator/)) |
| `spark-event-metrics.yaml` | CronJob diário (3h UTC) do job Spark que lê o Kafka: previsões, métricas e drift em Parquet no volume `spark-data`; ServiceAccount e Role para o driver criar o pod do executor (ver [spark/](../../spark/)) |
| `spark-daily-predictions.yaml` | CronJob diário (2h UTC) do job Spark do FR-01: lê o Supabase por JDBC, volta a pontuar as consultas futuras e grava-as; usa o `DATABASE_URL` do Secret e a ServiceAccount `spark` |
| `kustomization.yaml` | Junta os anteriores: `kubectl apply -k infra/k8s` |

O Secret `supabase` não está no git: cria-se a partir do `.env`.

## Primeira vez

Todos os comandos correm na raiz do projeto, com o Docker Desktop a correr. Num PC de 16 GB, o Docker precisa de
`memory=10GB` em `%UserProfile%\.wslconfig` (seguido de `wsl --shutdown`).

```bash
# 1. Cluster e addons
minikube start --driver=docker --memory 8g --cpus 6
minikube addons enable ingress
minikube addons enable metrics-server

# 2. Imagens: construídas no Docker e carregadas no minikube (que usa containerd e não as vê)
docker compose -f infra/docker-compose.yml build backend frontend
docker tag infra-backend:latest noshow-backend:0.9
docker tag infra-frontend:latest noshow-frontend:0.8
docker build -f generator/Dockerfile -t noshow-generator:0.2 .
docker build -f spark/Dockerfile -t noshow-spark:0.4 .
docker build -t noshow-mlflow:0.1 infra/mlflow
docker build -f mlops/Dockerfile -t noshow-mlops:0.2 .
minikube image load noshow-backend:0.9
minikube image load noshow-frontend:0.8
minikube image load noshow-generator:0.2
minikube image load noshow-spark:0.4
minikube image load noshow-mlflow:0.1
minikube image load noshow-mlops:0.2

# 3. Namespace, volume do modelo e Secret
kubectl apply -f infra/k8s/namespace.yaml -f infra/k8s/models-pvc.yaml
kubectl create secret generic supabase -n no-show-predictor --from-env-file=.env

# 4. Copiar o modelo (mlops/results/models) para o volume, por um pod temporário
kubectl run model-loader -n no-show-predictor --image=busybox:1.37 --restart=Never --overrides='{"spec":{"containers":[{"name":"model-loader","image":"busybox:1.37","command":["sleep","600"],"volumeMounts":[{"name":"models","mountPath":"/models"}]}],"volumes":[{"name":"models","persistentVolumeClaim":{"claimName":"models"}}]}}'
kubectl wait --for=condition=Ready pod/model-loader -n no-show-predictor
cd mlops/results/models
for f in model.pkl model_meta.json neighbourhood_risk.json; do kubectl cp "$f" "no-show-predictor/model-loader:/models/$f"; done
cd -
kubectl delete pod model-loader -n no-show-predictor

# 5. Backend, frontend, Ingress, Kafka, gerador e CronJob do Spark (o Job dos tópicos espera pelo broker)
kubectl apply -k infra/k8s
kubectl rollout status deploy/backend -n no-show-predictor
kubectl get pods -n no-show-predictor
```

No PowerShell, o `--overrides` do passo 4 precisa das aspas interiores escapadas (`\"`), e o ciclo do `kubectl cp` é
`foreach ($f in 'model.pkl','model_meta.json','neighbourhood_risk.json') { kubectl cp $f "no-show-predictor/model-loader:/models/$f" }`.

## Treinar no cluster

O treino corre como Job, à mão (não está no `kustomization.yaml`). Precisa do MLflow a correr (`kubectl apply -k infra/k8s`).
O Job treina os 5 modelos, escolhe o melhor na validação e compara-o com o que está em `production`
(`--promote-if-better`, ver [Promoção controlada](../../README.md#promoção-controlada)). Se for melhor, passa a
`production` e vai para o volume `models`, que os jobs Spark usam. Se não for, o volume e o `production` não mudam.

Com o MLflow vazio não há com que comparar e o primeiro modelo é sempre promovido. Para começar com o LightGBM, o
primeiro treino faz-se com `args: ["--export-model", "LightGBM", "--promote"]` no `training-job.yaml`.

```bash
kubectl apply -f infra/k8s/training-job.yaml
kubectl logs -n no-show-predictor job/training -f
kubectl top pod -n no-show-predictor -l app=training        # memória, enquanto corre
kubectl get job -n no-show-predictor training               # Complete 1/1 no fim
kubectl delete -f infra/k8s/training-job.yaml               # antes de voltar a correr
```

Se a imagem mudou, volta a construí-la e a carregá-la (`docker build -f mlops/Dockerfile -t noshow-mlops:0.2 .` e
`minikube image load noshow-mlops:0.2`; com a mesma tag, apaga antes a imagem velha com `minikube image rm`).

O backend carrega no arranque o modelo com o alias `production` do registry (`MLFLOW_TRACKING_URI` em `backend.yaml`).
Se o MLflow não responder ou ainda não houver versão `production`, arranca com o modelo do volume `models` e o
`/health` mostra `"source": "volume"` e `mlflow_error`. Depois de um treino, reinicia-o para carregar a versão nova:

```bash
kubectl rollout restart deploy/backend -n no-show-predictor
kubectl exec -n no-show-predictor deploy/backend -- python -c \
  "import urllib.request; print(urllib.request.urlopen('http://localhost:5000/health').read().decode())"   # "source": "mlflow"
```

## Abrir a aplicação

```bash
kubectl port-forward -n ingress-nginx svc/ingress-nginx-controller 8080:80   # http://localhost:8080, pelo Ingress
```

Alternativa: `minikube tunnel` num terminal à parte e a app fica em http://127.0.0.1.

## Depois de mudar o código

```bash
docker compose -f infra/docker-compose.yml build backend      # ou frontend
docker tag infra-backend:latest noshow-backend:1.0          # versão nova: subir também a tag em backend.yaml
minikube image load noshow-backend:1.0
kubectl apply -k infra/k8s
```

O gerador e o Spark não estão no compose: `docker build -f generator/Dockerfile -t noshow-generator:0.2 .` (ou
`spark/Dockerfile`, `noshow-spark`) e o resto igual.

## Verificar

```bash
kubectl logs -n no-show-predictor -l app=backend --prefix | grep MLEngine     # modelo carregado em cada pod
kubectl logs -n no-show-predictor -l app=backend --prefix -f | grep path=     # um pedido por linha (útil na demo)
kubectl exec -n no-show-predictor deploy/backend -- python -c \
  "import urllib.request; print(urllib.request.urlopen('http://localhost:5000/health').read().decode())"   # modelo e BD
kubectl top pods -n no-show-predictor                                          # memória (metrics-server)
kubectl delete pod -n no-show-predictor -l app=backend --wait=false            # NFR-06: o Deployment repõe as réplicas
```

MLflow:

```bash
kubectl get pods -n no-show-predictor -l app=mlflow            # Ready depois do apply
kubectl port-forward -n no-show-predictor svc/mlflow 5001:5000   # UI em http://localhost:5001
kubectl top pod -n no-show-predictor -l app=mlflow             # memória (~390 Mi; o limite é 1 Gi)
kubectl delete pod -n no-show-predictor -l app=mlflow          # os runs e o registry ficam no volume mlflow-data
```

O `--allowed-hosts` da imagem só aceita `mlflow:5000` e `localhost:5001`: por isso o port-forward é para a porta 5001
e as probes do pod enviam `Host: mlflow:5000`.

Kafka:

```bash
kubectl logs -n no-show-predictor job/kafka-topics                  # tópicos criados (até 10 min depois de terminar)
kubectl exec -n no-show-predictor kafka-0 -- /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:9092 --list
kubectl exec -it -n no-show-predictor kafka-0 -- /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server kafka:9092 --topic appointments --from-beginning   # ver os eventos a chegar (útil na demo)
kubectl exec -n no-show-predictor kafka-0 -- /opt/kafka/bin/kafka-get-offsets.sh \
  --bootstrap-server kafka:9092 --topic-partitions appointments,appointment-outcomes   # mensagens por partição
```

O Kubernetes não deixa mudar o volume de um StatefulSet que já existe. Num cluster criado quando o `kafka.yaml` pedia
menos (2 ou 4 GB), o `kubectl apply -k infra/k8s` dá erro no `kafka` até se apagar o StatefulSet (uma vez). O volume e as mensagens
ficam, e o volume continua a indicar o tamanho antigo:

```bash
kubectl delete statefulset kafka -n no-show-predictor
kubectl apply -k infra/k8s
```

Gerador:

```bash
kubectl logs -n no-show-predictor deploy/generator          # a cada minuto: marcações e resultados publicados
kubectl scale deploy/generator -n no-show-predictor --replicas=0   # pausar (o apply -k volta a pô-lo a 1)
# Carga rápida para o Spark: 20 mil consultas e resultados de uma vez, dentro do pod que já corre
kubectl exec -n no-show-predictor deploy/generator -- python generator.py --rate 0 --limit 20000 --seconds-per-day 0
```

Os resultados ainda por sair quando o pod pára perdem-se, como consultas que ninguém registou. A distribuição pelas
partições está em [Eventos no Kafka](../../README.md#eventos-no-kafka).

Jobs Spark (pontuações diárias e métricas):

```bash
kubectl create job -n no-show-predictor --from=cronjob/spark-daily-predictions spark-daily-predictions-manual
kubectl logs -n no-show-predictor job/spark-daily-predictions-manual -f   # consultas pontuadas e maiores mudanças
kubectl delete job -n no-show-predictor spark-daily-predictions-manual

kubectl create job -n no-show-predictor --from=cronjob/spark-event-metrics spark-event-metrics-manual   # correr já
kubectl get pods -n no-show-predictor -w        # o executor (event-metrics-exec-1) aparece e desaparece
kubectl logs -n no-show-predictor job/spark-event-metrics-manual   # tabelas das métricas e do drift no fim
kubectl delete job -n no-show-predictor spark-event-metrics-manual
```

Medido a 14/12: cada pod do backend gasta ~270 MiB, o frontend ~50 MiB, o Kafka ~450 MiB e o gerador ~105 MiB
(3m de CPU a 2 marcações/s; a carga rápida de 2000 consultas demorou 0,4 s).
O job Spark (com ~13 mil consultas) demorou ~1,5 min; o pod do driver chegou a ~370 MiB e o do executor a ~260 MiB.
