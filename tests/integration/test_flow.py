from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bankbot.api.app import create_app
from bankbot.application.service import ReviewError
from bankbot.application.users import add_user
from bankbot.context import AppContext
from tests import samples
from tests.conftest import make_config

pytestmark = pytest.mark.db
PASSWORD = "clave-de-prueba-123"


@pytest.fixture
def context(tmp_path: Path, db_env, clean_db) -> AppContext:
    ctx = AppContext(make_config(tmp_path, db_env=db_env))
    yield ctx
    ctx.close()


def receivables() -> list[dict]:
    return [
        {
            "external_id": "cxc-1",
            "kind": "cobrar",
            "document_number": "F001-00000123",
            "counterparty": "Comercial Andina SAC",
            "counterparty_tax_id": "20100047218",
            "due_date": date(2026, 10, 5),
            "currency": "PEN",
            "amount_cents": 118000,
        },
        {
            "external_id": "cxc-2",
            "kind": "cobrar",
            "document_number": "F001-00000150",
            "counterparty": "Cliente Demo SA",
            "counterparty_tax_id": "20601234565",
            "due_date": date(2026, 10, 3),
            "currency": "PEN",
            "amount_cents": 236000,
        },
        {
            "external_id": "cxp-1",
            "kind": "pagar",
            "document_number": "F003-10",
            "counterparty": "Logística del Sur S.A.C.",
            "due_date": date(2026, 10, 4),
            "currency": "PEN",
            "amount_cents": 50000,
        },
    ]


def test_import_match_review_and_report(context: AppContext, tmp_path: Path):
    service = context.service
    path = samples.bcp_xlsx(tmp_path / "bcp-octubre.xlsx")
    first = service.import_statement(path)
    assert (first.statements, first.new_transactions, first.balance_warnings) == (1, 5, [])
    assert service.import_statement(path).already_imported == 1
    # Otro archivo con movimientos superpuestos: solo entran los nuevos.
    overlap = samples.bcp_xlsx(tmp_path / "bcp-semana.xlsx", samples.BCP_ROWS[:2])
    assert service.import_statement(overlap).new_transactions == 0

    assert service.upsert_open_items(receivables(), source="erp") == {
        "inserted": 3,
        "updated": 0,
        "unchanged": 0,
    }
    assert service.upsert_open_items(receivables(), source="erp")["unchanged"] == 3

    summary = service.run_matching()
    # Referencia (F001-123) y RUC se confirman solos; ITF y comisión se clasifican; el nombre queda propuesto.
    assert (summary.confirmed, summary.classified, summary.proposed, summary.unmatched) == (
        2,
        2,
        1,
        0,
    )
    repo = context.repository
    proposal = repo.list_matches("proposed")[0]
    assert proposal["rule"] == "nombre" and proposal["items"][0]["document_number"] == "F003-10"
    service.confirm(proposal["id"], user="ana", note="ok tesorería")
    with pytest.raises(ReviewError):
        service.confirm(proposal["id"], user="ana")
    statuses = {i["document_number"]: i["status"] for i in repo.list_open_items()}
    assert statuses == {"F001-00000123": "paid", "F001-00000150": "paid", "F003-10": "paid"}

    # Deshacer y conciliar a mano.
    confirmed = next(m for m in repo.list_matches("confirmed") if m["rule"] == "nombre")
    with pytest.raises(ReviewError):
        service.undo(confirmed["id"], user="ana")
    service.undo(confirmed["id"], user="ana", note="era otro pago")
    item_id = next(i["id"] for i in repo.list_open_items() if i["document_number"] == "F003-10")
    result = service.manual_match(confirmed["transaction_id"], [item_id], user="ana")
    assert result["unallocated_cents"] == 0
    assert [a["action"] for a in repo.list_audit("match", confirmed["id"])] == ["confirm", "undo"]

    report = context.reconciliation_report("2026-10")
    assert report[:2] == b"PK"


def test_reject_is_remembered_and_classify(context: AppContext, tmp_path: Path):
    service = context.service
    service.import_statement(samples.interbank_csv(tmp_path / "ib.csv"))
    service.upsert_open_items(
        [
            {
                "kind": "pagar",
                "document_number": "F009-1",
                "currency": "PEN",
                "amount_cents": 30000,
                "due_date": date(2026, 10, 11),
            }
        ],
        source="erp",
    )
    service.run_matching()
    proposal = context.repository.list_matches("proposed")[0]
    assert proposal["rule"] == "importe_fecha"
    service.reject(proposal["id"], user="ana", note="no corresponde")
    assert service.run_matching().proposed == 0  # la misma pareja no se vuelve a proponer
    service.classify(proposal["transaction_id"], "transferencia_propia", user="ana")
    with pytest.raises(ReviewError):
        service.classify(proposal["transaction_id"], "inventada", user="ana")


def test_run_cycle_imports_inbox_and_items(context: AppContext):
    inbox = Path(context.config.run.inbox_dir)
    samples.bcp_xlsx(inbox / "bcp.xlsx")
    (inbox / "mt940.txt").write_text(samples.MT940, encoding="latin-1")
    (inbox / "partidas").mkdir(parents=True)
    (inbox / "partidas" / "cxc.csv").write_text(
        "Documento,Cliente,RUC,Moneda,Saldo\nF001-777,Comercial Andina SAC,20100047218,PEN,1200.00\n",
        encoding="utf-8",
    )
    result = context.run_cycle(trigger="scheduled")
    assert result.status == "success", result.summary
    assert (
        result.summary["import"]["statements"] == 2
        and result.summary["open_items"]["inserted"] == 1
    )
    assert result.summary["matching"]["confirmed"] >= 1
    assert Path(result.summary["report"]).is_file()
    assert context.repository.list_bot_runs(1)[0]["status"] == "success"


def test_api(context: AppContext, tmp_path: Path):
    add_user(context.users, "ana", password=PASSWORD)
    key, _ = context.users.create_api_key(name="erp", scope="write", created_by="ana")
    with TestClient(create_app(context), base_url="https://bankbot.test") as client:
        assert client.get("/api/v1/status").status_code == 401
        headers = {"x-api-key": key}
        files = [
            (
                "files",
                (
                    "bcp.xlsx",
                    samples.bcp_xlsx(tmp_path / "x.xlsx").read_bytes(),
                    "application/octet-stream",
                ),
            )
        ]
        res = client.post("/api/v1/statements", files=files, headers=headers)
        assert res.status_code == 201 and res.json()["results"][0]["new_transactions"] == 5
        body = {
            "source": "erp",
            "items": [
                {"kind": "receivable", "document_number": "F001-00000123", "amount": "1180.00"}
            ],
        }
        assert client.post("/api/v1/open-items", json=body, headers=headers).json()["inserted"] == 1
        assert client.post("/api/v1/match", headers=headers).json()["confirmed"] == 1
        login = client.post("/api/v1/auth/login", json={"username": "ana", "password": PASSWORD})
        csrf = login.json()["csrf"]
        pending = client.get("/api/v1/transactions?status=unmatched").json()["items"]
        tx_id = pending[0]["id"]
        assert (
            client.post(
                f"/api/v1/transactions/{tx_id}/classify", json={"category": "otro"}
            ).status_code
            == 403
        )
        ok = client.post(
            f"/api/v1/transactions/{tx_id}/classify",
            json={"category": "otro"},
            headers={"x-csrf-token": csrf},
        )
        assert ok.status_code == 200
        report = client.get("/api/v1/reports/reconciliation?month=2026-10")
        assert report.status_code == 200 and report.content[:2] == b"PK"
        assert client.get("/").status_code == 200
