"""Etapa 1D: resumen semanal y aviso inmediato cuando un producto pasa a rojo.

- `Notificador` es la interfaz: para sumar WhatsApp o Telegram se escribe otra clase con `enviar`.
- `NotificadorConsola` (desarrollo) imprime; `NotificadorEmail` manda por SMTP (configurable).
- Comando para programar con cron: `.venv/bin/python -m app.avisos semanal` (ver DEPLOY.md).
"""
import json
import logging
import math
import smtplib
import sys
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, services
from .models import CANAL_NOMBRE, CANALES, Config, Producto, Venta, VentaItem
from .reportes import filas_stock

log = logging.getLogger(__name__)

CLAVE_ROJOS = "rojos_avisados"  # ids de productos en rojo que ya se avisaron (tabla config)


# ------------------------------- notificadores -------------------------------
class Notificador(Protocol):
    """Canal de salida de los avisos. Implementar `enviar` para sumar WhatsApp, Telegram, etc."""

    def enviar(self, asunto: str, cuerpo: str) -> None: ...


class NotificadorConsola:
    def enviar(self, asunto: str, cuerpo: str) -> None:
        print(f"\n=== {asunto} ===\n{cuerpo}\n", file=sys.stdout, flush=True)


class NotificadorEmail:
    def __init__(self, host, puerto, usuario, clave, desde, destino, tls=True):
        self.host, self.puerto, self.usuario, self.clave = host, puerto, usuario, clave
        self.desde, self.destino, self.tls = desde, destino, tls

    def enviar(self, asunto: str, cuerpo: str) -> None:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = asunto, self.desde, self.destino
        msg.set_content(cuerpo)
        with smtplib.SMTP(self.host, self.puerto, timeout=20) as s:
            if self.tls:
                s.starttls()
            if self.usuario:
                s.login(self.usuario, self.clave)
            s.send_message(msg)


def notificador_actual() -> Notificador:
    """Consola por defecto (desarrollo). Email solo con AVISOS_MODO=email y SMTP completo."""
    if config.AVISOS_MODO == "email":
        if not (config.SMTP_HOST and config.AVISOS_DESTINO):
            log.warning("AVISOS_MODO=email pero faltan SMTP_HOST o AVISOS_DESTINO: se usa la consola")
            return NotificadorConsola()
        return NotificadorEmail(
            config.SMTP_HOST, config.SMTP_PUERTO, config.SMTP_USUARIO, config.SMTP_CLAVE,
            config.SMTP_DESDE or config.SMTP_USUARIO, config.AVISOS_DESTINO, config.SMTP_TLS,
        )
    return NotificadorConsola()


def _pesos(n: int) -> str:
    return "$" + f"{n:,}".replace(",", ".")


# ----------------------------- resumen semanal -----------------------------
def armar_resumen_semanal(db: Session, hoy: datetime | None = None) -> tuple[str, str]:
    """(asunto, cuerpo) con los últimos 7 días completos: ventas por canal, top 5 y qué reponer."""
    hoy = hoy or config.ahora()
    fin = datetime(hoy.year, hoy.month, hoy.day)
    ini = fin - timedelta(days=7)
    filas = db.execute(
        select(Venta.id, Venta.canal, VentaItem.producto_id, VentaItem.cantidad, VentaItem.precio_unit)
        .join(VentaItem, VentaItem.venta_id == Venta.id)
        .where(Venta.estado == "ok", Venta.fecha >= ini, Venta.fecha < fin)
    ).all()
    nombres = {p.id: p.nombre for p in db.scalars(select(Producto))}

    L = [f"Ventas del {ini:%d/%m} al {(fin - timedelta(days=1)):%d/%m}", "", "VENTAS POR CANAL"]
    for c in CANALES:
        f = [r for r in filas if r.canal == c]
        L.append(
            f"- {CANAL_NOMBRE[c]}: {len({r.id for r in f})} ventas, "
            f"{sum(r.cantidad for r in f)} u., {_pesos(sum(r.cantidad * r.precio_unit for r in f))}"
        )
    L.append(f"- Total: {_pesos(sum(r.cantidad * r.precio_unit for r in filas))}")

    por_prod: dict[int, int] = {}
    for r in filas:
        por_prod[r.producto_id] = por_prod.get(r.producto_id, 0) + r.cantidad
    L += ["", "TOP 5 DE LA SEMANA"]
    top = sorted(por_prod.items(), key=lambda x: (-x[1], nombres.get(x[0], "")))[:5]
    L += [f"{i}. {nombres[pid]}: {u} u." for i, (pid, u) in enumerate(top, 1)] or ["- Sin ventas."]

    L += ["", "QUÉ REPONER (rojo = menos de 15 días, amarillo = menos de 30)"]
    reponer = [f for f in filas_stock(db, hoy) if f["e"].orden < 2]
    for f in reponer:
        falta = max(math.ceil(f["por_mes"] - f["stock"]), 0)  # para cubrir 30 días al ritmo actual
        marca = "ROJO" if f["e"].orden == 0 else "amarillo"
        L.append(f"- [{marca}] {f['p'].nombre}: stock {f['stock']}, alcanza {f['e'].dias_txt}, para 30 días faltan {falta} u.")
    if not reponer:
        L.append("- Nada por reponer.")
    return f"Brote: resumen semanal {fin:%d/%m/%Y}", "\n".join(L)


