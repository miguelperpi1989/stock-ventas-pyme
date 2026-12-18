"""Aplicación web: rutas y permisos."""
import json
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.sessions import SessionMiddleware

from . import avisos, charts, config, reportes, services  # noqa: F401  (avisos registra su hook de stock)
from .db import get_db
from .export import respuesta
from .integraciones import ml, ml_sync, woo, woo_sync
from .models import CANAL_NOMBRE, CANALES, Config, MLPublicacion, Producto, Usuario, Venta, VentaItem
from .security import NecesitaLogin, autenticar, csrf_token, solo_duenio, usuario_actual, verificar_csrf

BASE = Path(__file__).parent
app = FastAPI(title="Brote", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=config.SECRET_KEY,
    https_only=config.SESSION_HTTPS_ONLY,
    same_site="lax",
    max_age=14 * 24 * 3600,
)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


# ------------------------------ filtros de plantilla ------------------------------
def pesos(n) -> str:
    return "$ " + f"{round(n or 0):,}".replace(",", ".")


def pesos_m(n) -> str:
    n = n or 0
    if n >= 1e6:
        return "$ " + f"{n / 1e6:.1f}".replace(".", ",") + " M"
    return pesos(n)


def fecha_corta(d: datetime) -> str:
    return d.strftime("%d/%m %H:%M")


templates.env.filters.update(pesos=pesos, pesos_m=pesos_m, fecha_corta=fecha_corta)
templates.env.globals.update(CANAL_NOMBRE=CANAL_NOMBRE, CANALES=CANALES)


def render(request: Request, nombre: str, user: Usuario | None, **ctx) -> HTMLResponse:
    ctx.update(
        user=user,
        es_duenio=bool(user and user.rol == "duenio"),
        csrf=csrf_token(request),
        flash=request.session.pop("flash", []),
        ruta=request.url.path,
    )
    return templates.TemplateResponse(request, nombre, ctx)


def avisar(request: Request, l1: str, l2: str = "") -> None:
    request.session["flash"] = request.session.get("flash", []) + [[l1, l2]]


@app.exception_handler(NecesitaLogin)
async def _login(request: Request, exc: NecesitaLogin):
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(HTTPException)
async def _http(request: Request, exc: HTTPException):
    if exc.status_code in (403, 404):
        r = render(request, "error.html", None, codigo=exc.status_code, mensaje=exc.detail)
        r.status_code = exc.status_code
        return r
    from fastapi.exception_handlers import http_exception_handler

    return await http_exception_handler(request, exc)


@app.get("/health")
def health():
    return {"ok": True}


# ----------------------------------- login -----------------------------------
@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return render(request, "login.html", None, error=None)


@app.post("/login", dependencies=[Depends(verificar_csrf)])
def login(request: Request, email: str = Form(""), password: str = Form(""), db: Session = Depends(get_db)):
    u = autenticar(db, email, password)
    if u is None:
        r = render(request, "login.html", None, error="Email o contraseña incorrectos.")
        r.status_code = 401
        return r
    request.session.clear()  # sesión nueva (evita fijación) con CSRF nuevo
    request.session["uid"] = u.id
    return RedirectResponse("/", status_code=303)


@app.post("/logout", dependencies=[Depends(verificar_csrf)])
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------------------------------- resumen ----------------------------------
@app.get("/", response_class=HTMLResponse)
def resumen(request: Request, user: Usuario = Depends(usuario_actual), db: Session = Depends(get_db)):
    r = reportes.resumen(db)
    dinero = user.rol == "duenio"
    clave = "pesos" if dinero else "unidades"
    nombres = [(c, CANAL_NOMBRE[c]) for c in CANALES]
    semanas = [{"etiqueta": s["etiqueta"], "valores": s[clave]} for s in r["semanas"]]
    rojo, amarillo = services.umbrales(db)
    return render(
        request, "resumen.html", user, r=r, rojo=rojo, amarillo=amarillo, tab="resumen",
        chart_semanas=charts.barras_semanas(semanas, nombres, dinero), semanas=semanas, nombres=nombres,
        chart_top=charts.barras_top(r["top"]), dinero=dinero,
    )


# --------------------------------- cargar venta ---------------------------------
def _productos(db: Session):
    return list(db.scalars(select(Producto).where(Producto.activo).order_by(Producto.id)))


