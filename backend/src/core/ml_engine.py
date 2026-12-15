import json
from pathlib import Path

import joblib
import pandas as pd
import sklearn

from noshow_shared.features import smoothed_risk


class MLEngine:
    """
    Padrão Singleton: Garante que o modelo (Pipeline preprocessor + modelo) é carregado
    para a memória apenas uma vez durante a vida útil da API.
    Os artefactos são gerados por mlops/src/train.py::save_artifacts.
    """

    _instance = None

    def __new__(cls, models_dir: str):
        if cls._instance is None:
            instance = super().__new__(cls)
            instance._initialize(models_dir)
            # Só fica guardada depois de carregar tudo: se falhar, a próxima chamada tenta outra vez
            cls._instance = instance
        return cls._instance

    def _initialize(self, models_dir: str):
        print(f"[*] A inicializar MLEngine a partir de: {models_dir}")
        path = Path(models_dir)

        try:
            # Pipeline com o preprocessor e o modelo juntos
            self.pipeline = joblib.load(path / "model.pkl")

            # Colunas esperadas, nome/versão do modelo, threshold e versão do sklearn do treino
            with open(path / "model_meta.json", encoding="utf-8") as f:
                self.meta = json.load(f)

            # Carregar o dicionário de risco dos bairros
            with open(path / "neighbourhood_risk.json", encoding="utf-8") as f:
                self.neighbourhood_risk = json.load(f)

            print("[+] Modelos e Artefactos de ML carregados com sucesso!")
        except Exception as e:
            print(f"[-] Erro ao carregar modelos de ML: {e}")
            raise e

        if self.meta["sklearn_version"] != sklearn.__version__:
            print(
                f"[!] O modelo foi treinado com scikit-learn {self.meta['sklearn_version']} mas a API "
                f"usa {sklearn.__version__}. Instala a mesma versão para evitar previsões erradas."
            )

    @property
    def model_name(self) -> str:
        return self.meta["model_name"]

    @property
    def threshold(self) -> float:
        return self.meta["threshold"]

    @property
    def trained_at(self) -> str | None:
        return self.meta.get("trained_at")

    def get_neighbourhood_risk(self, neighbourhood: str, stats: list[dict] | None = None) -> float:
        """
        Devolve o risco do bairro.
        Com as estatísticas da BD (vista neighbourhood_stats) é calculado em tempo real, com a mesma
        suavização do treino (noshow_shared.features.smoothed_risk): um bairro novo ou com poucas
        consultas fica perto da taxa global.
        Sem estatísticas (BD ainda sem nenhum resultado) devolve DEFAULT_RISK, a taxa global do dataset, para
        qualquer bairro: é o que o treino dá antes do primeiro resultado (NFR-03, issue #36).
        """
        if not stats:
            return self.neighbourhood_risk["DEFAULT_RISK"]

        # Na vista neighbourhood_stats os bairros estão em maiúsculas e sem espaços nas pontas
        bairro = str(neighbourhood).strip().upper()

        global_rate = sum(r["no_shows"] for r in stats) / sum(r["appointments"] for r in stats)
        row = next((r for r in stats if r["neighbourhood"] == bairro), {"appointments": 0, "no_shows": 0})
        m = self.meta["neighbourhood_smoothing"]
        return smoothed_risk(row["no_shows"], row["appointments"], global_rate, m)

    def predict(self, features_df: pd.DataFrame) -> float:
        """
        Aplica o pipeline (pré-processamento + modelo) aos dados da consulta
        e devolve a probabilidade de falta (classe 1).
        """
        expected = self.meta["feature_columns"]
        missing = set(expected) - set(features_df.columns)
        if missing:
            raise ValueError(f"Faltam features para o modelo: {sorted(missing)}")

        # O index [0][1] pega a probabilidade de No-Show (Classe 1)
        probability = self.pipeline.predict_proba(features_df[expected])[0][1]

        return float(probability)
