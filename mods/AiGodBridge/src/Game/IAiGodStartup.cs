using BepInEx.Logging;
using HarmonyLib;
using UnityEngine;

namespace AiGodBridge.Game;

public interface IAiGodStartup
{
    void Install(AiGodStartupContext ctx);
}

public sealed class AiGodStartupContext
{
    public AiGodStartupContext(Harmony harmony, ManualLogSource log, GameObject root)
    {
        Harmony = harmony;
        Log = log;
        Root = root;
    }

    public Harmony Harmony { get; }
    public ManualLogSource Log { get; }
    public GameObject Root { get; }
}