def _form_cargar(request, user, db, *, valores=None, aviso=None, status=200):
    prods = _productos(db)
    stock = services.stock_actual(db)
    rojo, amarillo = services.umbrales(db)
    ritmo = services.ventas_por_dia(db)
    info = {}
    for p in prods:
        e = services.cobertura(stock.get(p.id, 0), ritmo.get(p.id, 0), rojo, amarillo)
        info[p.id] = {"stock": stock.get(p.id, 0), "estado": e, "precio": p.precio_lista}
    familias = list(dict.fromkeys(p.familia for p in prods))
    v = {"producto_id": "", "cantidad": 1, "canal": request.query_params.get("canal", "wa"),
         "precio": "", "cliente": ""}
    v.update(valores or {})
    if v["canal"] not in ("wa", "local"):
        v["canal"] = "wa"
    r = render(request, "cargar.html", user, prods=prods, familias=familias, info=info, v=v,
               aviso=aviso, tab="cargar")
    r.status_code = status
    return r


@app.get("/cargar", response_class=HTMLResponse)
def cargar_form(request: Request, user: Usuario = Depends(usuario_actual), db: Session = Depends(get_db)):
    return _form_cargar(request, user, db)


def _entero(txt: str, defecto: int | None = None) -> int | None:
    limpio = "".join(ch for ch in (txt or "") if ch.isdigit())
    return int(limpio) if limpio else defecto


@app.post("/cargar", dependencies=[Depends(verificar_csrf)])
def cargar(
    request: Request,
    producto_id: str = Form(""),
    cantidad: str = Form("1"),
    canal: str = Form("wa"),
    precio: str = Form(""),
    cliente: str = Form(""),
    forzar: str = Form(""),
    user: Usuario = Depends(usuario_actual),
    db: Session = Depends(get_db),
):
    valores = {"producto_id": producto_id, "cantidad": cantidad, "canal": canal, "precio": precio, "cliente": cliente}
    pid = _entero(producto_id)
    cant = _entero(cantidad, 1)
    if canal not in ("wa", "local"):  # ML y web entran solos (Etapas 1B/1C)
        return _form_cargar(request, user, db, valores=valores, aviso={"error": "Canal inválido."}, status=400)
    if not pid or not db.get(Producto, pid):
        return _form_cargar(request, user, db, valores=valores, aviso={"error": "Elegí un producto."}, status=400)
    if not cant or cant <= 0:
        return _form_cargar(request, user, db, valores=valores, aviso={"error": "La cantidad tiene que ser mayor a 0."}, status=400)
    items = [(pid, cant, _entero(precio))]
    if not forzar:
        falta = services.faltantes(db, items)
        if falta:
            p, pedido, hay = falta[0]
            return _form_cargar(
                request, user, db, valores=valores, status=200,
                aviso={"stock": f"Vas a vender {pedido} × {p.nombre} y en el sistema hay {hay}. "
                                "Revisá el conteo o guardá igual."},
            )
    try:
        venta, _ = services.registrar_venta(
            db, canal=canal, items=items, cliente=cliente, usuario_id=user.id
        )
    except services.ErrorNegocio as e:
        return _form_cargar(request, user, db, valores=valores, aviso={"error": str(e)}, status=400)
    p = db.get(Producto, pid)
    hay = services.stock_actual(db, pid)[pid]
    antes = hay + cant
    avisar(request, f"Venta guardada: {cant} × {p.nombre}", f"Stock {antes} → {hay}")
    return RedirectResponse(f"/cargar?canal={canal}", status_code=303)


# ------------------------------------- stock -------------------------------------
@app.get("/stock", response_class=HTMLResponse)
def stock(request: Request, fam: str = "", est: str = "", user: Usuario = Depends(usuario_actual),
          db: Session = Depends(get_db)):
    rojo, amarillo = services.umbrales(db)
    todas = list(dict.fromkeys(p.familia for p in _productos(db)))
    return render(request, "stock.html", user, filas=reportes.filas_stock(db, familia=fam, estado=est),
                  familias=todas, fam=fam, est=est, rojo=rojo, amarillo=amarillo, tab="stock")


