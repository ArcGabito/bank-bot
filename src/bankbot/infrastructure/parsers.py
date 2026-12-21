"""Lectura de extractos bancarios.

- Excel / CSV de banca por internet (BCP, BBVA, Interbank, Scotiabank, BanBif, Caja…):
  se busca la fila de encabezados y se reconocen las columnas por sus nombres
  habituales, con importe con signo o con columnas de cargo y abono.
- ISO 20022 camt.053 (XML): el estándar de los extractos de banca empresarial.
- SWIFT MT940 (texto): el formato de los host-to-host.
"""

from __future__ import annotations

import csv
import io
import itertools
import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET

from bankbot.domain.models import BankTransaction, Statement, normalize_text
from bankbot.errors import ConfigError, DocumentReadError
from bankbot.money import to_cents

SUPPORTED_EXTENSIONS = (".csv", ".txt", ".xlsx", ".xlsm", ".xml", ".sta", ".mt940", ".940")

#: Nombres de columna (normalizados) → campo. El primero que aparezca gana.
_COLUMNS: dict[str, tuple[str, ...]] = {
    "booking_date": (
        "FECHA OPERACION",
        "FECHA DE OPERACION",
        "F OPERACION",
        "FECHA",
        "FECHA TRANSACCION",
        "FECHA MOVIMIENTO",
    ),
    "value_date": ("FECHA VALOR", "FECHA VALUTA", "FECHA DE PROCESO", "FECHA PROCESO", "F VALOR"),
    "description": (
        "DESCRIPCION OPERACION",
        "DESCRIPCION",
        "CONCEPTO",
        "DETALLE",
        "GLOSA",
        "MOVIMIENTO",
        "DESCRIPCION DEL MOVIMIENTO",
    ),
    "amount": (
        "MONTO",
        "IMPORTE",
        "IMPORTE S",
        "MONTO S",
        "VALOR",
        "IMPORTE SOLES",
        "IMPORTE DOLARES",
    ),
    "debit": ("CARGO", "CARGOS", "DEBITO", "DEBITOS", "RETIROS", "EGRESOS", "CARGO ABONO CARGO"),
    "credit": ("ABONO", "ABONOS", "CREDITO", "CREDITOS", "DEPOSITOS", "INGRESOS"),
    "balance": ("SALDO", "SALDO CONTABLE", "SALDO DISPONIBLE", "SALDO FINAL"),
    "operation_number": (
        "NRO OPERACION",
        "N OPERACION",
        "NUMERO DE OPERACION",
        "NRO DE OPERACION",
        "OPERACION NUMERO",
        "NUMERO OPERACION",
        "N DE OPERACION",
        "NO OPERACION",
        "N DOC",
        "NRO DOC",
        "NUMERO DOCUMENTO",
        "CODIGO OPERACION",
    ),
    "reference": ("REFERENCIA", "REFERENCIA2", "REFERENCIA 2", "REF", "OBSERVACION"),
    "currency": ("MONEDA", "DIVISA"),
}
_ACCOUNT = re.compile(
    r"(?:CUENTA|CTA|N[°ºO]?\s*DE\s*CUENTA|CCI)[^0-9]{0,20}([0-9][0-9 -]{6,30}[0-9])", re.IGNORECASE
)


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, int | float) and 20000 < value < 80000:  # Número de serie de Excel.
        return date(1899, 12, 30) + timedelta(days=int(value))
    text = str(value).strip()
    for pattern, order in (
        (r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", "dmy"),
        (r"(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})", "ymd"),
        (r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2})$", "dmy2"),
    ):
        m = re.match(pattern, text)
        if not m:
            continue
        a, b, c = (int(x) for x in m.groups())
        try:
            if order == "dmy":
                return date(c, b, a)
            if order == "ymd":
                return date(a, b, c)
            return date(2000 + c, b, a)
        except ValueError:
            return None
    return None


def _cents(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, float):
        value = f"{value:.2f}"
    try:
        return to_cents(value)
    except ValueError:
        return None


