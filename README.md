# Sistema Multiagente

Sistema de simulación y experimentación para un enjambre de drones autónomos dentro de Unity, con coordinación y modelos de cobertura implementados en Python. El proyecto conecta el entorno 3D, la comunicación entre agentes y el análisis de cobertura visual mediante WebSockets.

## Funcionalidades

- Simulación de un bosque 3D con Unity.
- Visualización de hasta tres drones y sus estados.
- Movimiento de drones mediante posiciones enviadas por un servidor Python.
- Captura de imágenes desde las cámaras de los drones.
- Cálculo y visualización acumulada de cobertura del terreno.
- Modelado de agentes con AgentPy.
- Comunicación entre Unity y Python mediante WebSockets.
- Herramientas del editor Unity para terreno, rutas y prefabs de personas.

## Arquitectura

```text
Unity / droneSim
      │
      ├── Puerto 8767 ── posiciones, estados y enlaces del enjambre
      │
      └── Puerto 8766 ── imágenes y máscara de visibilidad
                              │
                              ▼
                  Servidores Python
                 /                 \
        servidor_enjambre.py   servidor_vision.py
                                      │
                                      ▼
                              AgentPy / métricas
```

| Componente | Tecnología | Función |
|---|---|---|
| `unity/droneSim` | Unity 6000.6.8f1, C#, URP | Simulación 3D y cámaras de los drones |
| `python/servidor_enjambre.py` | Python, WebSockets | Publica posiciones, estados y enlaces de demostración |
| `python/servidor_vision.py` | Python, OpenCV, AgentPy | Recibe imágenes y cobertura visible; muestra mapas y métricas |
| `agentpy` | Python, AgentPy | Modelos de drones y evaluación de cobertura |
| `swarm_agents` | Python | Implementación adicional de agentes y navegación |
| `Intel-Drone-Vision` | Python, FastAPI, YOLO, OpenVINO | Servicio independiente de detección visual |

## Requisitos

### Para ejecutar la simulación principal

- Unity Hub.
- Unity Editor **6000.6.8f1**.
- Python 3.11 recomendado.
- `pip` y `venv`.
- Sistema operativo Windows o macOS.

### Dependencias Python principales

Las dependencias para los servidores principales están en [`python/requirements.txt`](python/requirements.txt):

- `websockets`
- `opencv-python`
- `numpy`
- `agentpy`

El servicio de visión con OpenVINO tiene sus propias dependencias en [`Intel-Drone-Vision/requirements.txt`](Intel-Drone-Vision/requirements.txt).

## Instalación

### 1. Clonar el repositorio

```bash
git clone https://github.com/Regina988/SistemaMultiagente.git
cd SistemaMultiagente
```

### 2. Abrir Unity

Siga la guía detallada en [`docs/SETUP_UNITY.md`](docs/SETUP_UNITY.md).

En resumen:

1. Abra Unity Hub.
2. Seleccione **Projects → Add → Add project from disk**.
3. Elija `unity/droneSim`.
4. Confirme la versión del editor `6000.6.8f1`.
5. Abra `Assets/Scenes/Bosque.unity`.

No es necesario descargar los assets de terceros incluidos en el proyecto.

### 3. Instalar las dependencias Python

Desde la raíz del repositorio:

```bash
cd python
python3 -m venv .venv
```

Active el entorno virtual:

**macOS / Linux**

```bash
source .venv/bin/activate
```

**Windows PowerShell**

```powershell
.\.venv\Scripts\Activate.ps1
```

Instale las dependencias:

```bash
pip install -r requirements.txt
```

## Ejecución

Abra tres terminales desde la carpeta `python` y deje activos ambos servidores antes de iniciar la escena en Unity.

### Terminal 1: servidor del enjambre

```bash
cd python
python servidor_enjambre.py
```

Este servidor escucha en `ws://localhost:8767` y envía a Unity las posiciones de tres drones, sus estados y los enlaces de comunicación.

### Terminal 2: servidor de visión y cobertura

```bash
cd python
python servidor_vision.py
```

Este servidor escucha en `ws://localhost:8766`. Abre las vistas de las cámaras y calcula el mapa acumulado de cobertura visible.

### Terminal 3: ejecutar Unity

1. Abra `Assets/Scenes/Bosque.unity`.
2. Pulse **Play**.
3. Compruebe que se crean los drones `MAV_1`, `MAV_2` y `MAV_3`.
4. Revise las ventanas de OpenCV y el mapa de cobertura.

Al cerrar `servidor_vision.py`, las métricas de AgentPy se guardan en:

```text
agentpy/results/coverage_metrics.csv
agentpy/results/drone_metrics.csv
```

## Comunicación

La comunicación entre Unity y Python utiliza dos canales WebSocket:

| Puerto | Dirección | Contenido |
|---|---|---|
| `8767` | Python → Unity | Posiciones, estados y enlaces del enjambre |
| `8766` | Unity → Python | Frames JPEG y máscaras de terreno visible |

La documentación técnica del protocolo está disponible en [`docs/COMUNICACION.md`](docs/COMUNICACION.md).

## Intel Drone Vision

El directorio [`Intel-Drone-Vision`](Intel-Drone-Vision) contiene un servicio independiente de detección por computadora basado en YOLO, FastAPI y OpenVINO.

Consulte su [`README.md`](Intel-Drone-Vision/README.md) para exportar el modelo y ejecutar el servicio:

```bash
cd Intel-Drone-Vision
python -m venv .venv
# Active el entorno virtual
pip install -r requirements.txt
python export_model.py
uvicorn app.main:app --reload
```

La documentación interactiva estará disponible en `http://localhost:8000/docs`.

## Estructura del repositorio

```text
SistemaMultiagente/
├── agentpy/                 # Modelo AgentPy y evaluación de cobertura
├── communication/           # Componentes compartidos de comunicación
├── docs/                    # Documentación y configuración
├── Intel-Drone-Vision/      # Servicio FastAPI de detección visual
├── python/                  # Servidores WebSocket principales
├── swarm_agents/            # Agentes, navegación y evaluación
├── unity/droneSim/          # Proyecto Unity
│   ├── Assets/
│   ├── Packages/
│   └── ProjectSettings/
├── .gitattributes
└── .gitignore
```

## Documentación

- [Configuración de Unity](docs/SETUP_UNITY.md)
- [Comunicación Unity ↔ Python](docs/COMUNICACION.md)
- [Servicio Intel Drone Vision](Intel-Drone-Vision/README.md)
- [Reporte inicial](docs/Reporte%20Inicial.pdf)

## Desarrollo colaborativo

- Mantenga el mismo editor Unity indicado en la guía de configuración.
- No envíe carpetas locales como `Library/`, `Temp/`, `Logs/` o `UserSettings/`.
- Incluya los archivos `.meta` junto con sus assets.
- Evite editar simultáneamente archivos `.unity` compartidos.
- Cierre Unity antes de cambiar de rama o realizar `git pull`.

Consulte [`docs/SETUP_UNITY.md`](docs/SETUP_UNITY.md) para las reglas completas de trabajo con Git.

## Licencia

Este repositorio no contiene actualmente una licencia declarada.