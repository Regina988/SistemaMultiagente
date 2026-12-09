using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Linq;
using System.Net.WebSockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;

// ─────────────── Mensaje que manda Python (AgentPy) a Unity ───────────────
// {
//   "drones":  [ { "id": "MAV_1", "x": 10, "y": 30, "z": -5, "estado": "patrullando" }, ... ],
//   "enlaces": [ { "origen": "MAV_2", "destino": "MAV_1" }, ... ]
// }
// Ver docs/COMUNICACION.md

[Serializable]
public class DatosDron
{
    public string id;
    public float x;
    public float y;
    public float z;
    public string estado;
    public string estado_ruta;
    public bool mirando_objetivo;
    public float objetivo_x;
    public float objetivo_z;
}

[Serializable]
public class EnlaceComunicacion
{
    public string origen;
    public string destino;
}

[Serializable]
public class EstadoEnjambre
{
    public List<DatosDron> drones;
    public List<EnlaceComunicacion> enlaces;
    public DatosVision vision;
    public EstadoNavegacion navegacion;
}

[Serializable]
public class DatosVision
{
    public int frames;
    public int visibility_frames;
    public bool datos_disponibles;
    public float fps;
    public float latencia_media_ms;
    public float coverage_pct;
    public long covered_samples;
    public List<DeteccionDron> por_dron;
}

[Serializable]
public class DeteccionDron
{
    public string id;
    public bool dato_disponible;
    public bool detectado;
    public float confianza;
}

[Serializable]
public class EstadoNavegacion
{
    public bool mapa_listo;
    public string error;
    public string mensaje;
}

[Serializable]
public class ObstaculoMapa
{
    public float x;
    public float z;
    public float radio;
    public float y_min;
    public float y_max;
}

[Serializable]
public class MensajeMapaObstaculos
{
    public string tipo = "mapa_obstaculos";
    public int version = 1;
    public float origin_x;
    public float origin_z;
    public float width_m;
    public float height_m;
    public float cell_size_m = 1f;
    public List<ObstaculoMapa> obstaculos = new List<ObstaculoMapa>();
}

/// <summary>
/// Recibe por WebSocket el estado del enjambre desde Python, crea un dron por cada id nuevo
/// (a partir del prefab) y actualiza su posición, estado y los enlaces de comunicación.
/// Va en un GameObject vacío de la escena.
/// </summary>
public class ManagerEnjambre : MonoBehaviour
{
    [Header("Conexión")]
    public string urlServidor = "ws://localhost:8767";

    [Header("Drones")]
    public GameObject prefabDron;

    [Tooltip("Si está activo, la 'y' que manda Python es la altura sobre el suelo, no la altura absoluta.")]
    public bool alturaRelativaAlSuelo = true;

    [Tooltip("Terreno para calcular la altura del suelo. Si se deja vacío usa el terreno activo.")]
    public Terrain terreno;

    [Header("Enlaces")]
    public bool mostrarEnlaces = true;
    public float grosorEnlace = 0.15f;

    private ClientWebSocket ws;
    private CancellationTokenSource cts;
    private readonly ConcurrentQueue<string> colaEstados = new ConcurrentQueue<string>();

    private readonly Dictionary<string, VisualDron> dronesActivos = new Dictionary<string, VisualDron>();
    private readonly List<LineRenderer> lineas = new List<LineRenderer>();
    private Material materialLineas;
    private byte siguienteIdNumerico = 1;
    private EstadoEnjambre ultimoEstado;
    private string errorLocalMapa = "";
    private bool estadoInicialRegistrado;
    private CamaraWebSocket[] camarasVista = Array.Empty<CamaraWebSocket>();
    private float proximaBusquedaCamaras;
    private int idCamaraVistaSeleccionada;

    private void Awake()
    {
        // Seguir simulando aunque Unity no tenga el foco (p. ej. mientras se ven las ventanas
        // de Python). Sin esto la simulación se pausa y se cortan los mensajes.
        Application.runInBackground = true;
    }

