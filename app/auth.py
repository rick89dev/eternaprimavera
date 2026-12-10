"""Contraseñas (PBKDF2, solo librería estándar) y sesiones.

Dos accesos separados en la misma cookie firmada:
- cliente ("uid"): /cuenta/entrar, para comprar y ver sus pedidos; nunca da acceso al admin;
- administrador ("admin_uid"): /admin/entrar (o la ruta secreta), dura ADMIN_HORAS sin uso y se cierra aparte.
Una cuenta de administrador no entra por el acceso de clientes.
"""
import hashlib
import hmac
import secrets
import time

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .db import Usuario

ITERACIONES = 260_000


def hashear(clave: str) -> str:
    sal = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", clave.encode(), sal.encode(), ITERACIONES).hex()
    return f"pbkdf2${ITERACIONES}${sal}${h}"


def verificar(clave: str, guardada: str) -> bool:
    try:
        _, it, sal, h = guardada.split("$")
        prueba = hashlib.pbkdf2_hmac("sha256", clave.encode(), sal.encode(), int(it)).hex()
        return hmac.compare_digest(prueba, h)
    except ValueError:
        return False


ADMIN_HORAS = 12   # la sesión de admin se cierra sola tras este tiempo sin usarla


def usuario_actual(request: Request, db: Session) -> Usuario | None:
    """Cliente con sesión iniciada en la tienda (nunca un administrador)."""
    uid = request.session.get("uid")
    if not uid:
        return None
    u = db.get(Usuario, uid)
    if not u or not u.activo or u.es_admin:
        request.session.pop("uid", None)
        return None
    return u


def admin_actual(request: Request, db: Session) -> Usuario | None:
    """Administrador con sesión de admin vigente (se renueva con cada uso)."""
    uid, desde = request.session.get("admin_uid"), request.session.get("admin_t", 0)
    if not uid:
        return None
    ahora = int(time.time())
    u = db.get(Usuario, uid)
    if not u or not u.activo or not u.es_admin or ahora - int(desde or 0) > ADMIN_HORAS * 3600:
        cerrar_admin(request)
        return None
    if ahora - int(desde or 0) > 300:   # no reescribir la cookie en cada clic
        request.session["admin_t"] = ahora
    return u


def abrir_admin(request: Request, u: Usuario) -> None:
    request.session["admin_uid"], request.session["admin_t"] = u.id, int(time.time())


def cerrar_admin(request: Request) -> None:
    request.session.pop("admin_uid", None)
    request.session.pop("admin_t", None)


def es_admin_configurado(email: str) -> bool:
    """Correo en ADMINS del .env: puede volverse administrador al entrar por el acceso de admin."""
    return email.lower() in {e.strip().lower() for e in config.ADMINS.split(",") if e.strip()}


def rol_inicial(db: Session, email: str) -> str:
    """
    Quién nace administrador:
    - si REYBASAR_ADMINS tiene correos, solo esos;
    - si está vacío, el PRIMER usuario que se registra (para arrancar).
    Después, un admin da de alta a otros desde Admin > Usuarios.
    """
    lista = {e.strip().lower() for e in config.ADMINS.split(",") if e.strip()}
    if lista:
        return "admin" if email.lower() in lista else "cliente"
    hay_admin = db.scalar(select(func.count()).select_from(Usuario).where(Usuario.rol == "admin"))
    return "cliente" if hay_admin else "admin"
