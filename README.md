# Sistema Multiagente

Sistema de simulación y coordinación de un enjambre de drones autónomos dentro de **Unity**. Integra:

- simulación 3D y navegación de drones;
- coordinación distribuida con **AgentPy**;
- detección de personas con **YOLO/OpenVINO**;
- comunicación entre Unity y Python mediante **WebSockets**;
- cálculo y visualización de métricas de cobertura.

El proyecto dispone de perfiles de demostración, visión y coordinación completa con mapa de obstáculos. La coordinación admite YOLO en PyTorch (`.pt`) y modelos OpenVINO.

## Tecnologías

- Unity `6000.6.8f1`, C# y URP;
- Python 3.11 o 3.12;
- AgentPy, NumPy y OpenCV;
- WebSockets;
- YOLO11n, PyTorch, FastAPI y OpenVINO;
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
| Proyecto Unity | [`unity/droneSim`](unity/droneSim) | Escena 3D, drones, cámaras, selector de cámara y WebSockets |
| Coordinación | [`python/coordinacion.py`](python/coordinacion.py) | AgentPy, detección, consenso, navegación A* y cobertura |
| Visión y cobertura demo | [`python/servidor_vision.py`](python/servidor_vision.py) | Recibe frames y muestra cámaras y cobertura acumulada |
| Enjambre demo | [`python/servidor_enjambre.py`](python/servidor_enjambre.py) | Publicador básico de posiciones de prueba en 8767 |
| Modelo AgentPy | [`swarm_agents`](swarm_agents) | Agentes, cobertura, métricas y navegación |
| Comunicación AgentPy | [`agentpy/communication`](agentpy/communication) | Decodifica el paquete de visibilidad `VIS1` |
| Intel Drone Vision | [`Intel-Drone-Vision`](Intel-Drone-Vision) | Servicio FastAPI independiente para detección visual |

### Puertos

| Puerto | Dirección | Datos |
|---|---|---|
| `8767` | Python → Unity | Estado del enjambre, enlaces, drones y navegación |
| `8766` | Unity → Python | Frames JPEG, pose de cámara y paquete de visibilidad `VIS1` |

No ejecutes simultáneamente servidores que intenten usar el mismo puerto.

## Requisitos

- Unity Hub y Unity Editor `6000.6.8f1`;
- Python 3.11 o 3.12;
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
4. Confirma la versión `6000.6.8f1`.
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
- `--modelo`: archivo de pesos `.pt` de PyTorch o directorio de modelo OpenVINO con `.xml` y `.bin`;
- `--preparar-modelo`: descarga YOLO11n y genera el modelo OpenVINO;
- `--sin-vision`: inicia sin YOLO/OpenVINO para probar navegación y obstáculos;
- `--mostrar-ventanas`: muestra las cámaras recibidas y el mapa de cobertura en ventanas OpenCV.

El checkpoint fine-tuned de la ronda 2 está incluido en `Intel-Drone-Vision/runs/personas_yolo11n_gpu_ronda2/weights/best.pt`. Para usarlo desde `python/`:

```bash
python coordinacion.py --drones 3 --color naranja --modelo ../Intel-Drone-Vision/runs/personas_yolo11n_gpu_ronda2/weights/best.pt
```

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

Desde la raíz, configura `PYTHONPATH` y ejecuta las pruebas:

PowerShell:

```powershell
$env:PYTHONPATH = "python;swarm_agents;Intel-Drone-Vision"
python -m unittest discover -s python -p test_coordinacion.py
python -m unittest discover -s swarm_agents -p test_integracion.py
```

Bash (Linux/macOS):

```bash
PYTHONPATH=python:swarm_agents:Intel-Drone-Vision python -m unittest discover -s python -p test_coordinacion.py
PYTHONPATH=python:swarm_agents:Intel-Drone-Vision python -m unittest discover -s swarm_agents -p test_integracion.py
```

Las pruebas cubren coordinación, navegación, visibilidad, cobertura y el protocolo WebSocket; no arrancan Unity. La prueba de inferencia OpenVINO real se omite si el modelo IR local no está descargado.

## Buenas prácticas de desarrollo

- Mantén una sola versión del Editor Unity indicada en `docs/SETUP_UNITY.md`.
- No subas carpetas locales como `Library/`, `Temp/`, `Logs/` o `UserSettings/`.
- Conserva los archivos `.meta` junto a sus assets.
- Evita editar simultáneamente archivos `.unity` compartidos.
- Cierra Unity antes de cambiar de rama o ejecutar `git pull`.
- Antes de subir cambios, verifica los puertos activos y libera `8766`/`8767` si están ocupados.

## Estado del proyecto

El repositorio incluye una implementación funcional de simulación, comunicación, visión y coordinación. Algunas decisiones finales de integración y mejoras visuales continúan documentadas en [`docs/PENDIENTES_FUNCIONALES.md`](docs/PENDIENTES_FUNCIONALES.md).
