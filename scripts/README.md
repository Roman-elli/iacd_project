# Scripts de medição e da demo

| Ficheiro | O que faz |
|---|---|
| [medir_latencia.py](medir_latencia.py) | Mede a latência e os erros de `POST /api/v1/predict-and-save` (NFR-01, NFR-02 e NFR-06) |
| [nfr03_features.py](nfr03_features.py) | Mede a NFR-03 nos dados reais: o treino e a API calculam as mesmas features e dão a mesma pontuação |
| [limpar_medicao.sql](limpar_medicao.sql) | Apaga os pacientes que as medições criaram, com as consultas e as previsões |
| [demo_seed.sql](demo_seed.sql) | Repõe o paciente da demo e uma consulta dele ontem, por registar ([guião da demo](../docs/demo/README.md)) |

## Como mede

- **Corre dentro do cluster**, num pod `python:3.12-slim` (o script só usa a biblioteca padrão). O backend não tem
  porta exposta, e um `kubectl port-forward` liga a um só pod. Lá dentro, `http://backend:5000` distribui os pedidos
  pelas 2 réplicas e continua a responder quando um pod morre (NFR-06).
- **Um pedido de cada vez**, depois de 10 de aquecimento que não contam.
  - Pedidos pares: um **paciente novo**.
  - Pedidos ímpares: o **paciente existente** criado no pedido anterior.

  Todos marcam a consulta para daqui a 7 dias, com a conta `receptionist` da medição.
- **Latência:** do envio do pedido até ao fim da resposta.
- **Erro:** um status diferente de 201, ou uma falha de rede (status 0).
- **Resumo:** a mediana, o p95 (*nearest-rank*) e o máximo contam só os pedidos com 201. Os erros contam-se à parte.
- **Pacientes:** só no intervalo `[9 000 000 000 000 000, 9 100 000 000 000 000[`, acima de todos os do dataset
  (o maior é 999 981 631 772 427) e abaixo do paciente da demo. O script recusa-se a correr fora dele.
- Cada pedido leva o `X-Request-ID` `medir-<corrida>-<n>`. Com ele encontra-se a linha do log do backend
  (`kubectl logs -l app=backend --prefix | grep medir-`) e a do `audit_log`.

| Variável | Obrigatória | Por omissão |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_KEY` | sim | as do `.env` |
| `MEDICAO_EMAIL`, `MEDICAO_PASSWORD` | sim | conta `receptionist` só para medições |
| `BACKEND_URL` | não | `http://backend:5000` |
| `N` | não | `200` |
| `AQUECIMENTO` | não | `10` |
| `PRIMEIRO_PACIENTE` | não | `9000000000000000` |

O CSV sai no stdout, uma linha por pedido, com as colunas `pedido`, `instante_utc`, `paciente`, `tipo`, `status`,
`latencia_ms`, `request_id` e `erro`. O progresso e o resumo saem no stderr.

## Correr

Os comandos são para bash (Git Bash no Windows) e correm a partir da raiz. No PowerShell 5, o `>` grava o CSV em
UTF-16.

```bash
# 0. Base de dados sem restos de medições anteriores: scripts/limpar_medicao.sql no SQL Editor do Supabase
#    (um paciente que já exista dá 409 e conta como erro)

# 1. Pod de medição, no namespace da app
kubectl run medir-latencia -n no-show-predictor --image=python:3.12-slim --restart=Never --command -- sleep 7200
kubectl wait -n no-show-predictor --for=condition=Ready pod/medir-latencia

# 2. Medir: o script entra pelo stdin; o CSV vem para o ficheiro e o progresso fica no terminal
set -a; source .env; set +a                     # SUPABASE_URL e SUPABASE_KEY
mkdir -p docs/medicoes
kubectl exec -i -n no-show-predictor medir-latencia -- env \
  SUPABASE_URL="$SUPABASE_URL" SUPABASE_KEY="$SUPABASE_KEY" \
  MEDICAO_EMAIL="<email da conta>" MEDICAO_PASSWORD="<password>" N=200 \
  python - < scripts/medir_latencia.py > docs/medicoes/nfr02.csv

# 3. Arrumar: apagar o pod e correr outra vez o scripts/limpar_medicao.sql
kubectl delete pod -n no-show-predictor medir-latencia
```

Teste rápido antes da medição a sério: `N=10 AQUECIMENTO=0`, seguido de `limpar_medicao.sql`.

### NFR-06: apagar uma réplica a meio

Noutro terminal, quando o progresso mostrar `100/200 pedidos`:

```bash
NS=no-show-predictor
kubectl delete -n $NS $(kubectl get pod -n $NS -l app=backend -o name | head -1) --wait=false; date -u +%T.%3N
until [ "$(kubectl get deploy backend -n $NS -o jsonpath='{.status.readyReplicas}')" = 2 ]; do sleep 1; done
date -u +%T.%3N                                  # a diferença é o tempo até haver de novo 2 réplicas prontas
```

O CSV mostra quais pedidos falharam e quando, pela coluna `instante_utc`.

## Depois de medir

- Os resultados e as condições (máquina, recursos do minikube, rede, imagens) ficam na issue da medição e na folha
  NFRs do workbook.
- O `audit_log` guarda uma linha `create_appointment` por pedido, com o `request_id` `medir-...`. Não se apaga,
  porque só cresce.

## NFR-03: as mesmas features no treino e na API

`nfr03_features.py` corre no teu PC, não no cluster, com o ambiente do `tests/requirements.txt` e o pacote `shared`
instalados (`pip install -e shared`). Usa 1000 consultas dos dias de teste do dataset (1 a 8 de junho de 2016,
escolhidas com a seed 42) e compara, por consulta:

- as features do **treino** (`engineer_features`, sobre o dataset todo) com as da **API** (`build_features` e
  `MLEngine.get_neighbourhood_risk`, como o backend os chama). Para a API, o histórico do paciente e as estatísticas
  dos bairros são recalculados só com as consultas que a BD já teria no momento da marcação (dia da consulta
  anterior ao da marcação);
- a pontuação das duas com o mesmo `model.pkl`.

```bash
python scripts/nfr03_features.py --models-dir mlops/results/models    # --n 1000 --seed 42
```

Imprime o número de consultas, as consultas com alguma feature diferente (e quais), a diferença máxima de pontuação e
se cumpre o critério (0 consultas diferentes e diferença < 1e-9). Sai com 1 se não cumprir. No macOS, o LightGBM precisa
da libomp (`brew install libomp`).

Quando a BD ainda não tem nenhum resultado registado (arranque a frio), o treino e a API usam a taxa global do dataset
(`DEFAULT_RISK` do `neighbourhood_risk.json`) para todos os bairros (#36). O script conta à parte estas consultas.
