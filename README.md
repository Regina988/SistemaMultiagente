# Sistema Multiagente

Sistema de simulación y coordinación de un enjambre de drones autónomos dentro de **Unity**. Integra:

- simulación 3D y navegación de drones;
- coordinación distribuida con **AgentPy**;
- detección de personas con **YOLO/OpenVINO**;
- comunicación entre Unity y Python mediante **WebSockets**;
- cálculo y visualización de métricas de cobertura.

El proyecto dispone de varios perfiles de ejecución: demostración, visión, coordinación completa con mapa de obstáculos y navegación independiente con Intel/YOLO.

## Tecnologías

- Unity `6000.0.61f1`, C# y URP;
- Python 3.11;
- AgentPy, NumPy y OpenCV;
- WebSockets;
- YOLO11n, FastAPI y OpenVINO;
- Unity C# scripts para cámaras, movimiento y recepción del estado del enjambre.

## Arquitectura

```text
Unity / unity/droneSim
       │
       ├── puerto 8767 ── estado del enjambre, mapa de obstáculos
       │
       └── puerto 8766 ── frames JPEG, pose y máscara de visibilidad
                              │
                              ▼
                    Python / detección y coordinación
```

| Componente | Ruta | Responsabilidad |
|---|---|---|
<<<<<<< Updated upstream
| Proyecto Unity | [`unity/droneSim`](unity/droneSim) | Escena 3D, drones, cámaras y recepción WebSocket |
| Coordinación | [`python/coordinacion.py`](python/coordinacion.py) | AgentPy, consenso, navegación A*, detección y cobertura |
| Visión de Unity | [`python/servidor_vision.py`](python/servidor_vision.py) | Recepción de frames y generación del mapa de cobertura |
| Enjambre de prueba | [`python/servidor_enjambre.py`](python/servidor_enjambre.py) | Servidor básico de demostración en el puerto 8767 |
| Modelo AgentPy | [`swarm_agents`](swarm_agents) | Modelo, agentes, comunicación, navegación y evaluación |
| Puente AgentPy | [`agentpy`](agentpy) | Extensión de comunicación y pruebas de integración |
| Servicio Intel Drone Vision | [`Intel-Drone-Vision`](Intel-Drone-Vision) | Servicio FastAPI independiente para detección por computador |

### Puertos

| Puerto | Dirección | Datos |
|---|---|---|
| `8767` | Python → Unity | Estado del enjambre, enlaces, drones y navegación |
| `8766` | Unity → Python | Frames JPEG, pose de cámara y paquete de visibilidad `VIS1` |

No ejecutes simultáneamente servidores que intenten usar el mismo puerto.
=======
| `unity/droneSim` | Unity 6000.6.8f1, C#, URP | Simulación 3D y cámaras de los drones |
| `python/servidor_enjambre.py` | Python, WebSockets | Publicador de posiciones de prueba, alterno e independiente |
| `python/servidor_vision.py` | Python, OpenCV, AgentPy | Perfil demo integrado: recibe cámaras por 8766, publica enjambre y métricas por 8767 y muestra cobertura |
| `python/coordinacion.py` | Python, AgentPy, YOLO/OpenVINO | Perfil coordinado: detección, consenso, cobertura y métricas |
| `swarm_agents` | Python, AgentPy | Modelo, acumulador de cobertura, métricas y navegación |
| `agentpy/communication` | Python | Decodificador del paquete `VIS1` enviado por Unity |
| `Intel-Drone-Vision` | Python, FastAPI, YOLO, OpenVINO | Servicio independiente de detección visual |
>>>>>>> Stashed changes

## Requisitos

- Unity Hub y Unity Editor `6000.0.61f1`;
- Python 3.11 recomendado;
- `pip` y entorno virtual `venv`;
- Windows, Linux o macOS;
- OpenCV compatible con el sistema;
- alrededor de los puertos locales `8766` y `8767` deben estar libres.

## Instalación

### 1. Clonar el proyecto

```bash
git clone https://github.com/Regina988/SistemaMultiagente.git
cd SistemaMultiagente
```

### 2. Abrir Unity

Sigue la guía detallada de [`docs/SETUP_UNITY.md`](docs/SETUP_UNITY.md).

1. Abre Unity Hub.
2. Selecciona **Projects → Add → Add project from disk**.
3. Elige la carpeta `unity/droneSim`.
4. Confirma la versión `6000.0.61f1`.
5. Abre `Assets/Scenes/Bosque.unity`.

Los paquetes y archivos de Unity incluidos en el repositorio no deben reemplazarse salvo que sea necesario.

### 3. Crear el entorno Python

Desde la raíz del repositorio:

```bash
python -m venv .venv
```

Actívalo en Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Actívalo en macOS/Linux:

