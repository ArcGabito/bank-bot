from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from bankbot.application.service import invoice_to_open_items, normalize_open_item, read_open_items
from bankbot.config import load_config
from bankbot.domain.matching import name_matches, propose_matches, transaction_tokens
from bankbot.domain.models import BankTransaction, OpenItem
from bankbot.errors import DocumentReadError
from bankbot.infrastructure.parsers import parse_camt053, parse_mt940, parse_statement_file
from bankbot.infrastructure.reports import balance_continuity
from tests import samples


def tx(amount: int, description: str, day: int = 10, currency: str = "PEN") -> BankTransaction:
    return BankTransaction("1911234567012", date(2026, 10, day), amount, currency, description)


def item(
    id_: int,
    amount: int,
    doc: str,
    *,
    kind: str = "receivable",
    name: str | None = None,
    ruc: str | None = None,
    due: int = 8,
) -> OpenItem:
    return OpenItem(id_, kind, doc, name, ruc, "PEN", amount, due_date=date(2026, 10, due))


class TestParsers:
    def test_bcp_excel_with_preamble_and_descending_balances(self, tmp_path: Path):
        statement = parse_statement_file(samples.bcp_xlsx(tmp_path / "movimientos.xlsx"))[0]
        assert statement.account == "19112345670" + "12"
        assert statement.currency == "PEN" and len(statement.transactions) == 5
        first = statement.transactions[0]
        assert (first.amount_cents, first.operation_number, first.booking_date) == (
            118000,
            "00012345",
            date(2026, 10, 5),
        )
        assert (
            statement.opening_balance_cents == 814000 and statement.closing_balance_cents == 1116999
        )
        assert statement.balance_difference() == 0
        assert (statement.period_start, statement.period_end) == (
            date(2026, 10, 2),
            date(2026, 10, 5),
        )

    def test_interbank_csv_debit_credit_columns(self, tmp_path: Path):
        statement = parse_statement_file(samples.interbank_csv(tmp_path / "ib.csv"))[0]
        assert statement.account == "2003001234567"
        assert [t.amount_cents for t in statement.transactions] == [85050, -30000]
        assert (
            statement.opening_balance_cents == 100000 and statement.closing_balance_cents == 155050
        )

    def test_camt053(self):
        statement = parse_camt053(samples.CAMT)[0]
        assert (statement.account, statement.currency) == ("0011-0123-0100012345", "USD")
        assert [t.amount_cents for t in statement.transactions] == [50000, -5000]
        assert "EXPORTADORA NORTE SAC" in statement.transactions[0].description
        assert statement.balance_difference() == 0

    def test_mt940(self):
        statement = parse_mt940(samples.MT940)[0]
        assert statement.account == "1911234567012" and statement.currency == "PEN"
        first, second = statement.transactions
        assert (first.amount_cents, first.reference, first.operation_number) == (
            120000,
            "F001-777",
            "OP555",
        )
        assert (
            second.amount_cents == -3550
            and second.reference is None
            and "PORTES" in second.description
        )
        assert statement.balance_difference() == 0

    def test_unknown_layout(self, tmp_path: Path):
        path = tmp_path / "otro.csv"
        path.write_text("a,b\n1,2\n", encoding="utf-8")
        with pytest.raises(DocumentReadError):
            parse_statement_file(path, account="1")

    def test_fingerprint_is_stable_and_distinguishes_twins(self, tmp_path: Path):
        rows = [
            *samples.BCP_ROWS[:1],
            ("05/10/2026", "05/10/2026", "ITF", "-0.01", "", ""),
            ("05/10/2026", "05/10/2026", "ITF", "-0.01", "", ""),
        ]
        first = parse_statement_file(samples.bcp_xlsx(tmp_path / "a.xlsx", rows))[0]
        again = parse_statement_file(samples.bcp_xlsx(tmp_path / "b.xlsx", rows))[0]
        assert [t.fingerprint() for t in first.transactions] == [
            t.fingerprint() for t in again.transactions
        ]
        assert len({t.fingerprint() for t in first.transactions}) == 3


