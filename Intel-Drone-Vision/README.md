
# Intel Drone Vision Service

Servicio de vision para el enjambre de drones. Incluye captura de imagenes desde Unity,
entrenamiento YOLO con etiquetas propias y exportacion OpenVINO FP32, FP16 e INT8.

## Technologies

- Python 3.11
- YOLO11n
- Intel OpenVINO
- OpenCV
- FastAPI
- NumPy
- WebSockets

## Installation

Create a virtual environment:

```bash
python -m venv .venv
```

Activate on Windows:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
pip install -r requirements.txt
```

## Dataset de Unity

El script `collect_unity.py` escucha el mismo protocolo binario que `CamaraWebSocket.cs`
en el puerto 8766 y guarda cada JPG sin etiquetar. Ejecuta el colector antes de dar Play
en Unity. Si el servidor real ya usa ese puerto, selecciona otro puerto y actualiza la
URL del componente `CamaraWebSocket` en Unity.

```powershell
python collect_unity.py --port 8766 --output datasets/unlabeled
```

El colector solo guarda imagenes; no genera etiquetas automaticamente. Revisa y etiqueta
las capturas en CVAT o Label Studio con cajas para `person`, y exporta las etiquetas en
formato YOLO. Las imagenes sin personas llevan un archivo `.txt` vacio correspondiente.
Descarta capturas borrosas/repetidas y separa entrenamiento, validacion y prueba por
escena o sesion para evitar fotogramas casi identicos entre divisiones.

Estructura esperada (puedes copiar `dataset.example.yaml` como `dataset.yaml`):

```text
datasets/yolo_dataset/
	images/{train,val,test}/
	labels/{train,val,test}/
```

Una sola clase es suficiente: `0: person`. Las escenas sin personas cuentan como
negativos; no hace falta una clase `no_person` para deteccion de objetos.

## Entrenar y exportar

Desde esta carpeta, con el entorno virtual activado:

```powershell
python train_model.py --data dataset.yaml --epochs 100 --imgsz 640 --batch 8
python export_model.py --weights runs/detect/person_unity/weights/best.pt --precision all --data dataset.yaml
```

El entrenamiento parte de `yolo11n.pt` (descargado por Ultralytics si hace falta). Ajusta
`--batch` a la memoria disponible y agrega `--device cpu` para entrenar sin GPU. Las
exportaciones quedan en `models/person_fp32`, `models/person_fp16` y `models/person_int8`.
INT8 usa el YAML para calibracion; emplea datos representativos de entrenamiento/calibracion,
no el conjunto de prueba.

## Comparar modelos

Evalua los tres artefactos sobre el mismo conjunto de prueba y genera un CSV con precision,
recall, mAP y latencia reportada por Ultralytics:

```powershell
python evaluate_models.py --data dataset.yaml --split test --models models/person_fp32 models/person_fp16 models/person_int8
```

Compara tambien falsos positivos en imagenes negativas y mide latencia en el hardware final.
La medicion de validacion no sustituye una prueba de carga con varios drones.

## Ejecutar el servicio

Selecciona el artefacto OpenVINO que quieras probar mediante `VISION_MODEL_PATH`:

```powershell
$env:VISION_MODEL_PATH = "models/person_fp16"
uvicorn app.main:app --reload
```

Por defecto el servicio conserva `models/yolo11n_openvino_model` para compatibilidad con
la exportacion anterior. Rutas relativas se resuelven desde esta carpeta.

```text
API: http://localhost:8000/docs
```

## API

GET `/health`

GET `/v1/detections/health`

POST `/v1/detections`

El servicio FastAPI recibe imagenes por HTTP. `collect_unity.py` sirve para recolectar
capturas con el WebSocket de Unity; no reemplaza el servidor WebSocket de inferencia del
enjambre.

```bash
uvicorn app.main:app --reload
```

## API documentation

http://localhost:8000/docs

## Endpoints

GET /health

GET /v1/detections/health

POST /v1/detections

## Responsibilities

- Receive images from Unity.
- Detect people using YOLO.
- Execute inference using OpenVINO.
- Analyze basic visual attributes.
- Return structured JSON detections.
- Provide detection results to AgentPy.
