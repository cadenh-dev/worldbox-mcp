using AiGodBridge.Core;
using AiGodBridge.Core.Ui;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Ui;

public class UiRequestTests
{
    [Theory]
    [InlineData("{layers:{cities:true,armies:true}}")]
    [InlineData("{main_hidden:0}")]
    [InlineData("{layers:{cities:null}}")]
    [InlineData("{layers:[]}")]
    [InlineData("{other:false}")]
    public void RejectsInvalidPatch(string json) =>
        Assert.Throws<ArgError>(() => new UiRequest(JObject.Parse(json)));

    [Fact]
    public void AcceptsFalseValuesAlongsideOneTrue()
    {
        var request = new UiRequest(JObject.Parse("{layers:{armies:false,cities:true,clans:false}}"));
        Assert.Null(request.MainHidden);
        Assert.True(request.Layers["cities"]);
        Assert.Equal(3, request.Layers.Count);
    }

    [Fact]
    public void IdentifiesUnknownLayer() =>
        Assert.Equal("city", Assert.Throws<UnknownLayer>(
            () => new UiRequest(JObject.Parse("{layers:{city:false}}"))).Id);

    [Fact]
    public void LayerTableMatchesTheContract()
    {
        var ids = new[]
        {
            "kingdoms", "cities", "clans", "religions", "cultures",
            "subspecies", "families", "languages", "alliances", "armies",
        };
        Assert.Equal(ids, LayerTable.ById.Keys);
        foreach (var layer in LayerTable.ById.Values)
        {
            Assert.Equal(layer.Id is not ("alliances" or "armies"), layer.HasDisplayMode);
            Assert.Equal("map_" + layer.Power, layer.Setting);
        }
    }
}
