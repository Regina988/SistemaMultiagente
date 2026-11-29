using System.Collections.Generic;
using System.IO;
using Unity.Mathematics;
using UnityEditor;
using UnityEngine;
using UnityEngine.Splines;
using Random = System.Random;

/// <summary>
/// Genera rutas (Splines) sobre el terreno para que las personas las recorran con
/// Persona → Comportamiento = Seguir Ruta. Las rutas esquivan troncos, rocas y troncos caídos.
/// Menú: Herramientas → Crear rutas de personas.
/// Todas quedan dentro de un objeto "Rutas" en la escena; volver a generarlas lo reemplaza.
/// </summary>
public class CrearRutas : EditorWindow
{
    int semilla = 7;
    int rutasCerradas = 4;
    int rutasAbiertas = 3;
    float radioMin = 4f, radioMax = 10f;
    float largoAbiertaMin = 20f, largoAbiertaMax = 50f;
    float margenBorde = 15f;      // distancia mínima al borde del terreno (m)
    float distanciaObstaculo = 1f;   // distancia mínima de la ruta a troncos y rocas (m)
    float separacionRutas = 20f;     // distancia mínima entre rutas distintas (m)
    bool rutaCamino = true;          // agregar una ruta de ida y vuelta por el camino de tierra

    [MenuItem("Herramientas/Crear rutas de personas")]
    static void Abrir() => GetWindow<CrearRutas>("Crear rutas");

    void OnGUI()
    {
        semilla = EditorGUILayout.IntField(new GUIContent("Semilla", "Misma semilla = mismas rutas"), semilla);
        rutasCerradas = EditorGUILayout.IntSlider(new GUIContent("Rutas cerradas", "Circuitos: la persona da vueltas"), rutasCerradas, 0, 15);
        EditorGUILayout.MinMaxSlider("Radio circuito (m)", ref radioMin, ref radioMax, 3f, 40f);
        EditorGUILayout.LabelField(" ", $"{radioMin:F0} – {radioMax:F0} m");
        rutasAbiertas = EditorGUILayout.IntSlider(new GUIContent("Rutas abiertas", "Ida y vuelta"), rutasAbiertas, 0, 15);
        EditorGUILayout.MinMaxSlider("Largo ida y vuelta (m)", ref largoAbiertaMin, ref largoAbiertaMax, 10f, 150f);
        EditorGUILayout.LabelField(" ", $"{largoAbiertaMin:F0} – {largoAbiertaMax:F0} m");
        margenBorde = EditorGUILayout.Slider("Margen al borde (m)", margenBorde, 0f, 50f);
        distanciaObstaculo = EditorGUILayout.Slider("Distancia a obstáculos (m)", distanciaObstaculo, 0.5f, 4f);
        separacionRutas = EditorGUILayout.Slider(
            new GUIContent("Separación entre rutas (m)", "Ningún punto de una ruta queda más cerca que esto de otra ruta"),
            separacionRutas, 0f, 60f);
        rutaCamino = EditorGUILayout.Toggle(
            new GUIContent("Ruta por el camino de tierra", "Ida y vuelta por el centro del camino pintado (capa Forest_Road)"),
            rutaCamino);

        EditorGUILayout.Space();
        if (GUILayout.Button("Generar rutas"))
            Generar();
        EditorGUILayout.HelpBox(
            "Reemplaza el objeto 'Rutas' de la escena. Se puede deshacer con Cmd/Ctrl + Z.\n" +
            "Después puedes mover los puntos a mano con la herramienta de Splines.",
            MessageType.Info);
    }