    private async void Start()
    {
        if (terreno == null) terreno = Terrain.activeTerrain;
        materialLineas = new Material(Shader.Find("Sprites/Default"));

        ws = new ClientWebSocket();
        cts = new CancellationTokenSource();

        try
        {
            await ws.ConnectAsync(new Uri(urlServidor), cts.Token);
            Debug.Log($"ManagerEnjambre conectado a {urlServidor}");
            _ = EscucharServidor();
            await EnviarMapaObstaculos();
            _ = ActualizarMapaObstaculosPeriodicamente();
        }
        catch (Exception e)
        {
            Debug.LogError($"ManagerEnjambre: no se pudo conectar a {urlServidor}: {e.Message}");
        }
    }

    private void Update()
    {
        // Solo importa el estado más reciente; los anteriores se descartan.
        string ultimoJson = null;
        while (colaEstados.TryDequeue(out string json)) ultimoJson = json;
        if (ultimoJson == null) return;

        EstadoEnjambre estado;
        try
        {
            estado = JsonUtility.FromJson<EstadoEnjambre>(ultimoJson);
        }
        catch (Exception e)
        {
            Debug.LogWarning($"ManagerEnjambre: JSON inválido ({e.Message}): {ultimoJson}");
            return;
        }

        if (!estadoInicialRegistrado)
        {
            Debug.Log(
                $"ManagerEnjambre recibió el estado inicial con {estado.drones?.Count ?? 0} drones."
            );
            estadoInicialRegistrado = true;
        }

        ultimoEstado = estado;
        ActualizarDrones(estado);
        ActualizarEnlaces(estado);
    }

    private void ActualizarDrones(EstadoEnjambre estado)
    {
        if (estado.navegacion != null && !estado.navegacion.mapa_listo)
        {
            foreach (VisualDron visual in dronesActivos.Values)
                visual.DetenerEnPosicionActual();
            return;
        }
        if (estado.drones == null) return;

        var posiciones = new Dictionary<string, Vector3>();
        foreach (DatosDron d in estado.drones)
        {
            Vector3 pos = new Vector3(d.x, d.y, d.z);
            if (alturaRelativaAlSuelo && terreno != null)
                pos.y += terreno.SampleHeight(pos) + terreno.transform.position.y;

            if (!dronesActivos.ContainsKey(d.id))
                CrearDron(d.id, pos);
            posiciones[d.id] = pos;
        }

        foreach (DatosDron d in estado.drones)
        {
            Vector3 pos = posiciones[d.id];
            Vector3? objetivo = d.mirando_objetivo
                ? new Vector3(d.objetivo_x, pos.y, d.objetivo_z)
                : (Vector3?)null;
            Vector3? rumboAlternativo = null;
            if (objetivo.HasValue)
            {
                Vector3 diferencia = objetivo.Value - dronesActivos[d.id].transform.position;
                diferencia.y = 0f;
                if (diferencia.sqrMagnitude <= 0.01f)
                    rumboAlternativo = ObtenerRumboDeCompanero(d, estado);
            }
            dronesActivos[d.id].ActualizarDatos(pos, d.estado, objetivo, rumboAlternativo);
        }
    }

    private Vector3? ObtenerRumboDeCompanero(DatosDron dron, EstadoEnjambre estado)
    {
        foreach (DatosDron companero in estado.drones)
        {
            if (companero.id == dron.id || !companero.mirando_objetivo ||
                Mathf.Abs(companero.objetivo_x - dron.objetivo_x) > 0.1f ||
                Mathf.Abs(companero.objetivo_z - dron.objetivo_z) > 0.1f ||
                !dronesActivos.TryGetValue(companero.id, out VisualDron visualCompanero))
                continue;

            Vector3 rumbo = visualCompanero.transform.forward;
            rumbo.y = 0f;
            if (rumbo.sqrMagnitude > 0.01f)
                return rumbo.normalized;
        }
        return null;
    }

    private void CrearDron(string id, Vector3 pos)
    {
        GameObject obj = Instantiate(prefabDron, pos, Quaternion.identity);
        obj.name = id;

        VisualDron visual = obj.GetComponent<VisualDron>();
        if (visual == null) visual = obj.AddComponent<VisualDron>();
        dronesActivos[id] = visual;

        // La cámara identifica sus imágenes con un número de 1 byte (1..255).
        CamaraWebSocket camara = obj.GetComponent<CamaraWebSocket>();
        string origenComponente = "prefab";
        if (camara == null)
        {
            camara = obj.AddComponent<CamaraWebSocket>();
            origenComponente = "agregado en runtime";
        }

        camara.idDron = IdNumerico(id);
        camara.enabled = true;
        Debug.Log(
            $"Dron '{id}' creado con CamaraWebSocket {origenComponente}; " +
            $"sus imágenes llegan a Python con id_dron = {camara.idDron}."
        );
    }

