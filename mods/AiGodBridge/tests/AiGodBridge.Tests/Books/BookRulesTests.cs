using AiGodBridge.Core.Books;
using Xunit;

namespace AiGodBridge.Tests.Books;

public sealed class BookCreateRulesTests
{
    [Fact]
    public void AcceptsACivilizedAuthorWithEveryPrerequisite()
    {
        Assert.Null(BookCreateRules.AuthorProblem(5, 2, true, true, true));
    }

    [Fact]
    public void RefusesAnAuthorWithoutACity()
    {
        Assert.Equal("actor 5 is not civilized", BookCreateRules.AuthorProblem(5, null, true, true, true));
    }

    [Fact]
    public void RefusesAnAuthorWithoutALanguage()
    {
        Assert.Equal("actor 5 has no language", BookCreateRules.AuthorProblem(5, 2, false, true, true));
    }

    [Fact]
    public void RefusesAnAuthorWithoutACulture()
    {
        Assert.Equal("actor 5 has no culture", BookCreateRules.AuthorProblem(5, 2, true, false, true));
    }

    [Fact]
    public void RefusesACityWithoutAFreeBookSlot()
    {
        Assert.Equal("city 2 has no free book slot", BookCreateRules.AuthorProblem(5, 2, true, true, false));
    }

    [Fact]
    public void ReportsTheCityBeforeItsLanguage()
    {
        // An author with no city is refused for that reason first, whatever else is missing.
        Assert.Equal("actor 9 is not civilized", BookCreateRules.AuthorProblem(9, null, false, false, false));
    }

    [Fact]
    public void NamesTheAuthorWhenNoBookTypeFits()
    {
        Assert.Equal("no book type is available for actor 7", BookCreateRules.NoBookType(7));
    }
}
