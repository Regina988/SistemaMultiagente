# Estado actual de Intel Drone Vision

## Alcance de este documento

Este inventario describe el contenido que existe actualmente en el directorio de trabajo `Intel-Drone-Vision` y el comportamiento del benchmark independiente. No describe como presentes los archivos que Git marca como eliminados.

## Estado del árbol del proyecto

Antes de crear este documento, la raíz de `Intel-Drone-Vision` contenía únicamente la carpeta `benchmark/`. Git muestra como eliminados varios archivos versionados del servicio y del flujo YOLO. No se restauraron ni modificaron esos archivos para crear el benchmark. Ahora la raíz también contiene este inventario.

### Archivos presentes

```text
Intel-Drone-Vision/
  ESTADO_ACTUAL_Y_BENCHMARK.md
  benchmark/
    .gitignore
    __init__.py
    benchmark.py
    README.md
    requirements.txt
    results/
      .gitkeep
      benchmark_report.txt
      benchmark_results.csv
      benchmark_summary.json
    tests/
      test_benchmark.py
```

También pueden aparecer carpetas `__pycache__/` generadas por Python; `benchmark/.gitignore` las excluye.

### Archivos originales que Git marca como eliminados

Estos paths aparecen con estado `D` en Git en el momento de la inspección:

```text
.gitignore
README.md
app/api/main.py
app/api/routes.py
app/core/config.py
app/main.py
app/schemas/detection.py
app/vision/__init__.py
app/vision/detector.py
app/vision/target_matcher.py
app/vision/unity_protocol.py
bus.jpg
collect_unity.py
dataset.example.yaml
datasets/yolo_dataset/dataset.yaml
evaluate_models.py
export_model.py
predict_model.py
requirements.txt
tests/test_api.py
tests/test_collect_unity.py
tests/test_config.py
tests/test_dataset_yaml.py
tests/test_detector.py
tests/test_export_model.py
tests/test_websocket_server.py
train_model.py
websocket_server.py
```

Por ese motivo, en el árbol actual **no existen** `app/`, `models/`, `datasets/`, `runs/`, `yolo11n.pt` ni los 26 tests anteriores. Esto es un estado del repositorio observado; el benchmark nuevo no causó esas eliminaciones.

## Benchmark independiente

El código está en [benchmark/benchmark.py](benchmark/benchmark.py). Es autónomo: no importa el servicio anterior y no requiere que FastAPI, Unity o AgentPy estén en ejecución.

Busca estas carpetas relativas a la raíz del proyecto:

```text
models/person_fp32/
models/person_fp16/
models/person_int8/
```

Cada variante debe tener exactamente un archivo `.xml` y el `.bin` compañero con el mismo nombre base. Un modelo faltante, ambiguo o no compilable queda marcado con su error; las otras variantes se siguen intentando.

## Cómo funciona `benchmark.py`

