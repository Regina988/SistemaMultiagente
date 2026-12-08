# Intel Drone Vision Service

Servicio de detección de personas con YOLO y OpenVINO. Incluye captura de imágenes desde Unity, entrenamiento, exportación de precisiones y evaluación.

## Instalación

Desde esta carpeta:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Ultralytics está fijado a `8.4.211` para que entrenamiento y exportación usen una versión reproducible.

## Capturar y preparar el dataset

El colector recibe el protocolo binario de `CamaraWebSocket.cs`: un byte con el ID del dron seguido por una imagen JPG. Guarda imágenes sin etiquetar en `datasets/unlabeled`.

```powershell
python collect_unity.py --port 8766 --output datasets/unlabeled
```

El colector y el servidor de inferencia usan el puerto `8766`; ejecútalos por separado. Para recolectar mientras configuras Unity para el puerto alternativo `8768`, ejecuta:

```powershell
python collect_unity.py --port 8768 --output datasets/unlabeled
```

El repositorio incluye `datasets/yolo_dataset/dataset.yaml`. Después de etiquetar las imágenes en formato YOLO, organiza el dataset así:

```text
datasets/yolo_dataset/
  dataset.yaml
  images/{train,val,test}/
  labels/{train,val,test}/
```

El YAML no fija `path`: Ultralytics usa la carpeta donde está `dataset.yaml` como raíz. Mantén las divisiones por escena o sesión para evitar fotogramas casi idénticos entre entrenamiento, validación y prueba. Usa una sola clase `person` (`0: person`); deja vacías las etiquetas YOLO de imágenes negativas.

## Entrenar, exportar y comparar

```powershell
python train_model.py --data datasets/yolo_dataset/dataset.yaml --epochs 100 --imgsz 640 --batch 8
python export_model.py --weights runs/detect/person_unity/weights/best.pt --precision all --data datasets/yolo_dataset/dataset.yaml
python evaluate_models.py --data datasets/yolo_dataset/dataset.yaml --split test --models models/person_fp32 models/person_fp16 models/person_int8
```

Las exportaciones aparecen en `models/person_fp32`, `models/person_fp16` y `models/person_int8`. Si alguna carpeta solicitada ya existe, el exportador aborta sin reemplazarla; agrega `--overwrite` para publicar las nuevas exportaciones. Primero completa el entrenamiento; INT8 usa el YAML para calibración y no debe calibrarse con el conjunto de prueba.

La evaluación escribe `model_comparison.csv` con precisión, recall, mAP50, mAP50-95 y latencia reportada por Ultralytics. Revisa también falsos positivos en imágenes negativas y mide el rendimiento en el hardware final.

## Ejecutar la API HTTP

`VISION_MODEL_PATH` es obligatorio. Las rutas relativas se resuelven desde esta carpeta. Ejemplo en PowerShell:

```powershell
$env:VISION_MODEL_PATH = "models/person_fp32"
uvicorn app.main:app --reload
```

La API está en `http://localhost:8000/docs` y ofrece `GET /health`, `GET /v1/detections/health` y `POST /v1/detections`.

## Ejecutar inferencia para Unity

En otra terminal, desde esta carpeta y con la misma variable configurada:

```powershell
$env:VISION_MODEL_PATH = "models/person_fp32"
python websocket_server.py --port 8766
```

Este servidor responde a `CamaraWebSocket` con los campos `id_dron`, `detectado`, `clase`, `confianza` y `latencia_ms`, más `detecciones` con las cajas. La lista incluye clases humanas `person`, `pedestrian` y `people`, normalizadas como `person`.

`python/servidor_vision.py` sigue disponible como servidor de prueba que muestra imágenes y envía respuestas vacías. No corre inferencia OpenVINO. No inicies ese servidor de prueba, el colector y el servidor de inferencia al mismo tiempo en el mismo puerto.

Para probar un artefacto con una imagen local:

```powershell
python predict_model.py --image bus.jpg
```

## Pruebas

Desde la raíz del repositorio:

```powershell
python -m pytest
```

Las pruebas usan imágenes pequeñas, datos temporales y detectores simulados; no entrenan modelos ni generan métricas reales.
