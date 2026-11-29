using UnityEngine;
using UnityEngine.Rendering;

/// <summary>
/// Sube el nivel de detalle solo mientras renderiza esta cámara y lo regresa al terminar.
/// Pensado para la cámara general, que está lejos del bosque: sin esto los árboles pasan a
/// sus LODs más simples, los objetos pequeños desaparecen y el terreno usa texturas de baja
/// resolución. Las cámaras de los drones no se ven afectadas.
/// </summary>
[ExecuteAlways]
[RequireComponent(typeof(Camera))]
public class CamaraAltaCalidad : MonoBehaviour
{
    [Tooltip("Multiplica la distancia a la que los objetos cambian a LODs más simples o desaparecen.")]
    [Range(1f, 10f)] public float lodBias = 5f;

    [Header("Terreno")]
    [Tooltip("Hasta esta distancia el terreno usa sus texturas completas (no el basemap de baja resolución).")]
    public float distanciaTexturaCompleta = 1000f;
    [Tooltip("Hasta esta distancia se dibujan los detalles pintados (plantas, pasto).")]
    public float distanciaDetalles = 250f;
    [Tooltip("Error permitido en la malla del terreno (menor = más preciso).")]
    [Range(1f, 200f)] public float errorMalla = 1f;

    private Camera cam;
    private float lodBiasOriginal;
    private int maxLodOriginal;
    private Terrain[] terrenos = new Terrain[0];
    private float[] basemapOriginal, detallesOriginal, errorOriginal;

    private void OnEnable()
    {
        cam = GetComponent<Camera>();
        RenderPipelineManager.beginCameraRendering += AntesDeRenderizar;
        RenderPipelineManager.endCameraRendering += DespuesDeRenderizar;
    }

    private void OnDisable()
    {
        RenderPipelineManager.beginCameraRendering -= AntesDeRenderizar;
        RenderPipelineManager.endCameraRendering -= DespuesDeRenderizar;
    }

    private void AntesDeRenderizar(ScriptableRenderContext contexto, Camera camara)
    {
        if (camara != cam) return;

        lodBiasOriginal = QualitySettings.lodBias;
        maxLodOriginal = QualitySettings.maximumLODLevel;
        QualitySettings.lodBias = lodBias;
        QualitySettings.maximumLODLevel = 0;

        terrenos = Terrain.activeTerrains;
        basemapOriginal = new float[terrenos.Length];
        detallesOriginal = new float[terrenos.Length];
        errorOriginal = new float[terrenos.Length];
        for (int i = 0; i < terrenos.Length; i++)
        {
            Terrain t = terrenos[i];
            basemapOriginal[i] = t.basemapDistance;
            detallesOriginal[i] = t.detailObjectDistance;
            errorOriginal[i] = t.heightmapPixelError;
            t.basemapDistance = distanciaTexturaCompleta;
            t.detailObjectDistance = distanciaDetalles;
            t.heightmapPixelError = errorMalla;
        }
    }

    private void DespuesDeRenderizar(ScriptableRenderContext contexto, Camera camara)
    {
        if (camara != cam) return;

        QualitySettings.lodBias = lodBiasOriginal;
        QualitySettings.maximumLODLevel = maxLodOriginal;
        for (int i = 0; i < terrenos.Length; i++)
        {
            Terrain t = terrenos[i];
            if (t == null) continue;
            t.basemapDistance = basemapOriginal[i];
            t.detailObjectDistance = detallesOriginal[i];
            t.heightmapPixelError = errorOriginal[i];
        }
    }
}
