# Arquitectura de AgentPy – Enjambre de Drones

## 1. Estructura del proyecto

La integración actual de AgentPy vive en `agentpy/`. El servidor de enjambre de `python/servidor_enjambre.py` sigue siendo un simulador de prueba independiente; todavía no publica el estado producido por AgentPy.

```text
agentpy/
    ├── main.py
    ├── model.py
    ├── agents/
    │   ├── __init__.py
    │   └── drone_agent.py
    ├── navigation/
    │   ├── movement.py
    │   ├── exploration.py
    │   └── biods.py
    ├── evaluation/
    │   ├── coverage.py
    │   └── metrics.py
    ├── communication/
    │   └── unity_bridge.py
    └── docs/
        └── arch_agentpy.md
```

Los módulos de `navigation/`, `evaluation/` y `communication/` usan paquetes implícitos de Python; por eso esas carpetas no tienen `__init__.py`.

## 2. Archivos y responsabilidades

### Archivos principales

| Archivo | Función |
|---|---|
| `main.py` | Configura los parámetros e inicia la simulación. |
| `model.py` | Crea los drones y controla los pasos de simulación. |
| `drone_agent.py` | Define las propiedades de cada dron. `agent_method()` todavía no implementa movimiento. |

### Navegación (`navigation/`)

Esta carpeta aún contiene marcadores sin algoritmos implementados. Los archivos existentes son:

| Archivo | Función |
|---|---|
| `movement.py` | Pendiente: calcular velocidades y actualizar posiciones. |
| `exploration.py` | Pendiente: distribuir la exploración del terreno. |
| `biods.py` | Marcador actual; todavía no hay implementación de Boids. |

### Evaluación (`evaluation/`)

Aquí se analizará qué tan bien están explorando los drones el bosque.

| Archivo | Función |
|---|---|
| `coverage.py` | Acumula muestras de 1 m² visibles según el encuadre y los colliders; las agrupa en celdas de 5 × 5 m. |
| `metrics.py` | Calcula cobertura acumulada, área visible por dron, distancia recorrida y tiempo simulado. |

### Comunicación (`communication/`)

| Archivo | Función |
|---|---|
| `unity_bridge.py` | Decodifica los mensajes de máscara `VIS1` de Unity; no publica estados del enjambre. |

---

## 3. Agentes

Cada dron se representa con un agente independiente mediante `DroneAgent`, que hereda de `ap.Agent`.

Cada agente tendrá las siguientes propiedades:

| Propiedad | Descripción |
|---|---|
| `drone_id` | Identificador único. |
| `camera_id` | ID numérico que vincula el agente con los mensajes de Unity. |
| `position` | Posición actual (X, Y, Z). |
| `velocity` | Velocidad en los tres ejes. |
| `state` | Estado actual del dron. |
| `target` | Objetivo al que se dirige. |
| `distance_traveled_m` | Distancia acumulada desde las posiciones recibidas. |
| `visible_area_m2` | Área visible en la captura más reciente. |

Las posiciones y velocidades se manejarán mediante tuplas:

```python
position = (x, y, z)
velocity = (vx, vy, vz)
```

Se utilizará el mismo sistema de coordenadas que Unity, donde Y representa la altura.

Las posiciones iniciales se recibirán mediante los parámetros de la simulación. No se generarán aleatoriamente ni se definirán directamente dentro de la clase `DroneAgent`.

## 4. Funcionamiento de la simulación

El modelo actual crea los agentes desde `num_drones`, asigna sus posiciones iniciales y administra las observaciones de cámara y las métricas. El movimiento, la coordinación y la publicación del estado del enjambre desde AgentPy siguen pendientes.

### Flujo implementado

1. Al recibir la primera máscara `VIS1`, iniciar AgentPy y crear los agentes configurados.
2. Validar y encolar las posiciones XYZ y máscaras recibidas de Unity.
3. En cada paso, incorporar las observaciones pendientes y registrar cobertura, distancia y tiempo.
4. En el modo en vivo, avanzar el reloj de AgentPy cada 0.25 s. Las posiciones vienen de las cámaras de Unity; AgentPy aún no mueve los drones ni transmite estados al puerto 8767.

