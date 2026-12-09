# Coordinación y validación de drones

Modo de detección y coordinación en `python/coordinacion.py`. Usa agentes reales
de AgentPy, reutiliza `PersonDetector` y `TargetMatcher` de `Intel-Drone-Vision`
y se conecta a la escena mediante los WebSockets existentes. Ocupa los puertos
8766 y 8767; no se ejecuta al mismo tiempo que los servidores de demostración.
Acumula los paquetes `VIS1` con `CoverageGrid` y `MetricsTracker` de
`swarm_agents/evaluation/`, y guarda cobertura y distancia por dron al cerrar.
Al iniciar valida que ambos puertos estén libres; si alguno está ocupado indica
qué servidor detener. Unity envía el mapa de obstáculos por 8767 y el enjambre
permanece detenido hasta validarlo.

## Instalación y ejecución

Desde la raíz del repositorio, con Python 3.11 o 3.12:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r python/requirements-coordination.txt
.\.venv\Scripts\python.exe python/coordinacion.py --preparar-modelo
.\.venv\Scripts\python.exe python/coordinacion.py --drones 3 --color naranja
```

La preparación descarga **YOLO11n preentrenado en COCO** y lo exporta a OpenVINO
en `.venv/models/yolo11n_openvino_model/`. Es una descarga inicial, no un nuevo
entrenamiento. Los pesos y el entorno quedan fuera de Git. El servidor normal
usa los archivos locales y no descarga un modelo como sustitución silenciosa.
Si ya existe `Intel-Drone-Vision/models/yolo11n_openvino_model/`, se utiliza ese
directorio por defecto. También se puede indicar `--modelo RUTA_AL_DIRECTORIO`.

Para ejecutar un checkpoint fine-tuned en PyTorch sin OpenVINO, pasa el archivo
`.pt` directamente y omite `--preparar-modelo`. Ejemplo desde la raíz del repo:

```powershell
.\.venv-yolo-gpu\Scripts\python.exe python\coordinacion.py --drones 3 --color naranja --modelo "Intel-Drone-Vision\runs\personas_yolo11n_gpu_ronda2\weights\best.pt"
```

Iniciar el servidor, esperar el mensaje `Inicia Unity` y dar Play en la escena
`Bosque`, con la configuración descrita en `SETUP_UNITY.md`. Este proceso ocupa
los puertos 8766 y 8767: detener primero los dos servidores de prueba si estaban
abiertos. Mantener `Altura Relativa Al Suelo` activado en `ManagerEnjambre`.
En el HUD de Unity, el selector `Vista de cámara` permite mostrar a pantalla
completa la cámara de un dron o volver a la `Vista general`.

Colores admitidos: naranja, rojo, azul, verde, amarillo, negro y blanco; también
sus nombres en inglés. La misión se selecciona con `--color`: no hay un modelo
de lenguaje que interprete descripciones libres o cuadrantes. El número de
drones puede ir de 3 a 12; los identificadores son `MAV_1`, `MAV_2`, etc.

## Comportamiento

1. Cada dron patrulla una franja del área de 200 × 200 m mediante un barrido
   de ida y vuelta, a 30 m sobre el suelo. Si la ruta queda bloqueada y hay
   una columna vertical libre, puede subir hasta 10 m para pasar sobre las copas.
2. YOLO detecta personas y el comparador existente revisa el color del torso.
   Una persona proyectable con confianza >= 0.35 crea una duda aunque el color
   aún no coincida; los drones se acercan para seguirla y comprobarla. Los
   píxeles solos no cuentan como coordenadas del mundo.
3. El dron pasa a `duda` y solicita al dron libre más cercano que lo ayude.
   Ambos se acercan al candidato y lo siguen si se desplaza. Al iniciar el
   descenso, conservan el punto de revisión hasta llegar a 5 m sobre el suelo;
   después pueden reajustarlo si la persona se mueve. Buscan una columna
   despejada a 4, 6, 8, 10, 12, 14, 16 o hasta 18 m horizontalmente.
   El resto sigue patrullando.
4. Se confirma cuando **dos drones distintos** aportan **dos frames consecutivos
   cada uno**, con confianza de persona >= 0.65 y proporción de color >= 0.20.
   Los votos solo cuentan desde el punto cercano de revisión, deben tener como
   máximo 3 segundos y corresponder a ubicaciones dentro de un radio de 4 m del
   candidato. Repetir un frame no suma. Un frame sin coincidencia o de baja
   confianza rompe la secuencia de ese dron. Desde el punto cercano, dos
   detecciones consecutivas de la persona con color claramente distinto
   descartan el candidato y ambos drones vuelven de inmediato a sus rutas.
   Mientras esa persona siga visible como un descarte, no se vuelve a convocar
   al enjambre por ella. Se reconsidera si coincide con el color, se desplaza
   más de 8 m o deja de verse durante 8 segundos.
5. Una duda desaparece después de 8 segundos sin detecciones coincidentes o
   30 segundos sin lograr consenso. Los drones vuelven a sus rutas.
6. Un hallazgo confirmado queda registrado y sus drones se detienen en rojo.
   Los demás continúan. Reiniciar el proceso para comenzar una nueva misión.

Las constantes se encuentran en `Coordination.setup()` y los umbrales en
`observe()`. La separación mínima de comandos es 6 m; se revisa toda la
trayectoria de cada paso de 0.1 s. Un movimiento conflictivo se detiene.

### Mapa y planificación de rutas

`ManagerEnjambre` envía al conectar un mensaje versionado `mapa_obstaculos` por
8767. Incluye el rectángulo y resolución del terreno y obstáculos con centro
X/Z, radio conservador y altura relativa al suelo. Unity deriva árboles con
collider desde `TerrainData.treeInstances` y colliders físicos fijos de la
escena; descarta terreno, triggers y objetos bajo personas. El mapa es estático
durante la corrida.

Python valida la versión, dimensiones, resolución de 1 m, cobertura del área
de patrullaje, finitud y límites de cada obstáculo. El planificador A* considera el radio del
dron y un margen de 1 m, evita cortes diagonales entre celdas y consulta la
altura del obstáculo para los niveles de vuelo. Cada waypoint de patrullaje y
cada observación de candidato obtiene una ruta; los puntos de observación se
eligen a 4 m del candidato (con alternativas entre 6 y 12 m si hace falta), con
descenso vertical despejado de 30 a 5 m. Si el candidato se desplaza al menos
0.5 m, se actualiza su posición estimada, se descartan los votos previos y los
dos drones recalculan sus puntos para seguirlo. Los puntos se mantienen
separados al menos 6 m. Si no hay ruta segura, el dron conserva su posición,
muestra `esperando_ruta` y reintenta al cambiar el destino o después de un
segundo. Cuando se descarta o vence la duda, vuelve al barrido. Sin un mapa
válido, Python no publica posiciones de drones ni acepta votos de confirmación.

## Comunicación

Se mantiene el protocolo existente de posiciones, estados y enlaces en 8767.
Cada dron agrega `estado_ruta`, `mirando_objetivo` y coordenadas del objetivo
para orientar la cámara durante la ayuda. El estado incluye además
`tiempo_hasta_hallazgo_s`, estado del mapa y métricas de visión (`frames`, FPS,
latencia media, cobertura, frames de visibilidad y última detección/confianza
por dron). `ManagerEnjambre` dibuja el HUD y distingue la ausencia de datos de
un valor cero.
La latencia incluye decodificación, espera para inferencia e inferencia. Los FPS
son frames procesados por segundo desde que se creó el servidor, no FPS de Unity.

Antes de cada JPG, `CamaraWebSocket.cs` envía por la misma conexión la pose de
esa captura como texto, seguida del JPG binario y, si hay terreno activo, la
máscara `VIS1`:

```json
{
  "tipo": "camara", "id_dron": 1,
  "posicion": {"x": 0, "y": 30, "z": 0},
  "frente": {"x": 0, "y": -1, "z": 0},
  "derecha": {"x": 1, "y": 0, "z": 0},
  "arriba": {"x": 0, "y": 0, "z": 1},
  "fov": 60, "aspecto": 1.7778, "suelo": 0
}
```

La orientación del ejemplo es vertical; en ejecución se envía la orientación
real. La pose se captura antes del envío y solo se consume una vez. El servidor
de cobertura ignora el texto y procesa el JPG y `VIS1`; este servidor consume la
pose y el JPG para detección y el paquete `VIS1` para cobertura. Un cliente
antiguo que solo envía JPG recibe detecciones, pero no participa en el consenso
por falta de localización ni actualiza cobertura.

La respuesta del JPG conserva `detectado`, `clase`, `confianza` y `latencia_ms`,
y agrega las cajas, atributos, estado y disponibilidad de localización. Después
de cada máscara, Unity recibe otro JSON con `coverage_pct`, `covered_samples`,
`covered_area_m2`, `distance_total_m` y `visible_area_by_drone_m2`. `detectado`
significa que hay una persona; `estado: confirmado` significa consenso sobre la
misión. La inferencia se serializa en un hilo para no bloquear el movimiento ni
usar simultáneamente la misma instancia de YOLO desde distintas cámaras.

## OpenVINO como entrega separada

La preparación del entorno y del modelo queda a cargo de otra tarea. Requiere
Python 3.11 o 3.12, `python/requirements-coordination.txt` y ejecutar
`python/coordinacion.py --preparar-modelo`. El servidor espera un directorio con
archivos `.xml` y `.bin` en `.venv/models/yolo11n_openvino_model/` o en
`Intel-Drone-Vision/models/yolo11n_openvino_model/`; también acepta `--modelo`.
Las pruebas de coordinación usan un detector controlado y no descargan pesos.
La inferencia real debe verificarse después de que el responsable entregue el
artefacto.

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s python -p test_coordinacion.py -v
```