1. **Lee opciones.** Por defecto selecciona CPU, resolución 640, confianza `0.35`, IoU `0.45`, 20 warm-ups, 100 iteraciones y 3 repeticiones. Estos valores se pueden cambiar con argumentos.
2. **Inspecciona los modelos.** Verifica XML/BIN, carga el IR con OpenVINO, intenta compilarlo en el dispositivo pedido y registra las entradas/salidas, dimensiones, clases y metadatos disponibles. Calcula el tamaño y SHA-256 del BIN.
3. **Identifica precisiones.** Infiere FP32/FP16/INT8 a partir de los tipos almacenados en los nodos `Constant`; no confía en el nombre de la carpeta. La precisión de los kernels en ejecución se deja como `N/A` porque OpenVINO puede usar precisión mixta y no expone aquí una precisión fiable por inferencia. Registra por separado el dispositivo ejecutor real.
4. **Busca imágenes comunes.** Busca primero en `datasets/yolo_dataset/images/test/`, después en `datasets/unlabeled/` y luego en `datasets/`. `--images-dir` permite señalar otra carpeta. Por defecto utiliza hasta 32 imágenes; `--max-images 0` quita el límite. Las mismas imágenes se usan para todas las variantes.
5. **Si faltan imágenes**, genera una imagen determinista únicamente cuando haya al menos un modelo cargado. El informe queda marcado `SYNTHETIC — PERFORMANCE ONLY`; jamás calcula accuracy con esa imagen. Si no hay ningún modelo cargable, no hace inferencia ni crea datos sintéticos.
6. **Mide rendimiento.** Reutiliza un `InferRequest`. Separa preprocesamiento (BGR a RGB, resize, conversión y layout), inferencia (`InferRequest.infer`) y postprocesamiento (validación del tensor, decodificación YOLO y NMS). La carga y compilación del modelo no se incluyen en la latencia por imagen.
7. **Calcula métricas.** Por repetición calcula promedio, desviación estándar, mínimo, máximo, P50, P90, P95 y P99. FPS de inferencia es `1000 / latencia media de inferencia`; throughput de pipeline es `1000 / (preprocesamiento + inferencia + postprocesamiento)`, con ejecución secuencial.
8. **Monitorea recursos.** Usa `psutil` para CPU y memoria RSS del proceso Python. Solo usa `nvidia-smi` cuando OpenVINO informa un dispositivo NVIDIA como ejecutor; la telemetría es del dispositivo y puede incluir otros procesos. Para iGPU Intel, NPU o telemetría no disponible reporta `N/A` en las métricas GPU.
9. **Evalúa accuracy si hay ground truth.** `--data-yaml` y el split `test` o `val` deben apuntar a imágenes con sus etiquetas YOLO `.txt`; imágenes negativas llevan un `.txt` vacío. Calcula precision, recall, F1, mAP50, mAP50-95, falsos positivos y falsos negativos para la clase `person` (ID 0). Si faltan etiquetas o cajas de persona, las métricas quedan indisponibles.
10. **Compara predicciones.** FP16 e INT8 pueden compararse contra FP32 por agreement, diferencias de confianza/cajas y detecciones adicionales o perdidas. FP32 es solo el baseline de predicción, **no** ground truth.
11. **Decide si la comparación es válida.** No declara ganador global si falta una variante, no coinciden arquitectura/clases/entrada, no existe procedencia común verificada o falta accuracy real. Para verificar procedencia se puede pasar `--source-id`, pero solo después de comprobar que las variantes nacieron de los mismos pesos.
12. **Escribe resultados.** Guarda CSV detallado por repetición, JSON de resumen, informe de texto y gráficas en `benchmark/results/`. No crea gráficas para métricas ausentes.

Cuando están completos los tres modelos, el origen común y el ground truth, el criterio Balanced documentado usa 60% mAP50-95, 25% velocidad relativa del pipeline y 15% RAM relativa. Los líderes de rendimiento individuales se informan aparte y no se confunden con un ganador global.

## Estado experimental actual

El benchmark se ejecutó en CPU. El entorno registrado fue Windows 11, Python 3.13.14, OpenVINO 2026.5.0, Ultralytics 8.4.211, NumPy 2.4.3 y OpenCV 5.0.0. OpenVINO enumeró CPU, Intel Graphics (`GPU.0`), NVIDIA RTX 5060 Laptop (`GPU.1`) e Intel NPU.

No se pudieron cargar ni ejecutar modelos: las tres carpetas `models/person_fp32`, `models/person_fp16` y `models/person_int8` no existen en el árbol actual. Tampoco hay dataset ni imágenes. El resultado actual es:

- FP32, FP16 e INT8: `missing`.
- Datos: `NONE`, 0 imágenes.
- Latencia, FPS, recursos y accuracy: `N/A`.
- Ganador: ninguno.
- Gráficas: ninguna, porque no hay mediciones.

Los reportes actuales están en `benchmark/results/`. No son resultados de rendimiento; registran únicamente la ausencia de modelos y datos.

## Comandos

Desde la raíz `Intel-Drone-Vision`:

```powershell
python -m pip install -r benchmark/requirements.txt
python benchmark/benchmark.py
```

Opciones frecuentes:

```powershell
python benchmark/benchmark.py --device CPU --warmup 20 --iterations 100 --repetitions 3 --imgsz 640
python benchmark/benchmark.py --device GPU.1 --images-dir datasets/unlabeled
python benchmark/benchmark.py --data-yaml datasets/yolo_dataset/dataset.yaml --split test
python benchmark/benchmark.py --source-id ID_VERIFICADO_DE_LOS_PESOS
python -m pytest -v
```

Para poder comparar los formatos, primero deben volver a estar disponibles los modelos OpenVINO y las imágenes. Para afirmar precisión real se necesita además un split etiquetado completo. FP16 e INT8 no se generan automáticamente: el benchmark solo prueba modelos existentes y compilables.

## Tests presentes

El paquete nuevo tiene 13 pruebas en `benchmark/tests/test_benchmark.py`. Cubren validación de archivos XML/BIN, tipos almacenados, métricas de detección, escalado de etiquetas, agreement, comparabilidad, datos sintéticos deterministas y el caso sin modelos ni imágenes.

En la ejecución actual: **13 passed**. Las 26 pruebas originales no están en el árbol de trabajo porque Git muestra sus archivos como eliminados.
