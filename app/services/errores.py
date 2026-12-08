"""Errores de negocio que lanzan los servicios.

Los servicios no conocen HTTP (lo exige tests/test_reglas_arquitectura.py):
lanzan estas excepciones con un mensaje para el usuario y `app/main.py` las
traduce a la respuesta HTTP con el código que corresponde a cada tipo.
"""


class ErrorDeNegocio(Exception):
    """Base: la operación no se puede hacer por una regla del negocio."""

    def __init__(self, detalle: str):
        super().__init__(detalle)
        self.detalle = detalle


class DatoInvalido(ErrorDeNegocio):
    """Los datos no cumplen una regla (stock insuficiente, monto inválido...)."""


class NoEncontrado(ErrorDeNegocio):
    """El recurso pedido no existe."""


class Conflicto(ErrorDeNegocio):
    """Choca con el estado actual (código repetido, caja ya abierta...)."""


class SinPermiso(ErrorDeNegocio):
    """El usuario no puede hacer esta operación sobre este recurso."""


class NoProcesable(ErrorDeNegocio):
    """Entendible pero imposible de procesar (código o firma inválidos...)."""
