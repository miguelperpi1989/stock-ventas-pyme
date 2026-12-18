"""Mercado Libre: clientes (real y simulador), tokens cifrados y firma del webhook.

Los dos clientes tienen la misma interfaz (`ClienteML`), así que el resto del sistema no sabe
cuál está usando. Por defecto (`ML_MODO=simulador`) se usa `ClienteMLFalso`: nada sale a internet.
"""
import base64
import hashlib
import hmac
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from .. import config
from ..models import Config

API = "https://api.mercadolibre.com"
AUTH = "https://auth.mercadolibre.com.ar/authorization"


class ErrorML(Exception):
    """Falla al hablar con Mercado Libre (red, token, respuesta de error)."""


# ------------------------------- cifrado de tokens -------------------------------
def _fernet() -> Fernet:
    base = (config.ML_CRYPT_KEY or config.SECRET_KEY).encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(base).digest()))


def cifrar(texto: str) -> str:
    return _fernet().encrypt(texto.encode()).decode()


def descifrar(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ErrorML("No se pudo descifrar el token guardado (¿cambió la clave?).") from e


def _set(db: Session, clave: str, valor: str) -> None:
    c = db.get(Config, clave)
    if c is None:
        db.add(Config(clave=clave, valor=valor))
    else:
        c.valor = valor


def guardar_tokens(db: Session, tokens: dict) -> None:
    """Guarda access y refresh token CIFRADOS en la tabla config."""
    _set(db, "ml_access_token", cifrar(tokens["access_token"]))
    _set(db, "ml_refresh_token", cifrar(tokens["refresh_token"]))
    expira = datetime.now(timezone.utc) + timedelta(seconds=int(tokens.get("expires_in", 21600)))
    _set(db, "ml_expira", expira.isoformat())
    if tokens.get("user_id") is not None:
        _set(db, "ml_user_id", str(tokens["user_id"]))
    db.commit()


def leer_tokens(db: Session) -> dict | None:
    acc, ref, exp = (db.get(Config, k) for k in ("ml_access_token", "ml_refresh_token", "ml_expira"))
    if not (acc and ref and exp):
        return None
    uid = db.get(Config, "ml_user_id")
    return {
        "access_token": descifrar(acc.valor),
        "refresh_token": descifrar(ref.valor),
        "expira": datetime.fromisoformat(exp.valor),
        "user_id": uid.valor if uid else None,
    }


def conectado(db: Session) -> bool:
    return db.get(Config, "ml_access_token") is not None


def token_valido(db: Session, cliente: "ClienteML") -> str:
    """Access token vigente; si está por vencer usa el refresh token y guarda el nuevo par."""
    t = leer_tokens(db)
    if t is None:
        raise ErrorML("Mercado Libre no está conectado.")
    if t["expira"] - timedelta(seconds=120) <= datetime.now(timezone.utc):
        guardar_tokens(db, cliente.refrescar(t["refresh_token"]))
        t = leer_tokens(db)
    return t["access_token"]


# ------------------------------- firma del webhook -------------------------------
def firmar(secreto: str, order_id: str, request_id: str, ts: str) -> str:
    manifiesto = f"id:{order_id};request-id:{request_id};ts:{ts};"
    return hmac.new(secreto.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()


def verificar_firma(secreto: str, cabecera: str, order_id: str, request_id: str) -> bool:
    """`cabecera` = valor de x-signature: "ts=...,v1=...". Sin secreto configurado nada pasa."""
    if not secreto or not cabecera:
        return False
    partes = {}
    for p in cabecera.split(","):
        if "=" in p:
            k, v = p.strip().split("=", 1)
            partes[k] = v
    ts, v1 = partes.get("ts"), partes.get("v1")
    if not ts or not v1:
        return False
    return hmac.compare_digest(firmar(secreto, order_id, request_id, ts), v1)


# ------------------------------ forma de los datos ------------------------------
def normalizar_publicacion(item: dict) -> dict:
    """Publicación de la API → los datos que nos interesan."""
    sku = item.get("seller_custom_field") or next(
        (a.get("value_name") for a in item.get("attributes") or [] if a.get("id") == "SELLER_SKU"), None
    )
    return {
        "item_id": item["id"],
        "titulo": item.get("title", ""),
        "sku": sku,
        "estado": item.get("status", "active"),
        "cantidad": item.get("available_quantity"),
        "tiene_variantes": bool(item.get("variations")),
        "es_full": (item.get("shipping") or {}).get("logistic_type") == "fulfillment",
    }


def item_ml(item_id, titulo, sku=None, cantidad=0, variantes=False, full=False, estado="active") -> dict:
    """Publicación con la forma de la API de Mercado Libre (para el simulador y los tests)."""
    return {
        "id": item_id,
        "title": titulo,
        "seller_custom_field": sku,
        "status": estado,
        "available_quantity": cantidad,
        "variations": [{"id": 1}, {"id": 2}] if variantes else [],
        "shipping": {"logistic_type": "fulfillment" if full else "xd_drop_off"},
    }


def orden_ml(order_id, items, status="paid", comprador="COMPRADOR_PRUEBA", fecha=None) -> dict:
    """Orden con la forma de la API. `items` = [(item_id, cantidad, precio_unit, sku | None)]."""
    fecha = fecha or datetime.now(config.TZ).isoformat(timespec="seconds")
    return {
        "id": order_id,
        "status": status,
        "date_created": fecha,
        "buyer": {"id": 1, "nickname": comprador},
        "total_amount": sum(c * p for _, c, p, *_ in items),
        "order_items": [
            {
                "item": {"id": i, "title": f"Publicación {i}", "seller_sku": (r[0] if r else None)},
                "quantity": c,
                "unit_price": p,
            }
            for i, c, p, *r in items
        ],
    }


# ----------------------------------- clientes -----------------------------------
class ClienteML(ABC):
    @abstractmethod
    def url_autorizacion(self, state: str) -> str: ...

    @abstractmethod
    def intercambiar_codigo(self, code: str) -> dict: ...

    @abstractmethod
    def refrescar(self, refresh_token: str) -> dict: ...

    @abstractmethod
    def obtener_orden(self, order_id: str) -> dict: ...

    @abstractmethod
    def listar_publicaciones(self) -> list[dict]: ...

    @abstractmethod
    def actualizar_stock(self, item_id: str, cantidad: int) -> None: ...


class ClienteMLReal(ClienteML):
    """API real de Mercado Libre. Nunca se usa en desarrollo ni en los tests (salvo con transporte falso)."""

    def __init__(self, token_fn=None, app_id="", app_secret="", redirect_uri="", base_url=API, transport=None):
        self.token_fn = token_fn
        self.app_id, self.app_secret, self.redirect_uri = app_id, app_secret, redirect_uri
        self._http = httpx.Client(base_url=base_url, timeout=15, transport=transport)

    def _pedir(self, metodo: str, ruta: str, *, auth: bool = True, **kw):
        headers = {"Accept": "application/json"}
        if auth:
            if self.token_fn is None:
                raise ErrorML("Mercado Libre no está conectado.")
            headers["Authorization"] = f"Bearer {self.token_fn()}"
        try:
            r = self._http.request(metodo, ruta, headers=headers, **kw)
        except httpx.HTTPError as e:
            raise ErrorML(f"Error de red con Mercado Libre: {e}") from e
        if r.status_code >= 400:
            raise ErrorML(f"Mercado Libre respondió {r.status_code}: {r.text[:200]}")
        return r.json()

    def url_autorizacion(self, state: str) -> str:
        return AUTH + "?" + urlencode(
            {"response_type": "code", "client_id": self.app_id, "redirect_uri": self.redirect_uri, "state": state}
        )

    def _token(self, **datos) -> dict:
        datos.update(client_id=self.app_id, client_secret=self.app_secret)
        return self._pedir("POST", "/oauth/token", auth=False, data=datos)

    def intercambiar_codigo(self, code: str) -> dict:
        return self._token(grant_type="authorization_code", code=code, redirect_uri=self.redirect_uri)

    def refrescar(self, refresh_token: str) -> dict:
        return self._token(grant_type="refresh_token", refresh_token=refresh_token)

    def obtener_orden(self, order_id: str) -> dict:
        return self._pedir("GET", f"/orders/{order_id}")

    def listar_publicaciones(self) -> list[dict]:
        uid = self._pedir("GET", "/users/me")["id"]
        ids: list[str] = []
        while True:
            r = self._pedir("GET", f"/users/{uid}/items/search", params={"limit": 50, "offset": len(ids)})
            lote = r.get("results", [])
            ids += lote
            if not lote or len(ids) >= r.get("paging", {}).get("total", 0):
                break
        items = []
        for i in range(0, len(ids), 20):
            r = self._pedir("GET", "/items", params={"ids": ",".join(ids[i : i + 20])})
            items += [x["body"] for x in r if x.get("code") == 200]
        return items

    def actualizar_stock(self, item_id: str, cantidad: int) -> None:
        self._pedir("PUT", f"/items/{item_id}", json={"available_quantity": int(cantidad)})


class ClienteMLFalso(ClienteML):
    """Simulador local: guarda publicaciones y órdenes en memoria y anota lo que se le pide."""

    def __init__(self):
        self.publicaciones: dict[str, dict] = {}
        self.ordenes: dict[str, dict] = {}
        self.llamadas: list[tuple[str, int]] = []  # actualizar_stock(item_id, cantidad)
        self.falla = False  # para probar errores: todo pedido lanza ErrorML

    def agregar_publicacion(self, item: dict) -> dict:
        self.publicaciones[item["id"]] = item
        return item

    def agregar_orden(self, orden: dict) -> dict:
        self.ordenes[str(orden["id"])] = orden
        return orden

    def _chequear(self) -> None:
        if self.falla:
            raise ErrorML("Simulador: falla forzada.")

    def url_autorizacion(self, state: str) -> str:
        return "/ml/callback?" + urlencode({"code": "SIMULADOR", "state": state})

    def intercambiar_codigo(self, code: str) -> dict:
        if code != "SIMULADOR":
            raise ErrorML("Código de autorización inválido.")
        return {"access_token": "sim-access", "refresh_token": "sim-refresh", "expires_in": 21600, "user_id": 1}

    def refrescar(self, refresh_token: str) -> dict:
        return {"access_token": "sim-access-2", "refresh_token": "sim-refresh-2", "expires_in": 21600, "user_id": 1}

    def obtener_orden(self, order_id: str) -> dict:
        self._chequear()
        try:
            return self.ordenes[str(order_id)]
        except KeyError:
            raise ErrorML(f"Simulador: la orden {order_id} no existe.") from None

    def listar_publicaciones(self) -> list[dict]:
        self._chequear()
        return list(self.publicaciones.values())

    def actualizar_stock(self, item_id: str, cantidad: int) -> None:
        self._chequear()
        if item_id not in self.publicaciones:
            raise ErrorML(f"Simulador: la publicación {item_id} no existe.")
        self.publicaciones[item_id]["available_quantity"] = int(cantidad)
        self.llamadas.append((item_id, int(cantidad)))

    @classmethod
    def demo(cls) -> "ClienteMLFalso":
        """Publicaciones de ejemplo sobre el catálogo: una repetida, una con variantes y una Full."""
        from ..catalogo import CATALOGO

        c = cls()
        for n, (sku, nombre, *_) in enumerate(CATALOGO[:6]):
            c.agregar_publicacion(item_ml(f"MLA90000{n}", f"{nombre} Panel LED Cultivo", sku, cantidad=5))
        c.agregar_publicacion(item_ml("MLA910000", f"{CATALOGO[0][1]} (publicación 2)", CATALOGO[0][0], cantidad=5))
        c.agregar_publicacion(item_ml("MLA920000", f"{CATALOGO[6][1]} con variantes", CATALOGO[6][0], variantes=True))
        c.agregar_publicacion(item_ml("MLA930000", f"{CATALOGO[7][1]} Full", CATALOGO[7][0], cantidad=3, full=True))
        return c


# --------------------------- cliente en uso (intercambiable) ---------------------------
_cliente: ClienteML | None = None


def usar_cliente(cliente: ClienteML | None) -> None:
    """Fija el cliente que usa todo el sistema (los tests ponen uno falso propio)."""
    global _cliente
    _cliente = cliente


def cliente_actual(db: Session | None = None) -> ClienteML:
    global _cliente
    if _cliente is not None:
        return _cliente
    if config.ML_MODO == "real":
        if db is None:
            raise ErrorML("Hace falta la base de datos para leer los tokens.")
        c = ClienteMLReal(app_id=config.ML_APP_ID, app_secret=config.ML_APP_SECRET, redirect_uri=config.ML_REDIRECT_URI)
        c.token_fn = lambda: token_valido(db, c)
        return c
    _cliente = ClienteMLFalso.demo()
    return _cliente
