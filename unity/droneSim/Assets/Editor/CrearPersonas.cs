using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

/// <summary>
/// Genera un prefab de persona por cada personaje del paquete NPC Casual Set 00, sin modificar
/// el paquete: materiales URP (MaterialsUPR), Animator con Idle/Caminar (Human Basic Motions),
/// collider, componente Persona y etiqueta "Person".
/// Menú: Herramientas → Crear prefabs de personas.
/// </summary>
public static class CrearPersonas
{
    const string CarpetaNpc = "Assets/npc_casual_set_00";
    const string CarpetaMatUrp = CarpetaNpc + "/MaterialsUPR";
    const string CarpetaAnims = "Assets/Kevin Iglesias/Human Animations/Animations";
    const string RutaController = "Assets/Animations/Persona.controller";
    const string CarpetaSalida = "Assets/Prefabs/Personas";
    const string Etiqueta = "Person";

    [MenuItem("Herramientas/Crear prefabs de personas")]
    static void Crear()
    {
        AsegurarEtiqueta(Etiqueta);
        AnimatorController controller = CrearController();
        Directory.CreateDirectory(CarpetaSalida);

        string[] personajes = Directory.GetFiles(CarpetaNpc + "/Prefabs", "npc_csl_00_character_*.prefab");
        int creados = 0;
        foreach (string ruta in personajes.OrderBy(p => p))
        {
            var fuente = AssetDatabase.LoadAssetAtPath<GameObject>(ruta);
            string sufijo = Path.GetFileNameWithoutExtension(ruta).Replace("npc_csl_00_character_", "");
            if (CrearPrefab(fuente, sufijo, controller)) creados++;
        }

        AssetDatabase.SaveAssets();
        Debug.Log($"Prefabs de personas: {creados} creados en {CarpetaSalida}. Controller: {RutaController}");
    }

    static bool CrearPrefab(GameObject fuente, string sufijo, AnimatorController controller)
    {
        var raiz = new GameObject($"Persona_{sufijo}");
        try
        {
            raiz.tag = Etiqueta;

            // Modelo: instancia del prefab del paquete (anidado, así el paquete no se toca).
            var modelo = (GameObject)PrefabUtility.InstantiatePrefab(fuente, raiz.transform);
            modelo.name = "Modelo";
            modelo.transform.localPosition = Vector3.zero;
            modelo.transform.localRotation = Quaternion.identity;

            // 1. Materiales del pipeline viejo → sus copias URP (mismo nombre en MaterialsUPR).
            int sinUrp = 0;
            foreach (Renderer r in modelo.GetComponentsInChildren<Renderer>(true))
            {
                Material[] mats = r.sharedMaterials;
                for (int i = 0; i < mats.Length; i++)
                {
                    if (mats[i] == null) continue;
                    Material urp = MaterialUrp(mats[i].name);
                    if (urp != null) mats[i] = urp; else sinUrp++;
                }
                r.sharedMaterials = mats;
            }

            // 2. Animator con nuestro controller, sin root motion (el movimiento lo hace Persona).
            Animator animator = modelo.GetComponentInChildren<Animator>();
            if (animator == null) { Debug.LogWarning($"{fuente.name}: no tiene Animator, se omite."); return false; }

            // Solo personajes con una sola prenda arriba (camiseta). Los que llevan camisa abierta
            // encima de otra prenda se omiten.
            bool dosPrendas = modelo.GetComponentsInChildren<Renderer>(true)
                .Any(r => r.sharedMaterial != null && r.sharedMaterial.name.Contains("_shirtopenrolled_"));
            if (dosPrendas)
            {
                Debug.Log($"{fuente.name}: lleva dos prendas arriba, se omite.");
                return false;
            }
            animator.runtimeAnimatorController = controller;
            animator.applyRootMotion = false;
            // Siempre animar: las cámaras de los drones renderizan a mano cada 0.5 s y, con culling,
            // las personas saldrían congeladas en las fotos.
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;

            // 3. Collider de cuerpo completo.
            var col = raiz.AddComponent<CapsuleCollider>();
            col.center = new Vector3(0f, 0.9f, 0f);
            col.height = 1.8f;
            col.radius = 0.3f;

            // 4. Componente Persona con la ropa de arriba (camiseta o camisa) y su versión blanca.
            var persona = raiz.AddComponent<Persona>();
            persona.esMujer = Regex.IsMatch(sufijo, @"^\d+f_");
            var prendas = modelo.GetComponentsInChildren<Renderer>(true)
                .Where(r => r.sharedMaterial != null && Regex.IsMatch(r.sharedMaterial.name, @"_(tshirt|shirtopenrolled)_"))
                .ToArray();
            persona.prendaSuperior = prendas;
            persona.materialOriginal = prendas.Select(r => r.sharedMaterial).ToArray();
            persona.materialBlanco = prendas.Select(r => MaterialUrp(NombreBlanco(r.sharedMaterial.name))).ToArray();

            string rutaPrefab = $"{CarpetaSalida}/Persona_{sufijo}.prefab";
            PrefabUtility.SaveAsPrefabAsset(raiz, rutaPrefab);

            int pintables = persona.materialBlanco.Count(m => m != null);
            Debug.Log($"{rutaPrefab}: {(persona.esMujer ? "mujer" : "hombre")}, " +
                      $"{prendas.Length} renderers de ropa de arriba ({pintables} pintables)" +
                      (sinUrp > 0 ? $", {sinUrp} materiales sin versión URP" : ""));
            return true;
        }
        finally
        {
            Object.DestroyImmediate(raiz);
        }
    }

