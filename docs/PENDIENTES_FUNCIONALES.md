# Pendientes para cerrar la integración

Este documento registra lo que falta después de conectar la cobertura `VIS1`.
La guía de presentación se toma como referencia para la demo; no convierte por
sí sola cada sugerencia en un requisito de software.

## Estado actual

- Unity envía pose, JPEG y máscara `VIS1` por WebSocket.
- El perfil de coordinación detecta personas, reúne votos de varios drones,
  publica sus estados hacia Unity y acumula cobertura y distancia.
- Unity muestra posición y estado de cada dron, y las respuestas de cámara se
  escriben en la consola de Unity.
- Hay dos perfiles separados: demo de cobertura (`servidor_enjambre.py` y
  `servidor_vision.py`) y detección/coordinación (`coordinacion.py`). No se
  ejecutan simultáneamente porque comparten puertos.

## Pendientes funcionales

### P0 - Mostrar métricas durante la demo

La guía pide que la demo funcional muestre métricas en pantalla (sección 1,
diapositiva 9). No especifica un HUD ni exige que el panel esté dentro de
Unity. Hoy Unity recibe la respuesta de cobertura, pero la imprime en la
consola; el estado `vision` del servidor tampoco se representa en la vista.

**Cambio propuesto:** presentar en la vista de la demo, como overlay de Unity o
panel de métricas visible junto a la simulación:

- cobertura global acumulada;
- FPS de inferencia y latencia media;
- detecciones y estado de consenso por dron.

**Criterio de aceptación:** durante una corrida en vivo, los valores se
actualizan sin abrir la consola y distinguen claramente “sin dato” de cero.
La comparación detallada de rendimiento se registra aparte como benchmark.

### P0 - Definir una sola fuente de movimiento para el perfil final

`python/coordinacion.py` utiliza un barrido por franjas y publica sus posiciones
a Unity. El movimiento Boids/exploración de `swarm_agents/model.py` es otro
modelo y no controla esos drones en Unity. La demo puede funcionar con el
barrido actual, pero no debe presentarse como si ambos controladores fueran el
mismo sistema.

**Decisión requerida para cerrar el alcance:**

1. Conservar el barrido de `coordinacion.py` como controlador del perfil final
   y documentar Boids/exploración como experimento separado; o
2. Integrar Boids/exploración en el servidor que recibe visión y envía el
   estado a Unity.

**Criterio de aceptación:** el perfil elegido tiene un único modelo de estado
que consume observaciones, decide movimiento y publica las posiciones que se
ven en Unity. La arquitectura y la demo describen esa misma ruta.

### P1 - Resolver obstáculos físicos

El perfil coordinado mantiene separación entre drones deteniendo movimientos
que se acercarían demasiado. Unity cuenta y registra contactos con árboles,
suelo u otros colliders, pero el controlador no evita obstáculos ni recalcula
una ruta al detectarlos.

**Cambio propuesto:** añadir evitación/replanificación en la capa que controla
el movimiento, o declarar explícitamente que la evitación de obstáculos queda
fuera del alcance de esta demo.

**Criterio de aceptación si se implementa:** una ruta que intersecta un
obstáculo se desvía o se detiene de forma segura, se conserva la separación
entre drones y el agente puede reanudar el patrullaje. La guía también pide
explicar qué ocurre ante una colisión inminente (sección 2, casos críticos).

### P0 - Validar el recorrido completo en el entorno compatible

La integración de código está conectada, pero para declarar lista la corrida
hay que verificar en Unity: conexión a ambos puertos, creación de cámaras con
IDs correctos, recepción de poses/JPEG/`VIS1`, movimiento, estados, cobertura y
cierre con CSV. La compilación y esa corrida en vivo no quedaron verificadas.

El entorno disponible en la revisión usa Python 3.13, websockets 17 y OpenCV 5;
el perfil de coordinación declara websockets `<16`, OpenCV `<4.12` y la guía
del proyecto recomienda Python 3.11/3.12. Preparar un entorno compatible es
necesario para ejecutar las pruebas de protocolo sin cambiar los límites de
dependencias del proyecto.

**Criterio de aceptación:** Unity compila y una corrida de humo con los
servidores documentados completa el flujo de ida y vuelta sin errores de
protocolo. La prueba real del detector queda pendiente del modelo OpenVINO.

## Fuera de este backlog

La instalación de OpenVINO y la descarga/exportación del modelo se mantienen
como los dos pendientes que el equipo ya identificó. Este documento registra
los demás puntos; no cambia el alcance del modelo ni afirma que la guía sea una
especificación contractual del socio formador.
