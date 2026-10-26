import joblib
import json
import pandas as pd
from pathlib import Path

class MLEngine:
    """
    Padrão Singleton: Garante que o modelo e o pré-processador 
    são carregados para a memória apenas uma vez durante a vida útil da API.
    """
    _instance = None

    def __new__(cls, models_dir: str):
        if cls._instance is None:
            cls._instance = super(MLEngine, cls).__new__(cls)
            cls._instance._initialize(models_dir)
        return cls._instance

    def _initialize(self, models_dir: str):
        print(f"[*] A inicializar MLEngine a partir de: {models_dir}")
        path = Path(models_dir)
        
        try:
            # Carregar o Modelo e o Preprocessor do disco
            self.model = joblib.load(path / "LightGBM_best.pkl")
            self.preprocessor = joblib.load(path / "preprocessor.pkl")
            
            # Carregar o dicionário de risco dos bairros
            with open(path / "neighbourhood_risk.json", "r", encoding="utf-8") as f:
                self.neighbourhood_risk = json.load(f)
                
            print("[+] Modelos e Artefactos de ML carregados com sucesso!")
        except Exception as e:
            print(f"[-] Erro ao carregar modelos de ML: {e}")
            raise e

    def get_neighbourhood_risk(self, neighbourhood: str) -> float:
        """Devolve o risco do bairro (ou o risco default se for um bairro novo)"""
        # Converte para maiúsculas por segurança para dar match no dicionário
        bairro_upper = str(neighbourhood).upper()
        return self.neighbourhood_risk.get(bairro_upper, self.neighbourhood_risk.get('DEFAULT_RISK', 0.20))

    def predict(self, features_df: pd.DataFrame) -> float:
        """
        Aplica o pipeline de pré-processamento aos dados do paciente 
        e devolve a probabilidade de falta (classe 1).
        """
        # 1. Aplicar transformações (StandardScaler, etc.) guardadas no preprocessor
        X_processed = self.preprocessor.transform(features_df)
        
        # 2. Prever probabilidades. O index [0][1] pega a probabilidade de No-Show (Classe 1)
        probability = self.model.predict_proba(X_processed)[0][1]
        
        return float(probability)