    // "MAV_3" → 3. Si el id no termina en número, se asigna el siguiente libre.
    private byte IdNumerico(string id)
    {
        int i = id.Length;
        while (i > 0 && char.IsDigit(id[i - 1])) i--;
        if (i < id.Length && int.TryParse(id.Substring(i), out int n) && n >= 1 && n <= 255)
            return (byte)n;
        return siguienteIdNumerico++;
    }

    private void ActualizarEnlaces(EstadoEnjambre estado)
    {
        int usados = 0;
        if (mostrarEnlaces && estado.enlaces != null)
        {
            foreach (EnlaceComunicacion e in estado.enlaces)
            {
                if (!dronesActivos.TryGetValue(e.origen, out VisualDron a) ||
                    !dronesActivos.TryGetValue(e.destino, out VisualDron b))
                    continue;

                LineRenderer linea = ObtenerLinea(usados++);
                linea.positionCount = 2;
                linea.SetPosition(0, a.transform.position);
                linea.SetPosition(1, b.transform.position);
            }
        }

        for (int i = usados; i < lineas.Count; i++)
            lineas[i].positionCount = 0;
    }

    private LineRenderer ObtenerLinea(int indice)
    {
        while (lineas.Count <= indice)
        {
            var go = new GameObject($"Enlace_{lineas.Count}");
            go.transform.SetParent(transform, false);
            LineRenderer lr = go.AddComponent<LineRenderer>();
            lr.material = materialLineas; // Sprites/Default evita la línea rosa
            lr.startWidth = lr.endWidth = grosorEnlace;
            lr.startColor = Color.cyan;
            lr.endColor = Color.yellow;
            lr.positionCount = 0;
            lineas.Add(lr);
        }
        return lineas[indice];
    }

    private async Task EnviarMapaObstaculos()
    {
        if (ws == null || ws.State != WebSocketState.Open) return;
        try
        {
            MensajeMapaObstaculos mapa = CrearMapaObstaculos();
            byte[] bytes = Encoding.UTF8.GetBytes(JsonUtility.ToJson(mapa));
            await ws.SendAsync(new ArraySegment<byte>(bytes), WebSocketMessageType.Text,
                true, cts.Token);
            Debug.Log($"Mapa de obstáculos enviado a Python ({mapa.obstaculos.Count} elementos).");
        }
        catch (Exception e)
        {
            errorLocalMapa = $"No se pudo generar/enviar el mapa de obstáculos: {e.Message}";
            Debug.LogError(errorLocalMapa);
        }
    }

    private async Task ActualizarMapaObstaculosPeriodicamente()
    {
        while (!cts.IsCancellationRequested && ws != null &&
               ws.State == WebSocketState.Open)
        {
            try
            {
                await Task.Delay(500, cts.Token);
                await EnviarMapaObstaculos();
            }
            catch (OperationCanceledException)
            {
                break;
            }
        }
    }

