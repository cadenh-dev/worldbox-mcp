using BepInEx.Logging;
using UnityEngine;

namespace AiGodBridge.Game;

internal sealed class RootProbe : MonoBehaviour
{
    public ManualLogSource Log { private get; set; } = null!;

    private void Update()
    {
        if (global::World.world == null || !global::Config.game_loaded)
            return;

        Log.LogInfo("AiGodBridge root alive");
        enabled = false;
    }

    private void OnDestroy() => Log.LogInfo("AiGodBridge root destroyed");
}