    void Generar()
    {
        Terrain terreno = Terrain.activeTerrain;
        if (terreno == null) { Debug.LogError("No hay terreno en la escena."); return; }

        var azar = new Random(semilla);
        List<Vector2> obstaculos = Obstaculos(terreno);

        GameObject viejo = GameObject.Find("Rutas");
        if (viejo != null) Undo.DestroyObjectImmediate(viejo);
        var padre = new GameObject("Rutas");
        Undo.RegisterCreatedObjectUndo(padre, "Crear rutas");

        // Puntos ya ocupados por rutas aceptadas, para mantener la separación entre rutas.
        var ocupado = new List<Vector2>();
        int creadas = 0, fallidas = 0;

        if (rutaCamino)
        {
            List<Vector2> camino = RutaCamino(terreno, out string problema);
            if (camino == null)
                Debug.LogWarning($"No se creó la ruta del camino: {problema}");
            else
            {
                CrearSpline(padre, terreno, "Ruta_Camino (ida y vuelta)", camino, cerrada: false);
                ocupado.AddRange(Muestras(camino, false));
                int encima = ObstaculosSobre(camino, obstaculos);
                Debug.Log($"Ruta del camino: {Largo(camino):F0} m, {camino.Count} puntos." +
                          (encima > 0 ? $" Ojo: {encima} árboles/rocas quedan a menos de {distanciaObstaculo:F1} m del camino." : ""));
            }
        }

        for (int i = 0; i < rutasCerradas + rutasAbiertas; i++)
        {
            bool cerrada = i < rutasCerradas;
            List<Vector2> puntos = null;
            for (int intento = 0; intento < 1000 && puntos == null; intento++)
            {
                List<Vector2> candidato = cerrada ? Circuito(terreno, azar) : IdaYVuelta(terreno, azar);
                if (Libre(candidato, cerrada, obstaculos) && Separada(candidato, cerrada, ocupado))
                    puntos = candidato;
            }
            if (puntos == null) { fallidas++; continue; }

            creadas++;
            CrearSpline(padre, terreno, $"Ruta_{creadas} ({(cerrada ? "circuito" : "ida y vuelta")})", puntos, cerrada);
            ocupado.AddRange(Muestras(puntos, cerrada));
        }

        Selection.activeGameObject = padre;
        UnityEditor.SceneManagement.EditorSceneManager.MarkSceneDirty(padre.scene);
        Debug.Log($"Rutas creadas: {creadas}" + (rutaCamino ? " + camino" : "") +
                  (fallidas > 0 ? $" ({fallidas} no cupieron: baja la separación, el tamaño o la distancia a obstáculos)" : "") +
                  ". Guarda la escena (Cmd/Ctrl + S).");
    }

    static void CrearSpline(GameObject padre, Terrain terreno, string nombre, List<Vector2> puntos, bool cerrada)
    {
        var go = new GameObject(nombre);
        go.transform.SetParent(padre.transform, false);
        Spline spline = go.AddComponent<SplineContainer>().Spline;
        foreach (Vector2 p in puntos)
            spline.Add(new BezierKnot(new float3(p.x, AlturaSuelo(terreno, p) + 0.05f, p.y)), TangentMode.AutoSmooth);
        spline.Closed = cerrada;
    }

    // Un punto cada metro a lo largo de la ruta.
    static List<Vector2> Muestras(List<Vector2> puntos, bool cerrada)
    {
        var res = new List<Vector2>();
        int segmentos = cerrada ? puntos.Count : puntos.Count - 1;
        for (int i = 0; i < segmentos; i++)
        {
            Vector2 a = puntos[i], b = puntos[(i + 1) % puntos.Count];
            int pasos = Mathf.Max(1, Mathf.CeilToInt(Vector2.Distance(a, b)));
            for (int s = 0; s < pasos; s++) res.Add(Vector2.Lerp(a, b, s / (float)pasos));
        }
        if (!cerrada) res.Add(puntos[puntos.Count - 1]);
        return res;
    }

    bool Separada(List<Vector2> puntos, bool cerrada, List<Vector2> ocupado)
    {
        float min2 = separacionRutas * separacionRutas;
        foreach (Vector2 p in Muestras(puntos, cerrada))
            foreach (Vector2 o in ocupado)
                if ((p - o).sqrMagnitude < min2) return false;
        return true;
    }

