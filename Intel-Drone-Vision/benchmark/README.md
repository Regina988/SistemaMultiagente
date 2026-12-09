# Benchmark YOLO11n: PyTorch y OpenVINO

Este paquete es independiente del servicio, Unity y AgentPy. No importa ni modifica el benchmark del directorio padre.

## Ejecutar

Desde la raíz `Intel-Drone-Vision`:

```powershell
python benchmark/benchmark.py
```

La comparación principal usa CPU para ejecutar los cuatro modelos en el mismo host:

```powershell
python benchmark/benchmark.py --device CPU
python benchmark/benchmark.py --device GPU.1
python benchmark/benchmark.py --device GPU.0
python benchmark/benchmark.py --device NPU
```

Opciones principales:

```powershell
python benchmark/benchmark.py --warmup 20 --iterations 100 --repetitions 3 --imgsz 640
python benchmark/benchmark.py --images-dir datasets/unlabeled --max-images 32
python benchmark/benchmark.py --data-yaml datasets/yolo_dataset/dataset.yaml --split test
python benchmark/benchmark.py --source-id yolo11n-sha256:IDENTIFICADOR_VERIFICADO
```

`--source-id` es una comprobación adicional opcional: si se usa, debe ser el SHA256 de `Model/best.pt`. No sustituye a la evidencia de procedencia de los IR.

## Modelos esperados

El script busca exactamente:

```text
Model/best.pt
models/person_fp32/*.xml + *.bin
models/person_fp16/*.xml + *.bin
models/person_int8/*.xml + *.bin
```

BASE se carga con `ultralytics.YOLO` y PyTorch; no se reexporta. Cada directorio OpenVINO debe contener exactamente un XML y el BIN compañero con el mismo nombre base. Si falta o no compila un modelo, el benchmark registra el error y continúa con las variantes restantes. Lee `metadata.yaml` / `metadata.json` cuando estén presentes.

El SHA256 de `Model/best.pt` se calcula en cada ejecución y se registra como peso fuente de BASE. Los modelos OpenVINO solo se consideran de la misma procedencia si sus metadatos incluyen ese mismo SHA256 en un campo reconocido (`source_sha256`, `weights_sha256`, `base_weights_hash`, `source_model_id` o `weights_id`). La ausencia de esa evidencia deja la comparación y el ganador global como no verificados, incluso si se proporciona `--source-id`.

La precisión de almacenamiento se infiere de los tipos de los nodos Constant del IR. La precisión de ejecución se reporta mediante el dispositivo OpenVINO compilado; OpenVINO puede usar kernels de precisión mixta. No se etiqueta un modelo como INT8 por el nombre del directorio.

## Imágenes y datos

Se buscan imágenes en este orden:

1. `datasets/yolo_dataset/images/test/`
2. `datasets/unlabeled/`
3. `datasets/`

También se puede dar `--images-dir`. Todas las variantes usan la misma lista de imágenes, el mismo resize, confianza e IoU. Si hay modelo compilable pero no hay imágenes reales, se crea una imagen sintética reproducible para rendimiento y el informe marca:

```text
DATA TYPE: SYNTHETIC — PERFORMANCE ONLY
```

Una imagen sintética nunca se usa para accuracy. Si no hay ningún modelo cargable, no se hace inferencia ni se fabrican resultados.

Para accuracy se necesita un YAML YOLO y un split completo con etiquetas `.txt` para cada imagen. Se evalúa `person` (class 0) en el split indicado. Imágenes negativas requieren un `.txt` vacío. Si faltan etiquetas o cajas de persona, precision/recall/F1/mAP quedan como `N/A`.

## Mediciones

- 20 warm-ups, 100 iteraciones y 3 repeticiones por defecto; configurables por CLI.
- Tiempo de carga y compilación se separan de los tiempos por imagen.
- Preprocessing: BGR→RGB, resize a 640×640, conversión y layout de tensor.
- OpenVINO inference: llamada `InferRequest.infer` solamente.
- Postprocessing: lectura/verificación del output, decodificación YOLO y NMS.
- FPS de inferencia = `1000 / mean inference latency`.
- Throughput del pipeline = `1000 / mean (preprocess + inference + postprocess)` para procesamiento secuencial.
- BASE latency de inferencia interna: N/A. Ultralytics no ofrece en esta ruta una medición equivalente a `InferRequest.infer`.
- BASE pipeline: tiempo de pared alrededor de `YOLO.predict()` y conversión de detecciones; incluye el preprocesamiento, ejecución PyTorch y postprocesamiento internos de Ultralytics. El dato de pipeline sí representa extremo a extremo, pero sus límites internos no coinciden exactamente con las etapas OpenVINO.
- La carga BASE mide construcción de `YOLO` y traslado al dispositivo PyTorch; la carga/compilación OpenVINO se registra por separado. BASE usa CPU al seleccionar `--device CPU`; para GPU solo se ejecuta con CUDA disponible. Otros dispositivos PyTorch no soportados producen error explícito para BASE.
- CPU del proceso se normaliza contra la capacidad lógica total del equipo; RAM es RSS del proceso Python.
- GPU se registra solo si el dispositivo ejecutado es OpenVINO GPU. NVIDIA usa `nvidia-smi` (telemetría del dispositivo, potencialmente compartida); GPU Intel reporta N/A si no hay telemetría utilizable.

El P95/P99 se calcula sobre la distribución de latencias medida por repetición y se conserva cada repetición en CSV.

## Comparabilidad y selección

No se declara ganador global si falta un modelo, las arquitecturas/clases/dimensiones no coinciden, no se verifica la procedencia común por SHA256 o no hay accuracy válida de los cuatro modelos con ground truth. FP32 se usa únicamente como baseline para agreement; no es ground truth.

Cuando todos los requisitos están presentes, la selección Balanced utiliza 60% mAP50-95, 25% velocidad relativa del pipeline y 15% RAM relativa. Las métricas parciales se reportan, pero no equivalen a una recomendación final.

## Resultados

Los artefactos se guardan en `benchmark/results/`:

- `benchmark_results.csv`: una fila por modelo y repetición.
- `benchmark_summary.json`: entorno, dispositivos, modelos, configuración, accuracy y selección.
- `benchmark_report.txt`: tabla y definiciones.
- PNG de latencia, FPS/throughput, CPU, RAM, tamaño y métricas de accuracy (solo si existe ground truth).

No sobrescribe datasets, modelos ni archivos del servicio. Los resultados se regeneran en el directorio de resultados del benchmark.

## Tests

Desde la raíz del proyecto:

```powershell
python -m pytest benchmark/tests -v
```

Ejecución CPU con los mismos valores usados para la comparación etiquetada:

```powershell
python benchmark/benchmark.py --device CPU --images-dir .\fotos --data-yaml .\datasets\person_calibration.yaml --split val --warmup 20 --iterations 100 --repetitions 3 --imgsz 640 --max-images 0
```
