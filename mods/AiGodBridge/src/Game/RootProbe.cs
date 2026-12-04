using BepInEx.Logging;
using UnityEngine;

namespace AiGodBridge.Game;

internal sealed class RootProbe : MonoBehaviour
{
    public ManualLogSource Log { private get; set; } = null!;

    private bool _reportedAlive;

    private void Update()
    {
        if (_reportedAlive || global::World.world == null || !global::Config.game_loaded)
            return;

        _reportedAlive = true;
        Log.LogInfo("AiGodBridge root alive");
    }

    private void OnDestroy() => Log.LogInfo("AiGodBridge root destroyed");
}
