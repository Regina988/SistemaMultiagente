"""WebSocket listener startup helpers with actionable port-conflict errors."""

from __future__ import annotations

from contextlib import asynccontextmanager
import errno
import socket
from typing import Any, AsyncIterator

import websockets


class PortConflictError(RuntimeError):
    pass


def _is_address_in_use(error: OSError) -> bool:
    return error.errno == errno.EADDRINUSE or getattr(error, "winerror", None) == 10048


def port_conflict_message(port: int, profile: str) -> str:
    listeners = {
        8767: ("servidor_enjambre.py", "coordinacion.py"),
        8766: ("servidor_vision.py", "coordinacion.py"),
    }
    alternatives = listeners.get(port, ("otro servidor",))
    other = " o ".join(script for script in alternatives if script != profile)
    if not other:
        other = "otro proceso que escucha en ese puerto"
    return (
        f"El perfil {profile} no pudo iniciar: el puerto {port} ya está ocupado. "
        f"Detén el proceso que lo usa ({other}) antes de arrancar este perfil. "
        "Los perfiles demo y coordinación comparten 8766/8767 y se ejecutan por separado."
    )


def check_port_available(host: str, port: int, profile: str) -> None:
    """Preflight a port before loading a model; bind-time checks still handle races."""
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        for family, socktype, proto, _, address in addresses:
            probe = socket.socket(family, socktype, proto)
            try:
                probe.bind(address)
            finally:
                probe.close()
    except OSError as error:
        if _is_address_in_use(error):
            raise PortConflictError(port_conflict_message(port, profile)) from error
        raise


@asynccontextmanager
async def serve_with_port_diagnostic(
    handler: Any,
    host: str,
    port: int,
    profile: str,
    **kwargs: Any,
) -> AsyncIterator[Any]:
    """Bind a WebSocket listener and translate address-in-use into guidance."""
    # Fail synchronously before websockets' platform-specific server startup;
    # the bind below still handles the race if another process wins afterward.
    check_port_available(host, port, profile)
    server_context = websockets.serve(handler, host, port, **kwargs)
    started = False
    try:
        async with server_context as listener:
            started = True
            yield listener
    except OSError as error:
        if not started and _is_address_in_use(error):
            raise PortConflictError(port_conflict_message(port, profile)) from error
        raise