    static Material MaterialUrp(string nombre) =>
        AssetDatabase.LoadAssetAtPath<Material>($"{CarpetaMatUrp}/{nombre}.mat");

    // mtl_npc_csl_tshirt_00m_01_03 → mtl_npc_csl_tshirt_00m_01_01bw (textura gris que se puede teñir)
    static string NombreBlanco(string nombre) =>
        Regex.Replace(nombre, @"^(mtl_npc_csl_(?:tshirt|shirtopenrolled)_00[mf]_01)_\d+(bw)?$", "$1_01bw");

    static AnimatorController CrearController()
    {
        Directory.CreateDirectory(Path.GetDirectoryName(RutaController));
        AssetDatabase.DeleteAsset(RutaController);
        var ac = AnimatorController.CreateAnimatorControllerAtPath(RutaController);
        AnimatorStateMachine sm = ac.layers[0].stateMachine;

        AgregarEstado(sm, "Idle_M", $"{CarpetaAnims}/Male/Idles/HumanM@Idle01.fbx");
        AgregarEstado(sm, "Caminar_M", $"{CarpetaAnims}/Male/Movement/Walk/HumanM@Walk01_Forward.fbx");
        AgregarEstado(sm, "Idle_F", $"{CarpetaAnims}/Female/Idles/HumanF@Idle01.fbx");
        AgregarEstado(sm, "Caminar_F", $"{CarpetaAnims}/Female/Movement/Walk/HumanF@Walk01_Forward.fbx");
        sm.defaultState = sm.states[0].state;
        return ac;
    }

    static void AgregarEstado(AnimatorStateMachine sm, string nombre, string rutaFbx)
    {
        AnimationClip clip = AssetDatabase.LoadAllAssetsAtPath(rutaFbx)
            .OfType<AnimationClip>()
            .FirstOrDefault(c => !c.name.StartsWith("__preview__"));
        if (clip == null) Debug.LogWarning($"No encontré la animación en {rutaFbx}");
        sm.AddState(nombre).motion = clip;
    }

    static void AsegurarEtiqueta(string etiqueta)
    {
        var tm = new SerializedObject(AssetDatabase.LoadAllAssetsAtPath("ProjectSettings/TagManager.asset")[0]);
        SerializedProperty tags = tm.FindProperty("tags");
        for (int i = 0; i < tags.arraySize; i++)
            if (tags.GetArrayElementAtIndex(i).stringValue == etiqueta) return;
        tags.InsertArrayElementAtIndex(tags.arraySize);
        tags.GetArrayElementAtIndex(tags.arraySize - 1).stringValue = etiqueta;
        tm.ApplyModifiedProperties();
    }
}
