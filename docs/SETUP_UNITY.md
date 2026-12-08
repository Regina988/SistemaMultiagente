# Configuración del proyecto Unity

Guía para abrir y trabajar el proyecto `droneSim` en Mac o Windows.

## Requisitos

| Qué | Valor |
|---|---|
| Versión de Unity | **6000.6.8f1** (exacta) |
| Plantilla | Universal 3D (URP) |
| Ubicación en el repo | `unity/droneSim/` |

> Usen **exactamente** la misma versión. Si Unity Hub pregunta si quieres convertir el proyecto a otra versión, responde **no** e instala la correcta.

## Instalar Unity

1. Instalar [Unity Hub](https://unity.com/download).
2. En Unity Hub: **Installs → Install Editor** y elegir `6000.6.8f1`.
   - Si no aparece, buscarla en el [archivo de versiones](https://unity.com/releases/editor/archive) y dar **Install with Hub**.
3. No se necesitan módulos extra para trabajar en el editor (solo para generar ejecutables).

## Abrir el proyecto por primera vez

```bash
git clone https://github.com/Regina988/SistemaMultiagente.git
```

1. En Unity Hub: **Projects → Add → Add project from disk**.
2. Seleccionar la carpeta `SistemaMultiagente/unity/droneSim`.
3. La primera vez tarda varios minutos: Unity genera la carpeta `Library/` local (no se sube al repo) y descarga los paquetes de `Packages/manifest.json` (por ejemplo Splines).
4. Abrir la escena principal: `Assets/Scenes/Bosque.unity`.
5. Dar **Play**: las personas caminan por sus rutas. Para ver los drones hay que correr los servidores de Python (ver [COMUNICACION.md](COMUNICACION.md)).

`Bosque.unity` es también la primera escena habilitada en Build Settings, por lo que los ejecutables arrancan en la simulación principal.

> El clone pesa ~500 MB porque incluye los assets del bosque y de las personas (ver más abajo). Es normal que tarde.

## Assets de terceros incluidos en el repo

Estos paquetes del Asset Store **ya vienen en el repo**, no hay que descargarlos ni importarlos:

| Paquete | Ubicación | Para qué | Origen |
|---|---|---|---|
| Essential Nature Pack (Polyeler) | `Assets/Polyeler/EssentialNaturePack/` | Árboles, rocas, plantas y texturas del bosque | [Asset Store](https://assetstore.unity.com/packages/3d/environments/essential-nature-pack-381800) |
| NPC Casual Set 00 (Chepatack) | `Assets/npc_casual_set_00/` | Personajes (solo los 6 con camiseta: `01m_*` y `01f_*`) | [Asset Store](https://assetstore.unity.com/packages/3d/characters/humanoids/humans/npc-casual-set-00-326131) |
| Human Basic Motions FREE (Kevin Iglesias) | `Assets/Kevin Iglesias/` | Animaciones Idle y Walk de hombre y mujer | [Asset Store](https://assetstore.unity.com/packages/3d/animations/human-basic-motions-free-154271) |

Los tres son gratis y usan la licencia estándar del Asset Store. De los paquetes de personas **solo se dejó lo que se usa** (se borró lo demás para que el repo pese menos).

Reglas:

- **No muevas ni renombres las carpetas de los paquetes**: las herramientas de editor buscan archivos en esas rutas (`Editar Terreno` en `Polyeler/`, `Crear prefabs de personas` en `npc_casual_set_00/` y `Kevin Iglesias/`).
- **No modifiques archivos dentro del paquete.** Si necesitas cambiar algo (un material, un prefab), duplícalo (Cmd/Ctrl + D) a una carpeta propia del proyecto. Así el paquete queda igual al original y se puede actualizar sin perder cambios.
- **No reimportes los paquetes desde el Asset Store** encima de los que están en el repo, salvo que el equipo decida actualizarlos. En los de personas regresaría todo lo que se borró.
- El terreno que usa la escena es `Assets/Scenes/BosqueTerrain.asset` (copia propia), no el `New Terrain.asset` del paquete.

## Qué hay en el proyecto

| Carpeta | Contenido |
|---|---|
| `Assets/Scenes/` | `Bosque.unity` (escena principal), su terreno `BosqueTerrain.asset`, iluminación y post-processing |
| `Assets/Prefabs/` | `Dron.prefab` y `Personas/Persona_01*.prefab` (6) |
| `Assets/Scripts/` | Comunicación con Python (`ManagerEnjambre`, `CamaraWebSocket`, `VisualDron`), personas (`Persona`) y cámaras (`CamaraSinNiebla`, `CamaraAltaCalidad`) |
| `Assets/Editor/` | Herramientas del menú **Herramientas** (ver abajo) |
| `Assets/Models/`, `Assets/Materials/` | Modelo y material del dron |
| `Assets/Animations/` | `Persona.controller` (Idle y Caminar) |

### Escena `Bosque`

- **Terreno** de 200 × 200 m, centrado en el origen (X y Z de -100 a 100), aplanado.
- **`ManajerEnjambre`**: recibe el enjambre desde Python y crea los drones (`MAV_1`, `MAV_2`, …) desde `Dron.prefab`.
- **`Rutas`**: rutas (Splines) que recorren las personas, incluida `Ruta_Camino` por el camino de tierra.
- **6 personas** (`Persona_01*`), cada una en *Seguir Ruta* con su propia ruta.
- **`Camera`**: vista general del terreno (sin niebla y con más detalle que el resto).

### Personas (`Persona.cs`)

| Campo | Para qué |
|---|---|
| Es Objetivo | Marca a la persona que busca el enjambre (sirve para evaluar la detección). |
| Pintar Ropa Superior + Color | Tiñe la camiseta. Por defecto naranja `#FF6A00`. |
| Comportamiento | *Parado*, *Caminando* (paseo al azar en un radio) o *Seguir Ruta*. |
| Ruta + Inicio En Ruta | Spline a recorrer y punto de arranque (0 = inicio, 0.5 = mitad). Ruta cerrada: da vueltas; abierta: va y regresa. |

En el editor cada persona con ruta se coloca sola en su punto de inicio.

### Herramientas (menú **Herramientas**)

| Herramienta | Qué hace |
|---|---|
| Editar Terreno | Aplanar el terreno, reducir/igualar árboles, abrir claros, restaurar y rellenar objetos de suelo. |
| Crear rutas de personas | Genera rutas separadas que esquivan troncos y rocas, y una por el centro del camino de tierra. Misma semilla = mismas rutas. |
| Colocar personas al inicio de su ruta | Acomoda a todas las personas en el inicio de su ruta (útil después de regenerar o mover rutas). |
| Crear prefabs de personas | Regenera `Assets/Prefabs/Personas/` desde el paquete de personajes (materiales URP, animaciones, collider). |
| Configurar material del dron | Arma el material URP del dron a partir de sus texturas. |
| Centrar cámara sobre el terreno | Coloca la cámara seleccionada para ver el terreno completo. |

### Configuración que se cambió

- **Distancia de sombras: 150 m** (perfil PC en `Assets/Settings/PC_RPAsset`), para que las sombras no se corten en las fotos de los drones ni en la vista general.
- **Run In Background**: lo activa `ManagerEnjambre` al dar Play, para que la simulación no se pause cuando Unity no tiene el foco.

## Reglas para trabajar con Git

- **Siempre subir los archivos `.meta`** junto con su asset. Si falta un `.meta` se rompen referencias en escenas y prefabs.
- **No editar la misma escena (`.unity`) al mismo tiempo.** Los conflictos en escenas son muy difíciles de resolver. Avisar en el equipo antes de tocar una escena compartida, o trabajar con prefabs / escenas separadas.
- **Cerrar Unity antes de cambiar de rama o hacer `pull`.** Si Unity está abierto mientras Git reescribe muchos archivos, puede sobrescribir cambios o aparecer copias duplicadas con " 2" en el nombre (por ejemplo `npc_hmn_01m 2.fbx`). Si aparecen, **no las subas**: son copias y se pueden borrar.
- Antes de hacer commit, revisar con `git status` que **no** aparezcan `Library/`, `Temp/`, `Logs/`, `UserSettings/` ni archivos `.sln` / `.csproj`. Ya están en `.gitignore`.
- Lo que sí se sube: `Assets/`, `Packages/` y `ProjectSettings/`.

## Configuración del editor (ya debería venir así)

En **Edit → Project Settings → Editor**:

- **Version Control → Mode:** Visible Meta Files
- **Asset Serialization → Mode:** Force Text

## Mac vs Windows

El archivo `.gitattributes` en la raíz normaliza los fines de línea (LF en el repo), así que no deberían aparecer archivos "modificados" sin cambios reales al cambiar de sistema operativo. Si alguien en Windows ve todos los archivos modificados después de clonar, ejecutar:

```bash
git config --global core.autocrlf true
git add --renormalize .
```
