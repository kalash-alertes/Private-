"""Vérifie que l'API démarre et répond."""

from fastapi.testclient import TestClient

from backend.main import application
from web_interface.main import application as frontend_application


def test_health_endpoint_reports_ok() -> None:
    response = TestClient(application).get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_backend_and_frontend_routes_are_separated() -> None:
    assert TestClient(application).get("/").status_code == 404
    assert TestClient(frontend_application).get("/api/health").status_code == 404
    assert TestClient(frontend_application).get("/health").json() == {"status": "ok", "service": "frontend"}
