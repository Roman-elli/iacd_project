"""Papéis de profiles.role (ver database/schema.sql). O backend aplica a mesma regra em api/auth.py."""

# Quem marca consultas e regista presenças. O doctor só vê a lista de previsões.
FRONT_DESK = ("receptionist", "admin")
