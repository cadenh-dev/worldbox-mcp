using System.Collections.Generic;
using AiGodBridge.Core.Diplomacy;
using Xunit;

namespace AiGodBridge.Tests.Diplomacy
{
    public sealed class DiplomacyRulesTests
    {
        private static KingdomCheck Kingdom(long id, bool wild = false, bool alive = true, bool inAlliance = false) =>
            new(id, wild, alive, inAlliance);

        [Fact]
        public void WarStartAcceptsTwoDistinctCivilizedKingdoms()
        {
            Assert.Null(DiplomacyRules.WarStart(Kingdom(1), Kingdom(2), alreadyAtWar: false));
        }

        [Fact]
        public void WarStartRejectsTheSameKingdom()
        {
            Assert.Equal("kingdoms must be different",
                DiplomacyRules.WarStart(Kingdom(4), Kingdom(4), alreadyAtWar: false));
        }

        [Theory]
        [InlineData(true, false, "kingdom 1 is not civilized")]
        [InlineData(false, true, "kingdom 2 is not civilized")]
        public void WarStartRejectsAWildKingdom(bool attackerWild, bool defenderWild, string message)
        {
            Assert.Equal(message, DiplomacyRules.WarStart(
                Kingdom(1, wild: attackerWild), Kingdom(2, wild: defenderWild), alreadyAtWar: false));
        }

        [Theory]
        [InlineData(false, true, "kingdom 1 is not alive")]
        [InlineData(true, false, "kingdom 2 is not alive")]
        public void WarStartRejectsADeadKingdom(bool attackerAlive, bool defenderAlive, string message)
        {
            Assert.Equal(message, DiplomacyRules.WarStart(
                Kingdom(1, alive: attackerAlive), Kingdom(2, alive: defenderAlive), alreadyAtWar: false));
        }

        [Fact]
        public void WarStartRejectsKingdomsAlreadyAtWar()
        {
            Assert.Equal("kingdoms 1 and 2 are already at war",
                DiplomacyRules.WarStart(Kingdom(1), Kingdom(2), alreadyAtWar: true));
        }

        [Fact]
        public void AlreadyAtWarMatchesOppositeSidesInEitherDirection()
        {
            var wars = new[]
            {
                new WarSides(new long[] { 1, 3 }, new long[] { 2 }, active: false),
                new WarSides(new long[] { 8 }, new long[] { 9 }),
                new WarSides(new long[] { 2, 4 }, new long[] { 1, 5 }),
            };

            Assert.True(DiplomacyRules.AlreadyAtWar(1, 2, wars));
            Assert.True(DiplomacyRules.AlreadyAtWar(1, 4, wars));
            Assert.True(DiplomacyRules.AlreadyAtWar(2, 5, wars));
            Assert.False(DiplomacyRules.AlreadyAtWar(2, 4, wars));
            Assert.False(DiplomacyRules.AlreadyAtWar(1, 5, wars));
            Assert.False(DiplomacyRules.AlreadyAtWar(1, 3, wars));
            Assert.False(DiplomacyRules.AlreadyAtWar(1, 1, wars));
        }

        [Fact]
        public void AllianceCreateAcceptsTwoFreeKingdoms()
        {
            Assert.Null(DiplomacyRules.AllianceCreate(Kingdom(1), Kingdom(2)));
        }

        [Fact]
        public void AllianceCreateRejectsTheSameKingdomAndMembers()
        {
            Assert.Equal("kingdoms must be different",
                DiplomacyRules.AllianceCreate(Kingdom(3), Kingdom(3)));
            Assert.Equal("kingdom 3 is already in an alliance",
                DiplomacyRules.AllianceCreate(Kingdom(3, inAlliance: true), Kingdom(4)));
            Assert.Equal("kingdom 4 is already in an alliance",
                DiplomacyRules.AllianceCreate(Kingdom(3), Kingdom(4, inAlliance: true)));
        }

        [Fact]
        public void AllianceCreateRejectsAWildOrDeadKingdom()
        {
            Assert.Equal("kingdom 7 is not civilized",
                DiplomacyRules.AllianceCreate(Kingdom(7, wild: true), Kingdom(8)));
            Assert.Equal("kingdom 8 is not alive",
                DiplomacyRules.AllianceCreate(Kingdom(7), Kingdom(8, alive: false)));
        }