def enviar_resumen_semanal(db: Session, notificador: Notificador | None = None, hoy: datetime | None = None) -> str:
    asunto, cuerpo = armar_resumen_semanal(db, hoy)
    (notificador or notificador_actual()).enviar(asunto, cuerpo)
    return asunto


# ------------------------------- aviso de rojo -------------------------------
def _leer_avisados(db: Session) -> set[int] | None:
    c = db.get(Config, CLAVE_ROJOS)
    if c is None:
        return None
    try:
        return {int(x) for x in json.loads(c.valor)}
    except (ValueError, TypeError):
        return set()


def _guardar_avisados(db: Session, ids: set[int]) -> None:
    c = db.get(Config, CLAVE_ROJOS)
    valor = json.dumps(sorted(ids))
    if c is None:
        db.add(Config(clave=CLAVE_ROJOS, valor=valor))
    else:
        c.valor = valor
    db.commit()


def revisar_rojos(db: Session, producto_ids=None, notificador: Notificador | None = None, hoy: datetime | None = None) -> list[str]:
    """Avisa de los productos que PASARON a rojo (una sola vez hasta que salgan del rojo).

    Con `producto_ids` solo mira esos (es lo que hace el hook de stock); sin él, mira todos.
    Devuelve los nombres avisados. Si el envío falla, no se marca como avisado y se reintenta.
    """
    filas = filas_stock(db, hoy)
    rojos_ahora = {f["p"].id for f in filas if f["e"].orden == 0}
    previos = _leer_avisados(db)
    cambiados = set(producto_ids) if producto_ids is not None else None
    if previos is None:
        # Primera vez: lo que ya estaba en rojo antes de este cambio no es "novedad".
        previos = rojos_ahora - (cambiados if cambiados is not None else set())
    nuevos = [f for f in filas if f["p"].id in rojos_ahora - previos and (cambiados is None or f["p"].id in cambiados)]
    if nuevos:
        L = ["Estos productos pasaron a rojo (menos de %d días de stock):" % services.umbrales(db)[0], ""]
        for f in nuevos:
            L.append(f"- {f['p'].nombre}: stock {f['stock']}, alcanza {f['e'].dias_txt}")
        (notificador or notificador_actual()).enviar(f"Brote: {len(nuevos)} producto(s) en rojo", "\n".join(L))
    avisados = {f["p"].id for f in nuevos}
    # Los que ya no están en rojo se "rearman"; los que siguen en rojo quedan avisados.
    _guardar_avisados(db, (previos & rojos_ahora) | avisados)
    return [f["p"].nombre for f in nuevos]


def _hook(db: Session, producto_ids) -> None:
    revisar_rojos(db, producto_ids)


def registrar_hook() -> None:
    if _hook not in services.hooks_stock:
        services.hooks_stock.append(_hook)


registrar_hook()


# ----------------------------------- CLI -----------------------------------
def main(argv: list[str] | None = None) -> int:
    from .db import SessionLocal

    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("semanal", "rojos"):
        print("Uso: python -m app.avisos semanal | rojos", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        if args[0] == "semanal":
            enviar_resumen_semanal(db)
        else:
            revisar_rojos(db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
