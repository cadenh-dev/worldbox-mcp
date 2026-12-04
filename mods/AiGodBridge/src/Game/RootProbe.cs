using BepInEx.Logging;
using UnityEngine;

namespace AiGodBridge.Game;

internal sealed class RootProbe : MonoBehaviour
{
    public ManualLogSource Log { private get; set; } = null!;

    private void Update()
    {
        Log.LogInfo("AiGodBridge root alive");
        enabled = false;
    }
}
