using AiGodBridge.Core.Ui;
using Xunit;

namespace AiGodBridge.Tests.Ui;

public class CleanPlatePolicyTests
{
    [Theory]
    [InlineData(true, true, true)]
    [InlineData(true, false, false)]
    [InlineData(false, true, false)]
    [InlineData(false, false, false)]
    public void HidesUnhideButtonOnlyWhenBothFlagsAreSet(bool game, bool plate, bool expected)
    {
        Assert.Equal(expected, CleanPlatePolicy.HideUnhideButton(game, plate));
        Assert.Equal(expected, CleanPlatePolicy.Reconcile(game, plate));
    }

    [Fact]
    public void GameClearingItsFlagEndsThePlate()
    {
        var plate = CleanPlatePolicy.Reconcile(false, true);
        Assert.False(plate);
        // A later hide by the player (H key) must not inherit the stale plate flag.
        Assert.False(CleanPlatePolicy.HideUnhideButton(true, plate));
    }

    [Theory]
    [InlineData(true, true, true, true)]
    [InlineData(true, true, false, false)]
    [InlineData(true, false, true, false)]
    [InlineData(false, true, true, false)]
    [InlineData(false, false, true, false)]
    public void HidesToastOnlyForLayerChangeOnTheCleanPlate(bool game, bool plate, bool changed, bool expected) =>
        Assert.Equal(expected, CleanPlatePolicy.HideLayerToast(game, plate, changed));
}
