"""Configuración por variables de entorno (ver .env.ejemplo)."""
import os
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./brote.db")
SECRET_KEY = os.getenv("SECRET_KEY", "clave-solo-para-desarrollo-cambiar-en-produccion")
SESSION_HTTPS_ONLY = os.getenv("SESSION_HTTPS_ONLY", "0") == "1"
TZ_NAME = os.getenv("TZ_NAME", "America/Argentina/Buenos_Aires")

# Mercado Libre (Etapa 1B). Por defecto todo corre contra el simulador local.
ML_MODO = os.getenv("ML_MODO", "simulador")  # "simulador" | "real"
ML_APP_ID = os.getenv("ML_APP_ID", "")
ML_APP_SECRET = os.getenv("ML_APP_SECRET", "")
ML_REDIRECT_URI = os.getenv("ML_REDIRECT_URI", "http://localhost:8000/ml/callback")
ML_WEBHOOK_SECRET = os.getenv("ML_WEBHOOK_SECRET", "")  # vacío = el webhook rechaza todo
ML_CRYPT_KEY = os.getenv("ML_CRYPT_KEY", "")  # si falta, se deriva de SECRET_KEY

# WooCommerce (Etapa 1C). Por defecto todo corre contra el simulador local.
WOO_MODO = os.getenv("WOO_MODO", "simulador")  # "simulador" | "real"
WOO_URL = os.getenv("WOO_URL", "")  # https://tienda.ejemplo
WOO_KEY = os.getenv("WOO_KEY", "")  # consumer key de la API REST
WOO_SECRET = os.getenv("WOO_SECRET", "")  # consumer secret de la API REST
WOO_WEBHOOK_SECRET = os.getenv("WOO_WEBHOOK_SECRET", "")  # vacío = el webhook rechaza todo
WOO_SYNC_STOCK = os.getenv("WOO_SYNC_STOCK", "0") == "1"  # opcional: publicar el stock en la tienda

# Avisos (Etapa 1D). Por defecto salen por consola; "email" usa SMTP.
AVISOS_MODO = os.getenv("AVISOS_MODO", "consola")  # "consola" | "email"
AVISOS_DESTINO = os.getenv("AVISOS_DESTINO", "")
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PUERTO = int(os.getenv("SMTP_PUERTO", "587"))
SMTP_USUARIO = os.getenv("SMTP_USUARIO", "")
SMTP_CLAVE = os.getenv("SMTP_CLAVE", "")
SMTP_DESDE = os.getenv("SMTP_DESDE", "")
SMTP_TLS = os.getenv("SMTP_TLS", "1") == "1"

# Umbrales por defecto (se guardan en la tabla config al sembrar)
DIAS_ROJO = 15
DIAS_AMARILLO = 30

try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo(TZ_NAME)
except Exception:  # sin base de zonas horarias: Argentina es UTC-3 todo el año
    TZ = timezone(timedelta(hours=-3))


def ahora() -> datetime:
    """Hora local de Argentina, sin zona (así se guarda en la base)."""
    return datetime.now(TZ).replace(tzinfo=None, microsecond=0)
