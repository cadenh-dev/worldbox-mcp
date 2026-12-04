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
        var (ok, reason) = UpstreamRegistryHook.Connect(out var hook);
        if (!ok || hook == null)
        {
            Logger.LogError($"Could not connect to WorldBoxBridge: {reason}");
            return;
        }

        var root = new GameObject(Name);
        DontDestroyOnLoad(root);
        var context = new AiGodStartupContext(new Harmony(Guid), Logger, root);
        CommandLoader.Load(hook, context);
    }
}
