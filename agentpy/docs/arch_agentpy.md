# Arquitectura de AgentPy – Enjambre de Drones

## 1. Estructura del proyecto

La simulación con AgentPy estará dentro de `python/`, separada de los servidores actuales.

```text
python/
│
├── servidor_enjambre.py
├── servidor_vision.py
│
└── swarm_sim/
    ├── main.py
    ├── model.py
    │
    ├── agents/
    │   ├── __init__.py
    │   └── drone_agent.py
    │
    ├── navigation/
    │   ├── __init__.py
    │   ├── movement.py
    │   ├── exploration.py
    │   └── boids.py
    │
    ├── evaluation/
    │   ├── __init__.py
    │   ├── coverage.py
    │   └── metrics.py
    │
    └── communication/
        ├── __init__.py
        └── unity_bridge.py
```

## 2. Archivos y responsabilidades

### Archivos principales

| Archivo | Función |
|---|---|
| `main.py` | Configura los parámetros e inicia la simulación. |
| `model.py` | Crea los drones y controla los pasos de simulación. |
| `drone_agent.py` | Define las propiedades de cada dron y su comportamiento individual. |

### Navegación (`navigation/`)

Aquí estarán los algoritmos que controlan el movimiento y la coordinación del enjambre.

| Archivo | Función |
|---|---|
| `movement.py` | Calcula velocidades y actualiza posiciones. |
| `exploration.py` | Distribuye y organiza la exploración del terreno. |
| `boids.py` | Implementa separación, alineación y cohesión entre drones. |

### Evaluación (`evaluation/`)

Aquí se analizará qué tan bien están explorando los drones el bosque.

| Archivo | Función |
|---|---|
| `coverage.py` | Divide el terreno en una cuadrícula y registra las zonas exploradas. |
| `metrics.py` | Calcula cobertura, distancia recorrida y tiempo de exploración. |

### Comunicación (`communication/`)

| Archivo | Función |
|---|---|
| `unity_bridge.py` | Envía las posiciones y estados de los drones a Unity mediante WebSocket. |

---

## 3. Agentes

Cada dron será un agente independiente mediante la clase `DroneAgent`, que heredará de `ap.Agent`.

Cada agente tendrá las siguientes propiedades:

| Propiedad | Descripción |
|---|---|
| `drone_id` | Identificador único. |
| `position` | Posición actual (X, Y, Z). |
| `velocity` | Velocidad en los tres ejes. |
| `state` | Estado actual del dron. |
| `target` | Objetivo al que se dirige. |

Las posiciones y velocidades se manejarán mediante tuplas:

```python
position = (x, y, z)
velocity = (vx, vy, vz)
```

Se utilizará el mismo sistema de coordenadas que Unity, donde Y representa la altura.

Las posiciones iniciales se recibirán mediante los parámetros de la simulación. No se generarán aleatoriamente ni se definirán directamente dentro de la clase `DroneAgent`.

## 4. Funcionamiento de la simulación

`model.py` será el encargado de administrar el enjambre. Sus funciones principales serán:

1. Crear los drones según la cantidad indicada.
2. Asignar sus posiciones y propiedades iniciales.
3. Ejecutar los comportamientos de los agentes.
4. Actualizar sus posiciones y estados.
5. Proporcionar la información necesaria para evaluar la exploración y comunicarse con Unity.

Cada paso de simulación seguirá este orden:

1. Obtener las posiciones y estados actuales.
2. Calcular los movimientos de los drones.
3. Aplicar los algoritmos de navegación y coordinación.
4. Actualizar las posiciones.
5. Registrar la cobertura del terreno.
6. Actualizar las métricas.
7. Enviar el estado de los drones a Unity.

La evaluación utilizará las posiciones después de actualizar el movimiento.

## 5. Evaluación de cobertura

El terreno se representará mediante una cuadrícula bidimensional sobre los ejes X y Z.

Por ejemplo, si el área de búsqueda mide 200 × 200 metros y cada celda mide 5 × 5 metros, tendremos:

\[
40 \times 40 = 1600 \text{ celdas}
\]

Cada celda indicará si esa zona ya fue explorada.

### Cálculo de cobertura

Inicialmente, se utilizará un radio de cobertura configurable alrededor de cada dron. Una celda se marcará como explorada cuando su centro se encuentre dentro de ese radio.

\[
d = \sqrt{(x_c-x_d)^2+(z_c-z_d)^2}
\]

Donde:

- \(x_c,z_c\): centro de la celda.
- \(x_d,z_d\): posición del dron.
- \(d\): distancia entre ambos puntos.

Si \(d \leq R\), la celda se considera explorada.

Esta primera versión no considera obstáculos visuales ni el campo de visión real de la cámara.

### Métricas

Se calcularán tres métricas principales:

**Porcentaje de cobertura**

\[
C = \frac{\text{Celdas exploradas}}{\text{Celdas totales}}\times100
\]

**Distancia recorrida**

Se sumará la distancia entre las posiciones consecutivas de cada dron.

\[
D_i = \sum_{t=1}^{n-1}\|p_{t+1}-p_t\|
\]

**Tiempo de exploración**

Se calculará a partir de los pasos de simulación y su duración.

### Conexión con navegación

El módulo de evaluación recibirá las posiciones de los drones en cada paso.

La función inicial será:

```python
def update_coverage(drones, coverage_grid):
    pass
```

Esta función actualizará las celdas exploradas utilizando las posiciones de los agentes. No modificará sus movimientos ni sus estados.

## 6. Comunicación con Unity

La comunicación se realizará mediante WebSocket, siguiendo el formato definido en `docs/COMUNICACION.md`.

Se enviarán:

- Identificador del dron.
- Posición XYZ.
- Estado actual.
- Enlaces de comunicación entre drones.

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

Cuando esté implementado `DroneAgent`, se sustituirán estos datos por las posiciones de los agentes de AgentPy.


## 7. Resultado esperado

Al finalizar, AgentPy permitirá:

1. Representar varios drones como agentes independientes.
2. Simular su movimiento y coordinación.
3. Distribuir la exploración del bosque.
4. Medir la cobertura y eficiencia de la búsqueda.
5. Enviar las posiciones y estados a Unity para visualizar la simulación.