    int ObstaculosSobre(List<Vector2> puntos, List<Vector2> obstaculos)
    {
        var cerca = new HashSet<int>();
        float min2 = distanciaObstaculo * distanciaObstaculo;
        foreach (Vector2 p in Muestras(puntos, false))
            for (int i = 0; i < obstaculos.Count; i++)
                if ((p - obstaculos[i]).sqrMagnitude < min2) cerca.Add(i);
        return cerca.Count;
    }

    static float Largo(List<Vector2> puntos)
    {
        float l = 0f;
        for (int i = 1; i < puntos.Count; i++) l += Vector2.Distance(puntos[i - 1], puntos[i]);
        return l;
    }

    // ─────────────── Ruta por el camino de tierra ───────────────
    // 1. Marca los píxeles del terreno donde domina la capa "Road".
    // 2. Se queda con la mancha de camino más grande.
    // 3. Calcula qué tan lejos está cada píxel de la orilla del camino.
    // 4. Busca los dos extremos más alejados del camino y la ruta entre ellos que va por el
    //    centro (Dijkstra que penaliza acercarse a la orilla).
    // 5. Toma un punto cada 5 m como nodo del Spline.
    List<Vector2> RutaCamino(Terrain t, out string problema)
    {
        TerrainData datos = t.terrainData;
        int capa = System.Array.FindIndex(datos.terrainLayers,
            l => l != null && l.name.ToLowerInvariant().Contains("road"));
        if (capa < 0) { problema = "el terreno no tiene una capa de textura de camino (Road)."; return null; }

        int w = datos.alphamapWidth, h = datos.alphamapHeight;
        float[,,] alfa = datos.GetAlphamaps(0, 0, w, h); // [z, x, capa]
        Vector3 origen = t.transform.position, tam = datos.size;
        float pxX = tam.x / w, pxZ = tam.z / h;
        int margenPx = Mathf.CeilToInt(5f / Mathf.Min(pxX, pxZ));

        // Camino = donde la textura de camino pesa al menos 10 %. En partes del mapa está pintado
        // muy tenue (peso típico 0.1–0.3) y con un umbral más alto queda partido en tramos.
        var base_ = new bool[w * h];
        var peso = new float[w * h];
        for (int z = margenPx; z < h - margenPx; z++)
            for (int x = margenPx; x < w - margenPx; x++)
            {
                peso[z * w + x] = alfa[z, x, capa];
                base_[z * w + x] = alfa[z, x, capa] > 0.1f;
            }

        // Cerrar huecos de hasta ~2 m para que los tramos no queden partidos.
        int radioCierre = Mathf.Max(1, Mathf.RoundToInt(2f / Mathf.Min(pxX, pxZ)));
        var camino = new bool[w * h];
        for (int z = 0; z < h; z++)
            for (int x = 0; x < w; x++)
            {
                if (!base_[z * w + x]) continue;
                for (int dz = -radioCierre; dz <= radioCierre; dz++)
                    for (int dx = -radioCierre; dx <= radioCierre; dx++)
                    {
                        int nx = x + dx, nz = z + dz;
                        if (nx >= margenPx && nx < w - margenPx && nz >= margenPx && nz < h - margenPx)
                            camino[nz * w + nx] = true;
                    }
            }

        // 2. Mancha más grande.
        var componente = new int[w * h];
        int mejor = 0, tamMejor = 0, etiqueta = 0;
        var cola = new Queue<int>();
        for (int i = 0; i < w * h; i++)
        {
            if (!camino[i] || componente[i] != 0) continue;
            etiqueta++;
            int tamano = 0;
            componente[i] = etiqueta;
            cola.Enqueue(i);
            while (cola.Count > 0)
            {
                int c = cola.Dequeue();
                tamano++;
                foreach (int v in Vecinos(c, w, h))
                    if (camino[v] && componente[v] == 0) { componente[v] = etiqueta; cola.Enqueue(v); }
            }
            if (tamano > tamMejor) { tamMejor = tamano; mejor = etiqueta; }
        }
        if (tamMejor < 50) { problema = "no encontré un camino pintado suficientemente grande."; return null; }
        var tamanos = new Dictionary<int, int>();
        for (int i = 0; i < w * h; i++)
            if (componente[i] != 0) tamanos[componente[i]] = tamanos.TryGetValue(componente[i], out int n) ? n + 1 : 1;
        int totalCamino = 0;
        foreach (int n in tamanos.Values) totalCamino += n;
        Debug.Log($"Camino: {tamanos.Count} tramos separados; el más grande tiene {100f * tamMejor / totalCamino:F0} % del camino pintado.");
        for (int i = 0; i < w * h; i++) camino[i] = componente[i] == mejor;

        // 3. Distancia (en píxeles) a la orilla del camino.
        var orilla = new float[w * h];
        for (int i = 0; i < w * h; i++)
        {
            orilla[i] = float.MaxValue;
            if (!camino[i]) continue;
            foreach (int v in Vecinos(i, w, h))
                if (!camino[v]) { orilla[i] = 1f; cola.Enqueue(i); break; }
        }
        while (cola.Count > 0)
        {
            int c = cola.Dequeue();
            foreach (int v in Vecinos(c, w, h))
                if (camino[v] && orilla[v] > orilla[c] + 1f) { orilla[v] = orilla[c] + 1f; cola.Enqueue(v); }
        }

        // 4. Extremos más alejados y ruta por el centro.
        int inicio = System.Array.FindIndex(camino, c => c);
        Dijkstra(inicio, camino, orilla, peso, w, h, out float[] d0, out _);
        int extremoA = IndiceMaximo(d0, camino);
        Dijkstra(extremoA, camino, orilla, peso, w, h, out float[] d1, out int[] previo);
        int extremoB = IndiceMaximo(d1, camino);

        var pixeles = new List<int>();
        for (int c = extremoB; c != -1; c = previo[c]) pixeles.Add(c);

        GuardarDiagnostico(alfa, capa, w, h, componente, mejor, pixeles);

        // 5. Píxeles → mundo, un nodo cada 5 m.
        var puntos = new List<Vector2>();
        float acumulado = 0f;
        Vector2 anterior = Vector2.zero;
        for (int k = 0; k < pixeles.Count; k++)
        {
            int x = pixeles[k] % w, z = pixeles[k] / w;
            var p = new Vector2(origen.x + (x + 0.5f) * pxX, origen.z + (z + 0.5f) * pxZ);
            if (k > 0) acumulado += Vector2.Distance(anterior, p);
            if (k == 0 || acumulado >= 5f || k == pixeles.Count - 1) { puntos.Add(p); acumulado = 0f; }
            anterior = p;
        }

        problema = null;
        if (puntos.Count < 2) { problema = "el camino encontrado es demasiado corto."; return null; }
        return puntos;
    }

