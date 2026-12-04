using AiGodBridge.Core.Ui;
using Newtonsoft.Json.Linq;

namespace AiGodBridge.Game.Ui;

internal static class UiState
{
    public static JObject Snapshot()
    {
        var layers = new JObject();
        foreach (var layer in LayerTable.ById.Values)
            layers[layer.Id] = global::PlayerConfig.optionBoolEnabled(layer.Setting);
        return new JObject { ["main_hidden"] = global::Config.ui_main_hidden, ["layers"] = layers };
    }

    public static bool SetLayer(Layer layer, bool enabled)
    {
        if (global::PlayerConfig.optionBoolEnabled(layer.Setting) == enabled)
            return false;
        var power = global::AssetManager.powers.get(layer.Power);
        if (enabled || !layer.HasDisplayMode)
        {
            power.toggle_action(power.id);
            return true;
        }

        // The forward button action switches off after the final display mode.
        var preference = global::PlayerConfig.getOptionInt(layer.Setting);
        try
        {
            var option = global::AssetManager.options_library.get(layer.Setting);
            global::PlayerConfig.setOptionInt(layer.Setting, option.max_value);
            // The forward handler directly, so the mouse button state cannot reverse the cycle.
            global::AssetManager.meta_type_library.getFromPower(power).toggleOptionZone(power);
        }
        finally
        {
            global::PlayerConfig.setOptionInt(layer.Setting, preference);
            global::PlayerConfig.saveData();
        }
        return true;
    }

    public static void SetMainHidden(bool hidden)
    {
        global::Config.ui_main_hidden = hidden;
        CleanPlate.Active = hidden;
    }

    /// <summary>Refresh the toggle icons once, as the game's buttons and hotkeys do, and drop the toast.</summary>
    public static void FinishLayerChange()
    {
        global::PowerButtonSelector.instance?.checkToggleIcons();
        if (CleanPlatePolicy.HideLayerToast(global::Config.ui_main_hidden, CleanPlate.Active, true))
            global::WorldTip.hideNow();
    }
}
