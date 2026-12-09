using System;
using System.Collections.Concurrent;
using System.Net.WebSockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

/// <summary>
/// Captures the drone camera and sends its image and visible-ground mask to Python.
/// </summary>
public class CamaraWebSocket : MonoBehaviour
{
    private const int FasesCaptura = 3;
    private const int MuestrasPorLado = 200;
    private const int BytesMascara = MuestrasPorLado * MuestrasPorLado / 8;
    private const int CabeceraMascara = 57;
    private const float MinimoTerreno = -100f;
    private const float SeparacionMuestra = 1f;
    private static readonly byte[] MarcaMascara = { (byte)'V', (byte)'I', (byte)'S', (byte)'1' };

    [Header("Identificación y red")]
    [Tooltip("1..255. ManagerEnjambre lo asigna a partir del id del dron (MAV_3 → 3).")]
    public byte idDron = 1;
    public string urlServidorVision = "ws://localhost:8766";

    [Header("Cámara")]
    [Tooltip("Si se deja vacío usa la cámara hija del dron.")]
    public Camera camaraDron;
    public int ancho = 1280;
    public int alto = 720;

    public RenderTexture TexturaVista => renderTexture;
    public bool EstaConectada => ws != null && ws.State == WebSocketState.Open;
    public bool TieneVistaDisponible => capturaDisponible && renderTexture != null && renderTexture.IsCreated();

    [Range(0.1f, 2f)]
    public float intervaloCaptura = 0.5f;

    [Range(10, 100)]
    public int calidadJPG = 75;

    [Header("Depuración")]
    public bool mostrarRespuestas = true;

    private ClientWebSocket ws;
    private CancellationTokenSource cts;
    private RenderTexture renderTexture;
    private Texture2D texturaTemporal;
    private UniversalRenderPipeline.SingleCameraRequest solicitudRender;
    private bool capturaDisponible;
    private Terrain terreno;
    private TerrainCollider terrenoCollider;
    private Vector3[] puntosMuestreoTerreno;
    private readonly ConcurrentQueue<string> respuestasVision = new ConcurrentQueue<string>();
    private float siguienteTiempoCaptura;
    private bool enviando;

    // Metadatos del frame para el servidor de coordinación. El de cobertura los ignora.
    [Serializable]
    private class PoseCamara
    {
        public string tipo = "camara";
        public int id_dron;
        public Vector3 posicion, frente, derecha, arriba;
        public float fov, aspecto, suelo;
    }

    private async void Start()
    {
        if (camaraDron == null) camaraDron = GetComponentInChildren<Camera>();
        if (camaraDron == null)
        {
            Debug.LogError($"{name}: no encontré la cámara del dron.");
            enabled = false;
            return;
        }

        terreno = Terrain.activeTerrain;
        if (terreno != null) terrenoCollider = terreno.GetComponent<TerrainCollider>();
        if (terreno != null) puntosMuestreoTerreno = CrearPuntosMuestreoTerreno();
        UniversalAdditionalCameraData datosCamara =
            camaraDron.GetComponent<UniversalAdditionalCameraData>();
        if (datosCamara == null)
            datosCamara = camaraDron.gameObject.AddComponent<UniversalAdditionalCameraData>();
        datosCamara.renderType = CameraRenderType.Base;

        renderTexture = new RenderTexture(ancho, alto, 24) { name = $"RT_{name}" };
        renderTexture.Create();
        camaraDron.targetTexture = renderTexture;
        solicitudRender = new UniversalRenderPipeline.SingleCameraRequest
        {
            destination = renderTexture
        };
        camaraDron.enabled = false;
        texturaTemporal = new Texture2D(ancho, alto, TextureFormat.RGB24, false);

        ws = new ClientWebSocket();
        cts = new CancellationTokenSource();
        try
        {
            await ws.ConnectAsync(new Uri(urlServidorVision), cts.Token);
            float periodo = Mathf.Max(intervaloCaptura, 0.1f);
            float faseCaptura =
                Mathf.Repeat(idDron - 1f, FasesCaptura) * periodo / FasesCaptura;
            float tiempoEnFase = Mathf.Repeat(Time.time - faseCaptura, periodo);
            siguienteTiempoCaptura = Time.time + periodo - tiempoEnFase;
            Debug.Log($"Cámara de {name} (id {idDron}) conectada a {urlServidorVision}");
            _ = EscucharRespuestas();
        }
        catch (Exception e)
        {
            Debug.LogError($"Cámara de {name}: no se pudo conectar a {urlServidorVision}: {e.Message}");
        }
    }

    private void Update()
    {
        while (respuestasVision.TryDequeue(out string json))
            if (mostrarRespuestas) Debug.Log($"Visión ({name}): {json}");

        if (ws == null || ws.State != WebSocketState.Open || enviando) return;

        if (Time.time < siguienteTiempoCaptura) return;

        float periodo = Mathf.Max(intervaloCaptura, 0.1f);
        do
        {
            siguienteTiempoCaptura += periodo;
        } while (siguienteTiempoCaptura <= Time.time);

        CapturarYEnviar();
    }