        [Fact]
        public void AllianceJoinRejectsMembersAndOtherAlliances()
        {
            Assert.Null(DiplomacyRules.AllianceJoin(Kingdom(5), 10, alreadyMember: false));
            Assert.Equal("kingdom 5 is already in alliance 10",
                DiplomacyRules.AllianceJoin(Kingdom(5, inAlliance: true), 10, alreadyMember: true));
            Assert.Equal("kingdom 5 is already in an alliance",
                DiplomacyRules.AllianceJoin(Kingdom(5, inAlliance: true), 10, alreadyMember: false));
        }

        [Fact]
        public void CityRebelRequiresALivingLeaderAndACivilizedKingdom()
        {
            Assert.Null(DiplomacyRules.CityRebel(3, true, true, Kingdom(1), false, false, false, false,
                    true, true, true, true, true, true));
            Assert.Equal("city 3 is not alive",
                DiplomacyRules.CityRebel(3, false, true, Kingdom(1), false, false, false, false,
                    true, true, true, true, true, true));
            Assert.Equal("city 3 has no leader",
                DiplomacyRules.CityRebel(3, true, false, Kingdom(1), false, false, false, false,
                    true, true, true, true, true, true));
            Assert.Equal("city 3 has no kingdom",
                DiplomacyRules.CityRebel(3, true, true, null, false, false, false, false,
                    true, true, true, true, true, true));
            Assert.Equal("kingdom 9 is not civilized",
                DiplomacyRules.CityRebel(3, true, true, Kingdom(9, wild: true), false, false, false, false,
                    true, true, true, true, true, true));
        }

        [Theory]
        [InlineData(true, true, true, true, false, false, false, false, false, false, "city 3's leader is the king")]
        [InlineData(false, true, true, true, false, false, false, false, false, false, "kingdom 1 has only one city")]
        [InlineData(false, false, true, true, false, false, false, false, false, false, "city 3 is the capital")]
        [InlineData(false, false, false, true, false, false, false, false, false, false, "city 3's leader already has a plot")]
        [InlineData(false, false, false, false, false, false, false, false, false, false, "rebellion plot type is unavailable")]
        [InlineData(false, false, false, false, true, false, false, false, false, false, "rebellions are switched off by a world law")]
        [InlineData(false, false, false, false, true, true, false, false, false, false, "city 3's leader has no clan")]
        [InlineData(false, false, false, false, true, true, true, false, false, false, "city 3's leader is not a unit of its civilized kingdom")]
        [InlineData(false, false, false, false, true, true, true, true, false, false, "city 3's leader is not assigned to the city")]
        [InlineData(false, false, false, false, true, true, true, true, true, false, "city 3's rebellion plot cannot be forced")]
        [InlineData(false, false, false, false, true, true, true, true, true, true, null)]
        public void CityRebelReturnsFirstRejection(
            bool leaderIsKing, bool oneCity, bool capital, bool leaderHasPlot, bool plotAvailable,
            bool worldLawsAllow, bool hasClan, bool civilizedUnit, bool assignedToCity, bool canBeForced,
            string? message)
        {
            Assert.Equal(message, DiplomacyRules.CityRebel(
                3, true, true, Kingdom(1), leaderIsKing, capital, oneCity, leaderHasPlot,
                plotAvailable, worldLawsAllow, hasClan, civilizedUnit, assignedToCity, canBeForced));
        }

        [Fact]
        public void NewKingdomIdIsSetOnlyWhenTheCityOrLeaderChangedKingdom()
        {
            Assert.Null(DiplomacyRules.NewKingdomId(1, 1, 1));
            Assert.Equal(40, DiplomacyRules.NewKingdomId(1, 40, 40));
            Assert.Equal(40, DiplomacyRules.NewKingdomId(1, 1, 40));
            Assert.Equal(7, DiplomacyRules.NewKingdomId(null, 7, null));
            Assert.Null(DiplomacyRules.NewKingdomId(1, null, null));
        }

        [Fact]
        public void UnknownWarTypeSuggestsTheClosestIds()
        {
            IReadOnlyList<string> known = new[] { "normal", "spite", "inspire", "rebellion", "whisper_of_war" };
            Assert.Equal("unknown war type 'norml'", DiplomacyRules.UnknownMessage("war type", "norml"));
            var suggestions = DiplomacyRules.Suggestions("norml", known);
            Assert.Equal("normal", suggestions[0]);
            Assert.InRange(suggestions.Count, 1, 5);
        }
    }
}
