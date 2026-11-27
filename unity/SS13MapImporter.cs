// Place in an Editor folder in a VRChat Creator Companion Worlds project.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UdonSharpEditor;
using VRC.SDK3.Components;

public static class SS13MapImporter
{
    [Serializable] public class Zone
    {
        public int index, z, destination;
        public string spawnName, portalName;
    }
    [Serializable] public class Surface
    {
        public string name, texture;
        public float[] color;
        public bool transparent, cutout;
    }
    [Serializable] public class Manifest
    {
        public int schemaVersion;
        public string name, model;
        public Zone[] zones;
        public Surface[] materials;
    }

    [MenuItem("Tools/SS13 Maps/Build VRChat scene")]
    public static void BuildScene()
    {
        string path = EditorUtility.OpenFilePanel("Select generated gameplay.json", Application.dataPath, "json");
        if (string.IsNullOrEmpty(path)) return;
        string relative = FileUtil.GetProjectRelativePath(path);
        if (string.IsNullOrEmpty(relative) || !relative.StartsWith("Assets/"))
            throw new InvalidOperationException("Copy the exported Assets folder into this Unity project first.");
        BuildFromManifest(relative);
    }

    // Also callable from editor tests or a project build tool.
    public static void BuildFromManifest(string manifestPath)
    {
        Manifest manifest = JsonUtility.FromJson<Manifest>(File.ReadAllText(manifestPath));
        if (manifest == null || manifest.schemaVersion != 1 || manifest.zones == null || manifest.zones.Length == 0)
            throw new InvalidDataException("Not a supported SS13 gameplay manifest.");
        string folder = Path.GetDirectoryName(manifestPath).Replace('\\', '/');
        AssetDatabase.Refresh();
        string modelPath = folder + "/" + manifest.model;
        ModelImporter importer = AssetImporter.GetAtPath(modelPath) as ModelImporter;
        if (importer == null) throw new FileNotFoundException("Generated FBX was not imported", modelPath);
        importer.globalScale = 1;
        importer.useFileScale = true;
        importer.importCameras = false;
        importer.importLights = false;
        importer.isReadable = true; // Physics mesh cooking.
        importer.SaveAndReimport();
        GameObject prefab = AssetDatabase.LoadAssetAtPath<GameObject>(modelPath);
        if (prefab == null) throw new InvalidDataException("Could not load the generated FBX.");
        if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        GameObject map = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        PrefabUtility.UnpackPrefabInstance(map, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
        map.name = manifest.name;
        var transforms = map.GetComponentsInChildren<Transform>(true).ToDictionary(t => t.name);
        var materials = BuildMaterials(manifest.materials, folder);
        foreach (MeshRenderer renderer in map.GetComponentsInChildren<MeshRenderer>(true))
        {
            if (renderer.name.StartsWith("SS13_Collision_"))
            {
                MeshFilter filter = renderer.GetComponent<MeshFilter>();
                MeshCollider collider = renderer.gameObject.AddComponent<MeshCollider>();
                collider.sharedMesh = filter.sharedMesh;
                collider.convex = false;
                UnityEngine.Object.DestroyImmediate(renderer);
            }
            else
            {
                renderer.sharedMaterials = renderer.sharedMaterials.Select(material =>
                    material != null && materials.TryGetValue(material.name, out Material replacement)
                        ? replacement : material).ToArray();
            }
        }
        Transform[] spawns = manifest.zones.Select(zone => transforms[zone.spawnName]).ToArray();
        GameObject descriptorObject = new GameObject("VRC Scene Descriptor");
        VRCSceneDescriptor descriptor = descriptorObject.AddComponent<VRCSceneDescriptor>();
        // Always start in the main navigable region, rather than random isolated rooms.
        descriptor.spawns = new[] { spawns[0] };
        if (manifest.zones.Length > 1)
        {
            foreach (Zone zone in manifest.zones)
            {
                Transform marker = transforms[zone.portalName];
                GameObject button = GameObject.CreatePrimitive(PrimitiveType.Cube);
                button.name = "Travel to Z" + manifest.zones[zone.destination].z + " / area " + (zone.destination + 1);
                button.transform.position = marker.position + Vector3.up * 0.75f;
                button.transform.localScale = new Vector3(0.18f, 0.6f, 0.18f);
                SS13FloorPortal portal = button.AddUdonSharpComponent<SS13FloorPortal>();
                portal.destination = spawns[zone.destination];
                portal.ApplyProxyModifications();
                var behaviour = UdonSharpEditorUtility.GetBackingUdonBehaviour(portal);
                behaviour.interactText = button.name;
                behaviour.proximity = 2;
                GameObject label = new GameObject("Destination label");
                label.transform.position = button.transform.position + Vector3.up * 0.5f;
                TextMesh text = label.AddComponent<TextMesh>();
                text.text = button.name + "\nInteract to travel";
                text.characterSize = 0.05f;
                text.fontSize = 48;
                text.anchor = TextAnchor.MiddleCenter;
                label.transform.SetParent(button.transform, true);
            }
        }
        Bounds bounds = new Bounds(spawns[0].position, Vector3.one);
        foreach (MeshRenderer renderer in map.GetComponentsInChildren<MeshRenderer>())
            bounds.Encapsulate(renderer.bounds);
        GameObject recovery = new GameObject("Fall recovery");
        recovery.transform.position = new Vector3(bounds.center.x, spawns.Min(t => t.position.y) - 6, bounds.center.z);
        BoxCollider catcher = recovery.AddComponent<BoxCollider>();
        catcher.size = new Vector3(bounds.size.x + 100, 2, bounds.size.z + 100);
        catcher.isTrigger = true;
        SS13FloorPortal rescue = recovery.AddUdonSharpComponent<SS13FloorPortal>();
        rescue.destination = spawns[0];
        rescue.automatic = true;
        rescue.ApplyProxyModifications();
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(0.55f, 0.6f, 0.68f);
        Light sun = new GameObject("Sun").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.intensity = 1.1f;
        sun.transform.rotation = Quaternion.Euler(50, -30, 0);
        string scenePath = AssetDatabase.GenerateUniqueAssetPath(folder + "/" + manifest.name + ".unity");
        EditorSceneManager.SaveScene(scene, scenePath);
        Selection.activeGameObject = descriptorObject;
        Debug.Log("SS13 scene saved: " + scenePath + ". Run VRChat SDK Build & Test to check traversal before publishing.");
    }

    private static Dictionary<string, Material> BuildMaterials(Surface[] surfaces, string folder)
    {
        Directory.CreateDirectory(folder + "/Materials");
        AssetDatabase.Refresh();
        var result = new Dictionary<string, Material>();
        for (int i = 0; i < surfaces.Length; i++)
        {
            Surface surface = surfaces[i];
            string path = folder + "/Materials/Surface_" + i.ToString("D4") + ".mat";
            Material material = AssetDatabase.LoadAssetAtPath<Material>(path);
            Shader shader = Shader.Find(surface.transparent ? "SS13/Transparent Surface" : "SS13/Pixel Surface");
            if (shader == null) throw new InvalidDataException("Copy the generated Shaders folder and let Unity finish importing.");
            if (material == null)
            {
                material = new Material(shader);
                AssetDatabase.CreateAsset(material, path);
            }
            material.shader = shader;
            material.name = surface.name;
            material.color = new Color(surface.color[0], surface.color[1], surface.color[2], surface.color[3]);
            material.SetFloat("_Glossiness", 0.15f);
            material.SetFloat("_Metallic", 0);
            if (!string.IsNullOrEmpty(surface.texture))
            {
                string texturePath = folder + "/" + surface.texture;
                TextureImporter textureImporter = AssetImporter.GetAtPath(texturePath) as TextureImporter;
                if (textureImporter != null)
                {
                    textureImporter.filterMode = FilterMode.Point;
                    textureImporter.wrapMode = TextureWrapMode.Clamp;
                    textureImporter.alphaIsTransparency = true;
                    textureImporter.textureCompression = TextureImporterCompression.Uncompressed;
                    textureImporter.maxTextureSize = 8192;
                    textureImporter.SaveAndReimport();
                }
                material.mainTexture = AssetDatabase.LoadAssetAtPath<Texture2D>(texturePath);
            }
            material.SetOverrideTag("RenderType", surface.transparent ? "Transparent" : surface.cutout ? "TransparentCutout" : "Opaque");
            material.renderQueue = surface.transparent ? 3000 : surface.cutout ? 2450 : -1;
            if (!surface.transparent) material.SetFloat("_Cutoff", surface.cutout ? 0.12f : 0);
            EditorUtility.SetDirty(material);
            result[surface.name] = material;
        }
        AssetDatabase.SaveAssets();
        return result;
    }
}
