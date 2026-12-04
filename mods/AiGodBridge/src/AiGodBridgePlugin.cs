using System;
using AiGodBridge.Game;
using BepInEx;
using HarmonyLib;
using UnityEngine;

namespace AiGodBridge;

[BepInPlugin(Guid, Name, Version)]
[BepInDependency(UpstreamRegistryHook.PluginGuid)]
public sealed class AiGodBridgePlugin : BaseUnityPlugin
{
    public const string Guid = "ai_god.bridge";
    public const string Name = "AiGodBridge";
    public const string Version = "0.1.0";

    private void Awake()
    {
        try
        {
            var result = UpstreamRegistryHook.Connect(out var hook);
            if (!result.Ok || hook == null)
            {
                Logger.LogError($"Could not connect to WorldBoxBridge: {result.Reason}");
                return;
            }

            var root = new GameObject(Name) { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(root);
            var context = new AiGodStartupContext(new Harmony(Guid), Logger, root);
            CommandLoader.Load(hook, context);
            root.AddComponent<RootProbe>().Log = Logger;
            foreach (var component in root.GetComponents<Component>())
                component.hideFlags = HideFlags.HideAndDontSave;
        }
        catch (Exception error)
        {
            Logger.LogError($"AiGodBridge startup failed: {error.ToString()}");
        }
    }
}
