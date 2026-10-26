FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# app.py, api_client.py e pages/
COPY src/ .

EXPOSE 8501

# SUPABASE_URL, SUPABASE_KEY e BACKEND_URL vêm de variáveis de ambiente (docker run -e / Secret no Kubernetes)
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501"]
