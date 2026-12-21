"""Punto de entrada ASGI: `uvicorn bankbot.api.main:app`."""

from bankbot.api.app import create_app

app = create_app()
