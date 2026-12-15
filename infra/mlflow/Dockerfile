FROM python:3.12-slim

# Versão igual à de mlops/requirements.txt e backend/requirements.txt (mlflow-skinny)
RUN pip install --no-cache-dir mlflow==3.18.0

EXPOSE 5000

# --allowed-hosts: o MLflow recusa (403) pedidos cujo Host não esteja na lista; os outros contentores
# chegam-lhe por mlflow:5000 e o browser por localhost:5001 (porta publicada no compose).
# Os artefactos passam pelo servidor (--serve-artifacts), por isso os clientes não precisam de acesso ao disco.
# --workers 1: por omissão são 4 (~1,2 GB de RAM); com 1 fica em ~470 MB, e o tráfego é só do treino e do backend.
CMD ["mlflow", "server", "--host", "0.0.0.0", "--port", "5000", "--workers", "1", \
     "--backend-store-uri", "sqlite:////mlflow/mlflow.db", \
     "--artifacts-destination", "/mlflow/artifacts", "--serve-artifacts", \
     "--allowed-hosts", "mlflow:5000,localhost:5001,127.0.0.1:5001"]