@app.post("/stock/{producto_id}/fabricados", dependencies=[Depends(verificar_csrf)])
def fabricados(request: Request, producto_id: int, cantidad: str = Form(""),
               user: Usuario = Depends(usuario_actual), db: Session = Depends(get_db)):
    try:
        services.registrar_fabricacion(db, producto_id, _entero(cantidad, 0), user.id)
    except services.ErrorNegocio as e:
        avisar(request, str(e))
    else:
        p = db.get(Producto, producto_id)
        avisar(request, f"+{_entero(cantidad)} {p.nombre}", f"Stock ahora: {services.stock_actual(db, producto_id)[producto_id]}")
    return RedirectResponse("/stock", status_code=303)


@app.post("/stock/{producto_id}/conteo", dependencies=[Depends(verificar_csrf)])
def conteo(request: Request, producto_id: int, cantidad: str = Form(""),
           user: Usuario = Depends(usuario_actual), db: Session = Depends(get_db)):
    n = _entero(cantidad)
    try:
        if n is None:
            raise services.ErrorNegocio("Escribí el número contado.")
        antes = services.stock_actual(db, producto_id)[producto_id]
        dif = services.registrar_conteo(db, producto_id, n, user.id)
    except services.ErrorNegocio as e:
        avisar(request, str(e))
    else:
        p = db.get(Producto, producto_id)
        avisar(request, f"Conteo guardado: {p.nombre}",
               f"{antes} → {n}" + (f" (diferencia {dif:+d})" if dif else ""))
    return RedirectResponse("/stock", status_code=303)


# ------------------------------------- ventas -------------------------------------
def _fecha(txt: str) -> date | None:
    try:
        return date.fromisoformat(txt)
    except ValueError:
        return None


def _query_ventas(canal: str, estado: str, desde: str, hasta: str, producto: str):
    q = select(Venta).options(selectinload(Venta.items).selectinload(VentaItem.producto),
                              selectinload(Venta.usuario)).order_by(Venta.fecha.desc(), Venta.id.desc())
    if canal in CANALES:
        q = q.where(Venta.canal == canal)
    if estado in ("ok", "cancelada"):
        q = q.where(Venta.estado == estado)
    d, h = _fecha(desde), _fecha(hasta)
    if d:
        q = q.where(Venta.fecha >= datetime(d.year, d.month, d.day))
    if h:
        q = q.where(Venta.fecha < datetime(h.year, h.month, h.day) + timedelta(days=1))
    if (pid := _entero(producto)):
        q = q.where(Venta.id.in_(select(VentaItem.venta_id).where(VentaItem.producto_id == pid)))
    return q


@app.get("/ventas", response_class=HTMLResponse)
def ventas(request: Request, canal: str = "", estado: str = "", desde: str = "", hasta: str = "",
           producto: str = "", user: Usuario = Depends(usuario_actual), db: Session = Depends(get_db)):
    q = _query_ventas(canal, estado, desde, hasta, producto)
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    filas = list(db.scalars(q.limit(100)))
    return render(request, "ventas.html", user, ventas=filas, total=total, tab="ventas", productos=_productos(db),
                  f={"canal": canal, "estado": estado, "desde": desde, "hasta": hasta, "producto": producto})


@app.post("/ventas/{venta_id}/cancelar", dependencies=[Depends(verificar_csrf)])
def cancelar(request: Request, venta_id: int, user: Usuario = Depends(solo_duenio), db: Session = Depends(get_db)):
    try:
        hecho = services.cancelar_venta(db, venta_id, user.id)
    except services.ErrorNegocio as e:
        raise HTTPException(404, str(e))
    avisar(request, f"Venta #{venta_id} cancelada" if hecho else f"La venta #{venta_id} ya estaba cancelada",
           "El stock volvió a sumarse" if hecho else "")
    return RedirectResponse("/ventas", status_code=303)


