# Checklist: testar Docker e MLflow

Os Dockerfiles e o compose (vindos da branch `feature/mlflow-training`, já no `main`) foram escritos e validados sem
Docker. Esta lista serve para os construir e executar num PC com Docker Desktop; o resultado da 1.ª execução está no
fim. Ver também o [passo 8 do README](../README.md#8-treinar-com-docker-e-mlflow).

Todos os comandos correm na raiz do projeto.

## 0. Preparação

```bash
docker version && docker compose version
dc() { docker compose -f infra/docker-compose.yml --profile train "$@"; }   # atalho, só vale neste terminal
```

- [x] Ambos os comandos respondem sem erro (Docker Desktop a correr).

## A. Treino e MLflow (não precisa de `.env`)

### 1. Construir as imagens

```bash
dc build
```

- [x] Constrói `mlflow`, `mlops`, `backend` e `frontend` sem erros. O aviso de que `SUPABASE_*` não estão definidas é normal.

### 2. Servidor MLflow

```bash
dc up -d mlflow
dc ps
curl http://localhost:5001/health
```

- [x] O `mlflow` fica `healthy` (pode levar ~30 s) e o `curl` responde `OK`.
- [x] A UI abre em http://localhost:5001.

### 3. Treino rápido (testa a ligação ao MLflow)

```bash
dc run --rm mlops --models LogisticRegression --n-trials 2
ls mlops/results/models
```

- [x] Aparece `[*] MLflow: http://mlflow:5000` e, no fim, `[+] Registry: no-show-predictor v1 → alias 'production'`.
- [x] Em `mlops/results/models` estão `model.pkl`, `model_meta.json` e `neighbourhood_risk.json`.
- [x] Na UI há a experiência `no-show-prediction` com um run `training` e um run filho `LogisticRegression`
      (o filho tem a matriz de confusão; o `training` tem `api_artifacts/`).
- [x] No separador *Models* existe `no-show-predictor`, versão 1, com o alias `production`.

### 4. Promoção de versões

```bash
dc run --rm mlops --models LogisticRegression --n-trials 2              # sem --promote
dc run --rm mlops --models LogisticRegression --n-trials 2 --promote
```

- [x] A 2.ª versão fica só com `candidate`.
- [x] A 3.ª fica com `candidate` e `production`.

### 5. Persistência

```bash
dc down            # sem -v
dc up -d mlflow
```

- [x] Os runs e as versões continuam na UI (volume `mlflow-data`).

### 6. Treino completo (5 modelos × 30 trials, alguns minutos)

```bash
dc run --rm mlops
```

- [x] Termina sem erro.
- [x] A tabela final bate com a do README (LightGBM: threshold 0,58, ROC-AUC de teste 0,733).

## B. Stack normal e registry (precisa de `.env` e de um modelo em `mlops/results/models`)

```bash
dce() { docker compose --env-file .env -f infra/docker-compose.yml --profile train "$@"; }
```

### 7. Modo volume (como antes)

```bash
dce up --build -d backend frontend
dce ps
dce logs backend | grep -i "MLEngine\|Modelos"
```

- [x] O `backend` fica `healthy` e o `frontend` arranca.
- [x] Em http://localhost:8501 o login funciona e uma "Nova consulta" devolve a pontuação.

### 8. Modo registry (precisa do `mlflow` em cima e de uma versão `production`)

1. Acrescentar ao `.env`: `BACKEND_MLFLOW_URI=http://mlflow:5000`
2. Executar:

```bash
dce up -d mlflow
dce up -d --force-recreate backend frontend
dce logs backend | grep "descarregado do MLflow"
```

- [x] Aparece `Modelo 'no-show-predictor@production' descarregado do MLflow`.
- [x] Uma nova consulta continua a funcionar.
- [x] Promover outra versão (passo 4, com `--promote`) e fazer `dce restart backend`: o `model_name` nos logs muda.

### 9. Limpeza

```bash
dc down        # mantém o histórico do MLflow
dc down -v     # apaga também o volume
```

## Se falhar, os suspeitos mais prováveis

| Sintoma | Causa provável | Onde ver |
|---|---|---|
| `403` / `Invalid Host header` no treino | `Host` fora do `--allowed-hosts` ([infra/mlflow/Dockerfile](../infra/mlflow/Dockerfile)) | `dc logs mlflow` |
| `mlflow` fica `unhealthy` | arranque lento ou erro no servidor | `dc logs mlflow` |
| `Permission denied` em `results/` | permissões da pasta montada | saída do `mlops` |
| `Bind for 0.0.0.0:5001 failed` | porta ocupada | mudar `5001:5000` no compose e o `--allowed-hosts` |
| Backend falha com `model.pkl` em falta | ainda não houve treino | `dce logs backend` |
| Backend não liga ao MLflow no arranque | arrancou antes de o `mlflow` estar `healthy` | `dce restart backend` |

Anotar aqui o resultado de cada passo (OK / erro e mensagem) e quem testou, para corrigir o que falhar.

## Resultado: 14/12/2026 (Samuel, Windows 11 + Docker Desktop 29.10, a partir do `main`)

| Passo | Resultado |
|---|---|
| 1. Build | OK |
| 2. MLflow | OK |
| 3. Treino rápido | OK. A v1 fica com `production` **e** `candidate` |
| 4. Promoção | OK |
| 5. Persistência | OK (6 runs e 3 versões depois do `down`) |
| 6. Treino completo | OK: LightGBM com threshold 0,58, ROC-AUC 0,733, precisão 0,320, recall 0,575. O README tinha os de uma execução local de 28/10 (0,57 / 0,732); passou a ter estes, que são a referência |
| 7. Modo volume | OK: backend `healthy`, frontend responde |
| 8. Modo registry | OK: carrega `production`; ao mudar o alias e reiniciar, o `model_name` muda; login e "Nova consulta" no browser funcionam |

Notas:

- **Os `print` do backend não apareciam em `docker logs`**: faltava `PYTHONUNBUFFERED=1`, já acrescentado ao
  [Dockerfile do backend](../backend/Dockerfile). Depois disto, o `/health` passou a dizer que modelo está carregado
  (e a versão, se vier do MLflow) e se a BD responde, e cada pedido fica numa linha do log (ver
  [API](../README.md#get-health-e-get-healthlive)).
- Cada worker do gunicorn (2) descarrega o seu modelo do MLflow.
- No `mlops`, o MLflow avisa que não há `git` no contentor; é inofensivo (`GIT_PYTHON_REFRESH=quiet` cala-o).