    private MensajeMapaObstaculos CrearMapaObstaculos()
    {
        if (terreno == null || terreno.terrainData == null)
            throw new InvalidOperationException("No hay Terrain activo para generar el mapa.");

        TerrainData datos = terreno.terrainData;
        Vector3 origen = terreno.transform.position;
        Vector3 tamano = datos.size;
        var mapa = new MensajeMapaObstaculos
        {
            origin_x = origen.x,
            origin_z = origen.z,
            width_m = tamano.x,
            height_m = tamano.z,
        };

        TreePrototype[] prototipos = datos.treePrototypes;
        List<Bounds>[] limitesPrototipo = new List<Bounds>[prototipos.Length];
        for (int i = 0; i < prototipos.Length; i++)
        {
            GameObject prefab = prototipos[i].prefab;
            if (prefab == null) continue;
            List<Bounds> colliders = LimitesLocalesCollidersPrefab(prefab);
            if (colliders.Count > 0) limitesPrototipo[i] = colliders;
        }

        foreach (TreeInstance arbol in datos.treeInstances)
        {
            if (arbol.prototypeIndex < 0 || arbol.prototypeIndex >= limitesPrototipo.Length ||
                limitesPrototipo[arbol.prototypeIndex] == null) continue;
            Vector3 baseMundo = terreno.transform.TransformPoint(Vector3.Scale(arbol.position, tamano));
            Quaternion giro = Quaternion.Euler(0f, arbol.rotation * Mathf.Rad2Deg, 0f);
            Vector3 escala = new Vector3(arbol.widthScale, arbol.heightScale, arbol.widthScale);
            foreach (Bounds limites in limitesPrototipo[arbol.prototypeIndex])
                AgregarObstaculoDeArbol(mapa, limites, baseMundo, giro, escala);
        }

        foreach (Collider c in FindObjectsByType<Collider>())
        {
            if (c == null || !c.enabled || c.isTrigger || c is TerrainCollider ||
                c.bounds.size.y <= 0.4f) continue;
            Bounds b = c.bounds;
            float suelo = terreno.SampleHeight(b.center) + terreno.transform.position.y;
            mapa.obstaculos.Add(new ObstaculoMapa
            {
                x = b.center.x,
                z = b.center.z,
                radio = Mathf.Sqrt(b.extents.x * b.extents.x + b.extents.z * b.extents.z),
                y_min = b.min.y - suelo,
                y_max = b.max.y - suelo,
            });
        }

        DeduplicarObstaculos(mapa.obstaculos);
        return mapa;
    }

    private static List<Bounds> LimitesLocalesCollidersPrefab(GameObject prefab)
    {
        var limites = new List<Bounds>();
        Matrix4x4 raizInversa = prefab.transform.worldToLocalMatrix;
        foreach (Collider collider in prefab.GetComponentsInChildren<Collider>(true))
        {
            if (collider == null || !collider.enabled || collider.isTrigger) continue;

            Bounds local;
            bool boundsLocales = true;
            if (collider is BoxCollider caja)
                local = new Bounds(caja.center, caja.size);
            else if (collider is SphereCollider esfera)
                local = new Bounds(esfera.center, Vector3.one * (esfera.radius * 2f));
            else if (collider is CapsuleCollider capsula)
            {
                float diametro = capsula.radius * 2f;
                Vector3 tamano = Vector3.one * diametro;
                tamano[capsula.direction] = Mathf.Max(capsula.height, diametro);
                local = new Bounds(capsula.center, tamano);
            }
            else if (collider is CharacterController personaje)
                local = new Bounds(personaje.center,
                    new Vector3(personaje.radius * 2f, personaje.height, personaje.radius * 2f));
            else if (collider is MeshCollider malla && malla.sharedMesh != null)
                local = malla.sharedMesh.bounds;
            else
            {
                // Para tipos menos comunes, conserva el bounds físico del collider.
                Bounds mundo = collider.bounds;
                local = TransformarBounds(mundo, raizInversa);
                boundsLocales = false;
            }

            Bounds relativo;
            if (boundsLocales)
            {
                Matrix4x4 matriz = raizInversa * collider.transform.localToWorldMatrix;
                relativo = TransformarBounds(local, matriz);
            }
            else relativo = local;

            if (relativo.size.y > 0.4f) limites.Add(relativo);
        }
        return limites;
    }

    private static Bounds TransformarBounds(Bounds bounds, Matrix4x4 matriz)
    {
        bool encontrado = false;
        Bounds transformado = new Bounds(Vector3.zero, Vector3.zero);
        for (int corner = 0; corner < 8; corner++)
        {
            Vector3 p = new Vector3(
                (corner & 1) == 0 ? bounds.min.x : bounds.max.x,
                (corner & 2) == 0 ? bounds.min.y : bounds.max.y,
                (corner & 4) == 0 ? bounds.min.z : bounds.max.z);
            p = matriz.MultiplyPoint3x4(p);
            if (!encontrado) { transformado = new Bounds(p, Vector3.zero); encontrado = true; }
            else transformado.Encapsulate(p);
        }
        return transformado;
    }

