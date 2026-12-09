# Comunicación Unity ↔ Python

Unity y Python se comunican por **WebSockets**. Python es el **servidor** y Unity se conecta como **cliente** al darle Play. Hay dos canales:

| Canal | Puerto | Dirección | Formato | Script en Unity |
|---|---|---|---|---|
| Enjambre (demo o coordinación) | `8767` | Python → Unity; en coordinación también mapa Unity → Python | JSON (texto) | `ManagerEnjambre.cs` |
| Cámara | `8766` | Unity → Python, con respuesta | Pose JSON, JPEG y máscara `VIS1` cuando hay terreno | `CamaraWebSocket.cs` |

```
 Unity ──(8767, al conectar) mapa de obstáculos ──▶ coordinacion.py
 Unity ──(8766) pose + JPEG + VIS1 ──▶ servidor Python
 Servidor Python ──(8767) posiciones, estados y métricas ──▶ Unity
```

Hay dos perfiles de ejecución que comparten `8766` y `8767`; no se deben arrancar
a la vez. Todos los servidores revisan la disponibilidad al abrir el canal y
convierten un conflicto de bind en un mensaje legible. El perfil demo integrado
usa únicamente `servidor_vision.py`: recibe cámaras, inicia AgentPy y publica
el enjambre. `servidor_enjambre.py` es un publicador alternativo de posiciones
de prueba y no debe ejecutarse junto al servidor de visión. El perfil de
coordinación usa únicamente `python/coordinacion.py`: detecta personas,
coordina los drones, acumula cobertura y publica métricas; no abre el mapa
OpenCV del perfil demo. Si un puerto está ocupado, el servidor indica qué
perfil o proceso debe detenerse.

## Canal 1: Enjambre de prueba (puerto 8767)

Python manda el estado completo del enjambre, idealmente **unas 10 veces por segundo**. Unity solo usa el mensaje más reciente.

```json
{
  "drones": [
    { "id": "MAV_1", "x": 10.0, "y": 30.0, "z": -5.0, "estado": "patrullando" },
    { "id": "MAV_2", "x": -40.0, "y": 30.0, "z": 20.0, "estado": "duda" }
  ],
  "enlaces": [
    { "origen": "MAV_2", "destino": "MAV_1" }
  ]
}
```

| Campo | Significado |
|---|---|
| `id` | Nombre del dron. Si es nuevo, Unity lo crea desde el prefab `Dron`. Si termina en número (`MAV_3`), ese número es su `id_dron` en el canal de visión. |
| `x`, `z` | Posición horizontal en metros. El terreno va de **-100 a 100** en X y en Z (200 × 200 m, centrado en el origen). |
| `y` | **Altura sobre el suelo** en metros (por ejemplo 30). Unity le suma la altura del terreno. Se puede cambiar a altura absoluta desmarcando *Altura Relativa Al Suelo* en `ManagerEnjambre`. |
| `estado` | `patrullando` (esfera verde), `duda` (amarilla) o `confirmado` (roja). |
| `estado_ruta` | `listo` o `esperando_ruta`; indica si el planificador encontró una ruta segura. |
| `mirando_objetivo`, `objetivo_x`, `objetivo_z` | En coordinación, orienta la cámara del dron hacia el candidato mientras se acerca. |
| `enlaces` | Pares de drones que se están comunicando. Unity dibuja una línea entre ellos. Puede ir vacío: `[]`. |

Unity mueve cada dron suavemente hacia la posición recibida. Python no necesita mandar rotaciones.

En coordinación, `ManagerEnjambre` envía el mapa de obstáculos por 8767 al
conectar y lo actualiza cada 500 ms. El mensaje tiene `tipo: "mapa_obstaculos"`,
`version: 1`, origen y tamaño del terreno, resolución de 1 m y una lista
`obstaculos`; cada elemento lleva `x`, `z`, `radio`, `y_min` y `y_max`. Las
alturas son relativas al terreno local. Unity deriva el mapa de los árboles
con collider y de los colliders físicos activos, incluidos los objetos móviles;
excluye terreno y triggers. El servidor de coordinación valida el mapa antes
de publicar drones y revisa la ruta activa cuando recibe cambios. Un mapa
ausente o inválido deja el enjambre en espera segura. El simulador demo ignora
este mensaje.

## Canal 2: Visión (puerto 8766)

Cada dron abre su propia conexión y manda una captura cada `intervaloCaptura`
segundos (0.5 s por defecto). Los mensajes se envían en este orden:

1. Pose de cámara en JSON de texto.
2. Imagen JPEG binaria con el ID del dron como primer byte.
3. Máscara `VIS1` binaria, si hay un terreno activo.

El servidor de coordinación asocia la pose al JPG siguiente y acumula el paquete
`VIS1`. El servidor de cobertura ignora el JSON y consume el JPG y la máscara.

**Mensaje de Unity → Python (binario):**

```
[ byte 0 ] [ bytes 1 … N ]
  id_dron    imagen JPG (1280×720 por defecto)
```

Ejemplo de lectura en Python:

