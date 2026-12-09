# Cierre de la integración

Este documento registra lo que falta para dar por cerrada la demo coordinada
después de conectar la cobertura `VIS1`. La guía de presentación orienta la
demo; no convierte por sí sola cada sugerencia en un requisito contractual.

## Estado de implementación

- Unity envía pose, JPEG y máscara `VIS1` por WebSocket.
- El perfil final conserva el barrido por franjas de `coordinacion.py`.
- Una detección dudosa convoca al dron libre más cercano; dos drones en total
  investigan y el consenso mantiene los umbrales temporales y de confianza.
- Unity envía un mapa estático de obstáculos. Python valida el mapa y planifica
  rutas con A*, con espera segura cuando no encuentra ruta.
- El HUD de Unity muestra cobertura, FPS, latencia y última detección/confianza
  por dron, además del estado de ruta y del mapa.
- Los perfiles demo y coordinación conservan 8766/8767, son excluyentes y dan
  un diagnóstico cuando el puerto solicitado ya está ocupado.

## Pendiente de validación en vivo — P0

La implementación y las pruebas con detector controlado deben confirmarse en
Unity con la escena `Bosque`: conexiones a ambos puertos, recepción del mapa,
cámaras e IDs, pose/JPEG/`VIS1`, movimiento, apoyo ante una duda, rutas seguras,
métricas visibles y CSV al cerrar.

**Criterio de aceptación:** Unity compila y la corrida completa termina sin
errores de protocolo ni contactos físicos en las rutas verificadas. La prueba
con OpenVINO real depende de la entrega externa del modelo.

## Dependencia separada: OpenVINO y modelo

La instalación/preparación del entorno y la descarga/exportación de YOLO11n
quedan a cargo de otra tarea. El handoff requiere Python 3.11 o 3.12,
`python/requirements-coordination.txt`, el comando
`python/coordinacion.py --preparar-modelo` y un directorio de modelo con archivos
`.xml` y `.bin` en `.venv/models/yolo11n_openvino_model/` o
`Intel-Drone-Vision/models/yolo11n_openvino_model/`. El servidor también acepta
`--modelo RUTA`. Consultar [COORDINACION.md](COORDINACION.md) para los pasos y
las limitaciones de la validación real.
