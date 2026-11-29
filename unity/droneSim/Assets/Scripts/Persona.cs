using Unity.Mathematics;
using UnityEngine;
using UnityEngine.Splines;
using Random = UnityEngine.Random; // Unity.Mathematics también tiene un Random

public enum Comportamiento
{
    Parado,
    Caminando,  // paseo aleatorio alrededor de su posición inicial
    SeguirRuta  // recorre siempre la misma ruta (Spline dibujado en la escena)
}

/// <summary>
/// Persona en el bosque: objetivo o distractor. Controla la animación, el color de la
/// ropa de arriba y su movimiento: parada, paseo aleatorio o siguiendo una ruta fija.
/// Va en la raíz de los prefabs Assets/Prefabs/Personas/Persona_*.prefab
/// (generados con Herramientas → Crear prefabs de personas).
/// </summary>
public class Persona : MonoBehaviour
{
    [Header("Identidad")]
    [Tooltip("Es la persona que busca el enjambre (ground truth para evaluar la detección).")]
    public bool esObjetivo;

    [Header("Ropa de arriba")]
    [Tooltip("Pinta la camiseta / camisa con el color de abajo. Si está apagado conserva su color original.")]
    public bool pintarRopaSuperior;
    public Color colorRopaSuperior = new Color(1f, 0.416f, 0f); // #FF6A00, naranja del objetivo

    [Header("Comportamiento")]
    public Comportamiento comportamiento = Comportamiento.Parado;
    public float velocidad = 1.2f;
    [Tooltip("Al caminar, se aleja como máximo esta distancia (m) de su posición inicial.")]
    public float radioPaseo = 10f;

    [Header("Ruta (solo con Seguir Ruta)")]
    [Tooltip("Spline dibujado en la escena (GameObject → Spline → Draw Spline Tool). " +
             "Si la ruta es cerrada da vueltas; si es abierta va y regresa.")]
    public SplineContainer ruta;
    [Tooltip("Dónde empieza dentro de la ruta: 0 = inicio, 0.5 = a la mitad. " +
             "Sirve para poner varias personas en la misma ruta sin que se encimen.")]
    [Range(0f, 1f)] public float inicioEnRuta;

    // Los llena la herramienta que genera los prefabs.
    [HideInInspector] public bool esMujer;
    [HideInInspector] public Renderer[] prendaSuperior = new Renderer[0];
    [HideInInspector] public Material[] materialOriginal = new Material[0];
    [HideInInspector] public Material[] materialBlanco = new Material[0];

    private Animator animator;
    private Terrain terreno;
    private Vector3 origen;
    private Vector3 destino;
    private float largoRuta;
    private float distanciaEnRuta;
    private int sentido = 1;

    private void Start()
    {
        animator = GetComponentInChildren<Animator>();
        terreno = Terrain.activeTerrain;
        origen = transform.position;

        AplicarRopa();
        AsentarEnSuelo();

        if (animator != null)
        {
            bool camina = comportamiento != Comportamiento.Parado;
            string estado = (camina ? "Caminar" : "Idle") + (esMujer ? "_F" : "_M");
            animator.Play(estado, 0, Random.value); // fase aleatoria: que no se muevan sincronizados
        }
        NuevoDestino();

        if (comportamiento == Comportamiento.SeguirRuta)
        {
            if (ruta == null)
            {
                Debug.LogWarning($"{name}: está en Seguir Ruta pero no tiene ruta asignada; se queda parada.");
                comportamiento = Comportamiento.Parado;
                if (animator != null) animator.Play("Idle" + (esMujer ? "_F" : "_M"), 0, Random.value);
            }
            else
            {
                ColocarEnInicioDeRuta();
            }
        }
    }

    /// Cambia la prenda de arriba a su versión blanca (bw) y la tiñe; o la regresa a su material original.
    public void AplicarRopa()
    {
        var bloque = new MaterialPropertyBlock();
        for (int i = 0; i < prendaSuperior.Length; i++)
        {
            Renderer r = prendaSuperior[i];
            if (r == null) continue;

            if (pintarRopaSuperior && materialBlanco[i] != null)
            {
                r.sharedMaterial = materialBlanco[i];
                r.GetPropertyBlock(bloque);
                bloque.SetColor("_BaseColor", colorRopaSuperior);
                r.SetPropertyBlock(bloque);
            }
            else
            {
                if (materialOriginal[i] != null) r.sharedMaterial = materialOriginal[i];
                r.SetPropertyBlock(null);
            }
        }
    }

