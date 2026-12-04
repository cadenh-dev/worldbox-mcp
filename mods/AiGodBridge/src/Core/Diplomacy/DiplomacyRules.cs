using System;
using System.Collections.Generic;

namespace AiGodBridge.Core.Diplomacy
{
    public static class DiplomacyRules
    {
        public static string? WarStart(KingdomCheck attacker, KingdomCheck defender, bool alreadyAtWar)
        {
            if (attacker.Id == defender.Id)
                return "kingdoms must be different";

            var problem = KingdomReady(attacker) ?? KingdomReady(defender);
            if (problem != null)
                return problem;
            if (alreadyAtWar)
                return FormattableString.Invariant(
                    $"kingdoms {attacker.Id} and {defender.Id} are already at war");
            return null;
        }

        public static string? AllianceCreate(KingdomCheck left, KingdomCheck right)
        {
            if (left.Id == right.Id)
                return "kingdoms must be different";

            var problem = KingdomReady(left) ?? KingdomReady(right);
            if (problem != null)
                return problem;
            if (left.InAlliance)
                return FormattableString.Invariant($"kingdom {left.Id} is already in an alliance");
            if (right.InAlliance)
                return FormattableString.Invariant($"kingdom {right.Id} is already in an alliance");
            return null;
        }

        public static string? AllianceJoin(KingdomCheck kingdom, long allianceId, bool alreadyMember)
        {
            var problem = KingdomReady(kingdom);
            if (problem != null)
                return problem;
            if (alreadyMember)
                return FormattableString.Invariant(
                    $"kingdom {kingdom.Id} is already in alliance {allianceId}");
            if (kingdom.InAlliance)
                return FormattableString.Invariant($"kingdom {kingdom.Id} is already in an alliance");
            return null;
        }

        public static string JoinRefused(long kingdomId, long allianceId) =>
            FormattableString.Invariant($"kingdom {kingdomId} could not join alliance {allianceId}");

        public static string? CityRebel(long cityId, bool alive, bool hasLeader,
            KingdomCheck? kingdom, bool leaderIsKing, bool capital, bool oneCity, bool leaderHasPlot,
            bool plotAvailable, bool worldLawsAllow, bool hasClan, bool civilizedUnit, bool assignedToCity, bool canBeForced)
        {
            if (!alive)
                return FormattableString.Invariant($"city {cityId} is not alive");
            if (!hasLeader)
                return FormattableString.Invariant($"city {cityId} has no leader");
            if (kingdom is null)
                return FormattableString.Invariant($"city {cityId} has no kingdom");
            var problem = KingdomReady(kingdom.Value);
            if (problem != null)
                return problem;
            if (leaderIsKing)
                return FormattableString.Invariant($"city {cityId}'s leader is the king");
            if (oneCity)
                return FormattableString.Invariant($"kingdom {kingdom.Value.Id} has only one city");
            if (capital)
                return FormattableString.Invariant($"city {cityId} is the capital");
            if (leaderHasPlot)
                return FormattableString.Invariant($"city {cityId}'s leader already has a plot");
            if (!plotAvailable)
                return "rebellion plot type is unavailable";
            if (!worldLawsAllow)
                return "rebellions are switched off by a world law";
            if (!hasClan)
                return FormattableString.Invariant($"city {cityId}'s leader has no clan");
            if (!civilizedUnit)
                return FormattableString.Invariant($"city {cityId}'s leader is not a unit of its civilized kingdom");
            if (!assignedToCity)
                return FormattableString.Invariant($"city {cityId}'s leader is not assigned to the city");
            if (!canBeForced)
                return FormattableString.Invariant($"city {cityId}'s rebellion plot cannot be forced");
            return null;
        }

        public static bool AlreadyAtWar(long left, long right, IEnumerable<WarSides> wars)
        {
            if (left == right)
                return false;

            foreach (var war in wars)
            {
                if (!war.Active)
                    continue;
                var leftAttacks = Contains(war.Attackers, left);
                var leftDefends = Contains(war.Defenders, left);
                var rightAttacks = Contains(war.Attackers, right);
                var rightDefends = Contains(war.Defenders, right);
                if ((leftAttacks && rightDefends) || (leftDefends && rightAttacks))
                    return true;
            }

            return false;
        }

        // The id of a kingdom created while the rebellion ran, or null when the city stayed put.
        public static long? NewKingdomId(long? kingdomBefore, long? cityKingdomAfter, long? leaderKingdomAfter)
        {
            if (cityKingdomAfter is long cityKingdom && cityKingdom != kingdomBefore)
                return cityKingdom;
            if (leaderKingdomAfter is long leaderKingdom && leaderKingdom != kingdomBefore)
                return leaderKingdom;
            return null;
        }

        public static string UnknownMessage(string kind, string id) =>
            FormattableString.Invariant($"unknown {kind} '{id}'");

        public static IReadOnlyList<string> Suggestions(string id, IEnumerable<string> known) =>
            Suggest.Top(id, known);

        private static string? KingdomReady(KingdomCheck kingdom)
        {
            if (kingdom.Wild)
                return FormattableString.Invariant($"kingdom {kingdom.Id} is not civilized");
            if (!kingdom.Alive)
                return FormattableString.Invariant($"kingdom {kingdom.Id} is not alive");
            return null;
        }

        private static bool Contains(IReadOnlyList<long> ids, long id)
        {
            for (var i = 0; i < ids.Count; i++)
            {
                if (ids[i] == id)
                    return true;
            }

            return false;
        }
    }
}