class TestMatching:
    def test_reference_beats_amount_only(self):
        items = [item(1, 118000, "F001-00000123"), item(2, 118000, "F001-00000999")]
        proposals = propose_matches([(10, tx(118000, "PAGO FACT F001-123"))], items)
        assert proposals[0].rule == "referencia" and proposals[0].items == [(1, 118000)]
        assert proposals[0].confidence >= 0.95

    def test_ruc_name_group_partial_and_charges(self):
        items = [
            item(1, 236000, "F001-1", ruc="20601234565"),
            item(2, 50000, "F003-10", kind="payable", name="Logística del Sur S.A.C."),
            item(3, 30000, "F005-7", name="Exportadora Norte SAC"),
            item(4, 20000, "F005-8", name="Exportadora Norte SAC"),
            item(5, 100000, "F009-99"),
        ]
        transactions = [
            (1, tx(236000, "DEPOSITO 20601234565")),
            (2, tx(-50000, "TRANSF A LOGISTICA DEL SUR SAC")),
            (3, tx(50000, "ABONO EXPORTADORA NORTE")),
            (4, tx(40000, "PAGO A CUENTA F009-99")),
            (5, tx(-1, "ITF")),
            (6, tx(-1000, "COMISION MANTENIMIENTO CTA")),
            (7, tx(77700, "DEPOSITO EN EFECTIVO")),
        ]
        by_tx = {p.transaction_id: p for p in propose_matches(transactions, items)}
        assert by_tx[1].rule == "ruc" and by_tx[1].items == [(1, 236000)]
        assert by_tx[2].rule == "nombre" and by_tx[2].items == [(2, 50000)]
        assert by_tx[3].rule == "nombre_agrupado" and {i for i, _ in by_tx[3].items} == {3, 4}
        assert by_tx[4].rule == "referencia_parcial" and by_tx[4].items == [(5, 40000)]
        assert by_tx[5].category == "itf" and by_tx[6].category == "comision_bancaria"
        assert 7 not in by_tx

    def test_sign_currency_and_rejections(self):
        items = [item(1, 50000, "F001-1", kind="payable")]
        assert (
            propose_matches([(1, tx(50000, "F001-1"))], items) == []
        )  # un abono no paga una cuenta por pagar
        assert propose_matches([(1, tx(-50000, "F001-1", currency="USD"))], items) == []
        assert (
            propose_matches([(1, tx(-50000, "F001-1"))], items, rejected={1: {frozenset({1})}})
            == []
        )

    def test_amount_and_date_window(self):
        items = [item(1, 99900, "F001-5", due=1)]
        assert (
            propose_matches([(1, tx(99900, "ABONO VARIOS", day=20))], items)[0].rule
            == "importe_fecha"
        )
        assert (
            propose_matches([(1, tx(99900, "ABONO VARIOS", day=20))], items, date_window_days=5)
            == []
        )

    def test_one_item_is_not_promised_twice(self):
        items = [item(1, 10000, "F001-1")]
        proposals = propose_matches([(1, tx(10000, "PAGO F001-1")), (2, tx(10000, "ABONO"))], items)
        assert [p.transaction_id for p in proposals] == [1]

    def test_tokens_and_names(self):
        tokens = transaction_tokens(tx(1, "PAGO F001 00000123 Y F002-45"))
        assert {"F001123", "F00100000123", "F00245"} <= tokens
        assert name_matches("Comercial Andina S.A.C.", {"COMERCIAL", "ANDINA"})
        assert not name_matches("S.A.C.", {"SAC"})


class TestOpenItemsAndReports:
    def test_read_open_items_excel(self, tmp_path: Path):
        path = tmp_path / "cxc.csv"
        path.write_text(
            "Tipo,Documento,Cliente,RUC,Emisión,Vencimiento,Moneda,Saldo\n"
            'cobrar,F001-00000123,Comercial Andina SAC,20100047218,01/10/2026,31/10/2026,S/,"1,180.00"\n'
            "pagar,F003-10,Logística del Sur,20512345678,02/10/2026,,PEN,500\n",
            encoding="utf-8",
        )
        rows = [
            normalize_open_item(r, source="erp", default_currency="PEN")
            for r in read_open_items(path)
        ]
        assert (
            rows[0]["kind"] == "receivable"
            and rows[0]["amount_cents"] == 118000
            and rows[0]["currency"] == "PEN"
        )
        assert rows[0]["due_date"] == date(2026, 10, 31) and rows[1]["kind"] == "payable"

    def test_invoicebot_rows_split_detraction(self):
        items = invoice_to_open_items(
            {
                "invoice_id": "7",
                "series": "F001",
                "number": "88",
                "supplier_name": "Transportes Lima",
                "supplier_ruc": "20100047218",
                "currency": "PEN",
                "total": "1180.00",
                "net_payable": "1038.40",
                "detraction_amount": "141.60",
                "issue_date": "2026-10-01",
            }
        )
        assert [(i["document_number"], i["amount_cents"]) for i in items] == [
            ("F001-88", 103840),
            ("F001-88-DET", 14160),
        ]

    def test_balance_continuity(self):
        base = {"account": "1", "file_name": "x", "transactions": 1, "imported_at": None}
        rows = balance_continuity(
            [
                {
                    **base,
                    "id": 1,
                    "period_start": date(2026, 9, 1),
                    "period_end": date(2026, 9, 30),
                    "opening_balance_cents": 0,
                    "closing_balance_cents": 100,
                },
                {
                    **base,
                    "id": 2,
                    "period_start": date(2026, 10, 1),
                    "period_end": date(2026, 10, 31),
                    "opening_balance_cents": 150,
                    "closing_balance_cents": 200,
                },
            ]
        )
        assert [r["continuity"] for r in rows] == ["ok", "salto"]

    def test_config_accepts_ssms_connection_string(self):
        config = load_config(
            {
                "BANKBOT_DB_CONNECTION_STRING": r"Data Source=DBHOST\TEST;Integrated Security=True;TrustServerCertificate=True"
            }
        )
        from bankbot.infrastructure.db.connection import build_target

        target = build_target(config.db, config.env)
        assert target.auth == "windows" and target.database == "bankbot"

    def test_sql_default_and_azure_managed_identity(self):
        from bankbot.infrastructure.db.connection import build_target

        assert load_config({}).db.auth == "sql"
        env = {
            "BANKBOT_DB_AUTH": "managed-identity",
            "BANKBOT_DB_SERVER": "test.database.windows.net",
            "BANKBOT_DB_MI_CLIENT_ID": "identity-client-id",
        }
        target = build_target(load_config(env).db, env)
        assert "AUTHENTICATION=ActiveDirectoryMsi" in target.connection_string
        assert "UID=identity-client-id" in target.connection_string
        assert "PWD=" not in target.connection_string
        assert "ENCRYPT=yes" in target.connection_string
        assert "TRUSTSERVERCERTIFICATE=no" in target.connection_string
