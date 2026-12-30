"""Private WSGI entry point. Do not mount this under Alliance Auth's public URLs."""

import django
from django.core.handlers.wsgi import WSGIRequest
from django.db import close_old_connections
from django.http import JsonResponse

django.setup()


def application(environ, start_response):
    from .native import query

    close_old_connections()
    try:
        response = query(WSGIRequest(environ))
    except Exception:
        # No debug pages, headers, session cookies or upstream details in error responses.
        response = JsonResponse({"message": "Panel unavailable"}, status=503)
        response["Cache-Control"] = "no-store"
    finally:
        close_old_connections()
    start_response(f"{response.status_code} {response.reason_phrase}", list(response.items()))
    return [response.content]
