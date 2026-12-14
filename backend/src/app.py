import os
from flask import Flask
from dotenv import load_dotenv
from supabase import Client, create_client

load_dotenv()

from core.events import create_publisher
from core.ml_engine import MLEngine
from core.model_registry import download_model
from api.v1_appointments import appointments_bp
from api.v1_attendance import attendance_bp

def create_app(db: Client | None = None, events=None):
    """db e events permitem passar outros clientes (ex.: nos testes); por omissão ligam ao Supabase do .env
    e ao Kafka de KAFKA_BOOTSTRAP_SERVERS (sem essa variável, os eventos não são publicados)."""
    app = Flask(__name__)

    # Eventos para o Kafka (core/events.py). HOSPITAL_ID identifica este hospital nos eventos (o gerador usa outros)
    app.extensions["events"] = events or create_publisher(os.environ.get("KAFKA_BOOTSTRAP_SERVERS"))
    app.config["HOSPITAL_ID"] = int(os.environ.get("HOSPITAL_ID", "0"))

    # Cliente Supabase com a SECRET KEY: escreve sem RLS, por isso as rotas exigem login (api/auth.py)
    if db is None:
        supabase_url = os.environ.get("SUPABASE_URL")
        supabase_key = os.environ.get("SUPABASE_SECRET_KEY")
        if not supabase_url or not supabase_key:
            raise RuntimeError("Faltam SUPABASE_URL e SUPABASE_SECRET_KEY no .env")
        db = create_client(supabase_url, supabase_key)
    app.extensions["supabase"] = db

    # Modelo: do MLflow Model Registry se MLFLOW_TRACKING_URI estiver definido; senão da pasta dos
    # artefactos gerados pelo treino (MODELS_DIR permite mudá-la, ex.: Docker)
    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI")
    if tracking_uri:
        models_dir = download_model(
            tracking_uri,
            os.environ.get("MLFLOW_MODEL_NAME", "no-show-predictor"),
            os.environ.get("MLFLOW_MODEL_ALIAS", "production"),
        )
    else:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        models_dir = os.environ.get("MODELS_DIR", os.path.join(base_dir, "../mlops/results/models"))

    # Inicializar o Motor de ML (Singleton)
    MLEngine(models_dir=models_dir)

    # Registar as rotas da API
    app.register_blueprint(appointments_bp, url_prefix="/api/v1")
    app.register_blueprint(attendance_bp, url_prefix="/api/v1")

    # Rota de segurança
    @app.route("/health", methods=["GET"])
    def health_check():
        return {"status": "ok", "message": "API MLOps a funcionar perfeitamente!"}

    return app

if __name__ == "__main__":
    app = create_app()
    # Nunca ligar o debug em produção: o debugger do Werkzeug permite executar código remotamente
    app.run(host="0.0.0.0", port=5000, debug=os.getenv("FLASK_DEBUG") == "1")