    private void Update()
    {
        if (comportamiento == Comportamiento.SeguirRuta)
        {
            MoverEnRuta(velocidad * Time.deltaTime, instantaneo: false);
            return;
        }
        if (comportamiento != Comportamiento.Caminando) return;

        Vector3 hacia = destino - transform.position;
        hacia.y = 0f;
        if (hacia.magnitude < 0.5f)
        {
            NuevoDestino();
            return;
        }

        Vector3 dir = hacia.normalized;
        transform.rotation = Quaternion.Slerp(transform.rotation, Quaternion.LookRotation(dir), Time.deltaTime * 3f);
        transform.position += transform.forward * velocidad * Time.deltaTime;
        AsentarEnSuelo();
    }

    /// Pone a la persona en el punto de la ruta indicado por inicioEnRuta, mirando hacia donde va a caminar.
    public void ColocarEnInicioDeRuta()
    {
        if (ruta == null) return;
        terreno = Terrain.activeTerrain;
        largoRuta = ruta.CalculateLength();
        distanciaEnRuta = inicioEnRuta * largoRuta;
        sentido = 1;
        MoverEnRuta(0f, instantaneo: true);
    }

    /// Avanza una distancia (m) sobre la ruta. Ruta cerrada: da vueltas. Ruta abierta: va y regresa.
    private void MoverEnRuta(float avance, bool instantaneo)
    {
        if (largoRuta <= 0.01f) return;

        distanciaEnRuta += sentido * avance;
        if (ruta.Spline.Closed)
        {
            distanciaEnRuta = Mathf.Repeat(distanciaEnRuta, largoRuta);
        }
        else if (distanciaEnRuta > largoRuta)
        {
            distanciaEnRuta = 2f * largoRuta - distanciaEnRuta;
            sentido = -1;
        }
        else if (distanciaEnRuta < 0f)
        {
            distanciaEnRuta = -distanciaEnRuta;
            sentido = 1;
        }

        ruta.Evaluate(distanciaEnRuta / largoRuta, out float3 pos, out float3 tangente, out float3 _);
        transform.position = pos;
        AsentarEnSuelo();

        Vector3 dir = (Vector3)tangente * sentido;
        dir.y = 0f;
        if (dir.sqrMagnitude > 0.0001f)
        {
            Quaternion objetivo = Quaternion.LookRotation(dir.normalized);
            transform.rotation = instantaneo
                ? objetivo
                : Quaternion.Slerp(transform.rotation, objetivo, Time.deltaTime * 6f);
        }
    }

    private void NuevoDestino()
    {
        Vector2 r = Random.insideUnitCircle * radioPaseo;
        destino = origen + new Vector3(r.x, 0f, r.y);
    }

    private void AsentarEnSuelo()
    {
        if (terreno == null) return;
        Vector3 p = transform.position;
        p.y = terreno.SampleHeight(p) + terreno.transform.position.y;
        transform.position = p;
    }

#if UNITY_EDITOR
    // Ver el color de la ropa y la posición inicial en la ruta sin darle Play.
    private void OnValidate()
    {
        UnityEditor.EditorApplication.delayCall += () =>
        {
            if (this == null) return;
            AplicarRopa();
            if (!Application.isPlaying && comportamiento == Comportamiento.SeguirRuta && ruta != null &&
                gameObject.scene.IsValid())
            {
                Vector3 antes = transform.position;
                ColocarEnInicioDeRuta();
                if (transform.position != antes)
                {
                    UnityEditor.EditorUtility.SetDirty(transform);
                    UnityEditor.SceneManagement.EditorSceneManager.MarkSceneDirty(gameObject.scene);
                }
            }
        };
    }

    [UnityEditor.MenuItem("Herramientas/Colocar personas al inicio de su ruta")]
    private static void ColocarTodas()
    {
        int n = 0;
        foreach (Persona p in FindObjectsByType<Persona>(FindObjectsSortMode.None))
        {
            if (p.comportamiento != Comportamiento.SeguirRuta || p.ruta == null) continue;
            UnityEditor.Undo.RecordObject(p.transform, "Colocar personas en su ruta");
            p.ColocarEnInicioDeRuta();
            n++;
        }
        Debug.Log($"{n} personas colocadas al inicio de su ruta. Guarda la escena (Cmd/Ctrl + S).");
    }

    private void OnDrawGizmosSelected()
    {
        if (comportamiento == Comportamiento.Caminando)
        {
            Gizmos.color = Color.cyan;
            Gizmos.DrawWireSphere(Application.isPlaying ? origen : transform.position, radioPaseo);
        }
    }

    private void OnDrawGizmos()
    {
        if (!esObjetivo) return;
        Gizmos.color = Color.red;
        Gizmos.DrawWireSphere(transform.position + Vector3.up * 2.3f, 0.4f);
    }
#endif
}
