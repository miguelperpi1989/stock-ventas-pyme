"""Contraseñas (argon2), sesión y CSRF."""
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import Usuario

_ph = PasswordHasher()
_DUMMY = _ph.hash("no-existe")


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verificar_password(hash_: str, pw: str) -> bool:
    try:
        return _ph.verify(hash_, pw)
    except (VerificationError, InvalidHashError):
        return False


def autenticar(db: Session, email: str, password: str) -> Usuario | None:
    u = db.scalar(select(Usuario).where(Usuario.email == email.strip().lower()))
    if u is None:
        verificar_password(_DUMMY, password)  # mismo costo, no revela si el mail existe
        return None
    return u if verificar_password(u.hash_password, password) else None


class NecesitaLogin(Exception):
    pass


def usuario_actual(request: Request, db: Session = Depends(get_db)) -> Usuario:
    uid = request.session.get("uid")
    u = db.get(Usuario, uid) if uid else None
    if u is None:
        request.session.clear()
        raise NecesitaLogin()
    return u


def solo_duenio(u: Usuario = Depends(usuario_actual)) -> Usuario:
    if u.rol != "duenio":
        raise HTTPException(403, "Esta sección es solo para el dueño.")
    return u


# ----------------------------------- CSRF -----------------------------------
def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = request.session["csrf"] = secrets.token_urlsafe(32)
    return tok


async def verificar_csrf(request: Request) -> None:
    """Dependencia para todo POST: el campo `csrf` debe coincidir con el de la sesión."""
    esperado = request.session.get("csrf")
    form = await request.form()
    recibido = form.get("csrf")
    if not esperado or not isinstance(recibido, str) or not secrets.compare_digest(esperado, recibido):
        raise HTTPException(403, "Formulario vencido o inválido. Recargá la página e intentá de nuevo.")