En `agentpy/main.py`, la corrida batch solo comprueba el ciclo de AgentPy con posiciones iniciales fijas; no recibe máscaras ni calcula movimiento.

## 5. Evaluación basada en visibilidad

El área de búsqueda se mantiene en 200 × 200 m, de X/Z = -100 a 100. Unity divide el terreno en muestras de 1 × 1 m para la evaluación; el mapa visible agrupa cada bloque de 5 × 5 muestras en una celda de 5 × 5 m.

En cada captura, `CamaraWebSocket` usa la posición, orientación y campo de visión de la cámara para generar una máscara de muestras visibles del terreno. La oclusión se aproxima con los colliders habilitados en Unity; no se calcula a partir de la imagen ni representa necesariamente el follaje que no tenga collider.

Unity envía a Python una máscara por dron. El receptor de visión entrega la máscara al modelo AgentPy; este acumula la unión de muestras observadas durante la corrida. Las áreas vistas por varios drones no se cuentan dos veces.

### Métricas y salida

- `coverage_pct`: muestras únicas observadas divididas entre las 40 000 muestras del terreno.
- `visible_area_m2`: área visible en la captura más reciente de cada dron.
- `distance_traveled_m`: suma de distancias XYZ entre posiciones recibidas de ese dron.
- `distance_total_m`: suma de las distancias acumuladas del enjambre.
- `elapsed_sim_s`: número de paso multiplicado por la duración configurada (1 s por defecto).

AgentPy registra estas variables por paso. En el servidor en vivo, Unity envía capturas cada 0.5 s y AgentPy integra las máscaras cada 0.25 s; la simulación batch conserva un paso configurable de 1 s por defecto. La primera máscara inicia la corrida en `t=0`.

El mapa acumulado de OpenCV muestra cada celda de 5 × 5 m con intensidad proporcional a la fracción de sus 25 muestras de 1 m ya observadas, sin suavizado entre celdas. `servidor_vision.py` conserva las ventanas de imagen individuales y guarda las tablas AgentPy al cerrarse. El fondo uniforme no representa la distribución de los árboles.

## 6. Comunicación con Unity

La comunicación se realizará mediante WebSocket, siguiendo el formato definido en `docs/COMUNICACION.md`. El canal de cámara conserva el JPEG y agrega un mensaje `VIS1` con la pose, tres puntos del contorno proyectados al terreno y una máscara binaria de 200 × 200 muestras visibles.

El flujo actual es:

- Unity envía por el puerto 8766 un JPEG y un mensaje `VIS1` por captura.
- `servidor_vision.py` pasa las máscaras y posiciones a AgentPy y devuelve el JSON placeholder de detección.
- `servidor_enjambre.py` publica por el puerto 8767 las posiciones, estados y enlaces de prueba que consume Unity. AgentPy todavía no produce esos mensajes.

El formato deberá ser compatible con el servidor de prueba `servidor_enjambre.py`.

Ejemplo:

```json
{
    "drones": [
        {
            "id": "MAV_1",
            "x": 10.5,
            "y": 30.0,
            "z": 20.0,
            "estado": "patrullando"
        }
    ],
    "enlaces": []
}
```

El servidor actual seguirá utilizándose para probar Unity mientras se implementa la conexión con AgentPy.


### Trabajo inicial de evaluación

Para comenzar, se utilizarán posiciones de prueba:

```python
drones = [
    {
        "id": "MAV_1",
        "position": (10, 30, 20)
    },
    {
        "id": "MAV_2",
        "position": (25, 30, 40)
    }
]
```

Cuando se implementen los comportamientos de movimiento, estas posiciones fijas podrán sustituirse por las posiciones calculadas por AgentPy.


## 7. Objetivo pendiente

Al finalizar, AgentPy permitirá:

1. Representar varios drones como agentes independientes.
2. Simular su movimiento y coordinación.
3. Distribuir la exploración del bosque.
4. Medir la cobertura y eficiencia de la búsqueda.
5. Enviar las posiciones y estados a Unity para visualizar la simulación.