# --------------------------------- Mercado Libre ---------------------------------
@app.post("/webhooks/ml")
def webhook_ml(
    payload: dict = Body(...),
    x_signature: str = Header(""),
    x_request_id: str = Header(""),
    db: Session = Depends(get_db),
):
    """Notificaciones de Mercado Libre (tópico orders_v2). Firma verificada; idempotente."""
    if payload.get("topic") != "orders_v2":
        return {"estado": "ignorada"}
    resource = str(payload.get("resource", ""))
    order_id = resource.rstrip("/").rsplit("/", 1)[-1]
    if not resource.startswith("/orders/") or not order_id.isdigit():
        raise HTTPException(400, "Notificación inválida.")
    if not ml.verificar_firma(config.ML_WEBHOOK_SECRET, x_signature, order_id, x_request_id):
        raise HTTPException(401, "Firma inválida.")
    mio = db.get(Config, "ml_user_id")
    if mio and str(payload.get("user_id", mio.valor)) != mio.valor:
        return {"estado": "ignorada"}  # es de otra cuenta
    try:
        orden = ml.cliente_actual(db).obtener_orden(order_id)
        return {"estado": ml_sync.procesar_orden(db, orden)}
    except ml.ErrorML as e:  # 503: Mercado Libre reintenta la notificación más tarde
        raise HTTPException(503, str(e))


# --------------------------------- WooCommerce ---------------------------------
@app.post("/webhooks/woo")
async def webhook_woo(
    request: Request,
    x_wc_webhook_signature: str = Header(""),
    x_wc_webhook_topic: str = Header(""),
    db: Session = Depends(get_db),
):
    """Pedidos de WooCommerce (order.created / order.updated). Firma verificada; idempotente."""
    cuerpo = await request.body()  # la firma es sobre el cuerpo crudo, antes de interpretarlo
    if not woo.verificar_firma(config.WOO_WEBHOOK_SECRET, x_wc_webhook_signature, cuerpo):
        raise HTTPException(401, "Firma inválida.")
    if x_wc_webhook_topic not in ("order.created", "order.updated"):
        return {"estado": "ignorada"}  # incluye el ping que manda WooCommerce al crear el webhook
    try:
        orden = json.loads(cuerpo)
        if not isinstance(orden, dict) or "id" not in orden:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Pedido inválido.")
    try:
        return {"estado": woo_sync.procesar_orden(db, orden)}
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "Pedido inválido.")


@app.get("/ml", response_class=HTMLResponse)
def ml_pantalla(request: Request, user: Usuario = Depends(solo_duenio), db: Session = Depends(get_db)):
    pubs = list(db.scalars(select(MLPublicacion).order_by(MLPublicacion.producto_id.is_not(None), MLPublicacion.item_id)))
    return render(request, "ml.html", user, pubs=pubs, productos=_productos(db), tab="ml",
                  modo=config.ML_MODO, conectado=ml.conectado(db), pendientes=ml_sync.cantidad_pendientes(db))


@app.post("/ml/conectar", dependencies=[Depends(verificar_csrf)])
def ml_conectar(request: Request, user: Usuario = Depends(solo_duenio), db: Session = Depends(get_db)):
    state = request.session["ml_state"] = secrets.token_urlsafe(16)
    try:
        return RedirectResponse(ml.cliente_actual(db).url_autorizacion(state), status_code=303)
    except ml.ErrorML as e:
        avisar(request, str(e))
        return RedirectResponse("/ml", status_code=303)


@app.get("/ml/callback")
def ml_callback(request: Request, code: str = "", state: str = "", user: Usuario = Depends(solo_duenio),
                db: Session = Depends(get_db)):
    esperado = request.session.pop("ml_state", None)
    if not esperado or not secrets.compare_digest(esperado, state):
        raise HTTPException(403, "La conexión con Mercado Libre venció. Probá de nuevo.")
    try:
        ml.guardar_tokens(db, ml.cliente_actual(db).intercambiar_codigo(code))
    except ml.ErrorML as e:
        avisar(request, "No se pudo conectar con Mercado Libre", str(e))
    else:
        avisar(request, "Mercado Libre conectado", "Los tokens se guardaron cifrados.")
    return RedirectResponse("/ml", status_code=303)


@app.post("/ml/importar", dependencies=[Depends(verificar_csrf)])
def ml_importar(request: Request, user: Usuario = Depends(solo_duenio), db: Session = Depends(get_db)):
    try:
        total, sin = ml_sync.importar_publicaciones(db, ml.cliente_actual(db))
    except ml.ErrorML as e:
        avisar(request, "No se pudieron traer las publicaciones", str(e))
    else:
        avisar(request, f"{total} publicaciones", f"{sin} sin producto" if sin else "Todas vinculadas")
    return RedirectResponse("/ml", status_code=303)