    private static void AgregarObstaculoDeArbol(
        MensajeMapaObstaculos mapa, Bounds limites, Vector3 baseMundo,
        Quaternion giro, Vector3 escala)
    {
        float minX = float.MaxValue, maxX = float.MinValue;
        float minY = float.MaxValue, maxY = float.MinValue;
        float minZ = float.MaxValue, maxZ = float.MinValue;
        for (int corner = 0; corner < 8; corner++)
        {
            Vector3 local = new Vector3(
                (corner & 1) == 0 ? limites.min.x : limites.max.x,
                (corner & 2) == 0 ? limites.min.y : limites.max.y,
                (corner & 4) == 0 ? limites.min.z : limites.max.z);
            Vector3 mundo = baseMundo + giro * Vector3.Scale(local, escala);
            minX = Mathf.Min(minX, mundo.x); maxX = Mathf.Max(maxX, mundo.x);
            minY = Mathf.Min(minY, mundo.y); maxY = Mathf.Max(maxY, mundo.y);
            minZ = Mathf.Min(minZ, mundo.z); maxZ = Mathf.Max(maxZ, mundo.z);
        }
        float centerX = (minX + maxX) * 0.5f;
        float centerZ = (minZ + maxZ) * 0.5f;
        float ground = baseMundo.y;
        mapa.obstaculos.Add(new ObstaculoMapa
        {
            x = centerX,
            z = centerZ,
            radio = Mathf.Sqrt((maxX - minX) * (maxX - minX) + (maxZ - minZ) * (maxZ - minZ)) * 0.5f,
            y_min = minY - ground,
            y_max = maxY - ground,
        });
    }

    private static void DeduplicarObstaculos(List<ObstaculoMapa> obstaculos)
    {
        var vistos = new HashSet<string>();
        for (int i = obstaculos.Count - 1; i >= 0; i--)
        {
            ObstaculoMapa o = obstaculos[i];
            string clave = $"{Mathf.RoundToInt(o.x * 10)}:{Mathf.RoundToInt(o.z * 10)}:" +
                           $"{Mathf.RoundToInt(o.radio * 10)}:{Mathf.RoundToInt(o.y_min * 10)}:" +
                           $"{Mathf.RoundToInt(o.y_max * 10)}";
            if (!vistos.Add(clave)) obstaculos.RemoveAt(i);
        }
    }

    private void OnGUI()
    {
        ActualizarCamarasVista();
        DibujarVistaCamaraSeleccionada();
        DibujarSelectorVistaCamara();

        const float width = 560f;
        const float height = 248f;
        GUI.Box(new Rect(18f, 18f, width, height), GUIContent.none);
        GUILayout.BeginArea(new Rect(32f, 28f, width - 28f, height - 20f));
        GUILayout.Label("Métricas de la demo", TituloHud());

        DatosVision vision = ultimoEstado != null ? ultimoEstado.vision : null;
        string cobertura = vision != null && vision.visibility_frames > 0
            ? $"{vision.coverage_pct:F2}%" : "Sin dato";
        string fps = vision != null && vision.frames > 0 ? $"{vision.fps:F1}" : "Sin dato";
        string latencia = vision != null && vision.frames > 0
            ? $"{vision.latencia_media_ms:F1} ms" : "Sin dato";
        GUILayout.Label($"Cobertura: {cobertura}     FPS de inferencia: {fps}     Latencia media: {latencia}", TextoHud());

        if (ultimoEstado?.navegacion != null)
        {
            string nav = ultimoEstado.navegacion.mapa_listo
                ? "Mapa de obstáculos listo"
                : (!string.IsNullOrEmpty(ultimoEstado.navegacion.error)
                    ? ultimoEstado.navegacion.error
                    : ultimoEstado.navegacion.mensaje);
            GUILayout.Label(nav, TextoHud());
        }
        if (!string.IsNullOrEmpty(errorLocalMapa))
        {
            GUILayout.Label(errorLocalMapa, TextoHud());
        }

        if (vision?.por_dron != null)
        {
            foreach (DeteccionDron deteccion in vision.por_dron)
            {
                DatosDron dron = ultimoEstado.drones?.FirstOrDefault(d => d.id == deteccion.id);
                string estado = dron != null ? dron.estado : "sin conexión";
                if (dron != null && dron.estado_ruta == "esperando_ruta") estado += " / esperando ruta";
                string dato = !deteccion.dato_disponible
                    ? "Sin dato"
                    : deteccion.detectado
                        ? $"Persona, confianza {deteccion.confianza:P0}"
                        : $"Sin detección, confianza {deteccion.confianza:P0}";
                GUILayout.Label($"{deteccion.id}: {estado} — {dato}", TextoHud());
            }
        }
        GUILayout.EndArea();
    }

