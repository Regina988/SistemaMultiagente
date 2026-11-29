using UnityEngine;

public enum Comportamiento
{
    Parado,
    Caminando
}

/// <summary>
/// Persona en el bosque: objetivo o distractor. Controla la animación, el color de la
/// ropa de arriba y, si camina, un paseo aleatorio alrededor de donde la pusieron.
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

    // Los llena la herramienta que genera los prefabs.
    [HideInInspector] public bool esMujer;
    [HideInInspector] public Renderer[] prendaSuperior = new Renderer[0];
    [HideInInspector] public Material[] materialOriginal = new Material[0];
    [HideInInspector] public Material[] materialBlanco = new Material[0];

    private Animator animator;
    private Terrain terreno;
    private Vector3 origen;
    private Vector3 destino;

    private void Start()
    {
        animator = GetComponentInChildren<Animator>();
        terreno = Terrain.activeTerrain;
        origen = transform.position;

        AplicarRopa();
        AsentarEnSuelo();

        if (animator != null)
        {
            string estado = (comportamiento == Comportamiento.Caminando ? "Caminar" : "Idle") + (esMujer ? "_F" : "_M");
            animator.Play(estado, 0, Random.value); // fase aleatoria: que no se muevan sincronizados
        }
        NuevoDestino();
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
    // Ver el color de la ropa en el editor sin darle Play.
    private void OnValidate()
    {
        UnityEditor.EditorApplication.delayCall += () => { if (this != null) AplicarRopa(); };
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