Incluyen reparto de zonas, acercamiento, ayuda, consenso, frames repetidos,
personas en ubicaciones diferentes, color incorrecto, caducidad, separación
durante el movimiento, mapas inválidos, rutas A*, espera sin ruta, estado del HUD,
diagnóstico de puertos y WebSockets con JPG reales y un detector controlado.
Si está descargado el modelo local, también ejecutan inferencia OpenVINO real
sobre `Intel-Drone-Vision/bus.jpg`. Esa imagen prueba la detección de personas;
no acredita precisión sobre la escena del bosque ni sobre ropa naranja.

## Límites del prototipo

- La ubicación usa el pie del bbox y la intersección del rayo de cámara con un
  plano a la altura del terreno bajo el dron. Los bboxes cortados por abajo se
  descartan para el consenso. En pendientes, con oclusiones o personas muy
  cercanas, la aproximación puede fallar: no es identificación de personas.
  Para resolverlo sería necesario proyectar cada caja contra el terreno real.
- El detector y el comparador de color se conservan tal como están. No se
  reentrena YOLO ni se mide aquí precisión con un conjunto etiquetado del bosque.
- La separación opera sobre comandos de AgentPy, no sobre posiciones reales
  devueltas por Unity. No planifica alrededor de árboles ni garantiza cero
  colisiones físicas; los conteos existentes permanecen en Unity. Una disputa
  de espacio puede detener drones hasta que caduque la solicitud de apoyo.
- Este perfil calcula métricas de cobertura y las guarda en CSV, pero no dibuja
  el mapa OpenCV que muestra el perfil de demostración.
- La cámara mantiene la orientación que controla `VisualDron`. No se incorpora
  un gimbal ni teleoperación. Si una vista no permite reobservar al candidato,
  se agota el tiempo de validación y los drones retoman la búsqueda.

Referencias de las APIs empleadas:
[AgentPy](https://agentpy.readthedocs.io/en/stable/reference_models.html) y
[exportación OpenVINO de Ultralytics](https://docs.ultralytics.com/integrations/openvino/).
