# Checklist: testar Docker e MLflow

Os Dockerfiles e o compose da branch `feature/mlflow-training` foram escritos e validados sem Docker (testes, YAML,
script de treino e MLflow por HTTP), mas **nunca construídos nem executados**. Esta lista serve para o fazer num PC com
Docker Desktop. Ver também o [passo 8 do README](../README.md#8-treinar-com-docker-e-mlflow).

Todos os comandos correm na raiz do projeto.

## 0. Preparação

```bash
git checkout feature/mlflow-training
docker version && docker compose version
dc() { docker compose -f infra/docker-compose.yml --profile train "$@"; }   # atalho, só vale neste terminal
```

- [ ] Ambos os comandos respondem sem erro (Docker Desktop a correr).

## A. Treino e MLflow (não precisa de `.env`)

### 1. Construir as imagens

```bash
dc build
```

- [ ] Constrói `mlflow`, `mlops`, `backend` e `frontend` sem erros. O aviso de que `SUPABASE_*` não estão definidas é normal.

### 2. Servidor MLflow

```bash
dc up -d mlflow
dc ps
curl http://localhost:5001/health
```

- [ ] O `mlflow` fica `healthy` (pode levar ~30 s) e o `curl` responde `OK`.
- [ ] A UI abre em http://localhost:5001.

### 3. Treino rápido (testa a ligação ao MLflow)

```bash
dc run --rm mlops --models LogisticRegression --n-trials 2
ls mlops/results/models
```

- [ ] Aparece `[*] MLflow: http://mlflow:5000` e, no fim, `[+] Registry: no-show-predictor v1 → alias 'production'`.
- [ ] Em `mlops/results/models` estão `model.pkl`, `model_meta.json` e `neighbourhood_risk.json`.
- [ ] Na UI há a experiência `no-show-prediction` com um run `training` e um run filho `LogisticRegression`
      (o filho tem a matriz de confusão; o `training` tem `api_artifacts/`).
- [ ] No separador *Models* existe `no-show-predictor`, versão 1, com o alias `production`.

### 4. Promoção de versões

```bash
dc run --rm mlops --models LogisticRegression --n-trials 2              # sem --promote
dc run --rm mlops --models LogisticRegression --n-trials 2 --promote
```

- [ ] A 2.ª versão fica só com `candidate`.
- [ ] A 3.ª fica com `candidate` e `production`.

### 5. Persistência

```bash
dc down            # sem -v
dc up -d mlflow
```

- [ ] Os runs e as versões continuam na UI (volume `mlflow-data`).

### 6. Treino completo (5 modelos × 30 trials, alguns minutos)

```bash
dc run --rm mlops
```

- [ ] Termina sem erro.
- [ ] A tabela final bate com a do README (LightGBM: threshold 0,57, ROC-AUC de teste 0,732).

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

- [ ] O `backend` fica `healthy` e o `frontend` arranca.
- [ ] Em http://localhost:8501 o login funciona e uma "Nova consulta" devolve a pontuação.

### 8. Modo registry (precisa do `mlflow` em cima e de uma versão `production`)

1. Acrescentar ao `.env`: `BACKEND_MLFLOW_URI=http://mlflow:5000`
2. Executar:

```bash
dce up -d mlflow
dce up -d --force-recreate backend frontend
dce logs backend | grep "descarregado do MLflow"
```

- [ ] Aparece `Modelo 'no-show-predictor@production' descarregado do MLflow`.
- [ ] Uma nova consulta continua a funcionar.
- [ ] Promover outra versão (passo 4, com `--promote`) e fazer `dce restart backend`: o `model_name` nos logs muda.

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
