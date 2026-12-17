"""
Treino completo: dados → features → Optuna → avaliação temporal → modelo final → artefactos para a API.

É a mesma sequência do notebook (que chama run_experiment), para poder correr também sem Jupyter, por exemplo
no contentor do mlops:

    python -m src.run_training                                  # tudo, com os valores de config.py
    python -m src.run_training --models LogisticRegression --n-trials 5     # teste rápido
    python -m src.run_training --export-model LightGBM --promote            # promove sempre
    python -m src.run_training --export-model auto --promote-if-better      # só promove se for melhor (R-09)

Corre a partir da pasta mlops/. O servidor do MLflow vem de MLFLOW_TRACKING_URI; sem ele guarda em mlops/results.
"""

import argparse
import tempfile
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.metrics import confusion_matrix
from tqdm.auto import tqdm

import src.config as cfg
import src.pipeline as data_transform
import src.train as train_models
from src.promotion import PromotionDecision, decide_promotion, install_artifacts
from src.tracking import API_ARTIFACTS, MlflowTracker, NullTracker


@dataclass
class ExperimentResult:
    results: pd.DataFrame
    export_model: str
    meta: dict
    best_models: dict = field(repr=False)
    thresholds: dict = field(repr=False)
    trained_on_train: dict = field(repr=False)
    X_test: pd.DataFrame = field(repr=False)
    y_test: pd.Series = field(repr=False)
    registry: dict | None = None
    promotion: PromotionDecision | None = None  # só com promote_if_better


def load_training_data(use_processed=False):
    """Dados brutos transformados em memória, ou o CSV já processado (mlops/data/)."""
    if use_processed:
        df = pd.read_csv(cfg.PROCESSED_FILE_PATH)
        df["ScheduledDay"] = pd.to_datetime(df["ScheduledDay"])
        df["AppointmentDay"] = pd.to_datetime(df["AppointmentDay"])
        return df
    return data_transform.transform_data(pd.read_csv(cfg.RAW_DATA_PATH))


def select_export_model(results, requested=cfg.EXPORT_MODEL):
    """'auto': o modelo com maior ROC-AUC médio walk-forward (o conjunto de teste nunca decide)."""
    if requested != "auto":
        if requested not in set(results["Model"]):
            raise ValueError(f"O modelo '{requested}' não foi treinado. Disponíveis: {list(results['Model'])}")
        return requested
    return results.loc[results["cv_roc_auc_mean"].idxmax(), "Model"]


def evaluate_model(name, model, X_train, y_train, dates_train, X_test, y_test):
    """
    Walk-forward e threshold só no treino, métricas nos dias de teste. Usada nos candidatos e no modelo em produção.
    Devolve a linha de resultados, o Pipeline treinado só no treino e as probabilidades de teste.
    """
    cv_aucs, oof = train_models.evaluate_walk_forward(X_train, y_train, dates_train, model, cfg.N_TIME_FOLDS)
    validated = oof.notna()
    threshold = train_models.choose_threshold(y_train[validated], oof[validated])

    pipeline = train_models.build_pipeline(X_train, clone(model)).fit(X_train, y_train)
    test_proba = pipeline.predict_proba(X_test)[:, 1]
    row = {
        "Model": name,
        "threshold": threshold,
        "cv_roc_auc_mean": np.mean(cv_aucs),
        "cv_roc_auc_std": np.std(cv_aucs),
    }
    row.update({f"test_{k}": v for k, v in train_models.compute_metrics(y_test, test_proba, threshold).items()})
    return row, pipeline, test_proba


