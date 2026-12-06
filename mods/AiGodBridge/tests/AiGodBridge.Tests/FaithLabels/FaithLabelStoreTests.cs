using System.Linq;
using AiGodBridge.Core;
using AiGodBridge.Core.FaithLabels;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.FaithLabels;

public sealed class FaithLabelStoreTests
{
    [Theory]
    [InlineData("0")]
    [InlineData("-1")]
    [InlineData("abc")]
    [InlineData("9223372036854775808")]
    [InlineData("+1")]
    [InlineData("١")]
    [InlineData("1\0")]
    public void RejectsInvalidIds(string id) =>
        Assert.Throws<ArgError>(() => FaithLabelStore.Validate(Kingdom(id, "Ignis")));

    [Fact]
    public void DecimalKeyFormsShareOneId()
    {
        var labels = new JObject { ["7"] = "Ignis", ["007"] = "Mira", ["07"] = "Last" };
        var snapshot = new JObject { ["kingdoms"] = labels, ["religions"] = labels.DeepClone() };
        var store = new FaithLabelStore();

        Assert.Equal((1, 1), store.Replace(snapshot));
        Assert.True(store.TryGetKingdom(7, out var kingdom));
        Assert.True(store.TryGetReligion(7, out var religion));
        Assert.Equal("Last", kingdom);
        Assert.Equal("Last", religion);
    }

    [Theory]
    [InlineData("")]
    [InlineData(" \u2000 ")]
    [InlineData("a\nb")]
    [InlineData("a\u0085b")]
    [InlineData("a<b")]
    [InlineData("a>b")]
    public void RejectsInvalidLabels(string label) =>
        Assert.Throws<ArgError>(() => FaithLabelStore.Validate(Kingdom("1", label)));

    [Theory]
    [InlineData(96, "")]
    [InlineData(94, "🔥")]
    public void Accepts96Utf16UnitsAfterTrimming(int letters, string suffix)
    {
        var label = new string('x', letters) + suffix;
        var store = new FaithLabelStore();
        var counts = store.Replace(Kingdom("9223372036854775807", "  " + label + "  "));

        Assert.Equal((1, 0), counts);
        Assert.True(store.TryGetKingdom(long.MaxValue, out var stored));
        Assert.Equal(label, stored);
    }

    [Theory]
    [InlineData(97, "")]
    [InlineData(95, "🔥")]
    public void Rejects97Utf16Units(int letters, string suffix) =>
        Assert.Throws<ArgError>(() =>
            FaithLabelStore.Validate(Kingdom("1", new string('x', letters) + suffix)));

    [Theory]
    [InlineData("kingdoms")]
    [InlineData("religions")]
    public void CapsEachMapAt256Entries(string map)
    {
        var labels = new JObject(Enumerable.Range(1, 256).Select(i => new JProperty(i.ToString(), "Mira")));
        var args = new JObject { [map] = labels };
        FaithLabelStore.Validate(args);

        labels["257"] = "Ignis";
        Assert.Throws<ArgError>(() => FaithLabelStore.Validate(args));
    }

    [Theory]
    [InlineData("{\"kingdoms\":null}")]
    [InlineData("{\"kingdoms\":[]}")]
    [InlineData("{\"religions\":{\"1\":3}}")]
    [InlineData("{\"extra\":{}}")]
    public void RejectsInvalidShapes(string args) =>
        Assert.Throws<ArgError>(() => FaithLabelStore.Validate(JObject.Parse(args)));

    [Fact]
    public void ReplacesAtomicallyAndTracksChanges()
    {
        var store = new FaithLabelStore();
        Assert.Equal(0L, store.ChangeCount);

        var snapshot = Kingdom("2", "Ignis");
        snapshot["religions"] = new JObject { ["3"] = "Mira" };
        Assert.Equal((1, 1), store.Replace(snapshot));
        Assert.Equal(1L, store.ChangeCount);
        Assert.True(store.TryGetReligion(3, out var faith));
        Assert.Equal("Mira", faith);

        var bad = Kingdom("4", "Mira");
        bad["religions"] = new JObject { ["4"] = "<bad>" };
        Assert.Throws<ArgError>(() => store.Replace(bad));
        Assert.True(store.TryGetKingdom(2, out _));
        Assert.True(store.TryGetReligion(3, out _));
        Assert.False(store.TryGetKingdom(4, out _));
        Assert.Equal(1L, store.ChangeCount);

        store.Replace(snapshot);
        Assert.Equal(1L, store.ChangeCount);
        Assert.Equal((1, 0), store.Replace(Kingdom("4", "Mira")));
        Assert.False(store.TryGetKingdom(2, out _));
        Assert.False(store.TryGetReligion(3, out _));
        Assert.Equal(2L, store.ChangeCount);

        store.Clear();
        Assert.False(store.TryGetKingdom(4, out _));
        Assert.Equal(3L, store.ChangeCount);
        Assert.Equal((0, 0), store.Replace(new JObject()));
        store.Clear();
        Assert.Equal(3L, store.ChangeCount);
    }

    private static JObject Kingdom(string id, string label) =>
        new() { ["kingdoms"] = new JObject { [id] = label } };
}
