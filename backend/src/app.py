import os
from flask import Flask
from dotenv import load_dotenv

# 1. CARREGAR VARIÁVEIS ANTES DOS IMPORTS LOCAIS
load_dotenv()

# Só agora importamos os módulos, pois o .env já está na memória
from core.ml_engine import MLEngine
from api.v1_appointments import appointments_bp

def create_app():
    app = Flask(__name__)
    
    # Definir o caminho absoluto para a pasta dos modelos
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    models_dir = os.path.join(base_dir, "../mlops/results/models")
    
    # Inicializar o Motor de ML (Singleton)
    MLEngine(models_dir=models_dir)
    
    # Registar as rotas da API
    app.register_blueprint(appointments_bp, url_prefix="/api/v1")
    
    # Rota de segurança
    @app.route("/health", methods=["GET"])
    def health_check():
        return {"status": "ok", "message": "API MLOps a funcionar perfeitamente!"}

    return app

if __name__ == "__main__":
    app = create_app()
    app.run(host="0.0.0.0", port=5000, debug=True)