def _currency_from(text: str, default: str) -> str:
    upper = normalize_text(text)
    if re.search(r"\bUS\b|DOLAR|\bUSD\b", upper) or "US$" in text:
        return "USD"
    if re.search(r"\bEUR\b|EURO", upper):
        return "EUR"
    if re.search(r"SOLES|\bPEN\b", upper) or "S/" in text:
        return "PEN"
    return default


def _header_map(row: Sequence[Any]) -> dict[str, int]:
    names = [normalize_text(str(c)) if c is not None else "" for c in row]
    found: dict[str, int] = {}
    for field_name, synonyms in _COLUMNS.items():
        for synonym in synonyms:
            if synonym in names and names.index(synonym) not in found.values():
                found[field_name] = names.index(synonym)
                break
    return found


def _read_rows(path: Path) -> list[list[Any]]:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as error:
            raise DocumentReadError(f"No se pudo abrir el Excel: {error}") from error
        try:
            sheet = workbook.worksheets[0]
            return [list(r) for r in sheet.iter_rows(values_only=True)]
        finally:
            workbook.close()
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    return list(csv.reader(io.StringIO(text), delimiter=_best_delimiter(text)))


def _best_delimiter(text: str) -> str:
    """El separador con el que aparece una fila de encabezados reconocible.

    csv.Sniffer se confunde con las comas decimales ("850,50") de los extractos
    con punto y coma: aquí gana el separador que produce más columnas conocidas.
    """
    head = text.splitlines()[:40]
    best, best_score = ",", (-1, -1)
    for delimiter in (";", ",", "\t", "|"):
        parsed = list(csv.reader(head, delimiter=delimiter))
        score = (
            max((len(_header_map(r)) for r in parsed), default=0),
            max((len(r) for r in parsed), default=0),
        )
        if score > best_score:
            best, best_score = delimiter, score
    return best


def parse_tabular(path: Path, *, account: str | None, default_currency: str) -> Statement:
    rows = _read_rows(path)
    header_index = -1
    columns: dict[str, int] = {}
    for index, row in enumerate(rows[:40]):
        candidate = _header_map(row)
        if "booking_date" in candidate and (
            "amount" in candidate or {"debit", "credit"} & candidate.keys()
        ):
            header_index, columns = index, candidate
            break
    if header_index < 0:
        raise DocumentReadError(
            "No se reconoció la fila de encabezados (se buscan columnas como Fecha, Descripción, "
            "Monto o Cargo/Abono, Saldo)"
        )
    preamble = " ".join(str(c) for r in rows[:header_index] for c in r if c)
    if account is None and (m := _ACCOUNT.search(preamble)):
        account = re.sub(r"[ -]", "", m[1])
    if not account:
        # El número de cuenta suele estar en el nombre del archivo ("191-1234567-0-12.xlsx").
        digits = re.search(r"\d[\d-]{7,}\d", path.stem)
        account = digits[0].replace("-", "") if digits else None
    if not account:
        raise ConfigError(
            f"{path.name}: no se encontró el número de cuenta; indícalo con --account o "
            "BANKBOT_DEFAULT_ACCOUNT"
        )
    currency = _currency_from(preamble, default_currency)

    def cell(row: Sequence[Any], name: str) -> Any:
        i = columns.get(name)
        return row[i] if i is not None and i < len(row) else None

    transactions: list[BankTransaction] = []
    for row in rows[header_index + 1 :]:
        booking = _parse_date(cell(row, "booking_date"))
        if booking is None:
            continue  # Totales, pies de página o filas vacías.
        if "amount" in columns:
            amount = _cents(cell(row, "amount"))
        else:
            credit = _cents(cell(row, "credit")) or 0
            debit = _cents(cell(row, "debit")) or 0
            amount = abs(credit) - abs(debit) if (credit or debit) else None
        if amount is None or amount == 0:
            continue
        row_currency = cell(row, "currency")
        transactions.append(
            BankTransaction(
                account=account,
                booking_date=booking,
                value_date=_parse_date(cell(row, "value_date")),
                amount_cents=amount,
                currency=_currency_from(str(row_currency), currency) if row_currency else currency,
                description=str(cell(row, "description") or "").strip(),
                reference=(str(cell(row, "reference")).strip() or None)
                if cell(row, "reference")
                else None,
                operation_number=(str(cell(row, "operation_number")).strip() or None)
                if cell(row, "operation_number")
                else None,
                balance_cents=_cents(cell(row, "balance")),
            )
        )
    statement = Statement(
        account=account, currency=currency, format="tabular", transactions=transactions
    )
    _infer_balances(statement)
    return statement.finish()


