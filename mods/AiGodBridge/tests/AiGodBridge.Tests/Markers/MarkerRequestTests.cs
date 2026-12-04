using System;
using System.Linq;
using AiGodBridge.Core;
using AiGodBridge.Core.Markers;
using Newtonsoft.Json.Linq;
using Xunit;

namespace AiGodBridge.Tests.Markers;

public sealed class MarkerRequestTests
{
    private static MarkerRequest Parse(string json) => MarkerRequest.Parse(JObject.Parse(json));

    private static string Message(string json) =>
        Assert.Throws<ArgError>(() => Parse(json)).Message;

    [Fact]
    public void ParsesASigilAtATile()
    {
        var request = Parse(@"{""kind"":""sigil"",""x"":10,""y"":20.0,""color_hex"":""#FF8800""}");
        Assert.Equal(MarkerKind.Sigil, request.Kind);
        Assert.Equal(10, request.X);
        Assert.Equal(20, request.Y);
        Assert.Null(request.ActorId);
        Assert.Null(request.Text);
        Assert.Equal(0xFF8800, request.Rgb);
        Assert.Equal(4f, request.DurationSeconds);
        Assert.Null(request.GodId);
    }

    [Fact]
    public void ParsesABubbleOnAnActor()
    {
        var request = Parse(@"{""kind"":""bubble"",""actor_id"":123456789012,""text"":""  Hello,\n  world  "",
            ""color_hex"":""#00ff00"",""duration_s"":7.5,""god_id"":""ignis""}");
        Assert.Equal(MarkerKind.Bubble, request.Kind);
        Assert.Equal(123456789012L, request.ActorId);
        Assert.Null(request.X);
        Assert.Equal("Hello, world", request.Text);
        Assert.Equal(7.5f, request.DurationSeconds);
        Assert.Equal("ignis", request.GodId);
    }

    [Fact]
    public void NullOptionalArgumentsCountAsMissing()
    {
        var request = Parse(@"{""kind"":""sigil"",""x"":1,""y"":1,""actor_id"":null,""text"":null,
            ""color_hex"":""#000000"",""duration_s"":null,""god_id"":null}");
        Assert.Null(request.ActorId);
        Assert.Equal(4f, request.DurationSeconds);
    }

    [Fact]
    public void SigilIgnoresText()
    {
        var request = Parse(@"{""kind"":""sigil"",""x"":1,""y"":1,""text"":""ignored"",""color_hex"":""#000000""}");
        Assert.Null(request.Text);
    }

    [Theory]
    [InlineData(@"{""kind"":""label"",""x"":1,""y"":1,""color_hex"":""#000000""}")]
    [InlineData(@"{""kind"":""bubble"",""x"":1,""y"":1,""text"":"""",""color_hex"":""#000000""}")]
    [InlineData(@"{""kind"":""bubble"",""x"":1,""y"":1,""text"":""   \n "",""color_hex"":""#000000""}")]
    public void LabelsAndBubblesNeedText(string json)
    {
        Assert.Equal("text: is required for labels and bubbles", Message(json));
    }

    [Theory]
    [InlineData(@"{""kind"":""sigil"",""color_hex"":""#000000""}")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""color_hex"":""#000000""}")]
    [InlineData(@"{""kind"":""sigil"",""y"":1,""color_hex"":""#000000""}")]
    [InlineData(@"{""kind"":""sigil"",""actor_id"":5,""x"":1,""y"":1,""color_hex"":""#000000""}")]
    [InlineData(@"{""kind"":""sigil"",""actor_id"":5,""x"":1,""color_hex"":""#000000""}")]
    public void NeedsAnActorOrBothCoordinates(string json)
    {
        Assert.Equal("anchor: provide either actor_id or both x and y", Message(json));
    }

    [Theory]
    [InlineData(@"{""kind"":""ring"",""x"":1,""y"":1,""color_hex"":""#000000""}", "kind:")]
    [InlineData(@"{""x"":1,""y"":1,""color_hex"":""#000000""}", "kind: is required")]
    [InlineData(@"{""kind"":""sigil"",""x"":1.5,""y"":1,""color_hex"":""#000000""}", "x: must be an integer")]
    [InlineData(@"{""kind"":""sigil"",""x"":""1"",""y"":1,""color_hex"":""#000000""}", "x: must be an integer")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1}", "color_hex: is required")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""red""}", "color_hex:")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#12345""}", "color_hex: must look like #RRGGBB")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#GG0000""}", "color_hex: must look like #RRGGBB")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""FF0000""}", "color_hex:")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#000000"",""duration_s"":0.4}", "duration_s: must be between")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#000000"",""duration_s"":60.5}", "duration_s: must be between")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#000000"",""duration_s"":""4""}", "duration_s: must be a number")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#000000"",""bogus"":1}", "bogus: unknown argument")]
    [InlineData(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#000000"",""god_id"":5}", "god_id: must be a string")]
    public void RejectsBadArguments(string json, string messageStart)
    {
        Assert.StartsWith(messageStart, Message(json));
    }

    [Fact]
    public void TextLimitIsOneTwentyCodePoints()
    {
        var ok = new string('a', 120);
        Assert.Equal(120, Parse($@"{{""kind"":""label"",""x"":1,""y"":1,""text"":""{ok}"",""color_hex"":""#000000""}}").Text!.Length);
        Assert.Equal("text: must have at most 120 characters",
            Message($@"{{""kind"":""label"",""x"":1,""y"":1,""text"":""{ok}a"",""color_hex"":""#000000""}}"));
    }

    [Fact]
    public void DurationBoundsAreInclusive()
    {
        Assert.Equal(0.5f, Parse(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#000000"",""duration_s"":0.5}").DurationSeconds);
        Assert.Equal(60f, Parse(@"{""kind"":""sigil"",""x"":1,""y"":1,""color_hex"":""#000000"",""duration_s"":60}").DurationSeconds);
    }

    [Fact]
    public void ClearTakesAnOptionalId()
    {
        Assert.Null(MarkerRequest.ParseClear(new JObject()));
        Assert.Null(MarkerRequest.ParseClear(JObject.Parse(@"{""marker_id"":null}")));
        Assert.Equal(7, MarkerRequest.ParseClear(JObject.Parse(@"{""marker_id"":7.0}")));
        Assert.Equal("marker_id: must be an integer",
            Assert.Throws<ArgError>(() => MarkerRequest.ParseClear(JObject.Parse(@"{""marker_id"":""7""}"))).Message);
        Assert.Equal("extra: unknown argument",
            Assert.Throws<ArgError>(() => MarkerRequest.ParseClear(JObject.Parse(@"{""extra"":1}"))).Message);
    }

    [Fact]
    public void SchemasListEveryContractArgument()
    {
        var show = MarkerRequest.ShowSchema;
        var properties = (JObject)show["properties"]!;
        Assert.Equal(
            new[] { "actor_id", "color_hex", "duration_s", "god_id", "kind", "text", "x", "y" },
            properties.Properties().Select(p => p.Name).OrderBy(n => n, StringComparer.Ordinal).ToArray());
        Assert.Equal(new[] { "kind", "color_hex" }, show["required"]!.Select(t => (string)t!).ToArray());
        Assert.Equal(120, (int)properties["text"]!["maxLength"]!);
        Assert.Equal(0.5, (double)properties["duration_s"]!["minimum"]!);
        Assert.Equal(60, (double)properties["duration_s"]!["maximum"]!);
        Assert.Equal(4, (double)properties["duration_s"]!["default"]!);
        Assert.Equal(new[] { "sigil", "label", "bubble" }, properties["kind"]!["enum"]!.Select(t => (string)t!).ToArray());

        var clear = MarkerRequest.ClearSchema;
        Assert.Equal(new[] { "marker_id" }, ((JObject)clear["properties"]!).Properties().Select(p => p.Name).ToArray());
        Assert.Null(clear["required"]);
    }
}