    // Imagen para revisar la detección: gris = peso de la textura de camino, azul = tramo usado,
    // rojo = ruta trazada. Se guarda en droneSim/Temp/diagnostico_camino.png (no va al repo).
    static void GuardarDiagnostico(float[,,] alfa, int capa, int w, int h, int[] componente, int usado, List<int> ruta)
    {
        var img = new Texture2D(w, h, TextureFormat.RGB24, false);
        var px = new Color[w * h];
        for (int z = 0; z < h; z++)
            for (int x = 0; x < w; x++)
            {
                float g = alfa[z, x, capa];
                int i = z * w + x;
                px[i] = componente[i] == usado ? new Color(g * 0.5f, g * 0.5f, 0.4f + g * 0.6f) : new Color(g, g, g);
            }
        foreach (int i in ruta) px[i] = Color.red;
        img.SetPixels(px);
        string ruta_ = Path.Combine(Application.dataPath, "../Temp/diagnostico_camino.png");
        File.WriteAllBytes(ruta_, img.EncodeToPNG());
        Object.DestroyImmediate(img);
        Debug.Log($"Diagnóstico del camino guardado en {Path.GetFullPath(ruta_)}");
    }

    static IEnumerable<int> Vecinos(int i, int w, int h)
    {
        int x = i % w, z = i / w;
        for (int dz = -1; dz <= 1; dz++)
            for (int dx = -1; dx <= 1; dx++)
            {
                if (dx == 0 && dz == 0) continue;
                int nx = x + dx, nz = z + dz;
                if (nx >= 0 && nx < w && nz >= 0 && nz < h) yield return nz * w + nx;
            }
    }

