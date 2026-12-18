"""WooCommerce: clientes (real y simulador) y firma del webhook.

Los dos clientes tienen la misma interfaz (`ClienteWoo`). Por defecto (`WOO_MODO=simulador`)
se usa `ClienteWooFalso`: nada sale a internet. Solo se usa para publicar stock (opcional).
"""
import base64
import hashlib
import hmac
from abc import ABC, abstractmethod
from datetime import datetime

import httpx
from sqlalchemy.orm import Session

from .. import config


class ErrorWoo(Exception):
    """Falla al hablar con WooCommerce (red, credenciales, respuesta de error)."""


# ------------------------------- firma del webhook -------------------------------
def firmar(secreto: str, cuerpo: bytes) -> str:
    """Firma de WooCommerce: base64(HMAC-SHA256(cuerpo crudo, secreto)) → cabecera X-WC-Webhook-Signature."""
    return base64.b64encode(hmac.new(secreto.encode(), cuerpo, hashlib.sha256).digest()).decode()


def verificar_firma(secreto: str, cabecera: str, cuerpo: bytes) -> bool:
    """Sin secreto configurado o sin cabecera nada pasa."""
    if not secreto or not cabecera:
        return False
    return hmac.compare_digest(firmar(secreto, cuerpo), cabecera.strip())


# ------------------------------ forma de los datos ------------------------------
def pedido_woo(order_id, items, status="processing", nombre="Cliente Prueba", fecha=None) -> dict:
    """Pedido con la forma de la API/webhook. `items` = [(product_id, cantidad, precio_unit, sku | None)]."""
    fecha = fecha or datetime.utcnow().isoformat(timespec="seconds")
    return {
        "id": order_id,
        "status": status,
        "date_created_gmt": fecha,
        "billing": {"first_name": nombre.split(" ")[0], "last_name": " ".join(nombre.split(" ")[1:])},
        "total": str(sum(c * p for _, c, p, *_ in items)),
        "line_items": [
            {
                "product_id": pid,
                "variation_id": 0,
                "name": f"Producto {pid}",
                "sku": (r[0] if r else None) or "",
                "quantity": c,
                "price": p,
            }
            for pid, c, p, *r in items
        ],
    }


# ----------------------------------- clientes -----------------------------------
class ClienteWoo(ABC):
    @abstractmethod
    def actualizar_stock(self, product_id: str, cantidad: int) -> None: ...


class ClienteWooReal(ClienteWoo):
    """API REST real (wc/v3). Nunca se usa en desarrollo ni en los tests (salvo con transporte falso)."""

    def __init__(self, url="", key="", secret="", transport=None):
        self._http = httpx.Client(base_url=url.rstrip("/"), timeout=15, transport=transport, auth=(key, secret))

    def actualizar_stock(self, product_id: str, cantidad: int) -> None:
        try:
            r = self._http.put(
                f"/wp-json/wc/v3/products/{product_id}",
                json={"manage_stock": True, "stock_quantity": int(cantidad)},
            )
        except httpx.HTTPError as e:
            raise ErrorWoo(f"Error de red con WooCommerce: {e}") from e
        if r.status_code >= 400:
            raise ErrorWoo(f"WooCommerce respondió {r.status_code}: {r.text[:200]}")


class ClienteWooFalso(ClienteWoo):
    """Simulador local: anota lo que se le pide."""

    def __init__(self):
        self.stock: dict[str, int] = {}
        self.llamadas: list[tuple[str, int]] = []
        self.falla = False

    def actualizar_stock(self, product_id: str, cantidad: int) -> None:
        if self.falla:
            raise ErrorWoo("Simulador: falla forzada.")
        self.stock[str(product_id)] = int(cantidad)
        self.llamadas.append((str(product_id), int(cantidad)))


# --------------------------- cliente en uso (intercambiable) ---------------------------
_cliente: ClienteWoo | None = None


def usar_cliente(cliente: ClienteWoo | None) -> None:
    global _cliente
    _cliente = cliente


def cliente_actual(db: Session | None = None) -> ClienteWoo:
    global _cliente
    if _cliente is not None:
        return _cliente
    if config.WOO_MODO == "real":
        if not (config.WOO_URL and config.WOO_KEY and config.WOO_SECRET):
            raise ErrorWoo("Faltan WOO_URL, WOO_KEY o WOO_SECRET.")
        return ClienteWooReal(config.WOO_URL, config.WOO_KEY, config.WOO_SECRET)
    _cliente = ClienteWooFalso()
    return _cliente
