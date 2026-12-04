using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;

namespace AiGodBridge.Game.CameraWork;

internal sealed class CameraStartup : IAiGodStartup
{
    public void Install(AiGodStartupContext ctx)
    {
        ctx.Harmony.PatchAll(typeof(CameraUpdatePatch));
        ctx.Harmony.PatchAll(typeof(CameraInputPatch));
        ctx.RootObject.AddComponent<CameraDirector>();
    }
}

[HarmonyPatch(typeof(global::MoveCamera), nameof(global::MoveCamera.update))]
internal static class CameraUpdatePatch
{
    // Native controls and panning calculations start at the unshaken pose.
    private static void Prefix() => CameraDirector.Instance?.RemoveShake();
}

[HarmonyPatch]
internal static class CameraInputPatch
{
    private static IEnumerable<MethodBase> TargetMethods()
    {
        var names = new HashSet<string>
        {
            nameof(global::MoveCamera.move),
            nameof(global::MoveCamera.zoomIn),
            nameof(global::MoveCamera.zoomOut),
            nameof(global::MoveCamera.zoomInWheel),
            nameof(global::MoveCamera.zoomOutWheel),
            nameof(global::MoveCamera.focusOn),
            nameof(global::MoveCamera.focusOnAndFollow),
        };
        return AccessTools.GetDeclaredMethods(typeof(global::MoveCamera))
            .Where(method => names.Contains(method.Name));
    }

    private static void Prefix()
    {
        var director = CameraDirector.Instance;
        director?.RemoveShake();
        director?.YieldMotion();
    }
}