    private void ActualizarCamarasVista()
    {
        if (Time.unscaledTime < proximaBusquedaCamaras) return;
        camarasVista = FindObjectsByType<CamaraWebSocket>(
                FindObjectsInactive.Exclude,
                FindObjectsSortMode.None)
            .Where(camara => camara != null)
            .OrderBy(camara => camara.idDron)
            .ToArray();
        proximaBusquedaCamaras = Time.unscaledTime + 1f;
    }

    private void DibujarVistaCamaraSeleccionada()
    {
        if (idCamaraVistaSeleccionada == 0) return;
        CamaraWebSocket camara = camarasVista.FirstOrDefault(
            candidata => candidata.idDron == idCamaraVistaSeleccionada);
        if (camara != null && camara.TieneVistaDisponible)
        {
            GUI.DrawTexture(
                new Rect(0f, 0f, Screen.width, Screen.height),
                camara.TexturaVista,
                ScaleMode.ScaleToFit,
                false);
        }
    }

    private void DibujarSelectorVistaCamara()
    {
        const float ancho = 200f;
        const float altoBoton = 34f;
        float x = Mathf.Max(8f, Screen.width - ancho - 18f);
        float y = 18f;
        float alto = 42f + altoBoton * (camarasVista.Length + 1) +
                     (idCamaraVistaSeleccionada == 0 ? 0f : 30f);
        GUI.Box(new Rect(x, y, ancho, alto), "Vista de cámara");
        y += 24f;

        if (GUI.Button(new Rect(x + 8f, y, ancho - 16f, altoBoton - 4f), "Vista general"))
            idCamaraVistaSeleccionada = 0;
        y += altoBoton;

        foreach (CamaraWebSocket camara in camarasVista)
        {
            string estado = camara.EstaConectada ? "conectada" : "conectando";
            string etiqueta = $"MAV_{camara.idDron} ({estado})";
            if (GUI.Button(new Rect(x + 8f, y, ancho - 16f, altoBoton - 4f), etiqueta))
                idCamaraVistaSeleccionada = camara.idDron;
            y += altoBoton;
        }

        if (idCamaraVistaSeleccionada != 0)
        {
            CamaraWebSocket seleccionada = camarasVista.FirstOrDefault(
                camara => camara.idDron == idCamaraVistaSeleccionada);
            if (seleccionada == null || !seleccionada.TieneVistaDisponible)
                GUI.Label(new Rect(x + 8f, y, ancho - 16f, 30f), "Esperando imagen del dron…");
        }
    }

    private static GUIStyle TituloHud()
    {
        return new GUIStyle(GUI.skin.label)
        {
            fontSize = 20,
            fontStyle = FontStyle.Bold,
            normal = { textColor = Color.white },
        };
    }

    private static GUIStyle TextoHud()
    {
        return new GUIStyle(GUI.skin.label)
        {
            fontSize = 15,
            wordWrap = true,
            normal = { textColor = Color.white },
        };
    }

    private async Task EscucharServidor()
    {
        byte[] buffer = new byte[8192];
        var sb = new StringBuilder();

        try
        {
            while (ws.State == WebSocketState.Open && !cts.IsCancellationRequested)
            {
                sb.Clear();
                WebSocketReceiveResult res;
                do
                {
                    res = await ws.ReceiveAsync(new ArraySegment<byte>(buffer), cts.Token);
                    if (res.MessageType == WebSocketMessageType.Close) return;
                    sb.Append(Encoding.UTF8.GetString(buffer, 0, res.Count));
                }
                while (!res.EndOfMessage);

                colaEstados.Enqueue(sb.ToString());
            }
        }
        catch (OperationCanceledException) { }
        catch (Exception e)
        {
            Debug.LogWarning($"ManagerEnjambre: conexión perdida: {e.Message}");
        }
    }

    private async void OnApplicationQuit()
    {
        cts?.Cancel();
        if (ws != null && ws.State == WebSocketState.Open)
        {
            try { await ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "Cerrando", CancellationToken.None); }
            catch { }
        }
        ws?.Dispose();
    }
}
