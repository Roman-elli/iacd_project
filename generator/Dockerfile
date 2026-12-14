FROM python:3.12-slim

# Construída a partir da raiz do repositório, para incluir o pacote shared/ e o dataset
WORKDIR /app
COPY generator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shared/ /shared/
RUN pip install --no-cache-dir /shared
COPY mlops/assets/appointments_dataset.csv data/
COPY generator/src/ .

ENV DATASET_PATH=/app/data/appointments_dataset.csv
ENV PYTHONUNBUFFERED=1
CMD ["python", "generator.py"]
