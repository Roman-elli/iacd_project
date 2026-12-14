FROM python:3.12-slim

# O LightGBM precisa da biblioteca OpenMP, que a imagem slim não traz
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Construída a partir da raiz do repositório (infra/docker-compose.yml), para incluir o pacote shared/
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY shared/ /shared/
RUN pip install --no-cache-dir /shared
COPY backend/src/ .

ENV MODELS_DIR=/models
# Sem buffer no stdout: os print do arranque (modelo carregado) aparecem logo em docker logs
ENV PYTHONUNBUFFERED=1
EXPOSE 5000
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "app:create_app()"]
