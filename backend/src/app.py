import os

from dotenv import load_dotenv
from flask import Flask
from supabase import Client, create_client

load_dotenv()

from api.v1_appointments import appointments_bp
from api.v1_attendance import attendance_bp
from api.v1_audit import audit_bp
from api.v1_patients import patients_bp
from api.v1_predictions import predictions_bp
from core.events import create_publisher
from core.ml_engine import MLEngine
from core.model_registry import download_model
from core.observability import DatabaseCheck, init_request_logging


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
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    models_dir = os.environ.get("MODELS_DIR", os.path.join(base_dir, "../mlops/results/models"))
    model_source = {"source": "volume"}
    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI")
    if tracking_uri:
        registry = {
            "name": os.environ.get("MLFLOW_MODEL_NAME", "no-show-predictor"),
            "alias": os.environ.get("MLFLOW_MODEL_ALIAS", "production"),
        }
        try:
            models_dir, registry["version"] = download_model(tracking_uri, registry["name"], registry["alias"])
            model_source = {"source": "mlflow", "registry": registry}
        except Exception as e:
            # MLflow em baixo ou sem o alias: arranca com o modelo do volume (o Job de treino escreve lá o mesmo
            # modelo que promove), para o backend não ficar dependente do MLflow (NFR-06)
            print(f"[!] MLflow indisponível ({type(e).__name__}: {e}); a usar o modelo de {models_dir}")
            model_source = {"source": "volume", "mlflow_error": type(e).__name__}

    # Inicializar o Motor de ML (Singleton)
    ml = MLEngine(models_dir=models_dir)

    # Uma linha de log por pedido (core/observability.py)
    init_request_logging(app)

    # Registar as rotas da API
    app.register_blueprint(appointments_bp, url_prefix="/api/v1")
    app.register_blueprint(attendance_bp, url_prefix="/api/v1")
    app.register_blueprint(predictions_bp, url_prefix="/api/v1")
    app.register_blueprint(audit_bp, url_prefix="/api/v1")
    app.register_blueprint(patients_bp, url_prefix="/api/v1")

    model_info = {"name": ml.model_name, "trained_at": ml.trained_at, "threshold": ml.threshold, **model_source}
    database = DatabaseCheck(db)

    @app.route("/health/live", methods=["GET"])
    def health_live():
        """Liveness: o processo responde e tem o modelo (sem a BD, para o pod não reiniciar se o Supabase cair)."""
        return {"status": "ok", "model": ml.model_name}

    @app.route("/health", methods=["GET"])
    def health_check():
        """Readiness: modelo carregado e BD a responder. 503 se a BD falhar (o pod deixa de receber pedidos)."""
        db_status = database.status()
        body = {
            "status": "ok" if db_status["ok"] else "unavailable",
            "model": model_info,
            "database": db_status,
            "kafka": {"enabled": app.extensions["events"].enabled},
            "hospital_id": app.config["HOSPITAL_ID"],
        }
        return body, 200 if db_status["ok"] else 503

    return app


if __name__ == "__main__":
    app = create_app()
    # Nunca ligar o debug em produção: o debugger do Werkzeug permite executar código remotamente
    app.run(host="0.0.0.0", port=5000, debug=os.getenv("FLASK_DEBUG") == "1")