```bash
source .venv/bin/activate
```

Instala el entorno principal:

```bash
cd python
pip install -r requirements.txt
```

Para el perfil de coordinación completo:

```bash
pip install -r requirements-coordination.txt
```

Las dependencias principales son `websockets`, `opencv-python`, `numpy`, `agentpy`, además de YOLO/OpenVINO para la coordinación con visión.

## Ejecutar el perfil coordinado

Desde `python/`:

```bash
python coordinacion.py --preparar-modelo
python coordinacion.py --drones 3 --color naranja
```

Parámetros disponibles:

- `--drones`: cantidad de drones, entre `3` y `12`;
- `--color`: color objetivo, por ejemplo `naranja`, `rojo`, `azul`, `verde`, `amarillo`, `negro` o `blanco`;
- `--modelo`: ruta opcional a un modelo exportado en OpenVINO;
- `--preparar-modelo`: descarga YOLO11n y genera el modelo OpenVINO.

El servidor abre:

- `ws://localhost:8767` para el estado del enjambre;
- `ws://localhost:8766` para las cámaras y la visibilidad.

Luego abre la escena `Assets/Scenes/Bosque.unity` en Unity y pulsa **Play**. Unity debe enviar primero el mapa de obstáculos válido antes de que los drones comiencen a desplazarse.

Durante la coordinación, los drones pueden:

- patrullar franjas del terreno;
- detectar personas y asociar una ubicación;
- asignar candidatos a dos miembros;
- confirmar o rechazar una coincidencia mediante consenso;
- calcular rutas alrededor de obstáculos con A*;
- registrar distancia recorrida y cobertura visible.

Las métricas se guardan al detener el servidor:

```text
agentpy/results/coverage_metrics.csv
agentpy/results/drone_metrics.csv
```

## Otros perfiles de ejecución

### Visión y cobertura

Desde `python/`:

```bash
python servidor_vision.py
```

Este servidor recibe frames del puerto `8766`, procesa el paquete `VIS1` y muestra el mapa de cobertura acumulado junto con las vistas de cámara.

### Enjambre de prueba

Desde `python/`:

```bash
python servidor_enjambre.py
```

Publica en `8767` una simulación básica de tres drones en ciclo `patrullando → duda → confirmado`. Está pensado como perfil alternativo o de integración.

### Servicio Intel Drone Vision

Desde [`Intel-Drone-Vision`](Intel-Drone-Vision):

```bash
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python export_model.py
uvicorn app.main:app --reload
```

Documentación interactiva:

- `http://localhost:8000/docs`

Consulte [`Intel-Drone-Vision/README.md`](Intel-Drone-Vision/README.md) para endpoints y detalles del servicio FastAPI.

## Protocolo de comunicación

La integración usa dos canales WebSocket:

- **8767:** Unity recibe posiciones, estados, enlaces y mensajes de navegación.
- **8766:** Unity envía JPEG, pose de cámara y máscaras binarias de visibilidad.

La especificación completa está en [`docs/COMUNICACION.md`](docs/COMUNICACION.md).

## Documentación

- [Configuración de Unity](docs/SETUP_UNITY.md)
- [Protocolo de comunicación](docs/COMUNICACION.md)
- [Coordinación y navegación](docs/COORDINACION.md)
- [Pendientes funcionales](docs/PENDIENTES_FUNCIONALES.md)
- [Reporte inicial](docs/Reporte%20Inicial.pdf)
- [Servicio Intel Drone Vision](Intel-Drone-Vision/README.md)

## Pruebas

Desde la raíz:

```bash
python python/test_coordinacion.py
python swarm_agents/test_integracion.py
```

Las pruebas cubren coordinación, navegación, visibilidad, cobertura y la integración del protocolo con Unity.

## Buenas prácticas de desarrollo

- Mantén una sola versión del Editor Unity indicada en `docs/SETUP_UNITY.md`.
- No subas carpetas locales como `Library/`, `Temp/`, `Logs/` o `UserSettings/`.
- Conserva los archivos `.meta` junto a sus assets.
- Evita editar simultáneamente archivos `.unity` compartidos.
- Cierra Unity antes de cambiar de rama o ejecutar `git pull`.
- Antes de subir cambios, verifica los puertos activos y libera `8766`/`8767` si están ocupados.

## Estado del proyecto

El repositorio incluye una implementación funcional de simulación, comunicación, visión y coordinación. Algunas decisiones finales de integración y mejoras visuales continúan documentadas en [`docs/PENDIENTES_FUNCIONALES.md`](docs/PENDIENTES_FUNCIONALES.md).

## Licencia

Este repositorio no declara actualmente una licencia. Los responsables deben definir una licencia antes de redistribuir o reutilizar el proyecto externamente.
