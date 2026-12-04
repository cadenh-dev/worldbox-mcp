using BepInEx.Logging;
using HarmonyLib;
using UnityEngine;

namespace AiGodBridge.Game;

public interface IAiGodStartup
{
    // Patch only your own classes with PatchAll(typeof(MyPatches)) or CreateClassProcessor.
    // Never call PatchAll() without an argument.
    void Install(AiGodStartupContext ctx);
}

public sealed class AiGodStartupContext
{
    public AiGodStartupContext(Harmony harmony, ManualLogSource log, GameObject rootObject)
    {
        Harmony = harmony;
        Log = log;
        RootObject = rootObject;
    }

    public Harmony Harmony { get; }
    public ManualLogSource Log { get; }
    public GameObject RootObject { get; }
}
