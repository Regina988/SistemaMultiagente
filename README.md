# Sistema Multiagente

Simulación de un enjambre de drones que busca a una persona con camiseta naranja en un bosque. Unity dibuja la escena, mueve los drones y manda lo que ven sus cámaras. Python decide a dónde va cada dron, detecta personas con YOLO y confirma el hallazgo cuando al menos dos drones coinciden.

Partes del proyecto:

- simulación 3D del bosque, drones y personas en **Unity**;
- coordinación del enjambre con **AgentPy** (patrullaje, consenso y rutas A* que esquivan obstáculos);
- detección de personas con **YOLO11n** en PyTorch u **OpenVINO**;
- comunicación entre Unity y Python por **WebSockets**;
- métricas de cobertura y distancia recorrida.

---

## Contenido

1. [Requisitos](#requisitos)
2. [Instalación](#instalación)
3. [Inicio rápido](#inicio-rápido)
4. [Manual de uso](#manual-de-uso)
5. [Otros perfiles de ejecución](#otros-perfiles-de-ejecución)
6. [Pruebas](#pruebas)
7. [Problemas comunes](#problemas-comunes)
8. [Arquitectura](#arquitectura)
9. [Documentación](#documentación)
10. [Buenas prácticas con Git y Unity](#buenas-prácticas-con-git-y-unity)

---

## Requisitos

### Software

| Programa | Versión | Para qué |
|---|---|---|
| Unity Hub + Unity Editor | `6000.6.8f1` (con URP) | Abrir y correr la simulación (`unity/droneSim`) |
| Python | 3.11 o 3.12 recomendado | Servidores de coordinación y visión |
| pip + venv | los que vienen con Python | Instalar dependencias en un entorno aislado |
| Git | cualquiera reciente | Clonar y actualizar el repositorio |

Funciona en Windows, macOS y Linux. Los puertos locales `8766` y `8767` deben estar libres.

**Sobre el procesador y OpenVINO:** no hace falta un procesador Intel. OpenVINO es de Intel y rinde mejor en sus CPU, GPU integradas y NPU, pero también corre en CPU AMD y en Apple Silicon (M1–M4), solo que más lento. La aceleración por GPU o NPU funciona únicamente con hardware Intel. Si OpenVINO te da problemas, usa el modelo `.pt` con `--modelo`: lo ejecuta PyTorch y funciona en cualquier equipo.

> La versión del Editor tiene que ser exactamente `6000.6.8f1`. Con otra versión Unity reimporta todo el proyecto y puede romper la escena. Más detalles en [`docs/SETUP_UNITY.md`](docs/SETUP_UNITY.md).

### Librerías de Python

Hay tres archivos de requisitos, uno por perfil:

**`python/requirements.txt`**: servidores básicos (visión demo y enjambre de prueba)

| Librería | Versión | Uso |
|---|---|---|
| `websockets` | `>=12` | Servidores WebSocket con Unity |
| `opencv-python` | cualquiera | Decodificar frames JPEG y mostrar ventanas |
| `numpy` | cualquiera | Mapas de cobertura y cálculos |
| `agentpy` | `>=0.1.5` | Modelo de agentes |

**`python/requirements-coordination.txt`**: coordinación completa con visión (perfil principal)

| Librería | Versión | Uso |
|---|---|---|
| `agentpy` | `==0.1.5` | Agentes y modelo del enjambre |
| `numpy` | `>=1.26,<2` | Cálculos y mapas |
| `SALib` | `>=1.4.7,<1.5` | Dependencia de AgentPy |
| `opencv-python` | `>=4.7,<4.12` | Imágenes y ventanas |
| `ultralytics` | `>=8.3,<9` | YOLO11n (carga `.pt` y exporta a OpenVINO) |
| `openvino` | `>=2024` | Inferencia rápida en CPU |
| `websockets` | `>=12,<16` | Comunicación con Unity |

**`Intel-Drone-Vision/requirements.txt`**: servicio FastAPI de detección (opcional)

`ultralytics[export-openvino]`, `fastapi`, `uvicorn[standard]`, `python-multipart`, `opencv-python-headless`, `numpy`, `pydantic`, `requests`, `pytest`, `httpx`.

### Paquetes y assets de Unity

Ya vienen en el repositorio. No hay que instalar nada extra:

- Universal Render Pipeline (URP), Splines y los paquetes de `unity/droneSim/Packages/manifest.json`;
- assets de terceros (vegetación, rocas, personajes); la lista está en [`docs/SETUP_UNITY.md`](docs/SETUP_UNITY.md#assets-de-terceros-incluidos-en-el-repo).

---

## Instalación

### 1. Clonar el repositorio

```bash
git clone https://github.com/Regina988/SistemaMultiagente.git
cd SistemaMultiagente
```

### 2. Abrir el proyecto en Unity

1. Abre Unity Hub y elige **Projects → Add → Add project from disk**.
2. Selecciona la carpeta `unity/droneSim`.
3. Confirma la versión `6000.6.8f1`. La primera apertura tarda unos minutos porque Unity genera `Library/`.
4. Abre la escena `Assets/Scenes/Bosque.unity`.

### 3. Crear el entorno de Python

Desde la raíz del repositorio:

```bash
python -m venv .venv
```

Actívalo:

```bash
# macOS / Linux
source .venv/bin/activate
```

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

Instala las dependencias del perfil principal:

```bash
pip install -r python/requirements-coordination.txt
```

Si solo vas a usar los servidores demo, basta con `pip install -r python/requirements.txt`.

### 4. Preparar el modelo de detección

Tienes dos opciones:

- **Usar el modelo entrenado del equipo (recomendado).** Ya está en el repo:
  `Intel-Drone-Vision/runs/personas_yolo11n_gpu_ronda2/weights/best.pt`. Se pasa con `--modelo` (ver abajo).
- **Usar YOLO11n genérico en OpenVINO.** Se descarga y exporta una vez:

  ```bash
  cd python
  python coordinacion.py --preparar-modelo
  ```

  El modelo queda en `.venv/models/yolo11n_openvino_model` y `coordinacion.py` lo usa por defecto.

---

## Inicio rápido

Con el entorno activado:

```bash
cd python
python coordinacion.py --drones 3 --color naranja --modelo ../Intel-Drone-Vision/runs/personas_yolo11n_gpu_ronda2/weights/best.pt
```

Cuando la terminal muestre `Coordinación :8767 | Visión :8766 | … Inicia Unity.`:

1. En Unity, abre `Assets/Scenes/Bosque.unity`.
2. Pulsa **Play**.
3. Unity manda el mapa de obstáculos; cuando el HUD diga **"Mapa de obstáculos listo"**, los drones despegan y empiezan a patrullar.

Para detener todo, pulsa **Ctrl + C** en la terminal y luego sal de Play en Unity. Al detenerse, el servidor guarda las métricas.

> El orden importa: primero arranca Python y después da Play. Si das Play antes, las cámaras se quedan en "conectando" hasta que el servidor esté arriba.

---

## Manual de uso

### Parámetros de `coordinacion.py`

| Parámetro | Valor por defecto | Descripción |
|---|---|---|
| `--drones N` | `3` | Cantidad de drones, entre 3 y 12 |
| `--color C` | `naranja` | Color de ropa que se busca: `naranja`, `rojo`, `azul`, `verde`, `amarillo`, `negro` o `blanco` |
| `--modelo RUTA` | modelo OpenVINO local | Archivo `.pt` de PyTorch o carpeta OpenVINO con `.xml` y `.bin` |
| `--preparar-modelo` | — | Descarga YOLO11n, lo exporta a OpenVINO y termina |
| `--sin-vision` | — | Arranca sin YOLO, solo para probar navegación y obstáculos |
| `--mostrar-ventanas` | — | Abre ventanas de OpenCV con las cámaras recibidas y el mapa de cobertura |

Ejemplos:

```bash
# 6 drones buscando ropa roja, viendo las cámaras en ventanas
python coordinacion.py --drones 6 --color rojo --mostrar-ventanas --modelo ../Intel-Drone-Vision/runs/personas_yolo11n_gpu_ronda2/weights/best.pt

# Probar solo el movimiento y las rutas, sin cargar el modelo
python coordinacion.py --sin-vision
```

### Qué se ve en Unity durante Play

**HUD de métricas (arriba a la izquierda)**

- **Cobertura**: porcentaje del terreno que ya vieron las cámaras.
- **FPS de inferencia** y **latencia media** del modelo.
- Estado del mapa de obstáculos ("Mapa de obstáculos listo" o el error).
- Una línea por dron: su estado y la última detección, por ejemplo `MAV_1: patrullando — Persona, confianza 82%`. Si dice "esperando ruta", Python todavía está calculando su camino.

**Selector "Vista de cámara" (arriba a la derecha)**

- **Vista general**: la cámara principal sobre el bosque.
- **MAV_1, MAV_2, …**: muestra lo que ve ese dron. Al lado aparece si su cámara está "conectada" o "conectando".

**Esfera de color encima de cada dron**

| Color | Estado | Significado |
|---|---|---|
| 🟢 Verde | `patrullando` | Recorre su franja del bosque buscando |
| 🟡 Amarillo | `duda` | Vio un posible objetivo y va a revisarlo. Python manda un segundo dron para verificar |
| 🔴 Rojo | `confirmado` | Al menos dos drones detectaron a la persona en el mismo lugar: hallazgo confirmado |

Si el posible objetivo se descarta, los drones vuelven a verde y siguen patrullando. Las líneas entre drones son los enlaces de comunicación del enjambre (se pueden ocultar en el inspector de `ManajerEnjambre`, opción **Mostrar Enlaces**).

### Ajustes en la escena

Desde el inspector de Unity (sin tocar código):

- **Personas** (`Persona_01*`): marcar **Es Objetivo**, cambiar el color de la camiseta, el comportamiento (*Parado*, *Caminando*, *Seguir Ruta*) y la ruta.
- **Cámara del dron** (`CamaraWebSocket` en `Dron.prefab`): resolución, intervalo entre capturas y calidad JPEG.
- **Dron** (`VisualDron`): velocidad de movimiento y de giro, tamaño y altura de la esfera de estado.
- **Menú Herramientas**: editar terreno, regenerar rutas de personas, recolocar personas y centrar la cámara. Ver [`docs/SETUP_UNITY.md`](docs/SETUP_UNITY.md#herramientas-menú-herramientas).

### Resultados

Al detener `coordinacion.py` se guardan:

```text
agentpy/results/coverage_metrics.csv   # cobertura en el tiempo
agentpy/results/drone_metrics.csv      # distancia y datos por dron
```

---

## Otros perfiles de ejecución

Úsalos para probar partes por separado. Todos se corren desde `python/` y ocupan los mismos puertos, así que **corre uno a la vez**.

| Comando | Puerto | Qué hace |
|---|---|---|
| `python servidor_enjambre.py` | 8767 | Enjambre de prueba: 3 drones que cambian solos entre verde → amarillo → rojo. No necesita modelo. Útil para revisar la escena |
| `python servidor_vision.py` | 8766 | Recibe las cámaras de Unity y muestra la cobertura acumulada en ventanas |

### Servicio Intel Drone Vision (opcional)

API REST independiente para detectar personas en imágenes. Desde `Intel-Drone-Vision/`:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python export_model.py
uvicorn app.main:app --reload
```

Documentación interactiva en `http://localhost:8000/docs`. Detalles en [`Intel-Drone-Vision/README.md`](Intel-Drone-Vision/README.md).

---

## Pruebas

Desde la raíz del repositorio. No necesitan Unity abierto.

```bash
# macOS / Linux
PYTHONPATH=python:swarm_agents:Intel-Drone-Vision python -m unittest discover -s python -p test_coordinacion.py
PYTHONPATH=python:swarm_agents:Intel-Drone-Vision python -m unittest discover -s swarm_agents -p test_integracion.py
```

```powershell
# Windows PowerShell
$env:PYTHONPATH = "python;swarm_agents;Intel-Drone-Vision"
python -m unittest discover -s python -p test_coordinacion.py
python -m unittest discover -s swarm_agents -p test_integracion.py
```

Cubren coordinación, navegación, visibilidad, cobertura y el protocolo WebSocket. La prueba de inferencia OpenVINO se omite si no corriste `--preparar-modelo`.

---

## Problemas comunes

| Síntoma | Causa y solución |
|---|---|
| `…no pudo iniciar: el puerto 8767 ya está ocupado` (o 8766) | Hay otro servidor corriendo (otra terminal o un perfil demo). Ciérralo con Ctrl + C o termina el proceso que usa el puerto |
| `El modelo debe ser un archivo .pt o un directorio OpenVINO…` | No existe el modelo por defecto. Corre `--preparar-modelo` o pasa `--modelo` con la ruta a `best.pt` |
| Los drones no se mueven | Revisa que el HUD diga "Mapa de obstáculos listo". Si muestra un error, sal de Play y vuelve a darlo con el servidor ya corriendo |
| Las cámaras dicen "conectando" | El servidor de Python no está arriba o se cayó. Arráncalo y espera unos segundos |
| La escena se ve rosa o vacía | Abriste otra versión de Unity o no está abierta `Bosque.unity`. Usa `6000.6.8f1` |
| Aparecen archivos duplicados con " 2" en el nombre | Hiciste `git pull` o cambiaste de rama con Unity abierto. Cierra Unity antes de usar Git |
| `ModuleNotFoundError` | No activaste el entorno virtual o instalaste otro archivo de requisitos |

---

## Arquitectura

```text
Unity (unity/droneSim)
   │
   ├── puerto 8767  ◄── Python manda: posiciones, estados, enlaces y rutas
   │                ──► Unity manda: mapa de obstáculos
   │
   └── puerto 8766  ──► Unity manda: frames JPEG, pose de cámara y máscara de visibilidad (VIS1)
                              │
                              ▼
                   Python: detección (YOLO) + coordinación (AgentPy)
```

| Componente | Ruta | Responsabilidad |
|---|---|---|
| Proyecto Unity | [`unity/droneSim`](unity/droneSim) | Escena, drones, personas, cámaras y WebSockets |
| Coordinación | [`python/coordinacion.py`](python/coordinacion.py) | Perfil principal: detección, consenso, rutas A* y cobertura |
| Navegación con obstáculos | [`python/obstacle_navigation.py`](python/obstacle_navigation.py) | Mapa de obstáculos y planeación de rutas |
| Servidores demo | [`python/servidor_enjambre.py`](python/servidor_enjambre.py), [`python/servidor_vision.py`](python/servidor_vision.py) | Perfiles de prueba |
| Modelo AgentPy | [`swarm_agents`](swarm_agents) | Agentes, boids, exploración, cobertura y métricas |
| Comunicación AgentPy | [`agentpy/communication`](agentpy/communication) | Decodifica el paquete de visibilidad `VIS1` |
| Intel Drone Vision | [`Intel-Drone-Vision`](Intel-Drone-Vision) | Entrenamiento, benchmark y servicio FastAPI de detección |

El formato de los mensajes está en [`docs/COMUNICACION.md`](docs/COMUNICACION.md).

---

## Documentación

- [Configuración de Unity](docs/SETUP_UNITY.md)
- [Protocolo de comunicación](docs/COMUNICACION.md)
- [Coordinación y navegación](docs/COORDINACION.md)
- [Pendientes funcionales](docs/PENDIENTES_FUNCIONALES.md)
- [Reporte inicial](docs/Reporte%20Inicial.pdf)
- [Servicio Intel Drone Vision](Intel-Drone-Vision/README.md)

---

## Buenas prácticas con Git y Unity

- Cierra Unity antes de `git pull` o de cambiar de rama.
- Usa solo el Editor `6000.6.8f1`.
- No subas `Library/`, `Temp/`, `Logs/`, `UserSettings/` ni archivos `mono_crash*.json`.
- Sube siempre los `.meta` junto con su asset.
- Evita que dos personas editen `Bosque.unity` al mismo tiempo; avisen antes.
- Corre un solo servidor de Python a la vez para no chocar en los puertos.
