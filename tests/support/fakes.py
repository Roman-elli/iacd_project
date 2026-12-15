"""Duplos de teste: um Supabase em memória com a parte da API do postgrest que o projeto usa."""

import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace


class AuthApiError(Exception):
    pass


class PostgrestAPIError(Exception):
    def __init__(self, message: str = "", code: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class FakeResponse:
    data: list
    count: int | None = None


@dataclass
class FakeQuery:
    db: "FakeSupabase"
    table: str
    filters: list = field(default_factory=list)
    payload: dict | list | None = None
    update_payload: dict | None = None
    columns: str = "*"
    count_mode: str | None = None
    order_by: tuple | None = None
    max_rows: int | None = None
    _negate: bool = False

    # --- construção da query (muta e devolve self, como o postgrest-py) ---
    def select(self, columns="*", count=None, head=None):
        self.columns = columns
        self.count_mode = count
        return self

    def insert(self, payload):
        self.payload = payload
        return self

    def update(self, payload):
        self.update_payload = payload
        return self

    def in_(self, col, values):
        values = list(values)
        return self._add(lambda row: row.get(col) in values)

    @property
    def not_(self):
        self._negate = True
        return self

    def _add(self, predicate):
        negate, self._negate = self._negate, False
        self.filters.append((lambda row: not predicate(row)) if negate else predicate)
        return self

    def eq(self, col, value):
        return self._add(lambda row: row.get(col) == value)

    def gte(self, col, value):
        return self._add(lambda row: row.get(col) is not None and row[col] >= value)

    def lte(self, col, value):
        return self._add(lambda row: row.get(col) is not None and row[col] <= value)

    def contains(self, col, values):
        """Coluna array que contém todos os valores (operador @> do Postgres)."""
        return self._add(lambda row: set(values) <= set(row.get(col) or []))

    def is_(self, col, value):
        assert value == "null", "o fake só suporta is_(col, 'null')"
        return self._add(lambda row: row.get(col) is None)

    def order(self, col, desc=False):
        self.order_by = (col, desc)
        return self

    def limit(self, n):
        self.max_rows = n
        return self

    # --- execução ---
    def execute(self) -> FakeResponse:
        if self.db.unreachable is not None:
            raise self.db.unreachable
        if self.payload is not None:
            return self._execute_insert()
        rows = [r for r in self.db.tables.setdefault(self.table, []) if all(f(r) for f in self.filters)]
        if self.update_payload is not None:
            for row in rows:
                row.update(self.update_payload)
            self.db.updates.append((self.table, dict(self.update_payload), len(rows)))
            return FakeResponse(copy.deepcopy(rows))
        if self.order_by:
            col, desc = self.order_by
            rows.sort(key=lambda r: (r.get(col) is None, r.get(col)), reverse=desc)
        if self.max_rows is not None:
            rows = rows[: self.max_rows]
        count = len(rows) if self.count_mode == "exact" else None
        if self.columns != "*":
            # Como o PostgREST: só devolve as colunas pedidas
            wanted = [c.strip() for c in self.columns.split(",")]
            rows = [{c: r.get(c) for c in wanted} for r in rows]
        return FakeResponse(copy.deepcopy(rows), count)

    def _execute_insert(self) -> FakeResponse:
        rows = self.payload if isinstance(self.payload, list) else [self.payload]
        self.db.inserts.append((self.table, copy.deepcopy(self.payload)))
        if self.table in self.db.fail_on:
            raise self.db.fail_on[self.table]
        stored = []
        for row in rows:
            row = dict(row)
            if self.table == "audit_log":  # DEFAULT now() do schema.sql
                row.setdefault("created_at", datetime.now(UTC).isoformat())
            id_col = self.db.ID_COLUMNS.get(self.table)
            if id_col and id_col not in row:
                self.db.next_id += 1
                row[id_col] = self.db.next_id
            self.db.tables.setdefault(self.table, []).append(row)
            stored.append(copy.deepcopy(row))
        return FakeResponse(stored)


class FakeAuth:
    """auth.get_user(jwt): devolve o utilizador do token ou AuthApiError, como o Supabase Auth."""

    def __init__(self):
        self.users: dict[str, str] = {}  # token -> user id
        self.session_token: str | None = None  # sessão do frontend depois do login

    def get_session(self):
        return SimpleNamespace(access_token=self.session_token) if self.session_token else None

    def get_user(self, jwt=None):
        if jwt not in self.users:
            raise AuthApiError("invalid JWT")
        return SimpleNamespace(user=SimpleNamespace(id=self.users[jwt]))


@dataclass
class FakeRpc:
    db: "FakeSupabase"
    fn: str
    params: dict

    def execute(self) -> FakeResponse:
        self.db.rpc_calls.append((self.fn, copy.deepcopy(self.params)))
        if self.db.fail_on_rpc is not None:
            raise self.db.fail_on_rpc
        snapshot = copy.deepcopy(self.db.tables)
        try:
            return FakeResponse(getattr(self.db, f"_rpc_{self.fn}")(**self.params))
        except Exception:
            self.db.tables = snapshot  # como numa transação: se falhar, não fica nada a meio
            raise


class FakeSupabase:
    ID_COLUMNS = {"appointments": "appointment_id", "predictions": "prediction_id", "audit_log": "audit_id"}

    def __init__(self, tables: dict | None = None):
        self.tables: dict[str, list[dict]] = copy.deepcopy(tables) if tables else {}
        self.inserts: list[tuple[str, dict]] = []
        self.updates: list[tuple[str, dict, int]] = []
        self.rpc_calls: list[tuple[str, dict]] = []
        self.fail_on: dict[str, Exception] = {}  # insert numa tabela que falha
        self.fail_on_rpc: Exception | None = None  # se definido, todas as funções (rpc) falham
        self.unreachable: Exception | None = None  # se definido, todas as queries falham (BD em baixo)
        self.next_id = 1000
        self.auth = FakeAuth()

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(self, name)

    def rpc(self, fn: str, params: dict) -> FakeRpc:
        return FakeRpc(self, fn, params)

    def add_staff(self, token: str, user_id: str, role: str | None = "receptionist", name: str = "Ana") -> None:
        """Uma conta do Supabase Auth com este token; com role=None fica sem linha em profiles (não é funcionário)."""
        self.auth.users[token] = user_id
        if role is not None:
            self.tables.setdefault("profiles", []).append({"id": user_id, "name": name, "role": role})

    def inserted(self, table: str) -> list:
        return [payload for t, payload in self.inserts if t == table]

    def _rpc_create_appointment_with_prediction(
        self,
        p_patient_id,
        p_patient,
        p_scheduled_at,
        p_appointment_day,
        p_sms_received,
        p_created_by,
        p_model_name,
        p_probability,
        p_predicted_no_show,
        p_request_id=None,
    ):
        """Mesmo comportamento da função em database/schema.sql (testada a sério em test_database_schema.py)."""
        if p_patient is not None:
            if any(r["patient_id"] == p_patient_id for r in self.tables.get("patients", [])):
                raise PostgrestAPIError("duplicate key value violates unique constraint", code="23505")
            self.table("patients").insert({**p_patient, "patient_id": p_patient_id}).execute()
        appointment = (
            self.table("appointments")
            .insert(
                {
                    "patient_id": p_patient_id,
                    "scheduled_at": p_scheduled_at,
                    "appointment_day": p_appointment_day,
                    "sms_received": p_sms_received,
                    "created_by": p_created_by,
                }
            )
            .execute()
            .data[0]
        )
        self.table("predictions").insert(
            {
                "appointment_id": appointment["appointment_id"],
                "model_name": p_model_name,
                "probability": p_probability,
                "predicted_no_show": p_predicted_no_show,
                "initial_probability": p_probability,
                "initial_model_name": p_model_name,
                "scored_by": "app",
            }
        ).execute()
        self._audit(
            p_created_by,
            "create_appointment",
            [appointment["appointment_id"]],
            [p_patient_id],
            {"new_patient": p_patient is not None},
            p_request_id,
        )
        return appointment["appointment_id"]

    def _rpc_record_attendance(self, p_outcomes, p_today, p_user_id, p_request_id=None):
        """Mesmo comportamento da função em database/schema.sql: só consultas com dia <= p_today."""
        saved = []
        by_id = {r["appointment_id"]: r for r in self.tables.get("appointments", [])}
        for outcome in p_outcomes:
            row = by_id.get(outcome["appointment_id"])
            if row is not None and row.get("appointment_day") is not None and row["appointment_day"] <= p_today:
                row["no_show"] = outcome["no_show"]
                saved.append(row)
        self.updates.append(("appointments", {"no_show": "record_attendance"}, len(saved)))
        if saved:
            self._audit(
                p_user_id,
                "register_attendance",
                sorted(r["appointment_id"] for r in saved),
                sorted({r["patient_id"] for r in saved}),
                {"no_shows": sum(r["no_show"] for r in saved), "requested": len(p_outcomes)},
                p_request_id,
            )
        return [
            {"appointment_id": r["appointment_id"], "no_show": r["no_show"]}
            for r in sorted(saved, key=lambda r: r["appointment_id"])
        ]

    def _audit(self, user_id, action, appointment_ids, patient_ids, details, request_id):
        self.table("audit_log").insert(
            {
                "user_id": user_id,
                "action": action,
                "appointment_ids": appointment_ids,
                "patient_ids": patient_ids,
                "details": details,
                "request_id": request_id,
            }
        ).execute()

    def audit(self, action: str | None = None) -> list[dict]:
        """Linhas do audit_log (só as de uma ação, se dada)."""
        return [r for r in self.tables.get("audit_log", []) if action is None or r["action"] == action]


class FakeMLEngine:
    """Substitui o MLEngine: guarda as features que recebe e devolve uma probabilidade fixa."""

    model_name = "FakeModel_20260101"
    threshold = 0.5
    trained_at = "2026-01-01T00:00:00+00:00"

    def __init__(self, probability: float = 0.42, risk: dict | None = None, error: Exception | None = None):
        self.probability = probability
        self.risk = risk or {}
        self.error = error
        self.received = []
        self.stats_received = []

    def get_neighbourhood_risk(self, neighbourhood, stats=None):
        self.stats_received.append(stats)
        return self.risk.get(str(neighbourhood).upper(), 0.2)

    def predict(self, features_df):
        self.received.append(features_df.copy())
        if self.error:
            raise self.error
        return self.probability


class FakePublisher:
    """Substitui o publicador do Kafka (backend/src/core/events.py): guarda (tópico, chave, evento)."""

    enabled = True

    def __init__(self):
        self.published = []

    def publish(self, topic, key, event):
        self.published.append((topic, key, event))