@app.post("/ml/sincronizar", dependencies=[Depends(verificar_csrf)])
def ml_sincronizar(request: Request, user: Usuario = Depends(solo_duenio), db: Session = Depends(get_db)):
    try:
        n = ml_sync.sincronizar_todo(db)
    except ml.ErrorML as e:
        avisar(request, "No se pudo sincronizar", str(e))
    else:
        avisar(request, f"Stock publicado en {n} publicaciones")
    return RedirectResponse("/ml", status_code=303)


@app.post("/ml/pendientes", dependencies=[Depends(verificar_csrf)])
def ml_pendientes(request: Request, user: Usuario = Depends(solo_duenio), db: Session = Depends(get_db)):
    res = ml_sync.reprocesar_pendientes(db)
    avisar(request, "Órdenes reprocesadas", ", ".join(f"{n} {k}" for k, n in res.items()) or "No había pendientes")
    return RedirectResponse("/ml", status_code=303)


@app.post("/ml/{pub_id}/mapear", dependencies=[Depends(verificar_csrf)])
def ml_mapear(request: Request, pub_id: int, producto_id: str = Form(""), user: Usuario = Depends(solo_duenio),
              db: Session = Depends(get_db)):
    try:
        pub = ml_sync.mapear(db, pub_id, _entero(producto_id))
    except services.ErrorNegocio as e:
        avisar(request, str(e))
        return RedirectResponse("/ml", status_code=303)
    if pub.producto_id is None:
        avisar(request, f"{pub.item_id} desvinculada")
        return RedirectResponse("/ml", status_code=303)
    detalle = []
    reproc = ml_sync.reprocesar_pendientes(db)
    if reproc.get("creada"):
        detalle.append(f"{reproc['creada']} orden(es) pendientes pasaron a ventas")
    try:
        ml_sync.sincronizar_producto(db, pub.producto_id)
    except ml.ErrorML as e:
        detalle.append(f"No se pudo publicar el stock: {e}")
    avisar(request, f"{pub.item_id} vinculada", " · ".join(detalle))
    return RedirectResponse("/ml", status_code=303)


# ------------------------------------ exportar ------------------------------------
def _formato(f: str) -> str:
    return "xlsx" if f == "xlsx" else "csv"


@app.get("/export/ventas.{formato}")
def export_ventas(formato: str, canal: str = "", estado: str = "", desde: str = "", hasta: str = "",
                  producto: str = "", user: Usuario = Depends(solo_duenio), db: Session = Depends(get_db)):
    filas = []
    for v in db.scalars(_query_ventas(canal, estado, desde, hasta, producto)):
        for it in v.items:
            filas.append([v.id, v.fecha.strftime("%Y-%m-%d %H:%M"), CANAL_NOMBRE[v.canal], v.cliente,
                          it.producto.sku, it.producto.nombre, it.cantidad, it.precio_unit,
                          it.cantidad * it.precio_unit, v.estado, v.usuario.nombre if v.usuario else "automático",
                          v.externo_id])
    enc = ["venta", "fecha", "canal", "cliente", "sku", "producto", "cantidad", "precio_unit", "subtotal",
           "estado", "cargo", "id_externo"]
    return respuesta("ventas", enc, filas, _formato(formato))


@app.get("/export/stock.{formato}")
def export_stock(formato: str, user: Usuario = Depends(usuario_actual), db: Session = Depends(get_db)):
    dinero = user.rol == "duenio"  # el rol local no ve el valor del stock
    enc = ["sku", "producto", "familia", "stock", "vende_por_mes", "dias_de_stock", "estado"]
    if dinero:
        enc += ["precio_lista", "valor_en_stock"]
    filas = []
    for f in reportes.filas_stock(db):
        p, e = f["p"], f["e"]
        fila = [p.sku, p.nombre, p.familia, f["stock"], round(f["por_mes"], 1),
                None if e.dias is None else round(e.dias, 1), e.label]
        if dinero:
            fila += [p.precio_lista, f["valor"]]
        filas.append(fila)
    return respuesta("stock", enc, filas, _formato(formato))
