# Pasar Brote a producción (con PostgreSQL)

Pasos para llevar el sistema a producción. El proyecto se ejecuta en local con simuladores: no hay cuentas creadas ni despliegue hecho.

## 1. Dónde correrlo
Cualquier servidor o servicio que corra Python 3.12 y tenga PostgreSQL (un VPS, Railway, Render, etc.). Se contrata con la cuenta del negocio. Tiene que tener HTTPS (certificado propio o el que da el servicio).

## 2. Base de datos
1. Crear una base PostgreSQL `brote` y un usuario con permisos sobre ella.
2. En `.env`: `DATABASE_URL=postgresql+psycopg://usuario:clave@host/brote`.
3. Instalar el driver: `pip install "psycopg[binary]"` (no está en `requirements.txt`, porque en desarrollo se usa SQLite).
4. Crear las tablas: `.venv/bin/alembic upgrade head`.
5. **No** correr el seed de demo en producción (carga ventas inventadas). Cargar solo el catálogo y los usuarios reales; el seed (`app/seed.py`) tiene `sembrar_base` para eso.
6. Pasar los datos de SQLite a PostgreSQL solo si ya se cargó algo real (hay que exportar e importar a mano; las ventas de demo se descartan).

## 3. Variables de entorno (`.env`, ver `.env.ejemplo`)
- `SECRET_KEY`: cadena larga y aleatoria (distinta de la de desarrollo).
- `SESSION_HTTPS_ONLY=1`.
- `ML_MODO=real`, `ML_APP_ID`, `ML_APP_SECRET`, `ML_REDIRECT_URI` (URL pública + `/ml/callback`), `ML_WEBHOOK_SECRET`, `ML_CRYPT_KEY`.
- `WOO_MODO=real`, `WOO_URL`, `WOO_KEY`, `WOO_SECRET`, `WOO_WEBHOOK_SECRET`; `WOO_SYNC_STOCK=1` si se quiere publicar el stock.
- `AVISOS_MODO=email`, `AVISOS_DESTINO`, `SMTP_HOST`, `SMTP_PUERTO`, `SMTP_USUARIO`, `SMTP_CLAVE`, `SMTP_DESDE`.
- Nunca subir `.env` a git.

## 4. Usuarios
Cambiar las contraseñas de prueba del README antes de abrir el sistema: crear los usuarios reales (dueño y local) y borrar los `@brote.test`.

## 5. Levantar la app
```sh
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Detrás de un proxy con HTTPS (nginx, Caddy o el del servicio). Mantenerla viva con systemd o el supervisor del servicio.

## 6. Resumen semanal (lunes 9 h) con cron
No hay scheduler instalado en la app. Se programa con cron del servidor (con la zona horaria de Argentina):
```cron
CRON_TZ=America/Argentina/Buenos_Aires
0 9 * * 1  cd /ruta/a/brote && .venv/bin/python -m app.avisos semanal
```
Con `AVISOS_MODO=consola` el resumen se imprime en la salida de cron; con `AVISOS_MODO=email` se manda por SMTP.

El aviso de producto en rojo es inmediato: sale solo cuando cambia el stock (venta, conteo, fabricación). Como respaldo se puede revisar todo cada tanto:
```cron
0 * * * *  cd /ruta/a/brote && .venv/bin/python -m app.avisos rojos
```
Cada producto se avisa una sola vez hasta que sale del rojo.

## 7. Mercado Libre y WooCommerce
- Mercado Libre: registrar la app en developers.mercadolibre.com.ar con la cuenta del negocio, cargar la URL de redirección y la de notificaciones (`https://TU-DOMINIO/webhooks/ml`, tópico `orders_v2`), y conectar desde la pantalla "Mercado Libre". Confirmar el formato de firma contra la documentación vigente.
- WooCommerce: crear en la tienda el webhook `order.created` y `order.updated` hacia `https://TU-DOMINIO/webhooks/woo` con el mismo secreto que `WOO_WEBHOOK_SECRET`, y generar las claves de la API REST.

## 8. Copias de seguridad
Programar `pg_dump` diario de la base y guardarlo fuera del servidor.
