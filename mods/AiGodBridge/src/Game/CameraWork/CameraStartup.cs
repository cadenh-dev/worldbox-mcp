using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;

namespace AiGodBridge.Game.CameraWork;

internal sealed class CameraStartup : IAiGodStartup
{
    public void Install(AiGodStartupContext ctx)
    {
        // The director is what the commands need; the patches only refine how it shares the camera.
        // A failing patch is logged and must not keep the director from starting.
        ctx.RootObject.AddComponent<CameraDirector>();
        Patch(ctx, typeof(CameraUpdatePatch));
        Patch(ctx, typeof(CameraInputPatch));
    }

    private static void Patch(AiGodStartupContext ctx, System.Type patch)
    {
        try
        {
            ctx.Harmony.PatchAll(patch);
        }
        catch (System.Exception error)
        {
            ctx.Log.LogError($"Could not install {patch.Name}: {error}");
        }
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
