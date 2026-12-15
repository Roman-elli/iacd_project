FROM python:3.12-slim

# Logs do treino à medida que corre (kubectl logs -f), sem esperar que o buffer do Python encha.
# A imagem não tem git: sem GIT_PYTHON_REFRESH, o MLflow escreve 3 avisos longos por run ao tentar ler o commit.
ENV PYTHONUNBUFFERED=1 \
    GIT_PYTHON_REFRESH=quiet

# O LightGBM e o XGBoost precisam da biblioteca OpenMP, que a imagem slim não traz
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Construída a partir da raiz do repositório (infra/docker-compose.yml), para incluir o pacote shared/
WORKDIR /app
COPY mlops/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shared/ /shared/
RUN pip install --no-cache-dir /shared

COPY mlops/src/ src/
# O dataset vai na imagem, para o Job do Kubernetes não precisar de um volume com ele (o compose sobrepõe-no com o seu volume)
COPY mlops/assets/appointments_dataset.csv assets/

# A pasta de resultados (results/) entra por volume; o servidor MLflow vem de MLFLOW_TRACKING_URI.
# Argumentos extra: docker compose run mlops --models LightGBM --n-trials 10 --promote
ENTRYPOINT ["python", "-m", "src.run_training"]
