using AiGodBridge.Core;
using AiGodBridge.Core.Equipment;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Equipment;

public sealed class MaterialArgTests
{
    [Fact]
    public void AnOmittedMaterialPasses()
    {
        MaterialArg.RejectIfGiven(null);
    }

    [Fact]
    public void AnyMaterialIsAnArgError()
    {
        var error = FluentActions.Invoking(() => MaterialArg.RejectIfGiven("iron"))
            .Should().Throw<ArgError>().Which;

        error.Field.Should().Be("material");
        error.Message.Should().Be("material: material not supported");
    }

    [Fact]
    public void AnEmptyMaterialIsRejectedToo()
    {
        FluentActions.Invoking(() => MaterialArg.RejectIfGiven(""))
            .Should().Throw<ArgError>();
    }
}