def run_experiment(
    df,
    model_names=cfg.modelos,
    n_trials=cfg.OPTUNA_TRAIN_STEPS,
    export_model=cfg.EXPORT_MODEL,
    output_dir=cfg.MODELS_PATH,
    tracker=None,
    promote=False,
    promote_if_better=False,
    min_gain=cfg.PROMOTION_MIN_GAIN,
):
    """
    Treina e avalia cada modelo (teste = últimos dias, walk-forward e threshold só no treino), escolhe o que
    é exportado, treina-o com todos os dados e grava os artefactos da API em output_dir (e no MLflow).

    Com promote_if_better, só passa a produção se for melhor do que o modelo que lá está; se não for, output_dir
    fica como estava e o modelo novo fica no MLflow como candidate.
    """
    tracker = tracker or NullTracker()
    if promote_if_better and (promote or isinstance(tracker, NullTracker)):
        raise ValueError("promote_if_better precisa do MLflow e não se junta com promote")
    if export_model != "auto" and export_model not in model_names:
        # Falha antes de gastar minutos a treinar
        raise ValueError(
            f"O modelo a exportar ('{export_model}') não está entre os que vão ser treinados: {list(model_names)}"
        )
    # Antes de treinar: se o MLflow não responder, falha já
    production = tracker.load_production() if promote_if_better else None
    cfg.MATRICES_PATH.mkdir(parents=True, exist_ok=True)

    X, y = train_models.engineer_features(df)
    dates = df.loc[X.index, "AppointmentDay"]
    is_test = train_models.temporal_split(dates, cfg.TEST_SIZE)
    X_train, X_test, y_train, y_test = X[~is_test], X[is_test], y[~is_test], y[is_test]
    dates_train = dates[~is_test]

    run_params = {
        "models": ",".join(model_names),
        "n_trials": n_trials,
        "test_size": cfg.TEST_SIZE,
        "n_time_folds": cfg.N_TIME_FOLDS,
        "neighbourhood_smoothing": cfg.NEIGHBOURHOOD_SMOOTHING,
        "call_minutes": cfg.CALL_MINUTES,
        "appointment_minutes": cfg.APPOINTMENT_MINUTES,
        "intervention_success_rate": cfg.INTERVENTION_SUCCESS_RATE,
        "n_rows": len(X),
        "n_features": X.shape[1],
        "no_show_rate": round(float(y.mean()), 4),
        "train_days": f"{dates_train.min():%Y-%m-%d}/{dates_train.max():%Y-%m-%d}",
        "test_days": f"{dates[is_test].min():%Y-%m-%d}/{dates[is_test].max():%Y-%m-%d}",
    }
    print(f"Treino: {len(X_train)} consultas | Teste: {len(X_test)} consultas | {X.shape[1]} features")

    with tracker.run("training", run_params):
        best_models = {
            name: train_models.tune_model(X_train, y_train, dates_train, name, n_trials=n_trials)
            for name in tqdm(model_names, desc="Otimização Optuna")
        }

        rows, trained_on_train, thresholds = [], {}, {}
        for name, model in tqdm(best_models.items(), desc="Avaliação temporal"):
            row, trained_on_train[name], test_proba = evaluate_model(
                name, model, X_train, y_train, dates_train, X_test, y_test
            )
            thresholds[name] = row["threshold"]
            y_pred = (test_proba >= thresholds[name]).astype(int)
            train_models.save_confusion_matrix(confusion_matrix(y_test, y_pred), name, cfg.MATRICES_PATH)

            rows.append(row)
            tracker.log_candidate(
                name,
                model.get_params(),
                {k: v for k, v in row.items() if k != "Model"},
                files=[cfg.MATRICES_PATH / f"{name}_confusion_matrix.png"],
            )

        results = pd.DataFrame(rows)
        cfg.RESULTS_PATH.mkdir(parents=True, exist_ok=True)
        results.to_csv(cfg.RESULTS_PATH / "models_evaluation_results.csv", index=False)

        chosen = select_export_model(results, export_model)
        best = results.set_index("Model").loc[chosen]
        final_pipeline = train_models.build_pipeline(X, clone(best_models[chosen])).fit(X, y)

        decision = None
        if promote_if_better:
            compared = None
            if production is not None:
                # O modelo em produção foi treinado com todos os dados, incluindo os dias de teste. Para a comparação
                # ser justa, treina-se outra vez (mesmo algoritmo e hiperparâmetros) só com os dias de treino
                version, model = production
                row, _, _ = evaluate_model("production", model, X_train, y_train, dates_train, X_test, y_test)
                compared = (version, {k: v for k, v in row.items() if k != "Model"})
            decision = decide_promotion(best, compared and compared[1], min_gain)
            tracker.log_decision(decision, compared)

        with tempfile.TemporaryDirectory() as staging:
            # Com promote_if_better, output_dir (o volume que o Spark lê) só muda depois de o modelo ser promovido
            export_dir = staging if promote_if_better else output_dir
            meta = train_models.save_artifacts(
                pipeline=final_pipeline,
                neighbourhood_risk=train_models.build_neighbourhood_risk(df),
                model_name=chosen,
                metrics=best.drop("threshold").to_dict(),
                threshold=thresholds[chosen],
                output_dir=export_dir,
            )
            registry = tracker.log_export(meta, export_dir, decision.promoted if decision else promote)
            if decision and decision.promoted:
                install_artifacts(staging, output_dir, API_ARTIFACTS)

    return ExperimentResult(
        results, chosen, meta, best_models, thresholds, trained_on_train, X_test, y_test, registry, decision
    )


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Treina, avalia e exporta o modelo de previsão de faltas.")
    parser.add_argument("--models", nargs="+", default=cfg.modelos, choices=cfg.modelos, help="Modelos a treinar")
    parser.add_argument("--n-trials", type=int, default=cfg.OPTUNA_TRAIN_STEPS, help="Trials do Optuna por modelo")
    parser.add_argument(
        "--export-model",
        default=None,
        help=f"Modelo a exportar para a API, ou 'auto' (maior ROC-AUC walk-forward). "
        f"Por omissão {cfg.EXPORT_MODEL}, ou 'auto' se esse não for treinado",
    )
    parser.add_argument("--use-processed", action="store_true", help="Ler mlops/data/processed_appointments.csv")
    promotion = parser.add_mutually_exclusive_group()
    promotion.add_argument(
        "--promote",
        action="store_true",
        help="Dar o alias 'production' à nova versão no registry (por omissão fica 'candidate')",
    )
    promotion.add_argument(
        "--promote-if-better",
        action="store_true",
        help="Promover só se for melhor, nos dias de teste, do que o modelo em 'production'. "
        "Se não for, os artefactos da API ficam como estavam",
    )
    parser.add_argument(
        "--min-gain",
        type=float,
        default=cfg.PROMOTION_MIN_GAIN,
        help=f"Subida mínima do ROC-AUC para --promote-if-better (por omissão {cfg.PROMOTION_MIN_GAIN})",
    )
    parser.add_argument("--no-mlflow", action="store_true", help="Não registar nada no MLflow")
    args = parser.parse_args(argv)
    if args.promote_if_better and args.no_mlflow:
        parser.error("--promote-if-better precisa do MLflow (é lá que está o modelo em produção)")
    return args


def main(argv=None):
    args = parse_args(argv)
    export_model = args.export_model or (cfg.EXPORT_MODEL if cfg.EXPORT_MODEL in args.models else "auto")
    tracker = NullTracker() if args.no_mlflow else MlflowTracker()
    if not args.no_mlflow:
        print(f"[*] MLflow: {tracker.tracking_uri}")

    result = run_experiment(
        load_training_data(args.use_processed),
        args.models,
        args.n_trials,
        export_model,
        tracker=tracker,
        promote=args.promote,
        promote_if_better=args.promote_if_better,
        min_gain=args.min_gain,
    )

    print(result.results.round(3).to_string(index=False))
    print(f"\n[+] Modelo escolhido: {result.meta['model_name']} (threshold {result.meta['threshold']})")
    if result.promotion:
        print(f"[*] {'Promovido' if result.promotion.promoted else 'Não promovido'}: {result.promotion.reason}")
    if result.registry:
        print(
            f"[+] Registry: {cfg.MLFLOW_MODEL_NAME} v{result.registry['version']} "
            f"→ alias '{result.registry['alias']}'"
        )


if __name__ == "__main__":
    main()
