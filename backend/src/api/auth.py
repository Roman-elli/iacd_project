from functools import wraps

from flask import current_app, g, jsonify, request
from supabase import AuthApiError


def require_auth(view):
    """
    Exige o cabeçalho 'Authorization: Bearer <access_token>' de uma sessão Supabase válida.
    O backend escreve com a SECRET KEY (ignora o RLS), por isso nenhuma rota de escrita pode ficar aberta.
    O id do utilizador fica em g.user_id (é o created_by das consultas).
    """
    @wraps(view)
    def wrapper(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return jsonify({"error": "Autenticação necessária"}), 401

        try:
            res = current_app.extensions["supabase"].auth.get_user(header.removeprefix("Bearer ").strip())
        except AuthApiError:
            return jsonify({"error": "Sessão inválida ou expirada"}), 401
        if res is None or res.user is None:
            return jsonify({"error": "Sessão inválida ou expirada"}), 401

        g.user_id = res.user.id
        return view(*args, **kwargs)
    return wrapper
