using AiGodBridge.Core;
using AiGodBridge.Core.Ui;
using AiGodBridge.Game;
using AiGodBridge.Game.Ui;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;
using WorldBoxBridge.Commands.Action;

namespace AiGodBridge.Commands.Ui;

[AiGodCommand]
internal sealed class UiSetCommand : AiGodCommandBase
{
    public override string Name => "aigod_ui_set";
    public override string Description => "Change main UI visibility and map layers. Enable at most one layer.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema
    {
        get
        {
            var layers = new SchemaBuilder();
            foreach (var id in LayerTable.ById.Keys)
                layers.Bool(id, required: false);
            return new SchemaBuilder().Bool("main_hidden", required: false)
                .Property("layers", layers.Build(), required: false).Build();
        }
    }

    public override object Execute(JObject args)
    {
        WorldGuard.RequireWorld();
        UiRequest patch;
        try
        {
            patch = new UiRequest(args);
        }
        catch (UnknownLayer error)
        {
            throw new BridgeRejectionException("UNKNOWN_ASSET", error.Message,
                Suggest.Top(error.Id, LayerTable.ById.Keys));
        }

        var changed = false;
        try
        {
            foreach (var change in patch.Layers)
                changed |= UiState.SetLayer(LayerTable.ById[change.Key], change.Value);
            if (patch.MainHidden.HasValue)
                UiState.SetMainHidden(patch.MainHidden.Value);
        }
        finally
        {
            if (changed)
                UiState.FinishLayerChange();
        }
        return UiState.Snapshot();
    }
}
