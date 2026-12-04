using System.Collections.Generic;
using AiGodBridge.Core.Actors;
using FluentAssertions;
using Xunit;

namespace AiGodBridge.Tests.Actors;

public sealed class TraitPlanTests
{
    [Fact]
    public void AddAndRemoveProduceOperationsRemovalsFirst()
    {
        var plan = TraitPlan.Build(
            new[] { "strong", "quick" },
            add: new[] { "wise" },
            remove: new[] { "quick" });

        plan.Operations.Should().Equal(
            new PlanOperation(TraitPlan.RemoveOperation, "quick"),
            new PlanOperation(TraitPlan.AddOperation, "wise"));
        plan.Remove.Should().Equal("quick");
        plan.Add.Should().Equal("wise");
        plan.Traits.Should().Equal("strong", "wise");
        plan.Added.Should().Equal("wise");
        plan.Removed.Should().Equal("quick");
        plan.RefusedAdds.Should().BeEmpty();
    }

    [Fact]
    public void RemovingATraitTheActorDoesNotHaveProducesNoOperation()
    {
        var plan = TraitPlan.Build(
            new[] { "strong" },
            remove: new[] { "quick" });

        plan.Operations.Should().BeEmpty();
        plan.Traits.Should().Equal("strong");
    }

    [Fact]
    public void AddingATraitTheActorAlreadyHasIsARequestTheGameRefuses()
    {
        var plan = TraitPlan.Build(
            new[] { "strong" },
            add: new[] { "strong" });

        plan.RefusedAdds.Should().Equal("strong");
        plan.Operations.Should().BeEmpty();
        plan.Added.Should().BeEmpty();
        plan.Traits.Should().Equal("strong");
    }

    [Fact]
    public void ATraitBothRemovedAndAddedEndsUpPresent()
    {
        var plan = TraitPlan.Build(
            new[] { "strong" },
            add: new[] { "strong" },
            remove: new[] { "strong" });

        plan.Operations.Should().Equal(
            new PlanOperation(TraitPlan.RemoveOperation, "strong"),
            new PlanOperation(TraitPlan.AddOperation, "strong"));
        plan.Traits.Should().Equal("strong");
        plan.Added.Should().BeEmpty();
        plan.Removed.Should().BeEmpty();
    }

    [Fact]
    public void DuplicateIdsInOneListApplyOnceInRequestOrder()
    {
        var plan = TraitPlan.Build(
            new[] { "strong", "quick" },
            add: new[] { "wise", "wise", "smart" },
            remove: new[] { "quick", "quick" });

        plan.Remove.Should().Equal("quick");
        plan.Add.Should().Equal("wise", "smart");
        plan.Operations.Should().HaveCount(3);
    }

    [Fact]
    public void AnAddStripsItsOppositesAndItsRemovalsPredictably()
    {
        var rules = new Dictionary<string, TraitRules>
        {
            ["brave"] = new TraitRules(opposites: new[] { "coward" }, removes: new[] { "anxious" }),
        };

        var plan = TraitPlan.Build(
            new[] { "coward", "anxious", "strong" },
            add: new[] { "brave" },
            remove: null,
            lookup: id => rules.TryGetValue(id, out var value) ? value : null,
            hasStrongMind: false);

        plan.Traits.Should().Equal("brave", "strong");
        plan.Added.Should().Equal("brave");
        plan.Removed.Should().Equal("anxious", "coward");
    }

    [Fact]
    public void AMindAffectingTraitIsRefusedForAStrongMindedActor()
    {
        var rules = new Dictionary<string, TraitRules>
        {
            ["madness"] = new TraitRules(opposites: new string[0], removes: new string[0], affectsMind: true),
        };

        TraitPlan Build(bool hasStrongMind) => TraitPlan.Build(
            new[] { "strong" },
            add: new[] { "madness" },
            remove: null,
            lookup: id => rules.TryGetValue(id, out var value) ? value : null,
            hasStrongMind: hasStrongMind);

        var guarded = Build(hasStrongMind: true);
        guarded.RefusedAdds.Should().Equal("madness");
        guarded.Operations.Should().BeEmpty();
        guarded.Traits.Should().Equal("strong");

        var open = Build(hasStrongMind: false);
        open.RefusedAdds.Should().BeEmpty();
        open.Traits.Should().Equal("madness", "strong");
    }

    [Fact]
    public void NullListsAreEmptyAndTheCurrentSetIsNotMutated()
    {
        var current = new List<string> { "strong" };
        var plan = TraitPlan.Build(current);

        plan.Operations.Should().BeEmpty();
        plan.Traits.Should().Equal("strong");
        current.Should().Equal("strong");
    }
}