```python
id_dron = mensaje[0]
frame = cv2.imdecode(np.frombuffer(mensaje[1:], np.uint8), cv2.IMREAD_COLOR)
```

**Máscara de visibilidad Unity → Python (binario):**

```text
[ "VIS1" ] [ id_dron ] [ dron XYZ ] [ rumbo XZ ] [ cámara XZ ] [ suelo izq/centro/der ] [ visible: 5000 bytes ]
```

El encabezado `VIS1` mide 57 bytes. La máscara 200 × 200 marca las muestras de suelo dentro del encuadre que no encuentran un collider entre la cámara y el terreno. Cada muestra representa 1 × 1 m en el área X/Z de -100 a 100 m, usa orden little-bit-first y el índice `iz * 200 + ix`. Es una aproximación basada en colliders: no equivale a analizar píxeles ni incluye follaje sin collider. El encabezado conserva la posición del dron, la posición y rumbo de la cámara y tres puntos del suelo proyectados desde el borde izquierdo, centro y borde derecho del encuadre. Python también acepta encabezados `VIS1` anteriores de 17, 25 y 49 bytes.

Python acumula la unión de las máscaras de todos los drones y capturas. En el servidor de visión en vivo, Unity captura cada 500 ms con fases iniciales fijas separadas entre los tres IDs; AgentPy integra las máscaras cada 250 ms. La ventana del mapa se redibuja cada 30 ms. Desde que una máscara llega al servidor, espera como máximo un paso de AgentPy (aprox. 250 ms), más el tiempo de procesamiento, para reflejarse en el mapa. El porcentaje total usa las 40 000 muestras únicas. El mapa superior agrega cada 25 muestras a una celda de 5 × 5 m sin interpolar los valores entre celdas. La simulación batch de `agentpy/main.py` conserva su paso configurable de 1 s.

La primera captura llega dentro de un intervalo de captura desde que se conecta cada cámara. El servidor de prueba publica estados para tres drones, que Unity crea y mueve. OpenCV muestra una ventana por cámara y `Mapa de calor` (cobertura acumulada).

**Respuesta de Python → Unity (JSON).** Unity registra la respuesta de cámara en
la consola y el perfil de coordinación también publica la última detección por
dron dentro del estado de enjambre. El HUD muestra detección/confianza recientes,
estado de consenso y cobertura, FPS de inferencia y latencia media. Antes de la
primera captura muestra “Sin dato”. El perfil de demostración devuelve
`detectado: false`; el perfil de coordinación devuelve las detecciones, la
disponibilidad de localización y el estado del consenso.

```json
{ "id_dron": 2, "detectado": false, "clase": "ninguna", "confianza": 0.0, "latencia_ms": 1.2 }
```

> El receptor de visión acepta mensajes grandes: `websockets.serve(..., max_size=None)` en el perfil demo y hasta 10 MB en coordinación. La conexión 8767 de coordinación admite mapas de hasta 10 MB.

## Ejecución local

Para el perfil de demostración integrado, desde `python/`:

```bash
cd python
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python servidor_vision.py     # recibe cámaras y publica AgentPy en 8767
```

Al cerrar `servidor_vision.py` o `coordinacion.py`, se guardan
`coverage_metrics.csv` y `drone_metrics.csv` en `agentpy/results/`.

Después, dar **Play** en Unity con la escena `Bosque`. Deben aparecer tres drones, una ventana OpenCV por cámara y el mapa de cobertura acumulada. No ejecute `servidor_enjambre.py` en paralelo: también usa el puerto 8767.

Para detección y coordinación, desde la raíz del repositorio se prepara el
modelo y se ejecuta un solo servidor (detiene antes los dos servidores de
demostración):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r python/requirements-coordination.txt
.\.venv\Scripts\python.exe python/coordinacion.py --preparar-modelo
.\.venv\Scripts\python.exe python/coordinacion.py --drones 3 --color naranja
```

Con el mensaje `Inicia Unity`, dar **Play** en la escena `Bosque`. Unity recibe
el porcentaje de cobertura en las respuestas de cámara; al detener el servidor
se guardan los CSV de métricas.

Para probar navegación, cámaras y cobertura sin descargar ni ejecutar
OpenVINO, inicia coordinación con visión desactivada y ventanas de depuración:

```powershell
cd python
python coordinacion.py --sin-vision --mostrar-ventanas
```

Inicia Unity después de que aparezca `Inicia Unity`. Las ventanas muestran los
JPEG recibidos y el mapa de cobertura acumulada; la detección de personas está
desactivada en este modo.

## Configuración en Unity

- **`ManagerEnjambre`**: GameObject vacío en la escena. Campo *Prefab Dron* = `Assets/Prefabs/Dron.prefab`.
- **Prefab `Dron`**: lleva `VisualDron` (movimiento, esfera de estado y conteo de colisiones) y `CamaraWebSocket` (captura y envío de imágenes).
- Las colisiones aparecen en la consola como advertencias `¡Colisión! …` y se cuentan en el campo *Colisiones* de `VisualDron`.
