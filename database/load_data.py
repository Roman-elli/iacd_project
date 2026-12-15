"""Carrega o processed_appointments.csv para as tabelas patients e appointments.

Uso:
    python database/load_data.py            # falha se já houver consultas na BD
    python database/load_data.py --reset    # apaga pacientes, consultas e previsões antes de carregar

Precisa de DATABASE_URL no .env da raiz (connection string do Supabase, "Session pooler").
"""

import argparse
import os
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = PROJECT_ROOT / "mlops" / "data" / "processed_appointments.csv"

PATIENT_COLUMNS = [
    "patient_id",
    "gender",
    "age",
    "neighbourhood",
    "scholarship",
    "hipertension",
    "diabetes",
    "alcoholism",
    "handcap",
]
APPOINTMENT_COLUMNS = ["patient_id", "scheduled_at", "appointment_day", "sms_received", "no_show"]


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Remove linhas que violam as regras do esquema."""
    invalid_id = df["PatientId"] % 1 != 0
    invalid_age = df["Age"] < 0
    print(f"[*] Removidas {invalid_id.sum()} consultas com PatientId não inteiro")
    print(f"[*] Removidas {invalid_age.sum()} consultas com idade negativa")
    df = df[~invalid_id & ~invalid_age].copy()
    df["PatientId"] = df["PatientId"].astype("int64")
    return df


def build_patients(df: pd.DataFrame) -> pd.DataFrame:
    """Um paciente por PatientId. A idade muda entre consultas, por isso fica a mais recente."""
    latest = df.sort_values("AppointmentDay").groupby("PatientId").last().reset_index()
    patients = pd.DataFrame(
        {
            "patient_id": latest["PatientId"],
            "gender": latest["Gender"],
            "age": latest["Age"],
            "neighbourhood": latest["Neighbourhood"],
            "scholarship": latest["Scholarship"].astype(bool),
            "hipertension": latest["Hipertension"].astype(bool),
            "diabetes": latest["Diabetes"].astype(bool),
            "alcoholism": latest["Alcoholism"].astype(bool),
            "handcap": latest["Handcap"],
        }
    )
    return patients[PATIENT_COLUMNS]


def build_appointments(df: pd.DataFrame) -> pd.DataFrame:
    appointments = pd.DataFrame(
        {
            "patient_id": df["PatientId"],
            "scheduled_at": df["ScheduledDay"],
            "appointment_day": df["AppointmentDay"].str[:10],  # "2016-04-29 00:00:00+00:00" -> "2016-04-29"
            "sms_received": df["SMS_received"].astype(bool),
            "no_show": df["No-show"].astype(bool),
        }
    )
    return appointments[APPOINTMENT_COLUMNS]


def copy_rows(cur: psycopg.Cursor, table: str, df: pd.DataFrame):
    """COPY é muito mais rápido do que um INSERT por linha."""
    columns = ", ".join(df.columns)
    with cur.copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
        # astype(object) converte os tipos do numpy para tipos Python, que o psycopg sabe enviar
        for row in df.astype(object).itertuples(index=False, name=None):
            copy.write_row(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="apaga pacientes, consultas e previsões antes de carregar")
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise SystemExit(
            "[!] DATABASE_URL tem de ser a connection string do Postgres (postgresql://...), "
            "não o URL do projeto. No Supabase: Connect → Session pooler."
        )

    df = clean(pd.read_csv(CSV_PATH))
    patients = build_patients(df)
    appointments = build_appointments(df)

    # Tudo numa transação: ou carrega tudo, ou não fica nada a meio
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        if args.reset:
            cur.execute("TRUNCATE predictions, appointments, patients RESTART IDENTITY")
            print("[*] Tabelas patients, appointments e predictions esvaziadas")
        else:
            cur.execute("SELECT EXISTS (SELECT 1 FROM appointments)")
            if cur.fetchone()[0]:
                raise SystemExit("[!] Já existem consultas na BD. Usa --reset para apagar e carregar de novo.")

        copy_rows(cur, "patients", patients)
        print(f"[*] {len(patients)} pacientes carregados")
        copy_rows(cur, "appointments", appointments)
        print(f"[*] {len(appointments)} consultas carregadas")


if __name__ == "__main__":
    main()
