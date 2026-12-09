"""Servidor de PRUEBA del enjambre (sustituye a AgentPy mientras se integra).

Manda a Unity, 10 veces por segundo, la posición y el estado de 3 drones que vuelan
en círculos sobre el bosque, con un ciclo de demostración patrullando → duda → confirmado.

Uso:
    python servidor_enjambre.py
Luego dar Play en Unity (escena Bosque). Protocolo: docs/COMUNICACION.md
"""

import asyncio
import json
import math

import websockets
from port_utils import PortConflictError, serve_with_port_diagnostic

PUERTO = 8767
ALTURA_VUELO = 30.0  # metros sobre el suelo (Unity suma la altura del terreno)
RADIO = 50.0         # el terreno va de -100 a 100 en X y Z



async def simular_enjambre(websocket):
    print("Unity conectado al enjambre.")
    try:
        while True:
            estado = evaluador.get_swarm_state()
            await websocket.send(json.dumps(estado))
            await asyncio.sleep(0.1)
    except websockets.exceptions.ConnectionClosed:
        print("Unity desconectado del enjambre.")
    except websockets.exceptions.ConnectionClosed:
        print("Unity desconectado del enjambre.")


async def main():
    async with serve_with_port_diagnostic(
        simular_enjambre, "localhost", PUERTO, "servidor_enjambre.py"
    ):
        print(f"Servidor de enjambre activo en ws://localhost:{PUERTO}")
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except PortConflictError as error:
        print(error)
