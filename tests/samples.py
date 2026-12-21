"""Extractos de ejemplo con la forma que exporta cada banco (datos ficticios)."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

#: Banca por internet tipo BCP: Excel con cabecera, importe con signo y saldo; lo más reciente primero.
BCP_ROWS = [
    (
        "05/10/2026",
        "05/10/2026",
        "PAGO FACT F001-00000123 COMERCIAL ANDINA",
        "1,180.00",
        "11,169.99",
        "00012345",
    ),
    ("04/10/2026", "04/10/2026", "ITF", "-0.01", "9,989.99", "00012344"),
    (
        "04/10/2026",
        "04/10/2026",
        "TRANSF A LOGISTICA DEL SUR SAC",
        "-500.00",
        "9,990.00",
        "00012343",
    ),
    ("03/10/2026", "03/10/2026", "DEPOSITO 20601234565", "2,360.00", "10,490.00", "00012342"),
    ("02/10/2026", "02/10/2026", "COMISION MANTENIMIENTO CTA", "-10.00", "8,130.00", "00012341"),
]


def bcp_xlsx(path: Path, rows: list[tuple[str, ...]] = BCP_ROWS) -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Movimientos de la cuenta"])
    ws.append(["Cuenta: 191-1234567-0-12", "Moneda: Soles"])
    ws.append([])
    ws.append(
        ["Fecha", "Fecha valuta", "Descripción operación", "Monto", "Saldo", "Operación - Número"]
    )
    for row in rows:
        ws.append(list(row))
    ws.append(["Total", "", "", "3,030.00"])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def interbank_csv(path: Path) -> Path:
    """Tipo Interbank: CSV con punto y coma, columnas separadas de cargo y abono."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "Cuenta Corriente Soles;200-3001234567\n"
        "Fecha de operación;Fecha de proceso;Nro. de operación;Movimiento;Descripción;Cargo;Abono;Saldo contable\n"
        "10/10/2026;10/10/2026;771;Abono;ABONO CLIENTE DEMO SA PEDIDO OC-778;;850,50;1.850,50\n"
        "11/10/2026;11/10/2026;772;Cargo;PAGO PROVEEDOR;300,00;;1.550,50\n",
        encoding="cp1252",
    )
    return path


CAMT = b"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">
 <BkToCstmrStmt><Stmt><Id>EXT-1</Id>
  <Acct><Id><Othr><Id>0011-0123-0100012345</Id></Othr></Id><Ccy>USD</Ccy></Acct>
  <Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="USD">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
  <Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="USD">1450.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>
  <Ntry><Amt Ccy="USD">500.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><BookgDt><Dt>2026-10-12</Dt></BookgDt>
   <AcctSvcrRef>BBVA-998</AcctSvcrRef>
   <NtryDtls><TxDtls><Refs><EndToEndId>E2E-1</EndToEndId></Refs>
    <RltdPties><Dbtr><Nm>EXPORTADORA NORTE SAC</Nm></Dbtr></RltdPties>
    <RmtInf><Ustrd>FACTURAS F002-45 Y F002-46</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
  <Ntry><Amt Ccy="USD">50.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><BookgDt><Dt>2026-10-13</Dt></BookgDt>
   <AddtlNtryInf>COMISION TRANSFERENCIA EXTERIOR</AddtlNtryInf></Ntry>
 </Stmt></BkToCstmrStmt>
</Document>"""

MT940 = """{1:F01BCPLPEPLAXXX0000000000}{2:I940XXXXXXXXXXXXN}{4:
:20:STMT2026101
:25:1911234567012
:28C:00145/001
:60F:C261014PEN5000,00
:61:2610141014C1200,00NTRFF001-777//OP555
:86:ABONO COMERCIAL ANDINA SAC F001-777
:61:2610151015D35,50NCHGNONREF//OP556
:86:COMISION PORTES
:62F:C261015PEN6164,50
-}"""