    // Dijkstra sobre los píxeles del camino. Cada paso cuesta más cerca de la orilla y donde el
    // camino está pintado más tenue, así la ruta más barata va por el centro de lo más marcado.
    static void Dijkstra(int fuente, bool[] camino, float[] orilla, float[] peso, int w, int h, out float[] dist, out int[] previo)
    {
        dist = new float[w * h];
        previo = new int[w * h];
        for (int i = 0; i < dist.Length; i++) { dist[i] = float.MaxValue; previo[i] = -1; }
        dist[fuente] = 0f;
        var abiertos = new SortedSet<(float, int)> { (0f, fuente) };
        while (abiertos.Count > 0)
        {
            var (d, c) = abiertos.Min;
            abiertos.Remove(abiertos.Min);
            if (d > dist[c]) continue;
            int cx = c % w, cz = c / w;
            foreach (int v in Vecinos(c, w, h))
            {
                if (!camino[v]) continue;
                bool diagonal = v % w != cx && v / w != cz;
                float paso = (diagonal ? 1.4142f : 1f) * (1f + 6f / orilla[v]) * (1f + 3f * (1f - Mathf.Clamp01(peso[v])));
                float nd = d + paso;
                if (nd < dist[v])
                {
                    if (dist[v] != float.MaxValue) abiertos.Remove((dist[v], v));
                    dist[v] = nd;
                    previo[v] = c;
                    abiertos.Add((nd, v));
                }
            }
        }
    }

    static int IndiceMaximo(float[] dist, bool[] camino)
    {
        int mejor = -1;
        float max = -1f;
        for (int i = 0; i < dist.Length; i++)
            if (camino[i] && dist[i] != float.MaxValue && dist[i] > max) { max = dist[i]; mejor = i; }
        return mejor;
    }

    // Circuito irregular: puntos alrededor de un centro con radio variable.
    List<Vector2> Circuito(Terrain t, Random azar)
    {
        float radio = Lerp(radioMin, radioMax, azar);
        Vector2 centro = PuntoAlAzar(t, azar, margenBorde + radio);
        int n = azar.Next(6, 9);
        float giro = (float)(azar.NextDouble() * Mathf.PI * 2);
        var puntos = new List<Vector2>();
        for (int k = 0; k < n; k++)
        {
            float ang = giro + k * Mathf.PI * 2f / n;
            float r = radio * Lerp(0.7f, 1.2f, azar);
            puntos.Add(centro + new Vector2(Mathf.Cos(ang), Mathf.Sin(ang)) * r);
        }
        return puntos;
    }

    // Camino abierto con curvas suaves entre dos extremos.
    List<Vector2> IdaYVuelta(Terrain t, Random azar)
    {
        float largo = Lerp(largoAbiertaMin, largoAbiertaMax, azar);
        Vector2 inicio = PuntoAlAzar(t, azar, margenBorde);
        float ang = (float)(azar.NextDouble() * Mathf.PI * 2);
        Vector2 dir = new Vector2(Mathf.Cos(ang), Mathf.Sin(ang));
        Vector2 lado = new Vector2(-dir.y, dir.x);
        int n = 5;
        var puntos = new List<Vector2>();
        for (int k = 0; k < n; k++)
        {
            float avance = largo * k / (n - 1);
            float desvio = k == 0 || k == n - 1 ? 0f : Lerp(-largo * 0.12f, largo * 0.12f, azar);
            puntos.Add(inicio + dir * avance + lado * desvio);
        }
        return puntos;
    }

