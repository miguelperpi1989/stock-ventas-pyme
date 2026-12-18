"""Exportar a CSV (separador ';' y BOM, para que Excel en español lo abra bien) o XLSX."""
import csv
import io

from fastapi import Response
from openpyxl import Workbook


def respuesta(nombre: str, encabezado: list[str], filas: list[list], formato: str) -> Response:
    if formato == "xlsx":
        wb = Workbook()
        ws = wb.active
        ws.title = nombre[:30]
        ws.append(encabezado)
        for f in filas:
            ws.append(f)
        buf = io.BytesIO()
        wb.save(buf)
        return Response(
            buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{nombre}.xlsx"'},
        )
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(encabezado)
    for f in filas:
        w.writerow(["" if v is None else v for v in f])
    return Response(
        "﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}.csv"'},
    )