    private async void CapturarYEnviar()
    {
        enviando = true;
        RenderTexture anterior = RenderTexture.active;
        try
        {
            Vector3 posicionDron = transform.position;
            Vector3 posicionCamara = camaraDron.transform.position;
            Vector3 avanceCamara = camaraDron.transform.forward;
            Transform vista = camaraDron.transform;
            var pose = new PoseCamara
            {
                id_dron = idDron,
                posicion = posicionCamara,
                frente = avanceCamara,
                derecha = vista.right,
                arriba = vista.up,
                fov = camaraDron.fieldOfView,
                aspecto = camaraDron.aspect,
                suelo = terreno != null
                    ? terreno.SampleHeight(posicionCamara) + terreno.transform.position.y
                    : 0f
            };
            byte[] metadatos = Encoding.UTF8.GetBytes(JsonUtility.ToJson(pose));

            Vector2 rumboCamara = new Vector2(avanceCamara.x, avanceCamara.z);
            if (rumboCamara.sqrMagnitude < 0.0001f)
            {
                Vector3 avanceDron = transform.forward;
                rumboCamara = new Vector2(avanceDron.x, avanceDron.z);
            }
            if (rumboCamara.sqrMagnitude > 0.0001f)
                rumboCamara.Normalize();

            Vector2 bordeIzquierdo = ProyectarVistaAlTerreno(0f, 0.5f);
            Vector2 centroVista = ProyectarVistaAlTerreno(0.5f, 0.5f);
            Vector2 bordeDerecho = ProyectarVistaAlTerreno(1f, 0.5f);

            if (!RenderPipeline.SupportsRenderRequest(camaraDron, solicitudRender))
                throw new InvalidOperationException(
                    $"La canalización activa no admite render requests para {camaraDron.name}."
                );
            RenderPipeline.SubmitRenderRequest(camaraDron, solicitudRender);

            RenderTexture.active = renderTexture;
            texturaTemporal.ReadPixels(new Rect(0, 0, ancho, alto), 0, 0);
            texturaTemporal.Apply(false, false);
            capturaDisponible = true;

            byte[] mascara = terreno != null ? CrearMascaraVisibilidad() : null;
            byte[] paqueteMascara = mascara != null
                ? CrearPaqueteMascara(
                    mascara,
                    posicionDron,
                    posicionCamara,
                    rumboCamara,
                    bordeIzquierdo,
                    centroVista,
                    bordeDerecho
                )
                : null;

            byte[] jpg = texturaTemporal.EncodeToJPG(calidadJPG);
            byte[] paqueteImagen = new byte[jpg.Length + 1];
            paqueteImagen[0] = idDron;
            Buffer.BlockCopy(jpg, 0, paqueteImagen, 1, jpg.Length);

            // La pose debe preceder al JPG para que el servidor la asocie a este frame.
            await ws.SendAsync(
                new ArraySegment<byte>(metadatos),
                WebSocketMessageType.Text,
                true,
                cts.Token);
            await ws.SendAsync(
                new ArraySegment<byte>(paqueteImagen),
                WebSocketMessageType.Binary,
                true,
                cts.Token);

            if (paqueteMascara != null)
            {
                await ws.SendAsync(
                    new ArraySegment<byte>(paqueteMascara),
                    WebSocketMessageType.Binary,
                    true,
                    cts.Token);
            }
        }
        catch (Exception e)
        {
            if (this == null || cts == null || cts.IsCancellationRequested) return;
            Debug.LogWarning($"Cámara del dron {idDron}: error capturando o enviando imagen: {e.Message}");
        }
        finally
        {
            RenderTexture.active = anterior;
            enviando = false;
        }
    }
    private byte[] CrearMascaraVisibilidad()
    {
        var mascaraEncuadre = new byte[BytesMascara];
        for (int indice = 0; indice < puntosMuestreoTerreno.Length; indice++)
        {
            Vector3 viewport = camaraDron.WorldToViewportPoint(puntosMuestreoTerreno[indice]);
            if (viewport.z < camaraDron.nearClipPlane || viewport.z > camaraDron.farClipPlane ||
                viewport.x < 0f || viewport.x > 1f || viewport.y < 0f || viewport.y > 1f)
                continue;

            mascaraEncuadre[indice >> 3] |= (byte)(1 << (indice & 7));
        }

        var mascaraVisible = new byte[BytesMascara];
        CrearMascaraVisibilidadPorRaycast(mascaraVisible, mascaraEncuadre);
        return mascaraVisible;
    }

