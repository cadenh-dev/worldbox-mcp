namespace AiGodBridge.Core.Ui;

/// <summary>
/// Decides when the bridge keeps the game's own hide-UI chrome out of the picture.
/// The plate flag is ours: it is set by aigod_ui_set main_hidden = true and is only
/// honoured while the game's own Config.ui_main_hidden is still set, so Esc, the
/// unhide button and camera follow (which clear the game flag) end the clean plate.
/// </summary>
public static class CleanPlatePolicy
{
    /// <summary>The plate flag after reconciling it with the game's hide flag.</summary>
    public static bool Reconcile(bool gameHidden, bool plateSet) => gameHidden && plateSet;

    /// <summary>True when the game's unhide button must stay hidden (its update is skipped) this frame.</summary>
    public static bool HideUnhideButton(bool gameHidden, bool plateSet) => Reconcile(gameHidden, plateSet);

    /// <summary>True when a layer toggle's toast must be hidden straight away.</summary>
    public static bool HideLayerToast(bool gameHidden, bool plateSet, bool layerChanged) =>
        layerChanged && Reconcile(gameHidden, plateSet);
}
