# Brote · Sistema de stock y ventas para una pyme

**Aplicación web para que un pequeño fabricante y vendedor de equipos de cultivo indoor lleve su stock y sus ventas en un solo lugar, con ventas de Mercado Libre y de la tienda online que entran solas.**

`Python` · `FastAPI` · `SQLAlchemy` · `Alembic` · `SQLite / PostgreSQL` · `httpx` · `pytest` · `OAuth 2.0` · `Webhooks`

> **Brote** es una marca ficticia. El catálogo, los precios, los clientes y las ventas de la demo son inventados.

## El problema

Una pyme que vende por cuatro canales (Mercado Libre, WhatsApp, local y tienda web) suele llevar el stock en una planilla que se actualiza a mano. Eso trae ventas de productos sin stock, publicaciones desactualizadas y ninguna visibilidad sobre qué reponer.

## Qué hace

- **Stock como suma de movimientos.** No se guarda un número suelto: cada venta, cancelación, fabricación o conteo físico es un movimiento, y el stock se calcula. Así siempre se puede auditar de dónde salió un valor.
- **Semáforo de reposición.** Cada producto se clasifica en rojo, amarillo o verde según los días de stock que le quedan al ritmo de venta actual.
- **Integración con Mercado Libre.** Conexión OAuth 2.0 con tokens cifrados, recepción de órdenes por webhook con firma HMAC verificada, mapeo de publicaciones a productos y actualización automática del stock publicado.
- **Integración con WooCommerce.** Los pedidos de la tienda online entran por webhook firmado y el stock se puede sincronizar hacia la tienda.
- **Dos roles con permisos reales.** El dueño ve todo; el empleado del local carga ventas y cuenta stock, pero el servidor nunca le envía montos, totales ni valores (no se ocultan con CSS: no se envían).
- **Reportes y avisos.** Resumen semanal (ventas por canal, top 5 y qué reponer) y aviso inmediato cuando un producto pasa a rojo, por consola o correo.
- **Exportación** de ventas y stock a CSV (compatible con Excel en español) y XLSX.

## Decisiones técnicas

| Problema | Solución |
|---|---|
| Un webhook puede llegar dos veces | **Idempotencia:** cada venta externa tiene una clave única `(canal, id_externo)`. Una orden repetida devuelve la venta existente sin tocar el stock. |
| Cancelar no debe borrar historia | La venta se marca como cancelada y se agregan movimientos de devolución. Cancelar dos veces no devuelve el stock dos veces. |
| Una orden con un producto sin vincular | No se pierde ni se registra a medias: queda pendiente y se procesa sola cuando se vincula el producto. |
| Si Mercado Libre no responde | La venta se guarda igual y el error queda visible. El webhook responde 503 para que Mercado Libre reintente. |
| Seguridad | Contraseñas con argon2, sesión firmada, protección CSRF en todos los formularios, webhooks que rechazan todo si no hay secreto configurado. |
| Probar sin cuentas reales | Clientes intercambiables: un simulador en memoria para Mercado Libre y WooCommerce (por defecto) y un cliente real con httpx. |

## Estructura

```
├── app/
│   ├── main.py              Rutas y pantallas (FastAPI + Jinja2)
│   ├── models.py            Modelo de datos (SQLAlchemy)
│   ├── services.py          Reglas de negocio: ventas, cancelaciones, stock
│   ├── reportes.py          Métricas, semáforo y resúmenes
│   ├── charts.py            Gráficos SVG generados en el servidor
│   ├── security.py          Login, roles y CSRF
│   ├── avisos.py            Resumen semanal y avisos de reposición
│   ├── export.py            CSV y XLSX
│   └── integraciones/       Mercado Libre y WooCommerce (cliente real y simulador)
├── migrations/              Migraciones de Alembic
├── tests/                   104 pruebas con pytest
└── DEPLOY.md                Pasos para producción con PostgreSQL
```

## Cómo correrlo

Requiere Python 3.12.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.ejemplo .env
sh correr.sh          # migraciones, catálogo de ejemplo, 90 días de ventas inventadas y servidor en http://localhost:8000
```

Usuarios de prueba (solo para desarrollo):

| Rol | Email | Contraseña |
|---|---|---|
| Dueño | `duenio@brote.test` | `duenio-prueba-1` |
| Local | `local@brote.test` | `local-prueba-1` |

Pruebas:

```bash
.venv/bin/pytest      # 104 pruebas, sin acceso a internet
```

## Estado

- **Hecho:** núcleo de stock y ventas, Mercado Libre y WooCommerce contra simuladores, reportes y avisos.
- **Pendiente:** probar las integraciones contra las APIs reales, avisos por WhatsApp o Telegram, gestión de insumos e importaciones, y control de márgenes.

## Sobre el desarrollo

El proyecto se desarrolló con asistencia de IA (Claude Code). El relevamiento del problema, los requisitos, las reglas de negocio y las decisiones de diseño son del autor; la mayor parte del código se escribió con asistencia del modelo y se validó con pruebas automáticas.

## Autor

**Miguel Perpiñá** · Estudiante de Ciencia de Datos · Rosario, Argentina
