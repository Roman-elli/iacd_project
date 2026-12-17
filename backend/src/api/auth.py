from functools import wraps

from flask import current_app, g, jsonify, request
from supabase import AuthApiError

from core.observability import log_fields

# Quem marca consultas, verifica pacientes e regista presenças. O doctor só lê as previsões, pelo backend.
FRONT_DESK = ("receptionist", "admin")


def require_auth(view):
    """
    Exige o cabeçalho 'Authorization: Bearer <access_token>' de uma sessão Supabase válida e uma linha em profiles.
    O backend escreve com a SECRET KEY (ignora o RLS), por isso nenhuma rota de escrita pode ficar aberta e
    é aqui que se exige ser funcionário: o frontend só lê o próprio perfil diretamente no Supabase.
    O id do utilizador fica em g.user_id (é o created_by das consultas) e o papel em g.user_role.
    """

    @wraps(view)
    def wrapper(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return jsonify({"error": "Autenticação necessária"}), 401

        db = current_app.extensions["supabase"]
        try:
            res = db.auth.get_user(header.removeprefix("Bearer ").strip())
        except AuthApiError:
            return jsonify({"error": "Sessão inválida ou expirada"}), 401
        if res is None or res.user is None:
            return jsonify({"error": "Sessão inválida ou expirada"}), 401

        g.user_id = res.user.id
        try:
            profile = db.table("profiles").select("role").eq("id", res.user.id).limit(1).execute().data
        except Exception:
            current_app.logger.exception("Erro ao ler o perfil do utilizador")
            return jsonify({"error": "Erro interno ao verificar o utilizador"}), 500
        if not profile:
            return jsonify({"error": "Esta conta não tem perfil de funcionário"}), 403

        g.user_role = profile[0]["role"]
        log_fields(role=g.user_role)
        return view(*args, **kwargs)

    return wrapper


def require_role(*roles):
    """Usar por baixo de @require_auth. Devolve 403 se o papel do utilizador não estiver em roles."""

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if g.user_role not in roles:
                return jsonify({"error": "O seu papel não permite esta ação"}), 403
            return view(*args, **kwargs)

        return wrapper

    return decorator
