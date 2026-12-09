# Arquitectura de AgentPy y cobertura

## Organización del código

El paquete de simulación está en `swarm_agents/`. La carpeta `agentpy/` contiene
el puente del protocolo `VIS1` y un lanzador batch que importa el modelo real.

```text
agentpy/
├── communication/unity_bridge.py   # Decodifica paquetes VIS1
└── main.py                          # Corrida batch de humo

swarm_agents/
├── agents/drone_agent.py            # Estado de cada agente
├── evaluation/coverage.py           # Máscara y rejilla acumulada
├── evaluation/metrics.py            # Distancia y tiempo
├── navigation/                      # Movimiento, exploración y coordinación
└── model.py                         # DroneModel y métricas AgentPy

python/
├── servidor_vision.py               # Demo: mapa OpenCV y modelo AgentPy
└── coordinacion.py                  # Detección, consenso y métricas VIS1
```

`python/servidor_vision.py` y `python/coordinacion.py` son perfiles separados;
ambos usan los puertos 8766 y 8767 y no deben ejecutarse a la vez. El primero
publica el estado de `DroneModel` por 8767. `python/servidor_enjambre.py` es un
publicador alternativo de posiciones de prueba y tampoco debe ejecutarse junto
al perfil de visión.

## Componentes

| Archivo | Responsabilidad |
|---|---|
| `swarm_agents/model.py` | Crea `DroneAgent`, asigna objetivos, actualiza movimiento y acumula las observaciones de cámara. |
| `swarm_agents/evaluation/coverage.py` | Decodifica una máscara de 200 × 200 muestras de 1 m² y calcula la unión sin contar solapamientos dos veces. |
| `swarm_agents/evaluation/metrics.py` | Suma distancia entre posiciones recibidas por cámara y conserva el área visible por dron. |
| `agentpy/communication/unity_bridge.py` | Decodifica cabecera, pose, encuadre y máscara del mensaje `VIS1`. |
| `python/coordinacion.py` | Acumula `VIS1` con `CoverageGrid`/`MetricsTracker`, ejecuta detección y consenso, y guarda CSV al cerrar. |

El `DroneModel` usa `CoordinationManager`, navegación Boids y objetivos de
exploración. El perfil demo recibe posiciones de cámara y máscaras desde Unity
y publica su estado por 8767; el perfil de coordinación usa su propio
`Coordination` de AgentPy para patrullar y validar hallazgos.

## Flujo de cobertura en vivo

1. Unity envía pose, JPEG y después la máscara `VIS1` por el puerto 8766.
2. El puente valida y decodifica la máscara y sus metadatos.
3. `servidor_vision.py` inicializa `DroneModel` antes de abrir los puertos. La
   primera máscara válida se encola con `queue_camera_observation` y habilita
   los pasos AgentPy, que actualizan cobertura, distancia y tiempo.
4. `coordinacion.py` procesa cada `VIS1` directamente, actualiza la cobertura
   antes de responder con el porcentaje y las áreas visibles.
5. Ambos perfiles guardan `coverage_metrics.csv` y `drone_metrics.csv` en
   `agentpy/results/` al cerrar.

La rejilla cubre X/Z = -100 a 100 m y contiene 40 000 muestras de 1 × 1 m. La
unión se calcula a esa resolución; el mapa demo agrupa las muestras en celdas de
5 × 5 m. La distancia se calcula con las posiciones XYZ del encabezado `VIS1`.

## Límites conocidos

- La visibilidad usa raycasts contra colliders activos de Unity. No analiza los
  píxeles ni representa vegetación que no tenga collider.
- El mapa OpenCV existe en el perfil demo; el perfil de coordinación reporta
  métricas y CSV, pero no abre ese mapa.
- El publicador alternativo `servidor_enjambre.py` sigue generando posiciones de
  prueba; no debe ejecutarse junto al servidor de visión que también ocupa 8767.
- El lanzador batch `agentpy/main.py` comprueba el ciclo del modelo con
  posiciones iniciales fijas; no simula cámaras reales.
