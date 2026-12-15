import re
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def required_columns(schema_sql: str) -> dict[str, set[str]]:
    """Colunas NOT NULL sem DEFAULT (nem SERIAL) de cada tabela do schema.sql."""
    result = {}
    for table, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", schema_sql, re.S):
        cols = set()
        for line in body.splitlines():
            line = line.split("--")[0].strip()
            m = re.match(r"^(\w+)\s+(\w+)", line)
            if not m or m.group(1).upper() in ("CHECK", "UNIQUE", "PRIMARY", "FOREIGN"):
                continue
            upper = line.upper()
            not_null = "NOT NULL" in upper or "PRIMARY KEY" in upper
            auto = "DEFAULT" in upper or "SERIAL" in m.group(2).upper()
            if not_null and not auto:
                cols.add(m.group(1))
        result[table] = cols
    return result


def function_params(schema_sql: str, name: str) -> list[str]:
    """Nomes dos parâmetros de uma função SQL do schema.sql, pela ordem."""
    args = re.search(rf"CREATE OR REPLACE FUNCTION {name}\((.*?)\)\s*RETURNS", schema_sql, re.S).group(1)
    return [arg.split()[0] for arg in args.split(",")]


def make_raw_appointments(n_rows: int = 400, n_patients: int = 120, seed: int = 0) -> pd.DataFrame:
    """Dados sintéticos no formato do CSV original do Kaggle."""
    rng = np.random.default_rng(seed)
    base = pd.Timestamp("2016-04-01", tz="UTC")
    scheduled = base + pd.to_timedelta(rng.integers(0, 40 * 24 * 3600, n_rows), unit="s")
    appointment = scheduled.normalize() + pd.to_timedelta(rng.integers(0, 30, n_rows), unit="D")
    return pd.DataFrame(
        {
            "PatientId": rng.integers(1, n_patients + 1, n_rows).astype(float) * 1e6,
            "AppointmentID": np.arange(n_rows) + 5_000_000,
            "Gender": rng.choice(["F", "M"], n_rows),
            "ScheduledDay": scheduled.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "AppointmentDay": appointment.strftime("%Y-%m-%dT00:00:00Z"),
            "Age": rng.integers(0, 100, n_rows),
            "Neighbourhood": rng.choice(["CENTRO", "JARDIM DA PENHA", "MARUÍPE", "ITARARÉ"], n_rows),
            "Scholarship": rng.integers(0, 2, n_rows),
            "Hipertension": rng.integers(0, 2, n_rows),
            "Diabetes": rng.integers(0, 2, n_rows),
            "Alcoholism": rng.integers(0, 2, n_rows),
            "Handcap": rng.integers(0, 2, n_rows),
            "SMS_received": rng.integers(0, 2, n_rows),
            "No-show": rng.choice(["No", "Yes"], n_rows, p=[0.8, 0.2]),
        }
    )


def raw_rows(*rows):
    """Linhas no formato do CSV original. Cada row: (patient, scheduled, appointment, no_show[, age])."""
    data = []
    for i, (patient, scheduled, appointment, no_show, *age) in enumerate(rows):
        data.append(
            {
                "PatientId": float(patient),
                "AppointmentID": i,
                "Gender": "F",
                "ScheduledDay": scheduled,
                "AppointmentDay": appointment,
                "Age": age[0] if age else 30,
                "Neighbourhood": "CENTRO",
                "Scholarship": 0,
                "Hipertension": 0,
                "Diabetes": 0,
                "Alcoholism": 0,
                "Handcap": 0,
                "SMS_received": 1,
                "No-show": no_show,
            }
        )
    return pd.DataFrame(data)
