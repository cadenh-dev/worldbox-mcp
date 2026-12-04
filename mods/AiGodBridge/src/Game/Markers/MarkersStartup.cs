using UnityEngine;

namespace AiGodBridge.Game.Markers;

internal sealed class MarkersStartup : IAiGodStartup
{
    public void Install(AiGodStartupContext ctx)
    {
        var host = new GameObject("AiGodMarkers") { hideFlags = HideFlags.HideAndDontSave };
        host.transform.SetParent(ctx.RootObject.transform, false);
        var renderer = host.AddComponent<MarkerRenderer>();
        renderer.Log = ctx.Log;
        MarkerService.Renderer = renderer;
        ctx.Log.LogInfo("AiGodBridge markers: renderer installed");
    }
}