    private Vector3[] CrearPuntosMuestreoTerreno()
    {
        var puntos = new Vector3[MuestrasPorLado * MuestrasPorLado];
        for (int iz = 0; iz < MuestrasPorLado; iz++)
        {
            float z = MinimoTerreno + (iz + 0.5f) * SeparacionMuestra;
            for (int ix = 0; ix < MuestrasPorLado; ix++)
            {
                float x = MinimoTerreno + (ix + 0.5f) * SeparacionMuestra;
                var punto = new Vector3(x, 0f, z);
                punto.y = terreno.SampleHeight(punto) + terreno.transform.position.y;
                puntos[iz * MuestrasPorLado + ix] = punto;
            }
        }

        return puntos;
    }

    private int CrearMascaraVisibilidadPorRaycast(byte[] mascara, byte[] mascaraEncuadre)
    {
        const float margenSueloM = 0.75f;
        Vector3 origen = camaraDron.transform.position;
        int muestrasVisibles = 0;

        for (int indice = 0; indice < puntosMuestreoTerreno.Length; indice++)
        {
            if ((mascaraEncuadre[indice >> 3] & (1 << (indice & 7))) == 0)
                continue;

            Vector3 haciaSuelo = puntosMuestreoTerreno[indice] - origen;
            float distancia = haciaSuelo.magnitude;
            if (distancia <= margenSueloM ||
                Physics.Raycast(
                    origen,
                    haciaSuelo / distancia,
                    distancia - margenSueloM,
                    Physics.DefaultRaycastLayers,
                    QueryTriggerInteraction.Ignore
                ))
                continue;

            mascara[indice >> 3] |= (byte)(1 << (indice & 7));
            muestrasVisibles++;
        }

        return muestrasVisibles;
    }

    private Vector2 ProyectarVistaAlTerreno(float viewportX, float viewportY)
    {
        Ray rayo = camaraDron.ViewportPointToRay(new Vector3(viewportX, viewportY, 0f));
        if (terrenoCollider != null &&
            terrenoCollider.Raycast(rayo, out RaycastHit impacto, camaraDron.farClipPlane))
            return new Vector2(impacto.point.x, impacto.point.z);

        // Si el borde apunta fuera del terreno, Python recorta la línea al borde del mapa.
        Vector3 puntoLejano = rayo.GetPoint(camaraDron.farClipPlane);
        return new Vector2(puntoLejano.x, puntoLejano.z);
    }

    private byte[] CrearPaqueteMascara(
        byte[] mascara,
        Vector3 posicion,
        Vector3 posicionCamara,
        Vector2 rumboCamara,
        Vector2 bordeIzquierdo,
        Vector2 centroVista,
        Vector2 bordeDerecho
    )
    {
        var paquete = new byte[CabeceraMascara + mascara.Length];
        Buffer.BlockCopy(MarcaMascara, 0, paquete, 0, MarcaMascara.Length);
        paquete[4] = idDron;

        EscribirFloatLittleEndian(paquete, 5, posicion.x);
        EscribirFloatLittleEndian(paquete, 9, posicion.y);
        EscribirFloatLittleEndian(paquete, 13, posicion.z);
        EscribirFloatLittleEndian(paquete, 17, rumboCamara.x);
        EscribirFloatLittleEndian(paquete, 21, rumboCamara.y);
        EscribirFloatLittleEndian(paquete, 25, posicionCamara.x);
        EscribirFloatLittleEndian(paquete, 29, posicionCamara.z);
        EscribirFloatLittleEndian(paquete, 33, bordeIzquierdo.x);
        EscribirFloatLittleEndian(paquete, 37, bordeIzquierdo.y);
        EscribirFloatLittleEndian(paquete, 41, centroVista.x);
        EscribirFloatLittleEndian(paquete, 45, centroVista.y);
        EscribirFloatLittleEndian(paquete, 49, bordeDerecho.x);
        EscribirFloatLittleEndian(paquete, 53, bordeDerecho.y);
        Buffer.BlockCopy(mascara, 0, paquete, CabeceraMascara, mascara.Length);
        return paquete;
    }
    private static void EscribirFloatLittleEndian(byte[] destino, int offset, float valor)
    {
        byte[] bytes = BitConverter.GetBytes(valor);
        if (!BitConverter.IsLittleEndian) Array.Reverse(bytes);
        Buffer.BlockCopy(bytes, 0, destino, offset, sizeof(float));
    }

    private async Task EscucharRespuestas()
    {
        byte[] buffer = new byte[4096];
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

                respuestasVision.Enqueue(sb.ToString());
            }
        }
        catch (OperationCanceledException) { }
        catch (Exception e)
        {
            Debug.LogWarning($"Cámara de {name}: conexión perdida: {e.Message}");
        }
    }

    private async void OnDestroy()
    {
        cts?.Cancel();
        if (ws != null && ws.State == WebSocketState.Open)
        {
            try { await ws.CloseAsync(WebSocketCloseStatus.NormalClosure, "Cerrando", CancellationToken.None); }
            catch { }
        }
        ws?.Dispose();

        if (texturaTemporal != null) Destroy(texturaTemporal);
        if (renderTexture != null)
        {
            renderTexture.Release();
            Destroy(renderTexture);
        }
    }
}