    // ¿La ruta queda dentro del terreno y lejos de troncos y rocas? Se revisa cada 1 m.
    bool Libre(List<Vector2> puntos, bool cerrada, List<Vector2> obstaculos)
    {
        Terrain t = Terrain.activeTerrain;
        Vector3 min = t.transform.position;
        Vector3 max = min + t.terrainData.size;
        int segmentos = cerrada ? puntos.Count : puntos.Count - 1;
        for (int i = 0; i < segmentos; i++)
        {
            Vector2 a = puntos[i], b = puntos[(i + 1) % puntos.Count];
            int pasos = Mathf.Max(1, Mathf.CeilToInt(Vector2.Distance(a, b)));
            for (int s = 0; s <= pasos; s++)
            {
                Vector2 p = Vector2.Lerp(a, b, s / (float)pasos);
                if (p.x < min.x + margenBorde || p.x > max.x - margenBorde ||
                    p.y < min.z + margenBorde || p.y > max.z - margenBorde) return false;
                foreach (Vector2 o in obstaculos)
                    if ((p - o).sqrMagnitude < distanciaObstaculo * distanciaObstaculo) return false;
            }
        }
        return true;
    }

    // Posición (x, z) de cada árbol, roca o tronco pintado que tenga collider y sobresalga del
    // suelo (más de 40 cm). Las hojas secas y plantas bajas no cuentan: se puede caminar encima.
    static List<Vector2> Obstaculos(Terrain t)
    {
        TerrainData datos = t.terrainData;
        TreePrototype[] prototipos = datos.treePrototypes;
        var conCollider = new bool[prototipos.Length];
        for (int i = 0; i < prototipos.Length; i++)
            conCollider[i] = prototipos[i].prefab != null &&
                             prototipos[i].prefab.GetComponentInChildren<Collider>() != null &&
                             AlturaPrefab(prototipos[i].prefab) > 0.4f;

        var lista = new List<Vector2>();
        Vector3 origen = t.transform.position;
        foreach (TreeInstance a in datos.treeInstances)
            if (conCollider[a.prototypeIndex])
                lista.Add(new Vector2(origen.x + a.position.x * datos.size.x, origen.z + a.position.z * datos.size.z));

        // Objetos sueltos en la escena con collider (rocas, troncos caídos…), menos el terreno.
        foreach (Collider c in Object.FindObjectsByType<Collider>(FindObjectsSortMode.None))
            if (!(c is TerrainCollider) && c.GetComponentInParent<Persona>() == null && c.bounds.size.y > 0.4f)
                lista.Add(new Vector2(c.bounds.center.x, c.bounds.center.z));
        return lista;
    }

    static float AlturaPrefab(GameObject prefab)
    {
        float minY = float.MaxValue, maxY = float.MinValue;
        foreach (MeshFilter mf in prefab.GetComponentsInChildren<MeshFilter>(true))
        {
            if (mf.sharedMesh == null) continue;
            Bounds b = mf.sharedMesh.bounds;
            Matrix4x4 m = mf.transform.localToWorldMatrix;
            for (int i = 0; i < 8; i++)
            {
                float y = m.MultiplyPoint3x4(new Vector3(
                    (i & 1) == 0 ? b.min.x : b.max.x,
                    (i & 2) == 0 ? b.min.y : b.max.y,
                    (i & 4) == 0 ? b.min.z : b.max.z)).y;
                minY = Mathf.Min(minY, y);
                maxY = Mathf.Max(maxY, y);
            }
        }
        return maxY > minY ? maxY - minY : 0f;
    }

    static Vector2 PuntoAlAzar(Terrain t, Random azar, float margen)
    {
        Vector3 o = t.transform.position, s = t.terrainData.size;
        return new Vector2(
            o.x + margen + (float)azar.NextDouble() * Mathf.Max(0f, s.x - 2 * margen),
            o.z + margen + (float)azar.NextDouble() * Mathf.Max(0f, s.z - 2 * margen));
    }

    static float AlturaSuelo(Terrain t, Vector2 p) =>
        t.SampleHeight(new Vector3(p.x, 0f, p.y)) + t.transform.position.y;

    static float Lerp(float a, float b, Random azar) => Mathf.Lerp(a, b, (float)azar.NextDouble());
}
