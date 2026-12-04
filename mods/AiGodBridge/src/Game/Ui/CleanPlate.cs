using System;
using System.Reflection;
using AiGodBridge.Core.Ui;
using HarmonyLib;

namespace AiGodBridge.Game.Ui;

/// <summary>Clean-plate flag. Static, read and written on the main thread only.</summary>
internal static class CleanPlate
{
    internal static bool Active;
}

internal sealed class UiStartup : IAiGodStartup
{
    public void Install(AiGodStartupContext ctx)
    {
        try
        {
            ctx.Harmony.PatchAll(typeof(UnhideButtonPatch));
        }
        catch (Exception error)
        {
            ctx.Log.LogError($"Could not install {nameof(UnhideButtonPatch)}: {error}");
        }
    }
}

// While the clean plate is set, the game's per-frame updateHideUiButton (whose only job is to slide the
// unhide button in for ui_main_hidden) is skipped, and the button is slid out if it is already showing.
[HarmonyPatch(typeof(global::PowerButtonSelector), "updateHideUiButton")]
internal static class UnhideButtonPatch
{
    // UiMover.setVisible takes a DOTween callback the mod does not reference, so it is called by reflection.
    private static readonly MethodInfo? SetVisible = typeof(global::UiMover).GetMethod("setVisible");

    private static bool Prefix(global::PowerButtonSelector __instance)
    {
        try
        {
            CleanPlate.Active = CleanPlatePolicy.Reconcile(global::Config.ui_main_hidden, CleanPlate.Active);
            if (!CleanPlatePolicy.HideUnhideButton(global::Config.ui_main_hidden, CleanPlate.Active))
                return true;
            var mover = __instance.unhideButtonMover;
            if (mover != null && (mover.visible || mover.onVisible))
                SetVisible?.Invoke(mover, new object?[] { false, false, null });
            return false;
        }
        catch
        {
            // A cosmetic patch must never break the game's UI update.
            return true;
        }
    }
}
