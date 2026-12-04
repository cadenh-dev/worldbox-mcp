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

    public static void SetLayer(Layer layer, bool enabled)
    {
        if (global::PlayerConfig.optionBoolEnabled(layer.Setting) == enabled)
            return;
        var power = global::AssetManager.powers.get(layer.Power);
        if (enabled || !layer.HasDisplayMode)
        {
            power.toggle_action(power.id);
            return;
        }

        // The forward button action switches off after the final display mode.
        var preference = global::PlayerConfig.getOptionInt(layer.Setting);
        try
        {
            var option = global::AssetManager.options_library.get(layer.Setting);
            global::PlayerConfig.setOptionInt(layer.Setting, option.max_value);
            if (global::InputHelpers.GetMouseButtonUp(1))
            {
                // A concurrent right-click makes the button cycle backwards. Use its forward handler.
                global::AssetManager.meta_type_library.getFromPower(power).toggleOptionZone(power);
            }
            else
                power.toggle_action(power.id);
        }
        finally
        {
            global::PlayerConfig.setOptionInt(layer.Setting, preference);
            global::PlayerConfig.saveData();
        }
    }
}
