"""NFR-03 medida nos dados reais: o treino e a API calculam as mesmas features e dão a mesma pontuação.

Pega em N consultas dos dias de teste do dataset (por omissão 1 a 8 de junho de 2016) e calcula, para cada uma:
- caminho do treino: mlops/src/train.py::engineer_features, sobre o dataset todo;
- caminho da API: shared/noshow_shared/features.py::build_features, como o backend a chama
  (backend/src/api/v1_appointments.py): o histórico do paciente e as estatísticas dos bairros são recalculados
  só com as consultas anteriores à marcação, como a BD os daria (no_show preenchido, dia da consulta antes do dia
  da marcação), e o risco do bairro vem de MLEngine.get_neighbourhood_risk;
- a pontuação das duas com o mesmo model.pkl.

Corre-se a partir da raiz do projeto, com o ambiente do mlops e do backend instalado (ver tests/requirements.txt):

    python scripts/nfr03_features.py [--models-dir mlops/results/models] [--n 1000] [--seed 42]

Sai com 0 se não houver consultas com features diferentes e a diferença máxima de pontuação for menor que 1e-9;
com 1 se não for assim.
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for sub in ("mlops", "backend/src"):
    sys.path.insert(0, str(PROJECT_ROOT / sub))

import pandas as pd  # noqa: E402

import src.config as cfg  # noqa: E402
import src.pipeline as data_transform  # noqa: E402
import src.train as train_models  # noqa: E402
from core.ml_engine import MLEngine  # noqa: E402
from noshow_shared.features import build_features  # noqa: E402

TOLERANCIA_FEATURES = 1e-9
TOLERANCIA_PONTUACAO = 1e-9
PRIMEIRO_DIA = "2016-06-01"
ULTIMO_DIA = "2016-06-08"


def escolher_consultas(df, n, seed, primeiro_dia=PRIMEIRO_DIA, ultimo_dia=ULTIMO_DIA):
    """N consultas ao acaso (com seed) cujo dia de consulta está entre os dois dias, inclusive."""
    dia = df["AppointmentDay"].dt.strftime("%Y-%m-%d")
    candidatas = df[(dia >= primeiro_dia) & (dia <= ultimo_dia)]
    return candidatas.sample(n=min(n, len(candidatas)), random_state=seed).index


def features_da_api(df, ids, engine):
    """
    Features e pontuação de cada consulta pelo caminho do backend, com a BD tal como estava na marcação.
    O terceiro valor diz, por consulta, se a BD ainda não tinha nenhum resultado registado (arranque a frio).
    """
    bairro = df["Neighbourhood"].str.strip().str.upper()
    faltou = df["No-show"].astype(bool)
    linhas, pontuacoes, sem_resultados = [], [], []
    for i in ids:
        consulta = df.loc[i]
        marcacao = consulta["ScheduledDay"]
        # O que a BD tem no momento da marcação: consultas com resultado registado, de dias anteriores ao da marcação
        passadas = (df["AppointmentDay"] < marcacao.normalize()).to_numpy()
        sem_resultados.append(not passadas.any())

        do_paciente = passadas & (df["PatientId"] == consulta["PatientId"]).to_numpy()
        estatisticas = (
            pd.DataFrame({"neighbourhood": bairro[passadas], "no_show": faltou[passadas]})
            .groupby("neighbourhood")["no_show"]
            .agg(appointments="size", no_shows="sum")
            .reset_index()
            .to_dict("records")
        )

        features = build_features(
            patient={
                "gender": consulta["Gender"],
                "age": consulta["Age"],
                "scholarship": consulta["Scholarship"],
                "hipertension": consulta["Hipertension"],
                "diabetes": consulta["Diabetes"],
                "alcoholism": consulta["Alcoholism"],
                "handcap": consulta["Handcap"],
            },
            appointment_day=consulta["AppointmentDay"].date(),
            sms_received=bool(consulta["SMS_received"]),
            scheduled_at=marcacao.to_pydatetime(),
            past_no_shows=faltou[do_paciente].tolist(),
            neighbourhood_risk=engine.get_neighbourhood_risk(consulta["Neighbourhood"], estatisticas),
        )
        features.index = [i]
        linhas.append(features)
        pontuacoes.append(engine.predict(features))
    return pd.concat(linhas), pd.Series(pontuacoes, index=ids, name="api"), pd.Series(sem_resultados, index=ids)


def comparar_features(do_treino, da_api, colunas):
    """Para cada coluna, a série de diferenças absolutas (números) ou 1/0 (texto e categorias)."""
    diferencas = {}
    for coluna in colunas:
        a, b = do_treino[coluna], da_api[coluna]
        if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
            diferencas[coluna] = (a.astype("float64") - b.astype("float64")).abs()
        else:
            diferencas[coluna] = (a.astype(str) != b.astype(str)).astype(float)
    return pd.DataFrame(diferencas)


def medir(df_bruto, models_dir, n=1000, seed=42, primeiro_dia=PRIMEIRO_DIA, ultimo_dia=ULTIMO_DIA):
    """Devolve as diferenças por consulta e por feature, a diferença absoluta de pontuação e o arranque a frio."""
    engine = MLEngine(models_dir=str(models_dir))
    df = data_transform.transform_data(df_bruto)
    do_treino, _ = train_models.engineer_features(df)
    ids = escolher_consultas(df, n, seed, primeiro_dia, ultimo_dia)

    da_api, pontuacao_api, arranque_a_frio = features_da_api(df, ids, engine)

    colunas = engine.meta["feature_columns"]
    pontuacao_treino = pd.Series(
        engine.pipeline.predict_proba(do_treino.loc[ids, colunas])[:, 1], index=ids, name="treino"
    )
    diferencas = comparar_features(do_treino.loc[ids], da_api, colunas)
    return diferencas, (pontuacao_treino - pontuacao_api).abs(), arranque_a_frio


def resumo(diferencas, dif_pontuacao, arranque_a_frio):
    """Texto do resultado e se cumpre o critério (0 consultas com features diferentes, diferença < 1e-9)."""
    diferentes = diferencas > TOLERANCIA_FEATURES
    consultas_diferentes = diferentes.any(axis=1)
    max_pontuacao = float(dif_pontuacao.max())
    cumpre = not consultas_diferentes.any() and max_pontuacao < TOLERANCIA_PONTUACAO

    linhas = [
        f"Consultas: {len(diferencas)}",
        f"Features comparadas: {diferencas.shape[1]}",
        f"Consultas com alguma feature diferente: {int(consultas_diferentes.sum())}",
    ]
    por_feature = diferentes.sum()
    for feature, quantas in por_feature[por_feature > 0].items():
        linhas.append(f"  {feature}: {int(quantas)} consultas, diferença máxima {diferencas[feature].max():.3g}")
    if consultas_diferentes.any():
        linhas.append(
            f"  das quais com a BD ainda sem nenhum resultado registado (arranque a frio): "
            f"{int((consultas_diferentes & arranque_a_frio).sum())}"
        )
    linhas.append(f"Consultas marcadas com a BD sem nenhum resultado registado: {int(arranque_a_frio.sum())}")
    linhas.append(f"Diferença máxima absoluta de pontuação: {max_pontuacao:.3g}")
    linhas.append(
        f"Critério (0 consultas diferentes e diferença < {TOLERANCIA_PONTUACAO:g}): {'cumpre' if cumpre else 'NÃO cumpre'}"
    )
    if consultas_diferentes.any():
        linhas.append("Primeiras consultas que diferem (índice da linha do dataset):")
        linhas.append(", ".join(str(i) for i in diferencas.index[consultas_diferentes][:20]))
    return "\n".join(linhas), cumpre


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--models-dir", default=str(cfg.MODELS_PATH), help="Pasta com model.pkl (por omissão mlops/results/models)"
    )
    parser.add_argument("--n", type=int, default=1000, help="Número de consultas")
    parser.add_argument("--seed", type=int, default=42, help="Seed da escolha das consultas")
    args = parser.parse_args(argv)

    diferencas, dif_pontuacao, arranque_a_frio = medir(
        pd.read_csv(cfg.RAW_DATA_PATH), args.models_dir, args.n, args.seed
    )
    texto, cumpre = resumo(diferencas, dif_pontuacao, arranque_a_frio)
    print(texto)
    meta = MLEngine(models_dir=args.models_dir).meta
    print(f"Modelo: {meta['model_name']} (treinado em {meta.get('trained_at')}); seed {args.seed}")
    return 0 if cumpre else 1


if __name__ == "__main__":
    sys.exit(main())
