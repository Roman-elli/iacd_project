# Medições das NFRs

CSV de `scripts/medir_latencia.py`, um pedido por linha (`POST /api/v1/predict-and-save`). Método em
[scripts/README.md](../../scripts/README.md). Os critérios foram fixados antes de medir (#18).

## Resultados (15/12/2026)

| Ficheiro | NFR | Condição | Pedidos | Erros | Mediana | p95 | Máximo | Critério | Cumpre |
|---|---|---|---|---|---|---|---|---|---|
| [nfr02.csv](nfr02.csv) | NFR-02 | normal | 200 | 0 | 1121 ms | 1480 ms | 1909 ms | p95 < 2000 ms | sim |
| [nfr06.csv](nfr06.csv) | NFR-06 | 1 pod do backend apagado depois do pedido 100 | 200 | 0 | 1112 ms | 1476 ms | 1927 ms | ≤ 1 erro e 2/2 réplicas em < 60 s | sim (0 erros, 6,2 s) |
| [nfr01.csv](nfr01.csv) | NFR-01 | treino completo a correr | 200 | 0 | 1113 ms | 1617 ms | 2395 ms | p95 < 2000 ms e 0 erros | sim |

Mediana e p95 pelo método *nearest-rank*, só com os pedidos 201. Metade dos pedidos cria um paciente novo e a outra
metade usa o paciente do pedido anterior.

**NFR-06:** `kubectl delete pod` às 21:03:11.2 UTC (depois do pedido 100). O pod novo foi criado às 21:03:11 e ficou
pronto às 21:03:16; o Deployment voltou a 2/2 às 21:03:17.3 (**6,2 s**). Os pedidos 101 a 107, feitos nesse
intervalo, deram todos 201.

**NFR-01:** uma cópia do Job de treino (`infra/k8s/training-job.yaml`, 5 modelos × 30 trials, limites de 2 CPU e
2 GiB) com `--no-mlflow` e um `emptyDir` no lugar do volume `models`, para não mudar o modelo da defesa nem o
registry. O treino começou às 21:24:58, os pedidos correram das 21:25:01 às 21:28:54 e o treino acabou às 21:30:21.
`kubectl top` durante a medição:

| Instante (UTC) | Treino (CPU / memória) | backend 1 | backend 2 |
|---|---|---|---|
| 21:25:58 (pedido 40) | 1897m / 312Mi | 8m / 369Mi | 7m / 382Mi |
| 21:27:04 (pedido 100) | 2000m / 315Mi | 10m / 368Mi | 10m / 381Mi |
| 21:28:12 (pedido 160) | 2001m / 315Mi | 10m / 369Mi | 12m / 383Mi |

Com o treino, o p95 sobe 137 ms (1480 → 1617 ms) e a mediana não muda. O treino usa o limite de CPU dele (2 CPU)
e o backend (pedido de 250m, limite de 1 CPU) continua a ter CPU.

## Condições (iguais nas três)

- PC: AMD Ryzen 7 260, 32 GB de RAM, Windows 11, Wi-Fi. Supabase na Irlanda (eu-west).
- `minikube start --memory 10g --cpus 8` (driver docker, Kubernetes v1.37).
- Imagens: `noshow-backend:0.9` (2 réplicas, modelo `LightGBM_20261215` v1 do MLflow), `noshow-frontend:0.7`,
  `noshow-mlflow:0.1`, `noshow-mlops:0.1`.
- Gerador parado (`replicas: 0`) e nenhum job Spark a correr.
- 10 pedidos de aquecimento antes de cada corrida, que não contam.
- Conta de medição com o papel `receptionist`.
- Pacientes em blocos diferentes do intervalo de medição (`PRIMEIRO_PACIENTE` 9000…, 9001…, 9003…), apagados no fim
  com `scripts/limpar_medicao.sql`.

## FR-01: previsões atualizadas pelo job diário

Corrida real do `spark-daily-predictions` no cluster a 15/12 às 22:11 UTC (#41): 2 consultas futuras pontuadas com o
`LightGBM_20261215`. Na página Previsões ([fr01_previsoes.png](fr01_previsoes.png)), a consulta de 14/01/2027 passa de
0,67 (na marcação, `LightGBM_20261027`) para 0,69, atualizada a 15/12/2026 22:13.