def _infer_balances(statement: Statement) -> None:
    """Saldos inicial y final a partir de la columna de saldo, en el orden que traiga el banco."""
    txs = [t for t in statement.transactions if t.balance_cents is not None]
    if len(txs) != len(statement.transactions) or not txs:
        return

    def consistent(seq: list[BankTransaction]) -> bool:
        return all(
            prev.balance_cents is not None
            and cur.balance_cents is not None
            and prev.balance_cents + cur.amount_cents == cur.balance_cents
            for prev, cur in itertools.pairwise(seq)
        )

    for ordered in (txs, list(reversed(txs))):
        if consistent(ordered):
            first, last = ordered[0], ordered[-1]
            assert first.balance_cents is not None and last.balance_cents is not None
            statement.opening_balance_cents = first.balance_cents - first.amount_cents
            statement.closing_balance_cents = last.balance_cents
            return


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(node: Element | None, *path: str) -> Element | None:
    current = node
    for name in path:
        if current is None:
            return None
        current = next((c for c in current if _local(c.tag) == name), None)
    return current


def _find_all(node: Element | None, name: str) -> list[Element]:
    return [] if node is None else [c for c in node if _local(c.tag) == name]


def _text(node: Element | None) -> str | None:
    return node.text.strip() if node is not None and node.text and node.text.strip() else None


def parse_camt053(data: bytes) -> list[Statement]:
    try:
        root = SafeET.fromstring(data)
    except Exception as error:
        raise DocumentReadError(f"XML mal formado: {error}") from error
    report = _find(root, "BkToCstmrStmt")
    if report is None:
        raise DocumentReadError("El XML no es un extracto ISO 20022 camt.053 (falta BkToCstmrStmt)")
    statements: list[Statement] = []
    for stmt in _find_all(report, "Stmt"):
        acct = _find(stmt, "Acct")
        account = (
            _text(_find(acct, "Id", "IBAN"))
            or _text(_find(acct, "Id", "Othr", "Id"))
            or "desconocida"
        )
        currency = _text(_find(acct, "Ccy")) or "PEN"
        statement = Statement(account=account, currency=currency, format="camt.053")
        for bal in _find_all(stmt, "Bal"):
            code = _text(_find(bal, "Tp", "CdOrPrtry", "Cd"))
            amount = _cents(_text(_find(bal, "Amt")))
            if amount is None:
                continue
            if _text(_find(bal, "CdtDbtInd")) == "DBIT":
                amount = -amount
            if code in ("OPBD", "PRCD"):
                statement.opening_balance_cents = amount
            elif code in ("CLBD", "CLAV") and statement.closing_balance_cents is None:
                statement.closing_balance_cents = amount
        for entry in _find_all(stmt, "Ntry"):
            amount_node = _find(entry, "Amt")
            amount = _cents(_text(amount_node)) or 0
            if _text(_find(entry, "CdtDbtInd")) == "DBIT":
                amount = -amount
            booking = _parse_date(
                _text(_find(entry, "BookgDt", "Dt"))
                or (_text(_find(entry, "BookgDt", "DtTm")) or "")[:10]
            )
            if booking is None or amount == 0:
                continue
            details = _find(_find(entry, "NtryDtls"), "TxDtls")
            parties = _find(details, "RltdPties")
            counterparty = (
                _text(_find(parties, "Dbtr", "Nm"))
                if amount > 0
                else _text(_find(parties, "Cdtr", "Nm"))
            )
            remittance = " ".join(
                t for n in _find_all(_find(details, "RmtInf"), "Ustrd") if (t := _text(n))
            )
            description = " · ".join(
                p for p in (counterparty, remittance, _text(_find(entry, "AddtlNtryInf"))) if p
            )
            statement.transactions.append(
                BankTransaction(
                    account=account,
                    booking_date=booking,
                    value_date=_parse_date(_text(_find(entry, "ValDt", "Dt"))),
                    amount_cents=amount,
                    currency=(amount_node.get("Ccy") if amount_node is not None else None)
                    or currency,
                    description=description,
                    reference=_text(_find(details, "Refs", "EndToEndId")),
                    operation_number=_text(_find(entry, "AcctSvcrRef")),
                )
            )
        statements.append(statement.finish())
    return statements


