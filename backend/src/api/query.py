from flask import jsonify, request
from pydantic import BaseModel, ValidationError


def parse_query(model: type[BaseModel]):
    """Valida a query string com um modelo pydantic. Devolve (query, None) ou (None, resposta 400)."""
    try:
        return model(**request.args.to_dict()), None
    except ValidationError as e:
        details = e.errors(include_url=False, include_context=False, include_input=False)
        return None, (jsonify({"error": "Parâmetros inválidos", "details": details}), 400)
