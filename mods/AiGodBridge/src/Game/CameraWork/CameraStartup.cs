using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using BepInEx.Logging;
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
        CameraInputPatch.WarnIfTargetsChanged(ctx.Log);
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
    // WorldBox 0.51.2 MoveCamera: focusOn x2, focusOnAndFollow, move, zoomIn, zoomOut,
    // zoomInWheel and zoomOutWheel.
    private const int ExpectedTargetCount = 8;

    private static readonly HashSet<string> TargetNames = new()
    {
        nameof(global::MoveCamera.move),
        nameof(global::MoveCamera.zoomIn),
        nameof(global::MoveCamera.zoomOut),
        nameof(global::MoveCamera.zoomInWheel),
        nameof(global::MoveCamera.zoomOutWheel),
        nameof(global::MoveCamera.focusOn),
        nameof(global::MoveCamera.focusOnAndFollow),
    };

    private static IEnumerable<MethodBase> TargetMethods() =>
        AccessTools.GetDeclaredMethods(typeof(global::MoveCamera))
            .Where(method => TargetNames.Contains(method.Name));

    internal static void WarnIfTargetsChanged(ManualLogSource log)
    {
        var targets = TargetMethods().ToArray();
        if (targets.Length != ExpectedTargetCount)
            log.LogWarning($"{nameof(CameraInputPatch)} expected {ExpectedTargetCount} targets "
                + $"but found {targets.Length}");

        foreach (var name in TargetNames.Except(targets.Select(method => method.Name)))
            log.LogWarning($"{nameof(CameraInputPatch)} could not find MoveCamera.{name}");
    }

    private static void Prefix()
    {
        var director = CameraDirector.Instance;
        director?.RemoveShake();
        director?.YieldMotion();
    }
}