_MT_AMOUNT = re.compile(r"^(\d{6})(\d{4})?(R?[CD])([A-Z])?(\d+,\d{0,2})N?(\w{3})?(.*)$")


def _mt_amount(text: str) -> int:
    whole, _, fraction = text.partition(",")
    return int(whole) * 100 + int((fraction + "00")[:2])


def _mt_date(yymmdd: str) -> date:
    return date(2000 + int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6]))


def parse_mt940(text: str) -> list[Statement]:
    """Campos :25: cuenta, :60F/M: saldo inicial, :61: movimiento, :86: detalle, :62F/M: saldo final."""
    fields: list[tuple[str, str]] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"^:(\d{2}[A-Z]?):(.*)$", line)
        if m:
            fields.append((m[1], m[2]))
        elif fields and line and not line.startswith(("-}", "{")):
            tag, value = fields[-1]
            fields[-1] = (tag, f"{value}\n{line}")
    if not any(tag == "25" for tag, _ in fields):
        raise DocumentReadError("El archivo no es un extracto MT940 (falta el campo :25:)")
    statements: list[Statement] = []
    current: Statement | None = None
    for tag, value in fields:
        if tag == "25":
            current = Statement(
                account=value.strip().replace("/", "").replace(" ", ""),
                currency="PEN",
                format="mt940",
            )
            statements.append(current)
        elif current is None:
            continue
        elif tag in ("60F", "60M"):
            sign = -1 if value[0] == "D" else 1
            current.currency = value[7:10]
            current.opening_balance_cents = sign * _mt_amount(value[10:].strip())
        elif tag == "61":
            first, _, rest = value.partition("\n")
            m = _MT_AMOUNT.match(first.strip())
            if not m:
                continue
            booking = _mt_date(m[1])
            sign = -1 if m[3] in ("D", "RC") else 1
            ref_part, _, bank_ref = (m[7] or "").partition("//")
            reference = ref_part.strip() or None
            current.transactions.append(
                BankTransaction(
                    account=current.account,
                    booking_date=booking,
                    value_date=booking,
                    amount_cents=sign * _mt_amount(m[5]),
                    currency=current.currency,
                    description=rest.strip(),
                    reference=None if reference == "NONREF" else reference,
                    operation_number=bank_ref.strip() or None,
                )
            )
        elif tag == "86" and current.transactions:
            tx = current.transactions[-1]
            detail = " ".join(value.split())
            tx.description = f"{tx.description} {detail}".strip()
        elif tag in ("62F", "62M"):
            sign = -1 if value[0] == "D" else 1
            current.closing_balance_cents = sign * _mt_amount(value[10:].strip())
    return [s.finish() for s in statements]


def parse_statement_file(
    path: Path, *, account: str | None = None, default_currency: str = "PEN"
) -> list[Statement]:
    """Detecta el formato por la extensión y el contenido."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise DocumentReadError(f"Formato no soportado: {path.name}")
    if suffix == ".xml":
        return parse_camt053(path.read_bytes())
    if suffix in (".sta", ".mt940", ".940") or (
        suffix == ".txt"
        and path.read_bytes()[:400].count(b":20:") + path.read_bytes()[:2000].count(b":25:") >= 1
    ):
        return parse_mt940(path.read_bytes().decode("latin-1"))
    return [parse_tabular(path, account=account, default_currency=default_currency)]
